import json
from pathlib import Path

def apply_seed(conn):
    data=json.loads(Path(__file__).with_name('public.json').read_text())
    conn.executescript("""
    CREATE TABLE articles(route TEXT PRIMARY KEY,title TEXT);
    CREATE TABLE paragraphs(article TEXT REFERENCES articles,tag TEXT,anchor TEXT,body TEXT);
    CREATE TABLE products(section TEXT,title TEXT);
    """)
    for path,title,blocks in data['docs']:
        conn.execute('INSERT INTO articles VALUES(?,?)',(path,title))
        conn.executemany('INSERT INTO paragraphs VALUES(?,?,?,?)',[(path,*b) for b in blocks])
    for group,links in data['groups']:
        conn.executemany('INSERT INTO products VALUES(?,?)',[(group,k) for k in links])
