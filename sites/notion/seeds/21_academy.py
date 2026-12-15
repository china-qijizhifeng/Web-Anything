"""Academy collections and ordered memberships from the public catalog."""
from pathlib import Path
import json


def apply_seed(conn):
    data = json.loads(Path(__file__).with_name("academy.json").read_text())
    conn.executescript("""
        CREATE TABLE academy_pages(slug TEXT PRIMARY KEY,title TEXT NOT NULL,
            description TEXT,image TEXT,mode TEXT,body TEXT);
        CREATE TABLE academy_lessons(slug TEXT PRIMARY KEY,title TEXT NOT NULL,
            description TEXT,image TEXT,duration TEXT,price TEXT,tags TEXT);
        CREATE TABLE academy_sections(section TEXT,position INTEGER,
            lesson TEXT REFERENCES academy_lessons(slug),PRIMARY KEY(section,position));
        CREATE TABLE academy_resources(title TEXT PRIMARY KEY,description TEXT,
            label TEXT,href TEXT);
        CREATE TABLE academy_activity(slug TEXT REFERENCES academy_lessons(slug),
            action TEXT,created TEXT,PRIMARY KEY(slug,action));
    """)
    for slug, page in data["pages"].items():
        conn.execute("INSERT INTO academy_pages VALUES(?,?,?,?,?,?)",
                     (slug,page["title"],page["description"],page["image"],
                      page["mode"],json.dumps(page.get("body",[]))))
    for slug, lesson in data["lessons"].items():
        conn.execute("INSERT INTO academy_lessons VALUES(?,?,?,?,?,?,?)",
                     (slug,lesson["title"],lesson["description"],lesson["image"],
                      lesson["time"],lesson["price"],json.dumps(lesson["tags"],ensure_ascii=False)))
    for name, lessons in data["sections"].items():
        conn.executemany("INSERT INTO academy_sections VALUES(?,?,?)",
                         ((name,i,key) for i,key in enumerate(lessons)))
    conn.executemany("INSERT INTO academy_resources VALUES(?,?,?,?)",data["resources"])
