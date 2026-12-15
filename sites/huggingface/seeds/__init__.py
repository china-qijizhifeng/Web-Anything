"""Apply immutable, ordered public data imports, independent of the HTTP application."""
import gzip
import json
import runpy
from pathlib import Path
from functools import lru_cache

HERE = Path(__file__).resolve().parent

@lru_cache(maxsize=1)
def catalog():
    with gzip.open(HERE / 'public.json.gz', 'rt') as source:
        return json.load(source)

def install_sections(conn, shard):
    layout = json.loads((HERE.parent / 'site_config.json').read_text())
    routes = layout['wave_routes'][shard]
    data = catalog()
    names = set()
    for name, (url, shell, label) in data['screens'].items():
        if url in routes:
            names.add(name)
            conn.execute('INSERT INTO screens VALUES (?,?,?,?)', (url, name, shell, label))
    conn.executemany('INSERT INTO panel_rows VALUES (?,?,?,?,?,?,?)',
                     (r for r in data['sections'] if r[0] in names))

def apply(conn):
    for file in sorted(HERE.glob('[0-9]*.py')):
        runpy.run_path(str(file))['apply_seed'](conn)
    catalog.cache_clear()
