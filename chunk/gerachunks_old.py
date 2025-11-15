
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
RAG para Contratos – Chunking por cláusulas/seções, indexação com Sentence-Transformers,
busca com MMR, auto-merge on read e compressão extractiva guiada pela pergunta.

Uso:
  Indexar:
    python rag_contratos.py index --data ./docs --save ./out \
        --chunk-size 512 --overlap 80 --pattern "*.pdf,*.docx,*.txt"

  Consultar:
    python rag_contratos.py query --index ./out --query "Qual é o prazo de vigência e multa por rescisão?" \
        --top-k 6 --n-candidates 24 --auto-merge --compress
"""

import os
import re
import gc
import json
import math
import glob
import argparse
import pickle
import unicodedata
from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Tuple, Optional

import numpy as np

# Dependências opcionais: FAISS e tiktoken
try:
    import faiss  # type: ignore
    HAS_FAISS = True
except Exception:
    HAS_FAISS = False

try:
    import tiktoken  # type: ignore
    HAS_TIKTOKEN = True
except Exception:
    HAS_TIKTOKEN = False

# Leitura de arquivos
try:
    import fitz  # PyMuPDF
    HAS_PYMUPDF = True
except Exception:
    HAS_PYMUPDF = False

try:
    import docx  # python-docx
    HAS_DOCX = True
except Exception:
    HAS_DOCX = False

# Embeddings
from sentence_transformers import SentenceTransformer

# -----------------------------
# Utilidades
# -----------------------------

def normalize_ws(text: str) -> str:
    text = text.replace('\r', '\n')
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    return text.strip()

def strip_accents(s: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')

def read_txt(path: str) -> str:
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        return normalize_ws(f.read())

def read_pdf(path: str) -> str:
    if not HAS_PYMUPDF:
        raise RuntimeError("pymupdf (fitz) não instalado. Instale com: pip install pymupdf")
    doc = fitz.open(path)
    texts = []
    for page in doc:
        t = page.get_text("text")
        if t:
            texts.append(t)
    doc.close()
    return normalize_ws("\n".join(texts))

def read_docx(path: str) -> str:
    if not HAS_DOCX:
        raise RuntimeError("python-docx não instalado. Instale com: pip install python-docx")
    d = docx.Document(path)
    paras = [p.text for p in d.paragraphs]
    return normalize_ws("\n".join(paras))

def load_documents(data_dir: str, patterns: List[str]) -> List[Dict[str, Any]]:
    files = []
    for pat in patterns:
        files.extend(glob.glob(os.path.join(data_dir, pat.strip()), recursive=True)) #mudança de função
    files = sorted(set(files))
    docs = []
    for fp in files:
        ext = os.path.splitext(fp)[1].lower()
        try:
            if ext == '.pdf':
                text = read_pdf(fp)
            elif ext == '.docx':
                text = read_docx(fp)
            elif ext in ('.txt', '.md'):
                text = read_txt(fp)
            else:
                print(f"[AVISO] Extensão não suportada, ignorando: {fp}")
                continue
            if text.strip():
                docs.append({"doc_id": os.path.basename(fp), "path": fp, "text": text})
        except Exception as e:
            print(f"[ERRO] Falha ao ler {fp}: {e}")
    return docs

# -----------------------------
# Tokenização
# -----------------------------

class TokenCounter:
    """
    Conta tokens aproximados. Preferência:
    1) tiktoken (cl100k_base, mais próxima de GPT-4/4o/3.5)
    2) fallback por palavras (~1 token ≈ 0.75 palavras, heurístico)
    """
    def __init__(self, model_name: str = "cl100k_base"):
        self.using_tiktoken = False
        self.encoder = None
        if HAS_TIKTOKEN:
            try:
                self.encoder = tiktoken.get_encoding(model_name)
                self.using_tiktoken = True
            except Exception:
                self.encoder = None
        # fallback

    def count(self, text: str) -> int:
        if self.using_tiktoken and self.encoder:
            return len(self.encoder.encode(text))
        # Heurística: ~1 token ≈ 0.75 palavras
        words = re.findall(r'\S+', text)
        return max(1, int(len(words) / 0.75))

# -----------------------------
# Detecção de cabeçalhos (cláusulas, seções)
# -----------------------------

HEADING_PATTERNS = [
    r'^\s*(CL[ÁA]USULA|CLAUSULA)\s+[\w\.\-ºªIVXLCDM]+.*$',
    r'^\s*(SEÇÃO|SECAO|CAP[ÍI]TULO|ANEXO)\s+[\w\.\-ºªIVXLCDM]+.*$',
    r'^\s*\d+(\.\d+){0,3}\s+.+$',     # 1 Título / 1.1 Subtítulo
    r'^\s*[IVXLCDM]+\.\s+.+$',        # Numeração romana "II. TÍTULO"
    r'^[A-Z0-9][A-Z0-9 \-_/]{5,}$'   # Linha em CAIXA ALTA como título
]
HEADING_RE = re.compile("|".join(HEADING_PATTERNS), flags=re.MULTILINE)

def split_into_sections(text: str) -> List[Dict[str, str]]:
    """
    Divide o documento por seções/cabeçalhos. Retorna lista de blocos com 'title' e 'body'.
    """
    lines = text.split("\n")
    blocks = []
    current_title = "INÍCIO"
    current_body = []

    def push_block():
        nonlocal blocks, current_title, current_body
        body_text = normalize_ws("\n".join(current_body))
        if body_text.strip():
            blocks.append({"title": current_title.strip(), "body": body_text})
        current_body = []

    for line in lines:
        if HEADING_RE.match(line.strip()):
            # flush bloco corrente
            push_block()
            current_title = line.strip()
        else:
            current_body.append(line)
    push_block()
    return blocks if blocks else [{"title": "ÚNICO", "body": text}]

# -----------------------------
# Segmentação em sentenças simples (PT/EN)
# -----------------------------

SENT_SPLIT_RE = re.compile(r'(?<=[\.\?\!\:\;])\s+(?=[A-ZÁÂÃÀÉÊÍÓÔÕÚÜÇ])|[\n]+')

def split_sentences(text: str) -> List[str]:
    # divide nas quebras de linha e pontuação forte; limpa espaços extras
    parts = [s.strip() for s in SENT_SPLIT_RE.split(text) if s.strip()]
    return parts if parts else [text.strip()]

# -----------------------------
# Chunking semântico com overlap
# -----------------------------

@dataclass
class Chunk:
    doc_id: str
    doc_path: str
    section_title: str
    chunk_id: str
    text: str
    start_sent_idx: int
    end_sent_idx: int

def make_chunks_from_section(doc_id: str,
                             doc_path: str,
                             section_title: str,
                             body: str,
                             chunk_size: int = 512,
                             overlap: int = 80,
                             token_counter: Optional[TokenCounter] = None) -> List[Chunk]:
    """
    Empacota sentenças em chunks até atingir chunk_size (tokens aproximados).
    Overlap é aplicado replicando as últimas sentenças necessárias do chunk anterior.
    """
    token_counter = token_counter or TokenCounter()
    sents = split_sentences(body)
    chunks: List[Chunk] = []

    i = 0
    last_end_sent = -1
    chunk_idx = 0

    while i < len(sents):
        current = []
        current_tokens = 0
        start_i = i

        # Se houver overlap, recua algumas sentenças do chunk anterior
        if chunks and overlap > 0:
            # Inclui sentenças de overlap do final do chunk anterior
            prev = chunks[-1]
            overlap_sents = sents[prev.end_sent_idx+1 - min(prev.end_sent_idx - prev.start_sent_idx + 1, 8):prev.end_sent_idx+1]
            # Limitamos a 8 sentenças de overlap máx. (ajuste fino)
            if overlap_sents:
                current.extend(overlap_sents)
                current_tokens += token_counter.count(" ".join(overlap_sents))
                start_i = i  # i se mantém no ponto atual; overlap é "copiado"

        # Empacota até chunk_size
        j = i
        while j < len(sents):
            cand = sents[j]
            cand_tokens = token_counter.count(cand)
            if current_tokens + cand_tokens > chunk_size and current:
                break
            current.append(cand)
            current_tokens += cand_tokens
            j += 1

        if not current:
            # sentença isolada que excede o tamanho -> força inclusão
            current = [sents[j]]
            j += 1

        text_chunk = "\n".join(current).strip()
        end_sent_idx = j - 1
        chunk_id = f"{doc_id}::sec:{abs(hash(section_title)) % 10**6}::idx:{chunk_idx}"
        chunks.append(Chunk(
            doc_id=doc_id,
            section_title=section_title,
            doc_path=doc_path,
            chunk_id=chunk_id,
            text=text_chunk,
            start_sent_idx=start_i,
            end_sent_idx=end_sent_idx
        ))

        chunk_idx += 1
        i = j

    return chunks

def chunk_document(doc: Dict[str, Any],
                   chunk_size: int = 512,
                   overlap: int = 80,
                   token_counter: Optional[TokenCounter] = None) -> List[Chunk]:
    token_counter = token_counter or TokenCounter()
    sections = split_into_sections(doc["text"])
    all_chunks: List[Chunk] = []
    for sec in sections:
        sec_text = f"{sec['title']}\n\n{sec['body']}".strip()
        sec_chunks = make_chunks_from_section(
            doc_id=doc["doc_id"],
            doc_path=doc["path"],
            section_title=sec["title"],
            body=sec_text,
            chunk_size=chunk_size,
            overlap=overlap,
            token_counter=token_counter
        )
        all_chunks.extend(sec_chunks)
    return all_chunks

# -----------------------------
# Indexação e Busca
# -----------------------------

@dataclass
class IndexConfig:
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
    normalize_embeddings: bool = True
    use_faiss: bool = True

class RAGIndex:
    def __init__(self, config: IndexConfig):
        self.config = config
        self.model = SentenceTransformer(self.config.embedding_model)
        self.emb_dim = self.model.get_sentence_embedding_dimension()
        self.vecs: Optional[np.ndarray] = None
        self.meta: List[Dict[str, Any]] = []
        self.faiss_index = None

    def _embed(self, texts: List[str], batch_size: int = 64) -> np.ndarray:
        embs = self.model.encode(texts, batch_size=batch_size, show_progress_bar=True, convert_to_numpy=True, normalize_embeddings=self.config.normalize_embeddings)
        return embs.astype('float32')

    def build(self, chunks: List[Chunk], use_faiss: Optional[bool] = None):
        use_faiss = self.config.use_faiss if use_faiss is None else use_faiss
        texts = [c.text for c in chunks]
        self.meta = [asdict(c) for c in chunks]
        self.vecs = self._embed(texts)
        if use_faiss and HAS_FAISS:
            index = faiss.IndexFlatIP(self.emb_dim)  # IP com vetores normalizados == cos
            index.add(self.vecs)
            self.faiss_index = index
        else:
            self.faiss_index = None

    def save(self, out_dir: str):
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "meta.pkl"), "wb") as f:
            pickle.dump(self.meta, f)
        if self.faiss_index is not None and HAS_FAISS:
            faiss.write_index(self.faiss_index, os.path.join(out_dir, "vectors.faiss"))
        else:
            assert self.vecs is not None
            np.save(os.path.join(out_dir, "vectors.npy"), self.vecs)
        with open(os.path.join(out_dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump(asdict(self.config), f, ensure_ascii=False, indent=2)

    @staticmethod
    def load(out_dir: str) -> "RAGIndex":
        with open(os.path.join(out_dir, "config.json"), "r", encoding="utf-8") as f:
            cfg = IndexConfig(**json.load(f))
        idx = RAGIndex(cfg)
        with open(os.path.join(out_dir, "meta.pkl"), "rb") as f:
            idx.meta = pickle.load(f)
        if os.path.exists(os.path.join(out_dir, "vectors.faiss")) and HAS_FAISS and cfg.use_faiss:
            idx.faiss_index = faiss.read_index(os.path.join(out_dir, "vectors.faiss"))
            idx.emb_dim = idx.faiss_index.d
            idx.vecs = None
        else:
            idx.vecs = np.load(os.path.join(out_dir, "vectors.npy"))
            idx.emb_dim = idx.vecs.shape[1]
            idx.faiss_index = None
        # Lazy-load do modelo para consultas
        idx.model = SentenceTransformer(cfg.embedding_model)
        return idx

    #Pra uma filltragem de busca inteligente fiz uma mudanças nessa função.
    def search(self, query: str, top_k: int = 6, n_candidates: int = 24, mmr_lambda: float = 0.5, filter_doc_id: Optional[str] = None, filter_path: Optional[str] = None) -> List[Dict[str, Any]]:
        
        q = self.model.encode([query], convert_to_numpy=True, normalize_embeddings=self.config.normalize_embeddings).astype('float32')[0]
        
        # --- LÓGICA DE FILTRO PRÉ-BUSCA ---
        use_filtering = filter_doc_id or filter_path
        
        if use_filtering:
            if self.vecs is None:
                raise RuntimeError("Filtros (filter-doc-id, filter-path) exigem 'vectors.npy'. O índice FAISS puro não é suportado. Re-indexe com --use-faiss 0 ou garanta que 'vectors.npy' esteja presente.")
            
            # 1. Identifica os índices globais que passam no filtro
            candidate_global_indices = list(range(len(self.meta)))
            if filter_doc_id:
                candidate_global_indices = [
                    i for i in candidate_global_indices 
                    if self.meta[i]["doc_id"] == filter_doc_id
                ]
            if filter_path:
                candidate_global_indices = [
                    i for i in candidate_global_indices
                    # Garante que doc_path existe no metadado (deve existir após Alteração 1)
                    if filter_path in self.meta[i].get("doc_path", "")
                ]

            if not candidate_global_indices:
                return [] # Nenhum chunk corresponde ao filtro

            # 2. Cria subconjuntos de vetores para a busca
            search_vecs = self.vecs[candidate_global_indices]
            # Mapeia o índice local (do search_vecs) de volta para o índice global (do self.vecs)
            local_to_global_map = {local_idx: global_idx for local_idx, global_idx in enumerate(candidate_global_indices)}
            
            # 3. Busca no subconjunto
            sims = search_vecs @ q
            n_candidates_eff = min(n_candidates, len(sims))
            # idxs_local_candidates são índices locais (referentes ao search_vecs)
            idxs_local_candidates = np.argsort(-sims)[:n_candidates_eff]
            cand_vecs_for_mmr = search_vecs[idxs_local_candidates]
            
            # 4. MMR (opera em índices locais)
            selected_mmr_local_idxs = mmr_select(q, cand_vecs_for_mmr, k=top_k, lambda_mult=mmr_lambda)
            
            # 5. Mapeia de volta para índices globais
            selected_global = []
            for local_mmr_idx in selected_mmr_local_idxs:
                local_subset_idx = idxs_local_candidates[local_mmr_idx]
                global_idx = local_to_global_map[local_subset_idx]
                selected_global.append(int(global_idx))
                
            # Scores globais para os resultados
            all_global_sims = self.vecs @ q

        else:
            # --- LÓGICA ORIGINAL (SEM FILTRO) ---
            if self.faiss_index is not None:
                D, I = self.faiss_index.search(q.reshape(1, -1), n_candidates)
                # sims = D[0] # Scores do FAISS
                idxs_global_candidates = I[0]
                
                # O seu código em cmd_query já carrega self.vecs para MMR.
                if self.vecs is None:
                     raise RuntimeError("MMR com FAISS exige que 'vectors.npy' também esteja presente.")
                all_global_sims = self.vecs @ q # Usamos scores do numpy para consistência
                cand_vecs_for_mmr = self._get_vectors_by_indices(idxs_global_candidates)
            
            else:
                assert self.vecs is not None
                all_global_sims = self.vecs @ q
                idxs_global_candidates = np.argsort(-all_global_sims)[:n_candidates]
                cand_vecs_for_mmr = self.vecs[idxs_global_candidates]
                
            # MMR
            selected_mmr_local_idxs = mmr_select(q, cand_vecs_for_mmr, k=top_k, lambda_mult=mmr_lambda)
            
            # Mapeia de volta para global (aqui local_idxs = global_idxs)
            selected_global = [int(idxs_global_candidates[i]) for i in selected_mmr_local_idxs]

        # --- PREPARAR RESULTADOS (Comum a ambos os paths) ---
        results = []
        for rank, gi in enumerate(selected_global, 1):
            m = self.meta[gi].copy()
            m["rank"] = rank
            m["score"] = float(all_global_sims[gi]) 
            results.append(m)
        return results

def mmr_select(query_vec: np.ndarray, cand_vecs: np.ndarray, k: int = 6, lambda_mult: float = 0.5) -> List[int]:
    """
    Implementação de MMR.
    query_vec: (d,)
    cand_vecs: (n, d) normalizados
    Retorna índices locais (0..n-1) dos k selecionados.
    """
    n = cand_vecs.shape[0]
    if n == 0:
        return []
    k = min(k, n)
    sim_to_query = cand_vecs @ query_vec  # (n,)
    selected: List[int] = []
    candidates = set(range(n))
    # Primeiro: o mais similar
    first = int(np.argmax(sim_to_query))
    selected.append(first)
    candidates.remove(first)

    while len(selected) < k and candidates:
        # Similaridade máxima de cada candidato com os já selecionados
        S = cand_vecs[selected] @ cand_vecs.T  # (len(selected), n)
        max_sim_to_selected = S.max(axis=0)  # (n,)
        # MMR: lambda * sim(query, d) - (1 - lambda) * max_sim(d, S)
        mmr_score = lambda_mult * sim_to_query - (1 - lambda_mult) * max_sim_to_selected
        for s in selected:
            mmr_score[s] = -np.inf
        # Remove candidatos já escolhidos
        for c in range(n):
            if c not in candidates:
                mmr_score[c] = -np.inf
        pick = int(np.argmax(mmr_score))
        selected.append(pick)
        candidates.remove(pick)
    return selected

# -----------------------------
# Pós-processamento (auto-merge e compressão)
# -----------------------------

def auto_merge_on_read(results: List[Dict[str, Any]],
                       meta_all: List[Dict[str, Any]],
                       max_tokens_per_group: int = 700,
                       token_counter: Optional[TokenCounter] = None) -> List[Dict[str, Any]]:
    """
    Une chunks adjacentes do MESMO documento e seção, até um teto de tokens por grupo.
    """
    token_counter = token_counter or TokenCounter()
    # Mapear chunk_id -> idx em meta_all
    id_to_metaidx = {m["chunk_id"]: i for i, m in enumerate(meta_all)}

    grouped: List[Dict[str, Any]] = []
    visited = set()

    for r in results:
        if r["chunk_id"] in visited:
            continue
        doc_id = r["doc_id"]
        section = r["section_title"]

        # Começa pelo chunk atual e tenta expandir vizinhos sequenciais (idx +/- 1)
        idx = id_to_metaidx[r["chunk_id"]]
        text = meta_all[idx]["text"]
        start = idx
        end = idx
        budget = max_tokens_per_group - token_counter.count(text)

        # Expande para trás
        j = idx - 1
        while j >= 0:
            mj = meta_all[j]
            if mj["doc_id"] != doc_id or mj["section_title"] != section:
                break
            t = mj["text"]
            ct = token_counter.count(t)
            if ct <= budget:
                text = t + "\n\n" + text
                start = j
                budget -= ct
                j -= 1
            else:
                break

        # Expande para frente
        j = idx + 1
        while j < len(meta_all):
            mj = meta_all[j]
            if mj["doc_id"] != doc_id or mj["section_title"] != section:
                break
            t = mj["text"]
            ct = token_counter.count(t)
            if ct <= budget:
                text = text + "\n\n" + t
                end = j
                budget -= ct
                j += 1
            else:
                break

        # Marca visitados
        for k in range(start, end + 1):
            visited.add(meta_all[k]["chunk_id"])

        grouped.append({
            "doc_id": doc_id,
            "section_title": section,
            "text": text,
            "merged_from": [meta_all[k]["chunk_id"] for k in range(start, end + 1)]
        })

    return grouped

PT_STOPWORDS = set("""
a ao aos as às de do da dos das dum duma num numa o os a as um uma uns umas
com por para porquê porque que e ou mas porém todavia contudo então logo já
no na nos nas ao à até sob sobre entre perante contra diante após antes
se seu sua seus suas nele nela neles nelas deste desta destes destas
esse essa esses essas aquele aquela aqueles aquelas isto isso aquilo
é são foi eram será serão fui foram sido sendo
""".split())

def compress_extractive_by_query(text: str, query: str, max_tokens: int = 220, token_counter: Optional[TokenCounter] = None) -> str:
    """
    Compressão simples: seleciona sentenças com maior sobreposição de termos com a query.
    """
    token_counter = token_counter or TokenCounter()
    sents = split_sentences(text)
    q_terms = [w.lower() for w in re.findall(r'\w+', strip_accents(query)) if w.lower() not in PT_STOPWORDS and len(w) > 1]
    scored = []
    for s in sents:
        s_terms = [w.lower() for w in re.findall(r'\w+', strip_accents(s))]
        overlap = len(set(q_terms) & set(s_terms))
        scored.append((overlap, s))
    scored.sort(key=lambda x: (-x[0], len(x[1])))  # maior overlap, depois menor comprimento

    out = []
    total = 0
    for _, s in scored:
        c = token_counter.count(s)
        if total + c <= max_tokens:
            out.append(s)
            total += c
        if total >= max_tokens:
            break
    if not out:
        # fallback: início do texto
        return " ".join(sents)[:1000]
    return " ".join(out)

# -----------------------------
# CLI
# -----------------------------

def cmd_index(args):
    patterns = [p.strip() for p in args.pattern.split(",")] if args.pattern else ["*.pdf", "*.docx", "*.txt"]
    docs = load_documents(args.data, patterns)
    print(f"[INFO] Documentos carregados: {len(docs)}")

    token_counter = TokenCounter()
    all_chunks: List[Chunk] = []
    for d in docs:
        chs = chunk_document(d, chunk_size=args.chunk_size, overlap=args.overlap, token_counter=token_counter)
        all_chunks.extend(chs)
        print(f"[INFO] {d['doc_id']}: {len(chs)} chunks")

    cfg = IndexConfig(
        embedding_model=args.embedding_model,
        normalize_embeddings=True,
        use_faiss=(args.use_faiss and HAS_FAISS)
    )
    index = RAGIndex(cfg)
    index.build(all_chunks, use_faiss=cfg.use_faiss)
    index.save(args.save)
    print(f"[OK] Índice salvo em: {args.save}")

def cmd_query(args):
    index = RAGIndex.load(args.index)
    # Segurança: para MMR com FAISS, precisamos dos vetores na memória também
    if index.faiss_index is not None:
        print("[AVISO] FAISS ativo. Para MMR, certifique-se de reconstruir mantendo vetores numpy também "
              "(ajuste o código se quiser ambos). Por ora, troca para busca numpy.")
        # Carrega os vetores fallback (se existir)
        vec_path = os.path.join(args.index, "vectors.npy")
        if os.path.exists(vec_path):
            index.vecs = np.load(vec_path)
        else:
            raise RuntimeError("vectors.npy não encontrado. Reconstrua com --use-faiss 0 para usar MMR.")

    results = index.search(args.query, top_k=args.top_k, n_candidates=args.n_candidates, mmr_lambda=args.mmr_lambda, filter_doc_id=args.filter_doc_id, filter_path=args.filter_path) #dois novos argumentos

    contexts = []
    for r in results:
        contexts.append({
            "doc_id": r["doc_id"],
            "section_title": r["section_title"],
            "chunk_id": r["chunk_id"],
            "score": r["score"],
            "text": r["text"]
        })

    # Pós-processamento
    if args.auto_merge:
        merged = auto_merge_on_read(results, index.meta, max_tokens_per_group=args.auto_merge_max_tokens)
        contexts = []
        # Recalcula um "score" simples (média dos scores dos chunks originais quando possível)
        for m in merged:
            base_scores = []
            for cid in m["merged_from"]:
                meta_idx = next((i for i, mm in enumerate(index.meta) if mm["chunk_id"] == cid), None)
                if meta_idx is not None:
                    # Não temos os scores individuais aqui facilmente; usamos 0 como placeholder
                    base_scores.append(0.0)
            contexts.append({
                "doc_id": m["doc_id"],
                "section_title": m["section_title"],
                "score": float(np.mean(base_scores) if base_scores else 0.0),
                "text": m["text"]
            })

    if args.compress:
        tc = TokenCounter()
        contexts = [
            {
                **c,
                "text": compress_extractive_by_query(c["text"], args.query, max_tokens=args.compress_max_tokens, token_counter=tc)
            }
            for c in contexts
        ]

    # Limita contexto total por orçamento de tokens enviado ao LLM
    if args.context_budget > 0:
        tc = TokenCounter()
        total = 0
        trimmed = []
        for c in contexts:
            ct = tc.count(c["text"])
            if total + ct <= args.context_budget:
                trimmed.append(c)
                total += ct
            else:
                break
        contexts = trimmed

    output = {
        "query": args.query,
        "top_k": args.top_k,
        "contexts": contexts,
        "sources": [
            {"doc_id": c["doc_id"], "section_title": c["section_title"]} for c in contexts
        ]
    }

    print(json.dumps(output, ensure_ascii=False, indent=2))

    if args.show_prompt:
        prompt = build_prompt(args.query, contexts)
        print("\n================= PROMPT SUGERIDO =================\n")
        print(prompt)

def build_prompt(query: str, contexts: List[Dict[str, Any]]) -> str:
    ctx_text = "\n\n".join(
        [f"[Doc: {c['doc_id']} | Seção: {c['section_title']}]\n{c['text']}" for c in contexts]
    )
    return f"""Você é um assistente jurídico. Responda de forma fiel às fontes abaixo, citando Doc e Seção quando pertinente. 
