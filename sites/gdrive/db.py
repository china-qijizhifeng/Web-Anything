"""Rebuild the sample baseline with python db.py. Runtime writes never touch it."""

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "instance_seed/seed.db"
DB = ROOT / "instance/app.db"
LOCK = threading.RLock()
PROFILE = json.loads((ROOT / "auth_profile.json").read_text())
SCHEMA = """
CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE COLLATE NOCASE, color TEXT);
CREATE TABLE items(
 id INTEGER PRIMARY KEY AUTOINCREMENT, parent INTEGER REFERENCES items ON DELETE CASCADE,
 name TEXT NOT NULL, kind TEXT NOT NULL, owner INTEGER REFERENCES people NOT NULL,
 created TEXT NOT NULL, modified TEXT NOT NULL, opened TEXT, starred INTEGER DEFAULT 0,
 state TEXT DEFAULT 'live' CHECK(state IN ('live','trash','spam')),
 description TEXT DEFAULT '', access TEXT DEFAULT 'Restricted', source TEXT DEFAULT 'Drive');
CREATE INDEX children ON items(parent);
CREATE TABLE contents(item INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE,
 body TEXT DEFAULT '', media BLOB, mime TEXT, rotation INTEGER DEFAULT 0);
CREATE TABLE permissions(item INTEGER REFERENCES items ON DELETE CASCADE, person INTEGER REFERENCES people,
 role TEXT NOT NULL, PRIMARY KEY(item, person));
CREATE TABLE activity(id INTEGER PRIMARY KEY, item INTEGER REFERENCES items ON DELETE CASCADE,
 actor INTEGER REFERENCES people, event TEXT, stamp TEXT);
CREATE TABLE preferences(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE organizer(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, text TEXT, due TEXT, done INTEGER DEFAULT 0);
CREATE VIEW catalog AS SELECT i.*,p.name AS person,p.email,p.color,
 coalesce(length(c.media),0)+coalesce(length(cast(c.body as blob)),0) AS size,
 EXISTS(SELECT 1 FROM permissions WHERE item=i.id) AS shared
 FROM items i JOIN people p ON p.id=i.owner LEFT JOIN contents c ON c.item=i.id;
"""


@contextmanager
def connect(path=None):
    with LOCK:
        con = sqlite3.connect(path or DB)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with con:
                yield con
        finally:
            con.close()


def swap(path, writer):
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        writer(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def reset():
    with LOCK:
        swap(DB, lambda dest: shutil.copyfile(SEED, dest))
        with DB.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()


def build(path):
    from runpy import run_path
    with connect(path) as c:
        c.executescript(SCHEMA)
        for seed in sorted((ROOT / 'seeds').glob('[0-9]*.py')):
            run_path(str(seed))['apply_seed'](c)


if __name__ == "__main__" or not SEED.exists():
    swap(SEED, build)
if not DB.exists():
    reset()
