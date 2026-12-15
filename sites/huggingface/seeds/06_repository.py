"""Public Hub file sizes, commit annotations and community metadata."""
import json
from pathlib import Path


def apply_seed(conn):
    records = json.loads(Path(__file__).with_name('tab_rows.json').read_text())
    conn.executescript("""
        CREATE TABLE file_annotations(destination TEXT PRIMARY KEY REFERENCES repo_index(destination),
                                      size_label TEXT, change_note TEXT, age TEXT);
        CREATE TABLE repo_activity(item TEXT PRIMARY KEY REFERENCES items(path), avatar TEXT, author TEXT,
                                   note TEXT, thread TEXT, commit_hash TEXT, age TEXT, size_label TEXT,
                                   history TEXT, first_avatar TEXT, second_avatar TEXT);
        CREATE TABLE subject_details(path TEXT PRIMARY KEY REFERENCES items(path), author TEXT,
                                     age TEXT, avatar TEXT, replies INTEGER, is_pull INTEGER,
                                     closed INTEGER DEFAULT 0);
        ALTER TABLE discussions ADD COLUMN is_pull INTEGER DEFAULT 0;
    """)
    conn.executemany('INSERT INTO file_annotations VALUES(?,?,?,?)',records['files'])
    conn.execute('INSERT INTO repo_activity VALUES(?,?,?,?,?,?,?,?,?,?,?)', records['latest'])
    conn.executemany('INSERT INTO subject_details VALUES(?,?,?,?,?,?,0)',records['community'])
    for path,title,meta in records['closed']:
        age,author=meta.split(' opened ')[1].split(' by ')
        conn.execute("INSERT OR IGNORE INTO items(path,kind,title,description,owner) VALUES(?,'thread_entry',?,?,?)",
                     (path,title,title,path.split('/')[1]))
        conn.execute('INSERT INTO subject_details VALUES(?,?,?,?,?,?,1)',
                     (path,author,age,'',0,int(title.startswith('Update README'))))
    sections=records['conduct']
    conn.execute("INSERT INTO items(path,kind,title,owner,description,body) VALUES('/code-of-conduct','guide',?,'huggingface',?,?)",
                 (sections[0][1],sections[1][1],'\n\n'.join(text for tag,text in sections[2:])))
