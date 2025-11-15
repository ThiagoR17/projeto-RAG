import pdfplumber
import re
import json
import unicodedata
import os
import sys 
import glob
from typing import List, Dict, Tuple
import io
import csv


from app.database import SessionLocal
from app import crud
from app.bddir import Base, engine 

try:
    import tiktoken
except Exception:
    tiktoken = None
# ... (o resto dos seus imports de OCR estão ok) ...
try:
    import pytesseract
    from PIL import Image
    import cv2
    import numpy as np
except Exception:
    pytesseract = None
    Image = None
    cv2 = None
    np = None



def adjust_token_limits(pdf_path: str) -> tuple[int, int, int, int]:
    """Ajusta dinamicamente os limites de tokens com base no número de páginas do PDF.
       Valores base são para 100 páginas:
       TARGET=800, MIN=600, MAX=1000, OVERLAP=100
    """
    import pdfplumber

    try:
        with pdfplumber.open(pdf_path) as pdf:
            num_pages = len(pdf.pages)
    except Exception:
        num_pages = 1  # fallback

    # Evita valores absurdos
    num_pages = max(1, num_pages)

    # Base: 100 páginas
    base_pages = 100
    base_target = 800
    base_min = 600
    base_max = 1000
    base_overlap = 100

    # Fator proporcional ao número de páginas
    factor = num_pages / base_pages

    # Mantém limites mínimos e máximos razoáveis
    target_tokens = int(base_target * factor)
    min_tokens = int(base_min * factor)
    max_tokens = int(base_max * factor)
    overlap_tokens = int(base_overlap * factor ** 0.5)  # cresce mais suave

    # Evita chunks minúsculos
    target_tokens = max(target_tokens, 300)
    min_tokens = max(min_tokens, 200)
    overlap_tokens = max(overlap_tokens, 50)

    print(f" PDF com {num_pages} páginas → TARGET={target_tokens}, MIN={min_tokens}, MAX={max_tokens}, OVERLAP={overlap_tokens}")
    return target_tokens, min_tokens, max_tokens, overlap_tokens


DEFAULT_TARGET_TOKENS = 800
DEFAULT_MIN_TOKENS = 600
DEFAULT_MAX_TOKENS = 1000
DEFAULT_OVERLAP_TOKENS = 100

def get_tokenizer():
    if tiktoken is None:
        raise RuntimeError(
            "Dependência 'tiktoken' não encontrada. Adicione ao requirements e instale."
        )
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    enc = get_tokenizer()
    return len(enc.encode(text or ""))


def slice_by_tokens(text: str, start_tokens: int, max_tokens: int) -> Tuple[str, int]:
    enc = get_tokenizer()
    ids = enc.encode(text or "")
    end = min(start_tokens + max_tokens, len(ids))
    chunk_ids = ids[start_tokens:end]
    return enc.decode(chunk_ids), end


def normalize_text(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"-\n(?=\w)", "", s)
    s = re.sub(r"\s*\n\s*", "\n", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([,;:.!?])", r"\1", s)
    return s.strip()



def clean_page_artifacts(text: str, pdf_filename: str) -> str:
    """Aceita pdf_filename para remover cabeçalhos/rodapés dinamicamente."""
    lines = [ln for ln in text.splitlines() if ln is not None]
    cleaned: List[str] = []

    # Extrai o nome base do arquivo (ex: "Contrato BMW_Araquari_Completo")
    base_name = ""
    if pdf_filename:
        # Pega o nome do arquivo sem a extensão
        base_name = os.path.splitext(pdf_filename)[0]

    for ln in lines:
        ln_stripped = ln.strip()
        if not ln_stripped:
            continue
        # Remove números de página
        if re.fullmatch(r"[\-–—]*\d{1,4}[\-–—]*", ln_stripped):
            continue
        # Remove rodapé/cabeçalho se contiver o nome do arquivo
        if base_name and base_name in ln_stripped and len(ln_stripped) < 80:
            continue
        cleaned.append(ln)
    return "\n".join(cleaned)


def extract_tables_with_pdfplumber(pdf_path: str) -> Dict[int, List[str]]:
    # ... (Seu código original aqui - sem mudanças) ...
    tables_by_page: Dict[int, List[str]] = {}
    pdf_base = os.path.splitext(os.path.basename(pdf_path))[0]
    data_tables_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "tables")
    os.makedirs(data_tables_dir, exist_ok=True)

    try:
        with pdfplumber.open(pdf_path) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                tables = page.extract_tables() or []
                if not tables:
                    continue
                for t_i, table in enumerate(tables, start=1):
                    rows = [[(cell if cell is not None else "") for cell in row] for row in table]
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerows(rows)
                    csv_text = buf.getvalue()

                    csv_name = f"{pdf_base}_p{idx}_t{t_i}.csv"
                    csv_path = os.path.join(data_tables_dir, csv_name)
                    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
                        fh.write(csv_text)

                    tables_by_page.setdefault(idx, []).append(csv_text)
    except Exception as e:
        print(f"Erro ao extrair tabelas com pdfplumber: {e}")

    return tables_by_page

