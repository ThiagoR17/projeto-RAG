import json
import sys
import numpy as np
import faiss
from .config import settings
from .model import embed_texts, rerank_results
import os
from typing import Optional
from rank_bm25 import BM25Okapi
import re
import pickle # Para salvar/carregar o BM25

script_dir = os.path.dirname(os.path.abspath(__file__))
root_dir = os.path.dirname(script_dir)
sys.path.append(root_dir)

# Mantém o modelo BM25 do último carregamento
_bm25_model: BM25Okapi | None = None


def load_chunks_from_json(path="data/chunks.json"):
    """Lê um arquivo JSON com chunks e retorna listas."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    ids = [item.get("id", str(i)) for i, item in enumerate(data)]
    texts = [item.get("text", "") for item in data]
    items = [item.get("item", "") for item in data]
    metadata_list = [item.get("metadata", None) for item in data]
    
    return ids, texts, items, metadata_list

def _tokenize_text(text: str) -> list[str]:
    """Tokenização simples para BM25"""
    text = re.sub(r'[^\w\s]', ' ', text.lower())
    tokens = [token.strip() for token in text.split() if token.strip()]
    return tokens


def build_index(ids: list, texts: list, items: list, metadata_list: list[dict]):
    """Cria e salva FAISS, metadados e modelo BM25."""
    try:
        import faiss
    except Exception as e:
        raise RuntimeError("FAISS não encontrado.") from e

    # 1. Prepara BM25
    global _bm25_model
    tokenized_texts = [_tokenize_text(text) for text in texts]
    _bm25_model = BM25Okapi(tokenized_texts)
    print(f"Modelo BM25 construído com {len(tokenized_texts)} documentos.")
    
    # Salva o modelo BM25 (requer 'BM25_PATH' em config.py)
    try:
        with open(settings.BM25_PATH, "wb") as f_bm25:
            pickle.dump(_bm25_model, f_bm25)
    except Exception as e:
        print(f"Aviso: Falha ao salvar BM25_PATH. Defina-o em config.py. Erro: {e}")


    # 2. Prepara FAISS
    embeddings = embed_texts(texts, normalize_embeddings=True)
    dim = embeddings.shape[1]
    index = faiss.IndexFlatIP(dim)
    index.add(embeddings)
    
    # 3. Prepara Metadados
    meta_records = []
    for position, (t, i) in enumerate(zip(texts, items)):
        record = {"text": t, "item": i}
        if metadata_list is not None and position < len(metadata_list):
            md = metadata_list[position]
            if md is not None:
                record["metadata"] = md
        meta_records.append(record)
    
    meta = np.array(meta_records, dtype=object)
    
    # 4. Salva FAISS e Metadados
    faiss.write_index(index, settings.INDEX_PATH)
    np.save(settings.META_PATH, meta, allow_pickle=True)
    
    print(f"Índice FAISS e Metadados salvos. Total: {len(texts)} chunks.")
    return index


def load_index():
    """Carrega FAISS, Metadados e BM25 do disco."""
    global _bm25_model
    
    if not os.path.exists(settings.INDEX_PATH) or not os.path.exists(settings.META_PATH):
        print("Arquivos de índice (index.faiss) ou metadados (meta.npy) não encontrados.")
        return None, None
    
    try:
        import faiss
    except Exception as e:
        raise RuntimeError("FAISS não encontrado.") from e

    # Carrega FAISS e Metadados
    index = faiss.read_index(settings.INDEX_PATH)
    meta = np.load(settings.META_PATH, allow_pickle=True)
    
    # Carrega BM25
    try:
        if os.path.exists(settings.BM25_PATH):
            with open(settings.BM25_PATH, "rb") as f_bm25:
                _bm25_model = pickle.load(f_bm25)
            print(f"Modelo BM25 carregado. {len(meta)} documentos.")
        else:
            # Fallback: Recria o BM25 se o arquivo não existir
            print("Arquivo BM25 não encontrado. Recriando a partir dos metadados...")
            texts = [m.get("text", "") for m in meta]
            tokenized_texts = [_tokenize_text(text) for text in texts]
            _bm25_model = BM25Okapi(tokenized_texts)
            print(f"Modelo BM25 recriado com {len(texts)} documentos.")
    except Exception as e:
        print(f"Aviso: Falha ao carregar/recriar BM25. Erro: {e}")
        _bm25_model = None

    return index, meta


def _mmr_rerank(query_vec: np.ndarray, doc_vecs: np.ndarray, lambda_mult: float, top_k: int) -> list:
    """Aplica Maximal Marginal Relevance (MMR) para reordenar doc_vecs."""
    sim_to_query = (doc_vecs @ query_vec.T).ravel()
    sim_between_docs = doc_vecs @ doc_vecs.T
    selected = []
    candidates = list(range(doc_vecs.shape[0]))
    
    if not candidates:
        return []
        
    first = int(np.argmax(sim_to_query))
    selected.append(first)
    candidates.remove(first)
    
    while len(selected) < min(top_k, doc_vecs.shape[0]) and candidates:
        mmr_scores = []
        for c in candidates:
            relevance = sim_to_query[c]
            if selected:
                diversity = np.max(sim_between_docs[c, selected])
            else:
                diversity = 0.0
            score = lambda_mult * relevance - (1.0 - lambda_mult) * diversity
            mmr_scores.append((score, c))
        mmr_scores.sort(reverse=True)
        _, chosen = mmr_scores[0]
        selected.append(chosen)
        candidates.remove(chosen)
    return selected


def _hybrid_search(query: str, index, meta, k: int, min_score: Optional[float], alpha: float):
    """Busca híbrida (requer adaptação para filtros e rerank)."""
    global _bm25_model
    if _bm25_model is None:
        raise RuntimeError("Modelo lexico não encontrado. Recarregue o índice.")
    
    # ... (lógica do _hybrid_search) ...
    # (Esta função precisaria ser adaptada para aceitar k_pool e filtros)
    print("Aviso: Filtros e Rerank não estão implementados para busca híbrida.")
    
    q_emb = embed_texts([query], normalize_embeddings=True)
    pool_size = max(k * 3, 50)
    D_emb, I_emb = index.search(q_emb, pool_size)
    query_tokens = _tokenize_text(query)
    bm25_scores = _bm25_model.get_scores(query_tokens)
    emb_scores = D_emb[0]
    emb_scores_norm = (emb_scores - emb_scores.min()) / (emb_scores.max() - emb_scores.min() + 1e-8)
    bm25_scores_norm = (bm25_scores - bm25_scores.min()) / (bm25_scores.max() - bm25_scores.min() + 1e-8)
    hybrid_scores = {}
    for idx, emb_score in zip(I_emb[0], emb_scores_norm):
        if idx != -1 and idx < len(meta):
            hybrid_scores[int(idx)] = alpha * emb_score + (1 - alpha) * bm25_scores_norm[int(idx)]
    top_bm25_indices = np.argsort(bm25_scores)[-k*2:]
    for idx in top_bm25_indices:
        if idx not in hybrid_scores and bm25_scores[idx] > 0:
            hybrid_scores[idx] = alpha * 0.0 + (1 - alpha) * bm25_scores_norm[idx]
    if hybrid_scores:
        max_hybrid = max(hybrid_scores.values())
        min_hybrid = min(hybrid_scores.values())
        if max_hybrid > min_hybrid:
            for idx in hybrid_scores:
                hybrid_scores[idx] = (hybrid_scores[idx] - min_hybrid) / (max_hybrid - min_hybrid)
    sorted_indices = sorted(hybrid_scores.items(), key=lambda x: x[1], reverse=True)
    results = []
    for rank, (idx, hybrid_score) in enumerate(sorted_indices[:k]):
        if min_score is not None and hybrid_score < min_score: continue
        entry = meta[idx]
        emb_score_orig, bm25_score_orig = 0.0, 0.0
        for emb_idx, emb_score in zip(I_emb[0], D_emb[0]):
            if int(emb_idx) == idx:
                emb_score_orig = float(emb_score)
                break
        if idx < len(bm25_scores):
            bm25_score_orig = float(bm25_scores_norm[idx])
        hit = {
            "text": entry.get("text"), "item": entry.get("item"),
            "score": float(hybrid_score), "score_semantico": emb_score_orig,
            "score_lexico": bm25_score_orig, "index": int(idx), "rank": rank
        }
        if isinstance(entry, dict) and "metadata" in entry:
            hit["metadata"] = entry["metadata"]
        results.append(hit)
    return results


def search_index(
    query, 
    k=None, 
    pool_multiplier: float = 5.0, 
    pool_min: int = 20, 
    lambda_mmr: float = 0.5, 
    min_score: Optional[float] = None, 
    use_mmr: bool = True, 
    use_hybrid: bool = False, 
    alpha: float = 0.7, 
    use_rerank: bool = True,
    # Nossos parâmetros de filtro
    filter_pasta: str | None = None,
    filter_document: str | None = None
):
    """
    Busca no índice com suporte a MMR, filtros e re-ranking.
    """
    try:
        import faiss
    except Exception as e:
        raise RuntimeError("FAISS não encontrado.") from e
    
    k = k or settings.TOP_K
    index, meta = load_index()
    if index is None or meta is None:
        raise RuntimeError("Index not found. Build index first.")

    # Se for híbrido, chama a função e retorna
    if use_hybrid:
        return _hybrid_search(query, index, meta, k, min_score, alpha)

    # --- 1. SETUP DO POOL DE BUSCA ---
    if filter_pasta or filter_document:
        k_pool = max(int(k * pool_multiplier), pool_min * 2, k * 5)
    else:
        k_pool = k
        
    if use_mmr: # MMR sempre busca um pool maior
         k_pool = max(int(k * pool_multiplier), pool_min, k_pool)

    
    # --- 2. BUSCA INICIAL (POPULAR A LISTA 'results') ---
    results = []
    q_emb = embed_texts([query], normalize_embeddings=True)

    if not use_mmr:
        # Busca Simples
        D, I = index.search(q_emb, k_pool)
        
        for rank, (idx, score) in enumerate(zip(I[0], D[0])):
            if idx == -1 or idx < 0 or idx >= len(meta): continue
            if min_score is not None and float(score) < min_score: continue
            
            entry = meta[int(idx)]
            results.append({
                "text": entry.get("text"), "item": entry.get("item"),
                "score": float(score), "score_semantico": float(score),
                "score_lexico": 0.0, "index": int(idx), "rank": rank,
                "metadata": entry.get("metadata", {})
            })
    
    else:
        # Busca com MMR
        D, I = index.search(q_emb, k_pool)

        valid_mask = I[0] != -1
        I_valid = I[0][valid_mask]
        
        if I_valid.size > 0:
            doc_vecs = np.zeros((I_valid.size, index.d), dtype=np.float32)
            for pos, idx in enumerate(I_valid):
                if idx >= 0 and idx < index.ntotal:
                    doc_vecs[pos] = index.reconstruct(int(idx))

            selected_positions = _mmr_rerank(q_emb, doc_vecs, lambda_mmr, top_k=k_pool)

            for rank, pos in enumerate(selected_positions):
                idx = int(I_valid[pos])
                score = float(np.dot(doc_vecs[pos], q_emb[0]))
                if min_score is not None and score < min_score: continue
                if idx < 0 or idx >= len(meta): continue
                
                entry = meta[idx]
                results.append({
                    "text": entry.get("text"), "item": entry.get("item"),
                    "score": score, "score_semantico": score,
                    "score_lexico": 0.0, "index": int(idx), "rank": rank,
                    "metadata": entry.get("metadata", {})
                })

    # --- 3. APLICA O PÓS-FILTRO ---
    if filter_pasta or filter_document:
        filtered_results = []
        for hit in results:
            metadata = hit.get("metadata", {})
            if not metadata:
                continue

            # Filtro de Pasta
            if filter_pasta and metadata.get("pasta", "").lower() != filter_pasta.lower():
                continue

            # Filtro de Documento
            if filter_document and metadata.get("document", "").lower() != filter_document.lower():
                continue

            filtered_results.append(hit)
        
        results = filtered_results

    # --- 4. APLICA O RE-RANKING (CORRIGIDO) ---
    if use_rerank and results:
        try:
            candidate_texts = [r["text"] for r in results]
            
        
            ranked_list = rerank_results(query, candidate_texts) 
            
            rerank_scores = {text: score for _, text, score in ranked_list}
            
            for r in results:
                r["score_rerank"] = rerank_scores.get(r["text"], 0.0)
            
            results.sort(key=lambda x: x.get("score_rerank", 0.0), reverse=True)

        except Exception as e:
            # Imprime o erro real
            print(f" {e}")

    # --- 5. RETORNO FINAL ---
    final_k_results = results[:k]
    for i, r in enumerate(final_k_results):
        r["rank"] = i

    return final_k_results