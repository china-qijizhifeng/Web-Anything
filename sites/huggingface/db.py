"""Offline Hub storage. Only reset and initial setup replace the database."""

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "instance_seed/seed.db"
LIVE = ROOT / "instance/app.db"
IDENTITY = json.loads((ROOT / "auth_profile.json").read_text())
USER = IDENTITY["handle"]

SCHEMA = """
CREATE TABLE profile(handle TEXT PRIMARY KEY, name TEXT, bio TEXT DEFAULT '', location TEXT DEFAULT '',
 theme TEXT DEFAULT 'light', signed_in INTEGER DEFAULT 1, digest INTEGER DEFAULT 0, hardware TEXT DEFAULT '');
CREATE TABLE items(path TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, owner TEXT, description TEXT,
 image TEXT DEFAULT '', likes INTEGER DEFAULT 0, downloads INTEGER DEFAULT 0, updated TEXT,
 size INTEGER DEFAULT 0, card TEXT DEFAULT '', body TEXT DEFAULT '', private INTEGER DEFAULT 0, featured INTEGER DEFAULT 0);
CREATE INDEX by_kind ON items(kind);
CREATE TABLE facets(item REFERENCES items(path), facet TEXT, value TEXT COLLATE NOCASE, PRIMARY KEY(item,facet,value));
CREATE INDEX by_facet ON facets(facet,value,item);
CREATE TABLE files(item REFERENCES items(path), name TEXT, content TEXT, PRIMARY KEY(item,name));
CREATE TABLE revisions(id INTEGER PRIMARY KEY, item TEXT, name TEXT, content TEXT, author TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(item,name) REFERENCES files(item,name));
CREATE TABLE samples(item REFERENCES items(path), position INTEGER, cells TEXT, PRIMARY KEY(item,position));
CREATE TABLE membership(collection REFERENCES items(path), item REFERENCES items(path), PRIMARY KEY(collection,item));
CREATE TABLE reactions(actor REFERENCES profile(handle), item REFERENCES items(path), action TEXT, PRIMARY KEY(actor,item,action));
CREATE TABLE discussions(id INTEGER PRIMARY KEY, item REFERENCES items(path), title TEXT, actor TEXT, closed INTEGER DEFAULT 0,
 created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE comments(id INTEGER PRIMARY KEY,item REFERENCES items(path), thread INTEGER REFERENCES discussions(id), actor TEXT,
 body TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE runs(id INTEGER PRIMARY KEY,item REFERENCES items(path), actor TEXT, prompt TEXT, result TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE events(id INTEGER PRIMARY KEY,actor TEXT, verb TEXT,item REFERENCES items(path),detail TEXT,seen INTEGER DEFAULT 0,
 created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE preferences(actor TEXT,key TEXT,value TEXT,PRIMARY KEY(actor,key));
CREATE TABLE buckets(id INTEGER PRIMARY KEY,name TEXT UNIQUE,actor TEXT);
CREATE TABLE copies(bucket INTEGER REFERENCES buckets(id),item REFERENCES items(path),file TEXT,content TEXT,PRIMARY KEY(bucket,item,file));
"""


def connect(path=LIVE):
    conn = sqlite3.connect(path, timeout=12)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def populate_files(c, path, kind, title, description, metadata):
    readme = f"# {title}\n\n{description}\n"
    files = {
        "README.md": readme,
        ".gitattributes": "*.safetensors filter=lfs diff=lfs merge=lfs -text\n*.parquet filter=lfs diff=lfs merge=lfs -text",
    }
    if kind == "model":
        files["config.json"] = json.dumps(metadata, indent=2, ensure_ascii=False)
    if kind == "space":
        files["app.json"] = json.dumps(metadata, indent=2, ensure_ascii=False)
    if kind == "dataset":
        rows = [
            r[0] for r in c.execute("SELECT cells FROM samples WHERE item=? ORDER BY position", (path,))
        ]
        if rows and "Field" not in json.loads(rows[0]):
            name = "leaderboard" if "Score" in json.loads(rows[0]) else "train"
            files[f"data/{name}.jsonl"] = "\n".join(rows)
        files["dataset_info.json"] = json.dumps(metadata, indent=2)
    c.executemany("INSERT INTO files VALUES(?,?,?)", [(path, k, v) for k, v in files.items()])


def build_seed(destination=SEED):
    destination.parent.mkdir(exist_ok=True)
    with gzip.open(ROOT / "catalog.json.gz", "rt") as f:
        data = json.load(f)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
        path = Path(tmp.name)
    c = connect(path)
    try:
        c.executescript(SCHEMA)
        c.execute("INSERT INTO profile(handle,name) VALUES(?,?)", (USER, IDENTITY["display_name"]))
        for table in ("items", "facets", "samples", "membership"):
            for row in data[table]:
                c.execute(f"INSERT INTO {table} VALUES({','.join('?' * len(row))})", row)
        for path_id, (readme, meta) in data["files"].items():
            r = c.execute("SELECT kind,title FROM items WHERE path=?", (path_id,)).fetchone()
            populate_files(c, path_id, *r, readme, meta)
        import seeds
        seeds.apply(c)
        c.commit()
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        c.close()
    os.replace(path, destination)


def restore():
    LIVE.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=LIVE.parent, delete=False) as tmp, SEED.open("rb") as source:
        shutil.copyfileobj(source, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, LIVE)
    return hashlib.sha256(LIVE.read_bytes()).hexdigest()


if __name__ == "__main__":
    build_seed()
    print("Built", SEED, hashlib.sha256(SEED.read_bytes()).hexdigest())