def extract_tables_with_ocr(pdf_path: str) -> Dict[int, List[str]]:
    # ... (Seu código original aqui - sem mudanças) ...
    if pytesseract is None or Image is None or cv2 is None:
        print("OCR não disponível. Instale: pip install pytesseract opencv-python Pillow")
        return {}
    
    tables_by_page = {}
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                page_image = page.to_image(resolution=300)
                pil_image = page_image.original
                
                text = pytesseract.image_to_string(pil_image, config='--psm 6')
                
                lines = text.split('\n')
                table_lines = []
                
                for line in lines:
                    if len(line.split()) > 3 and any(char in line for char in ['|', '\t', '  ']):
                        table_lines.append(line.strip())
                
                if table_lines:
                    tables_by_page[idx] = ['\n'.join(table_lines)]
                    
    except Exception as e:
        print(f"Erro ao extrair tabelas com OCR: {e}")
    
    return tables_by_page


def extract_pdf_text_with_pages(pdf_path: str) -> List[Tuple[int, str]]:
    """Extrai texto e passa o nome do arquivo para clean_page_artifacts."""
    pdf_filename = os.path.basename(pdf_path) # ⬅️ Pega o nome do arquivo
    with pdfplumber.open(pdf_path) as pdf:
        out = []
        for idx, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text() or ""
            page_text = clean_page_artifacts(page_text, pdf_filename) 
            out.append((idx, page_text))
        return out

def extract_pdf_with_tables(pdf_path: str) -> List[Tuple[int, str]]:
    """Extrai texto e tabelas de PDF, combinando ambos"""
    pages_text = extract_pdf_text_with_pages(pdf_path)
    
    tables_by_page = extract_tables_with_pdfplumber(pdf_path)
    if not tables_by_page:
        tables_by_page = extract_tables_with_ocr(pdf_path)
    
    combined_pages = []
    for page_num, page_text in pages_text:
        combined_text = page_text
        
        if page_num in tables_by_page:
            table_texts = tables_by_page[page_num]
            for table_text in table_texts:
                combined_text += f"\n\n<TABLE_START>\n{table_text}\n<TABLE_END>\n"
                print(f"Tabela encontrada na página {page_num}: {len(table_text.splitlines())} linhas")
        combined_pages.append((page_num, combined_text))
    
    return combined_pages


# ⬇️ --- MODIFICADO --- ⬇️
def parse_sections_and_clauses(
    pages: List[Tuple[int, str]], 
    section_regex: re.Pattern,  # ⬅️ Recebe o Regex
    cabecalho_regex: re.Pattern # ⬅️ Recebe o Regex
) -> List[Dict]:
    
    blocks: List[Dict] = []
    current_section = None
    current_clause = None
    current_title = None
    buffer_lines: List[str] = []
    buffer_pages: List[int] = []

    def flush_block():
        # ... (Seu código original da sub-função flush_block aqui - sem mudanças) ...
        nonlocal buffer_lines, buffer_pages, current_section, current_clause, current_title
        if not buffer_lines:
            return
        def normalize_preserving_tables(s: str) -> str:
            parts = re.split(r'(<TABLE_START>.*?<TABLE_END>)', s, flags=re.S)
            out_parts: List[str] = []
            for p in parts:
                if not p:
                    continue
                if p.startswith("<TABLE_START>"):
                    out_parts.append(p.strip())
                else:
                    out_parts.append(normalize_text(p))
            return "\n\n".join([op for op in out_parts if op])

        content = normalize_preserving_tables("\n".join(buffer_lines).strip())
        if not content:
            buffer_lines = []
            buffer_pages = []
            return
        blocks.append(
            {
                "section": current_section,
                "clause_number": current_clause,
                "title": current_title,
                "text": content,
                "pages": list(sorted(set(buffer_pages))),
            }
        )
        buffer_lines = []
        buffer_pages = []
    # --- Fim da sub-função flush_block ---

    for page_num, page_text in pages:
        for line in (page_text or "").splitlines():
            
            # ⬅️ Usa o regex de seção passado como argumento
            if section_regex and section_regex.match(line): 
                flush_block()
                current_section = normalize_text(line).upper()
                current_clause = None
                current_title = None
                continue
            
            # ⬅️ Usa o regex de cabeçalho passado como argumento
            m = cabecalho_regex.match(line) 
            if m:
                flush_block()
                current_clause = m.group(1).strip()
                current_title = normalize_text(m.group(2).strip())
                buffer_lines = []
                buffer_pages = [page_num]
                continue
            
            buffer_lines.append(line)
            buffer_pages.append(page_num)

    flush_block()
    return blocks


