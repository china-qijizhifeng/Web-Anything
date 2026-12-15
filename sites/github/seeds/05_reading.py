from pathlib import Path
import json

def apply_seed(conn):
    conn.execute("""CREATE TABLE reading_blocks(
        page TEXT NOT NULL, position INTEGER NOT NULL, content TEXT NOT NULL,
        PRIMARY KEY(page,position))""")
    for page,blocks in json.loads(Path(__file__).with_name('rich_text.json').read_text()).items():
        conn.executemany('INSERT INTO reading_blocks VALUES(?,?,?)',
                         ((page,idx,json.dumps(block,ensure_ascii=False)) for idx,block in enumerate(blocks)))
