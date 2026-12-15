import json
from pathlib import Path

def apply_seed(conn):
    conn.executescript("""
    CREATE TABLE starters(name TEXT PRIMARY KEY,description TEXT,image TEXT);
    CREATE TABLE agent_items(id INTEGER PRIMARY KEY,kind TEXT,name TEXT,repo INTEGER REFERENCES repos,body TEXT,shared INT,starred INT DEFAULT 0);
    ALTER TABLE workspaces ADD COLUMN starter TEXT REFERENCES starters;
    """)
    data=json.loads(Path(__file__).with_name('public.json').read_text())
    conn.executemany('INSERT INTO starters VALUES(?,?,?)',data['templates'])