def merge_small_blocks(blocks: List[Dict]) -> List[Dict]:
    # ... (Seu código original aqui - sem mudanças) ...
    merged: List[Dict] = []
    acc: List[Dict] = []

    def acc_tokens(accum: List[Dict]) -> int:
        return count_tokens("\n\n".join(b["text"] for b in accum))

    for b in blocks:
        if not acc:
            acc = [b]
            continue
        
        # ⬇️ --- PEQUENA CORREÇÃO --- ⬇️
        # Adiciona verificação de token antes de fundir. 
        # A lógica original de merge baseava-se em MAX_TOKENS global, 
        # que pode não estar definido aqui. Vamos remover essa dependência
        # e fundir blocos pequenos, deixando 'chunk_with_overlap' dividir os grandes.
        
        # Se as seções são diferentes, funda o acumulador anterior
        if b.get("section") != acc[-1].get("section"):
            merged.append({
                **acc[0],
                "clause_number": ", ".join(x["clause_number"] for x in acc if x.get("clause_number")),
                "title": "; ".join(filter(None, (x.get("title") for x in acc))) or acc[0].get("title"),
                "text": "\n\n".join(x["text"] for x in acc),
                "pages": sorted(set(p for x in acc for p in x.get("pages", []))),
            })
            acc = [b] # Começa um novo acumulador
            continue
        
        # Se as seções são iguais, apenas acumula
        acc.append(b)
        
        

    if acc:
        merged.append({
            **acc[0],
            "clause_number": ", ".join(x["clause_number"] for x in acc if x.get("clause_number")),
            "title": "; ".join(filter(None, (x.get("title") for x in acc))) or acc[0].get("title"),
            "text": "\n\n".join(x["text"] for x in acc),
            "pages": sorted(set(p for x in acc for p in x.get("pages", []))),
        })

    return merged


def sentence_split(text: str) -> List[str]:
  
    parts = re.split(r'(<TABLE_START>.*?<TABLE_END>)', text, flags=re.S)
    out: List[str] = []
    for p in parts:
        if not p:
            continue
        if p.startswith('<TABLE_START>'):
            out.append(p.strip())
        else:
            pieces = re.split(r"(?<=[\.!?])\s+", p.strip())
            out.extend([q for q in pieces if q])
    return out


