import json
from pathlib import Path


def apply_seed(c):
    c.executescript("""
    CREATE TABLE resources(route TEXT PRIMARY KEY,title TEXT,family TEXT,sheet TEXT,classes TEXT,markup TEXT);
    CREATE TABLE sections(ref TEXT PRIMARY KEY,heading TEXT,slug TEXT,markup TEXT);
    CREATE TABLE feedback(id INTEGER PRIMARY KEY,route TEXT,message TEXT);
    """)
    for name,table,fields in [('pages','resources',6),('blocks','sections',4)]:
        data = json.loads(Path(__file__).with_name(name+'.json').read_text())
        c.executemany(f"INSERT INTO {table} VALUES("+','.join('?' * fields)+")", data)
