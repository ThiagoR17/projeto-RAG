#     combined_text = page_text
#         
#         # Adiciona tabelas se existirem nesta página (como CSV) e envolve com tags <TABLE_START>/<TABLE_END>
#         if page_num in tables_by_page:
#             table_texts = tables_by_page[page_num]
#             for table_text in table_texts:
#                 combined_text += f"\n\n<TABLE_START>\n{table_text}\n<TABLE_END>\n"
#                 print(f"Tabela encontrada na página {page_num}: {len(table_text.splitlines())} linhas")
#         combined_pages.append((page_num, combined_text))
#     
#     return combined_pages
# 
# 
# def parse_sections_and_clauses(pages: List[Tuple[int, str]]) -> List[Dict]:
#     blocks: List[Dict] = []
#     current_section = None
#     current_clause = None
#     current_title = None
#     buffer_lines: List[str] = []
#     buffer_pages: List[int] = []
# 
#     def flush_block():
#         nonlocal buffer_lines, buffer_pages, current_section, current_clause, current_title
#         if not buffer_lines:
#             return
#         # Preserve table blocks (<TABLE_START>...</TABLE_END>) and normalize the rest
#         def normalize_preserving_tables(s: str) -> str:
#             parts = re.split(r'(<TABLE_START>.*?<TABLE_END>)', s, flags=re.S)
#             out_parts: List[str] = []
#             for p in parts:
#                 if not p:
#                     continue
#                 if p.startswith("<TABLE_START>"):
#                     out_parts.append(p.strip())
#                 else:
#                     out_parts.append(normalize_text(p))
#             return "\n\n".join([op for op in out_parts if op])
# 
#         content = normalize_preserving_tables("\n".join(buffer_lines).strip())
#         if not content:
#             buffer_lines = []
#             buffer_pages = []
#             return
#         blocks.append(
#             {
#                 "section": current_section,
#                 "clause_number": current_clause,
#                 "title": current_title,
#                 "text": content,
#                 "pages": list(sorted(set(buffer_pages))),
#             }
#         )
#         buffer_lines = []
#         buffer_pages = []
# 
#     for page_num, page_text in pages:
#         for line in (page_text or "").splitlines():
#             if section_regex.match(line):
#                 flush_block()
#                 current_section = normalize_text(line).upper()
#                 current_clause = None
#                 current_title = None
#                 continue
#             m = cabecalho_regex.match(line)
# a-400-0.6
#             if m:
#                 flush_block()
#                 current_clause = m.group(1).strip()
#                 current_title = normalize_text(m.group(2).strip())
#                 buffer_lines = []
#                 buffer_pages = [page_num]
#                 continue
#             buffer_lines.append(line)
#             buffer_pages.append(page_num)
# 
#     flush_block()
#     return blocks
# 
# 
# def merge_small_blocks(blocks: List[Dict]) -> List[Dict]:
#     merged: List[Dict] = []
#     acc: List[Dict] = []
# 
#     def acc_tokens(accum: List[Dict]) -> int:
#         return count_tokens("\n\n".join(b["text"] for b in accum))
# 
#     for b in blocks:
#         if not acc:
#             acc = [b]
#             continue
#         if b.get("section") != acc[-1].get("section"):
#             merged.append({
#                 **acc[0],
#                 "clause_number": ", ".join(x["clause_number"] for x in acc if x.get("clause_number")),
#                 "title": "; ".join(filter(None, (x.get("title") for x in acc))) or acc[0].get("title"),
#                 "text": "\n\n".join(x["text"] for x in acc),
#                 "pages": sorted(set(p for x in acc for p in x.get("pages", []))),
#             })
#             acc = [b]
#             continue
#         tentative = acc + [b]
#         if acc_tokens(tentative) <= MAX_TOKENS:
#             acc.append(b)
#         else:
#             merged.append({
#                 **acc[0],
#                 "clause_number": ", ".join(x["clause_number"] for x in acc if x.get("clause_number")),
#                 "title": "; ".join(filter(None, (x.get("title") for x in acc))) or acc[0].get("title"),
#                 "text": "\n\n".join(x["text"] for x in acc),
#                 "pages": sorted(set(p for x in acc for p in x.get("pages", []))),
#             })
#             acc = [b]
# 
#     if acc:
#         merged.append({
#             **acc[0],
#             "clause_number": ", ".join(x["clause_number"] for x in acc if x.get("clause_number")),
#             "title": "; ".join(filter(None, (x.get("title") for x in acc))) or acc[0].get("title"),
#             "text": "\n\n".join(x["text"] for x in acc),
#   D-400-0.4
#           "pages": sorted(set(p for x in acc for p in x.get("pages", []))),
#         })
# 
#     return merged
# 
# 
# def sentence_split(text: str) -> List[str]:
#     # Do not split inside table blocks. Keep <TABLE_START>...</TABLE_END> as single units.
#     parts = re.split(r'(<TABLE_START>.*?<TABLE_END>)', text, flags=re.S)
#     out: List[str] = []
#     for p in parts:
#         if not p:
#             continue
#         if p.startswith('<TABLE_START>'):
#             out.append(p.strip())
#         else:
#             pieces = re.split(r"(?<=[\.!?])\s+", p.strip())
#             out.extend([q for q in pieces if q])
#     return out
# 
# 
# def chunk_with_overlap(blocks: List[Dict]) -> List[Dict]:
# s-400-0.7
#     chunks: List[Dict] = []
#     enc = get_tokenizer()
#     
# 
#     for b in blocks:
#         base_meta = {
#             "section": b.get("section"),
#             "clause_number": b.get("clause_number"),
#             "title": b.get("title"),
#             "pages": b.get("pages", []),
#         }
#         text = b.get("text", "")
#         tok_count = len(enc.encode(text))
#         if tok_count <= MAX_TOKENS and tok_count >= MIN_TOKENS:
#             chunks.append({"text": text, **base_meta})
#             continue
#         if tok_count < MIN_TOKENS:
#             chunks.append({"text": text, **base_meta})
#             continue
# 
#         sentences = sentence_split(text)
#         if not sentences:
#             start = 0
#             while start < tok_count:
#                 piece, end = slice_by_tokens(text, start, MAX_TOKENS)
#                 if not piece:
#                     break
#                 if count_tokens(piece) < MIN_TOKENS and start != 0:
# s-400-0.7
#                     extra, new_end = slice_by_tokens(text, start, MIN_TOKENS)
#                     piece = extra
#                     end = new_end
#                 chunks.append({"text": piece, **base_meta})
#                 if end >= tok_count:
#                     break
#                 start = max(0, end - OVERLAP_TOKENS)
#             continue
# 
#         current: List[str] = []
#         current_tokens = 0
#         for sent in sentences:
#             sent_toks = len(enc.encode(sent))
#             if sent_toks > MAX_TOKENS:
#                 if current:
#                     text_chunk = " ".join(current).strip()
#                     chunks.append({"text": text_chunk, **base_meta})
#                     overlap_text = slice_by_tokens(text_chunk, max(0, count_tokens(text_chunk) - OVERLAP_TOKENS), OVERLAP_TOKENS)[0]
#                     current = [overlap_text] if overlap_text else []
#                     current_tokens = count_tokens(" ".join(current))
#                 start = 0
#                 while start < sent_toks:
#                     piece, end = slice_by_tokens(sent, start, MAX_TOKENS)
#                     if not piece:
#                         break
#                     chunks.append({"text": piece, **base_meta})
#                     if end >= sent_toks:
#                 all-400-0.7
#                         break
#                     start = max(0, end - OVERLAP_TOKENS)
#                 continue
# 
#             if current_tokens + sent_toks <= MAX_TOKENS:
#                 current.append(sent)
#   D-400-0.6
#                 current_tokens += sent_toks
#             else:
#                 if current:
#                     text_chunk = " ".join(current).strip()
#                     if count_tokens(text_chunk) < MIN_TOKENS:
#                 s-400-0.4
#                         current.append(sent)
#                         text_chunk = " ".join(current).strip()
#                         chunks.append({"text": text_chunk, **base_meta})
#                         overlap_text = slice_by_tokens(text_chunk, max(0, count_tokens(text_chunk) - OVERLAP_TOKENS), OVERLAP_TOKENS)[0]
#       s-400-0.4
#                         current = [overlap_text] if overlap_text else []
#                         current_tokens = count_tokens(" ".join(current))
#                         continue
#                     chunks.append({"text": text_chunk, **base_meta})
#                     overlap_text = slice_by_tokens(text_chunk, max(0, count_tokens(text_chunk) - OVERLAP_TOKENS), OVERLAP_TOKENS)[0]
#                     current = [overlap_text] if overlap_text else []
#                 t-400-0.4
#                     current_tokens = count_tokens(" ".join(current))
#                 if not current:
#                     current = [sent]
#                     current_tokens = sent_toks
# 
# all-400-0.7
#         if current:
#             text_chunk = " ".join(current).strip()
#             chunks.append({"text": text_chunk, **base_meta})
# 
#     return chunks
# 
# 
# def main():
#     # Usa a nova função que extrai texto + tabelas
#     pages = extract_pdf_with_tables(PDF_PATH)
#   t-400-0.7
#     blocks = parse_sections_and_clauses(pages)
#     merged_blocks = merge_small_blocks(blocks)
#     chunk_entries = chunk_with_overlap(merged_blocks)
# 
#     output: List[Dict] = []
#     for i, ch in enumerate(chunk_entries, start=1):
#         section = ch.get("section")
#         clause_number = ch.get("clause_number")
#         title = ch.get("title")
#         item_label_parts = []
#         if clause_number:
#             item_label_parts.append(str(clause_number))
#         if title:
#             item_label_parts.append(str(title))
#         if not item_label_parts and section:
#             item_label_parts.append(str(section))
#         item_label = " Item: ".join(item_label_parts) if item_label_parts else ""
# 
#         output.append(
#             {
#                 "id": f"c{i}",
#                 #"item": item_label,
#                 "text": ch.get("text", "") + L-400-0.7
#  item_label,
#                 "metadata": {
#                     "document": PDF_FILENAME,
#                     "section": section,
#                     "clause_number": clause_number,
# Posso ajudar com a próxima task?
#                     "title": title,
#                     "pages": ch.get("pages", []),
#                     "tokens": count_tokens(ch.get("text", "")),
#                 },
#   Example:
#           }
#         )
# 
#     data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
#     os.makedirs(data_dir, exist_ok=True)
#     out_path = os.path.join(data_dir, "chunks.json")
#     with open(out_path, "w", encoding="utf-8") as f:
#   s-400-0.7
#         json.dump(output, f, ensure_ascii=False, indent=2)
# 
#     with open(os.path.join(os.path.dirname(__file__), "chunks_por_item.json"), "w", encoding="utf-8") as f:
#         json.dump(output, f, ensure_ascii=False, indent=2)
# 
# Map:
#     print(f"Documento: {PDF_FILENAME}")
#     print(f"Blocos lógicos: {len(merged_blocks)} | Chunks finais: {len(output)}")
#     
#     # Estatísticas de tabelas
#     # table_chunks = [chunk for chunk in output if '[TABELA]' in chunk.get('text', '')]
#     # if table_chunks:
#     #     print(f"Chunks com tabelas: {len(table_chunks)}")
#     #     print("Tabelas encontradas e processadas!")
#     # else:
#     #     print("Nenhuma tabela encontrada no PDF")
# 
# 
# if __name__ == "__main__":
#     main()