"""Offline PDF assets for public template records, with contact information removed."""
import hashlib
import json
from pathlib import Path


def apply_seed(conn):
    documents = json.loads(Path(__file__).with_name("documents.json").read_text())
    conn.execute("""CREATE TABLE template_documents(
        path TEXT PRIMARY KEY REFERENCES templates(path),
        filename TEXT UNIQUE NOT NULL,
        source_hash TEXT UNIQUE NOT NULL,
        pages INTEGER NOT NULL CHECK(pages>0)
    )""")
    for route, document in documents.items():
        source = conn.execute("SELECT source FROM templates WHERE path=?", (route,)).fetchone()[0]
        digest = hashlib.sha256(source.encode()).hexdigest()
        conn.execute("INSERT INTO template_documents VALUES(?,?,?,?)",
                     (route, document["file"], digest, document["pages"]))
        if "cover" in document:
            conn.execute("UPDATE template_details SET cover=? WHERE path=?",
                         (document["cover"], route))
