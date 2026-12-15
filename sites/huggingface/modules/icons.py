"""Render each matching vector once per document, keeping size and color on the outer SVG."""
import hashlib
import re
from pathlib import Path

SHAPE=re.compile(r'(<svg\b[^>]*>)(\s*(?:<(?:path|circle|ellipse|rect|polygon|polyline|line)\b[^>]*>(?:</(?:path|circle|ellipse|rect|polygon|polyline|line)>)?\s*)+)</svg>')
def canonical(body):
    return hashlib.sha256(body.encode()).hexdigest()[:20]

def definitions():
    path=Path(__file__).resolve().parents[1]/'templates'/'_symbols.html'
    if not path.exists(): return {}
    return {entry[1]:entry[0] for entry in re.finditer(r'<symbol id="hf-([0-9a-f]+)">.*?</symbol>',path.read_text(),re.S)}

SYMBOLS=definitions()

def inline_symbols(document):
    if not SYMBOLS or '</body>' not in document:return document
    used={}
    def ref(match):
        key=canonical(match[2])
        if key not in SYMBOLS:return match[0]
        used[key]=SYMBOLS[key]
        return match[1]+'<use href="#hf-'+key+'"></use></svg>'
    markup=SHAPE.sub(ref,document)
    if not used:return markup
    defs='<svg aria-hidden="true" width="0" height="0" style="position:absolute;pointer-events:none"><defs>'+''.join(used.values())+'</defs></svg>'
    return markup.replace('</body>',defs+'</body>',1)