# ⬇️ --- MODIFICADO --- ⬇️
def chunk_with_overlap(blocks: List[Dict], min_t: int, max_t: int, overlap_t: int) -> List[Dict]:
    """Aceita limites de token como argumentos."""
    chunks: List[Dict] = []
    enc = get_tokenizer()
    
    # ⬅️ Usa os argumentos passados para definir os limites locais
    MIN_TOKENS = min_t
    MAX_TOKENS = max_t
    OVERLAP_TOKENS = overlap_t

    for b in blocks:
        # ... (O resto da sua função chunk_with_overlap original vai aqui) ...
        # ... (Ela usará os MIN/MAX/OVERLAP_TOKENS definidos acima) ...
        base_meta = {
            "section": b.get("section"),
            "clause_number": b.get("clause_number"),
            "title": b.get("title"),
            "pages": b.get("pages", []),
        }
        text = b.get("text", "")
        tok_count = len(enc.encode(text))
        
        if tok_count == 0:
            continue

        if tok_count <= MAX_TOKENS and tok_count >= MIN_TOKENS:
            chunks.append({"text": text, **base_meta})
            continue
        if tok_count < MIN_TOKENS:
            chunks.append({"text": text, **base_meta})
            continue

        sentences = sentence_split(text)
        if not sentences:
            start = 0
            while start < tok_count:
                piece, end = slice_by_tokens(text, start, MAX_TOKENS)
                if not piece:
                    break
                if count_tokens(piece) < MIN_TOKENS and start != 0:
                    extra, new_end = slice_by_tokens(text, start, MIN_TOKENS)
                    piece = extra
                    end = new_end
                chunks.append({"text": piece, **base_meta})
                if end >= tok_count:
                    break
                start = max(0, end - OVERLAP_TOKENS)
            continue

        current: List[str] = []
        current_tokens = 0
        for sent in sentences:
            sent_toks = len(enc.encode(sent))
            if sent_toks > MAX_TOKENS:
                if current:
                    text_chunk = " ".join(current).strip()
                    chunks.append({"text": text_chunk, **base_meta})
                    overlap_text, _ = slice_by_tokens(text_chunk, max(0, count_tokens(text_chunk) - OVERLAP_TOKENS), OVERLAP_TOKENS)
                    current = [overlap_text] if overlap_text else []
                    current_tokens = count_tokens(" ".join(current))
                start = 0
                while start < sent_toks:
                    piece, end = slice_by_tokens(sent, start, MAX_TOKENS)
                    if not piece:
                        break
                    chunks.append({"text": piece, **base_meta})
                    if end >= sent_toks:
                        break
                    start = max(0, end - OVERLAP_TOKENS)
                continue

            if current_tokens + sent_toks <= MAX_TOKENS:
                current.append(sent)
                current_tokens += sent_toks
            else:
                if current:
                    text_chunk = " ".join(current).strip()
                    if count_tokens(text_chunk) < MIN_TOKENS:
                        current.append(sent)
                        text_chunk = " ".join(current).strip()
                        chunks.append({"text": text_chunk, **base_meta})
                        overlap_text, _ = slice_by_tokens(text_chunk, max(0, count_tokens(text_chunk) - OVERLAP_TOKENS), OVERLAP_TOKENS)
                        current = [overlap_text] if overlap_text else []
                        current_tokens = count_tokens(" ".join(current))
                        continue
                    chunks.append({"text": text_chunk, **base_meta})
                    overlap_text, _ = slice_by_tokens(text_chunk, max(0, count_tokens(text_chunk) - OVERLAP_TOKENS), OVERLAP_TOKENS)
                    current = [overlap_text] if overlap_text else []
                    current_tokens = count_tokens(" ".join(current))
                
                # Trata o caso de a sentença atual não caber no overlap
                if current_tokens + sent_toks > MAX_TOKENS:
                    current.append(sent) # Adiciona mesmo assim e deixa o próximo loop/chunk lidar
                else:
                    current = [sent]
                    current_tokens = sent_toks
        
        if current:
            text_chunk = " ".join(current).strip()
            chunks.append({"text": text_chunk, **base_meta})

    return chunks