Se a resposta não estiver clara nas fontes, diga explicitamente que não foi possível confirmar.

### Pergunta
{query}

### Fontes (excerto)
{ctx_text}

### Regras
- Cite os trechos relevantes nas fontes, se possível.
- Não invente informações que não estejam nas fontes.
- Responda de maneira objetiva e estruturada.
"""

def parse_args():
    p = argparse.ArgumentParser(description="RAG para Contratos (chunking por cláusulas, MMR, auto-merge, compressão).")
    sub = p.add_subparsers(dest="cmd")

    # index
    pi = sub.add_parser("index", help="Indexa documentos em uma pasta.")
    pi.add_argument("--data", type=str, required=True, help="Pasta com documentos.")
    pi.add_argument("--save", type=str, required=True, help="Pasta de saída do índice.")
    pi.add_argument("--pattern", type=str, default="*.pdf,*.docx,*.txt", help="Padrões separados por vírgula.")
    pi.add_argument("--chunk-size", type=int, default=512, help="Tamanho do chunk (tokens aprox.).")
    pi.add_argument("--overlap", type=int, default=80, help="Overlap entre chunks (tokens aprox.).")
    pi.add_argument("--embedding-model", type=str,
                    default="sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
                    help="Modelo de embeddings (Sentence-Transformers).")
    pi.add_argument("--use-faiss", type=int, default=1, help="1=usar FAISS (se disponível), 0=numpy.")
    pi.set_defaults(func=cmd_index)

    # query
    pq = sub.add_parser("query", help="Consulta o índice.")
    pq.add_argument("--index", type=str, required=True, help="Pasta do índice salvo.")
    pq.add_argument("--query", type=str, required=True, help="Pergunta do usuário.")
    pq.add_argument("--top-k", type=int, default=6, help="Número final de chunks.")
    pq.add_argument("--n-candidates", type=int, default=24, help="Candidatos iniciais antes do MMR.")
    pq.add_argument("--mmr-lambda", type=float, default=0.5, help="Equilíbrio relevância/diversidade (0..1).")
    pq.add_argument("--filter-doc-id", type=str, default=None, help="Busca apenas neste doc_id (filename).") #novo argumentos
    pq.add_argument("--filter-path", type=str, default=None, help="Busca apenas em chunks cujo 'path' contém este texto (e.g., um subdiretório).")#novo argumentos
    pq.add_argument("--auto-merge", action="store_true", help="Une chunks adjacentes na leitura.")#novo argumentos
    pq.add_argument("--auto-merge-max-tokens", type=int, default=700, help="Teto de tokens por grupo (auto-merge).")
    pq.add_argument("--compress", action="store_true", help="Compressão extractiva guiada pela pergunta.")
    pq.add_argument("--compress-max-tokens", type=int, default=220, help="Tokens por chunk após compressão.")
    pq.add_argument("--context-budget", type=int, default=1500, help="Orçamento de tokens total enviado ao LLM (0=ilimitado).")
    pq.add_argument("--show-prompt", action="store_true", help="Exibe prompt sugerido para o LLM.")
    pq.set_defaults(func=cmd_query)

    return p.parse_args()

def main():
    args = parse_args()
    if not args.cmd:
        print(__doc__)
        return
    args.func(args)

if __name__ == "__main__":
    main()
