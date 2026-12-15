from pathlib import Path
import json

def apply_seed(conn):
    def load(key):
        return json.loads(Path(__file__).with_name(key+'.json').read_text())
    conn.executescript("""
    CREATE TABLE options(id INTEGER PRIMARY KEY,scope TEXT,section TEXT,title TEXT,description TEXT,enabled INT,editable INT);
    CREATE TABLE doc_navigation(article TEXT REFERENCES articles,category TEXT,links TEXT);
    CREATE TABLE readme_media(repo INTEGER REFERENCES repos,asset TEXT,alt TEXT,width TEXT,position INTEGER);
    """)
    conn.executemany("INSERT INTO options(scope,section,title,description,enabled,editable) VALUES(?,?,?,?,?,?)",load('options'))
    for article,section,links in load('doc_navigation'):
        conn.execute('INSERT INTO doc_navigation VALUES(?,?,?)',(article,section,json.dumps(links)))
    media=load('readme_media')
    for slug,description in media['descriptions']:
        conn.execute("UPDATE repos SET description=? WHERE owner||'/'||name=?",(description,slug))
    for slug,asset,alt,width in media['images']:
        position={'WebAnything concept logo':3,'PipeAgent Harness architecture':2,'NexSight':0}.get(alt,1)
        if alt.startswith('Conceptual WebAnything'):position=8
        if alt.startswith('The reconstructed Mermaid'):position=35
        conn.execute("INSERT INTO readme_media SELECT id,?,?,?,? FROM repos WHERE owner||'/'||name=?",(asset,alt,width,position,slug))