# ⬇️ --- MODIFICADO --- ⬇️
# A função 'main' foi completamente reescrita
def main():
    # 1. Criar tabelas (só faz algo na primeira vez)
    Base.metadata.create_all(bind=engine)

    # 2. Obter o tema a processar (ex: "Contratos Solvi")
    if len(sys.argv) < 2:
        print("Erro: Forneça o nome do tema a processar.")
        print("Exemplo: python gera_chunks.py \"Contratos Solvi\"")
        sys.exit(1)
    
    theme_name = sys.argv[1]
    print(f"Iniciando processamento para o tema: '{theme_name}'")

    # 3. Conectar ao DB e buscar informações do tema
    db = SessionLocal()
    try:
        tema = crud.get_theme_by_name(db, theme_name)
        if not tema:
            print(f"Erro: Tema '{theme_name}' não encontrado no banco de dados.")
            print("Execute 'python -m app.seed_db' primeiro.")
            sys.exit(1)

        # 4. Compilar Regex de Seção dinamicamente
        section_titles_from_db = [t.titulo for t in tema.titulos_secao]
        section_regex = None
        if not section_titles_from_db:
            print(f"Aviso: Tema '{theme_name}' não possui títulos de seção no DB. A separação por seção será limitada.")
        else:
            print(f"Carregados {len(section_titles_from_db)} títulos de seção do DB.")
            section_regex = re.compile(
                r"^\s*(?:" + r"|".join(re.escape(t) for t in section_titles_from_db) + r")\s*$",
                re.IGNORECASE | re.MULTILINE,
            )
        
        # Define o regex de cabeçalho (antes era global)
        cabecalho_regex = re.compile(r"^\s*(\d+(?:\.\d+)*)(?:[\.)])?\s+(.*)$", re.MULTILINE)

        # 5. Encontrar todos os arquivos na pasta do tema
        folder_path = tema.caminho_pasta
        if not os.path.isdir(folder_path):
            print(f"Erro: A pasta '{folder_path}' não existe.")
            print("Verifique o caminho no banco de dados (rodou o seed_db.py?).")
            sys.exit(1)

        pdf_files_to_process = glob.glob(os.path.join(folder_path, "*.pdf"))
        
        if not pdf_files_to_process:
            print(f"Nenhum arquivo .pdf encontrado em '{folder_path}'.")
            sys.exit(0)
            
        print(f"Encontrados {len(pdf_files_to_process)} PDFs para processar em '{folder_path}'.")

        all_chunks_output: List[Dict] = []
        chunk_id_counter = 1

        # 6. Processar cada arquivo encontrado
        for pdf_path in pdf_files_to_process:
            pdf_filename = os.path.basename(pdf_path)
            print(f"\n--- Processando arquivo: {pdf_filename} ---")

            # Ajusta tokens dinamicamente por PDF
            try:
                TARGET_TOKENS, MIN_TOKENS, MAX_TOKENS, OVERLAP_TOKENS = adjust_token_limits(pdf_path)
            except Exception as e:
                print(f"Aviso: Falha ao ajustar tokens para {pdf_filename}: {e}. Usando padrões.")
                # Reseta para os padrões se falhar
                TARGET_TOKENS, MIN_TOKENS, MAX_TOKENS, OVERLAP_TOKENS = DEFAULT_TARGET_TOKENS, DEFAULT_MIN_TOKENS, DEFAULT_MAX_TOKENS, DEFAULT_OVERLAP_TOKENS
            
            # 7. Reutiliza sua lógica de chunking
            pages = extract_pdf_with_tables(pdf_path)
            blocks = parse_sections_and_clauses(pages, section_regex, cabecalho_regex)
            merged_blocks = merge_small_blocks(blocks)
            chunk_entries = chunk_with_overlap(merged_blocks, MIN_TOKENS, MAX_TOKENS, OVERLAP_TOKENS)

            print(f"Arquivo: {pdf_filename} | Blocos lógicos: {len(merged_blocks)} | Chunks finais: {len(chunk_entries)}")

            # 8. Formatar saída (seu código original)
            for ch in chunk_entries:
                section = ch.get("section")
                clause_number = ch.get("clause_number")
                title = ch.get("title")
                item_label_parts = []
                if clause_number:
                    item_label_parts.append(str(clause_number))
                if title:
                    item_label_parts.append(str(title))
                if not item_label_parts and section:
                    item_label_parts.append(str(section))
                
                item_label = " Item: ".join(item_label_parts) if item_label_parts else ""
                text_content = ch.get("text", "")

                all_chunks_output.append(
                    {
                        "id": f"c{chunk_id_counter}",
                        "text": text_content + item_label,
                        "metadata": {
                            # ⬅️ O documento agora é dinâmico
                            "document": pdf_filename, 
                            "pasta": theme_name, # ⬅️ Adiciona o tema/pasta
                            "section": section,
                            "clause_number": clause_number,
                            "title": title,
                            "pages": ch.get("pages", []),
                            "tokens": count_tokens(text_content),
                        },
                    }
                )
                chunk_id_counter += 1
        
        # 9. Salvar o JSON final com TODOS os chunks de TODOS os arquivos
        if not all_chunks_output:
            print("Nenhum chunk gerado no total.")
            return

        data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
        os.makedirs(data_dir, exist_ok=True)
        out_path = os.path.join(data_dir, "chunks.json")
        
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(all_chunks_output, f, ensure_ascii=False, indent=2)

        # Salva o JSON legado (chunks_por_item.json) também
        with open(os.path.join(os.path.dirname(__file__), "chunks_por_item.json"), "w", encoding="utf-8") as f:
             json.dump(all_chunks_output, f, ensure_ascii=False, indent=2)

        print(f"\nProcessamento concluído.")
        print(f"Total de {len(pdf_files_to_process)} arquivos processados.")
        print(f"Total de {len(all_chunks_output)} chunks gerados.")
        print(f"Salvo em: {out_path}")

    except Exception as e:
        print(f"Erro fatal no processamento: {e}")
    finally:
        db.close()


if __name__ == "__main__":
    main()