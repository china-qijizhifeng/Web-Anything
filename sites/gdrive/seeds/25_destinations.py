"""Public help destinations and locale menus extracted separately from article copy."""
import json
from pathlib import Path


def apply_seed(c):
    catalog = json.loads(Path(__file__).with_name("destinations.json").read_text())
    c.executescript("""
        CREATE TABLE destinations(route TEXT PRIMARY KEY, title TEXT, host TEXT, blocks TEXT);
        CREATE TABLE references_by_page(page TEXT, position INTEGER, destination TEXT, new_window INTEGER,
            PRIMARY KEY(page,position));
        CREATE TABLE languages(page TEXT, code TEXT, label TEXT, PRIMARY KEY(page,code));
    """)
    c.executemany("INSERT INTO destinations VALUES (?,?,?,?)", (
        (route,title,host,json.dumps(blocks,ensure_ascii=False))
        for route,title,host,blocks in catalog['pages']))
    for page,links in catalog['links'].items():
        c.executemany("INSERT INTO references_by_page VALUES (?,?,?,?)",
                      ((page,int(i),url,new) for i,(url,new) in links.items()))
    for page,langs in catalog['languages'].items():
        c.executemany("INSERT INTO languages VALUES (?,?,?)", ((page,*lang) for lang in langs))
