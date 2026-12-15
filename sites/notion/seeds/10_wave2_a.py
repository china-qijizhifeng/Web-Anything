"""Public content and independently editable directory entries."""
import gzip
import json
from pathlib import Path

def apply_seed(conn):
    with gzip.open(Path(__file__).with_name('catalog.json.gz')) as source:
        catalog = json.load(source)
    conn.executescript("""
    CREATE TABLE web_parts(id TEXT PRIMARY KEY, markup TEXT);
    CREATE TABLE web_pages(path TEXT PRIMARY KEY, family TEXT, title TEXT, theme TEXT, style TEXT, css TEXT, rules TEXT, layout TEXT, icons TEXT);
    CREATE TABLE web_cards(id TEXT PRIMARY KEY, kind TEXT, href TEXT, label TEXT, description TEXT, image TEXT, layout TEXT);
    CREATE INDEX web_href ON web_cards(href);
    CREATE TABLE web_articles(path TEXT PRIMARY KEY, title TEXT, blocks TEXT);
    CREATE TABLE web_prices(plan TEXT PRIMARY KEY, amounts TEXT);
    CREATE TABLE web_events(id INTEGER PRIMARY KEY, action TEXT, path TEXT, subject TEXT, body TEXT, created TEXT);
    """)
    conn.executemany('INSERT INTO web_parts VALUES(?,?)',catalog['regions'].items())
    for path, (family,title,theme,style,css,rules,layout,icons) in catalog['pages'].items():
        conn.execute('INSERT INTO web_pages VALUES(?,?,?,?,?,?,?,?,?)',(path,family,title,theme,style,json.dumps(css),rules,layout,json.dumps(icons)))
    for key, data in catalog['entities'].items():
        conn.execute('INSERT INTO web_cards VALUES(?,?,?,?,?,?,?)',(key,*data))
    for path, blocks in catalog['details'].items():
        conn.execute('INSERT INTO web_articles VALUES(?,?,?)',(path,json.loads(blocks)[0][1],blocks))
    for plan, amounts in catalog['prices'].items():
        conn.execute('INSERT INTO web_prices VALUES(?,?)',(plan,json.dumps(amounts)))
