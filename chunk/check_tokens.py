import json
import os
import sys
repo = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
json_path = os.path.join(os.path.dirname(__file__), 'chunks_por_item.json')
with open(json_path, 'r', encoding='utf-8') as f:
    data = json.load(f)
# import MAX_TOKENS from module
sys.path.insert(0, repo)
from chunk import gera_chunks as g
MAX = g.MAX_TOKENS

violations = []
for ch in data:
    meta = ch.get('metadata', {})
    if not meta.get('is_table', False):
        toks = meta.get('tokens', 0)
        # also compute token count fresh using tokenizer to compare
        try:
            enc = g.get_tokenizer()
            actual = len(enc.encode(ch.get('text','')))
        except Exception as e:
            actual = None
        if toks > MAX or (actual is not None and actual > MAX):
            violations.append({'id': ch.get('id'), 'stored_tokens': toks, 'actual_tokens': actual, 'title': meta.get('title'), 'pages': meta.get('pages')})

print('MAX_TOKENS =', MAX)
print('Non-table chunks with stored_tokens > MAX or actual_tokens > MAX:', len(violations))
for v in violations[:50]:
    print(v)

# Print a few statistics
print('\nSample totals:')
counts = [ch.get('metadata',{}).get('tokens',0) for ch in data if not ch.get('metadata',{}).get('is_table', False)]
print('max stored tokens (non-table):', max(counts) if counts else 0)
print('avg stored tokens (non-table):', sum(counts)/len(counts) if counts else 0)
