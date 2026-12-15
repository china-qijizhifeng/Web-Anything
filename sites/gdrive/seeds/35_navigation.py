"""Product navigation, plan variants and the content of linked detail pages."""
import json
from pathlib import Path


def apply_seed(c):
    content = json.loads(Path(__file__).with_name('expanded.json').read_text())
    c.executescript("""
    CREATE TABLE app_navigation(product TEXT, section TEXT, label TEXT, icon TEXT,
        PRIMARY KEY(product,section));
    CREATE TABLE storage_services(service TEXT PRIMARY KEY, route TEXT, bytes INTEGER);
    CREATE TABLE benefit_offers(slug TEXT PRIMARY KEY, title TEXT, intro TEXT, body TEXT,
        artwork TEXT, eligibility TEXT, note TEXT, action TEXT, terms TEXT);
    CREATE TABLE plan_variants(tier TEXT PRIMARY KEY, title TEXT, capacity TEXT, monthly TEXT,
        yearly TEXT, saving TEXT, audience TEXT, features TEXT);
    CREATE TABLE help_topics(parent TEXT REFERENCES resources(route), position INTEGER,
        route TEXT, heading TEXT, PRIMARY KEY(parent,position));
    CREATE TABLE help_documents(route TEXT PRIMARY KEY REFERENCES destinations(route),
        source TEXT, parent TEXT REFERENCES resources(route), title TEXT, heading TEXT, markup TEXT);
    """)
    c.executemany("INSERT INTO storage_services VALUES(?,?,?)", [
        ("Google Drive","/drive/quota",0),
        ("Gmail","/drive/quota?source=Gmail",round(0.03*1024**3)),
        ("Google Photos","/drive/quota?type=image",0)
    ])
    for product, entries in {
        'drive': [('home','Home'),('my-drive','My Drive'),('computers','Computers'),
                  ('shared-with-me','Shared with me'),('recent','Recent'), ('starred','Starred'),
                  ('spam','Spam'), ('trash','Trash'),('quota','Storage')],
        'one': [('home','Home','home'),('storage','Storage','quota'),
                ('benefits','Benefits','starred'),('ai','Google AI','spark')]
    }.items():
        c.executemany('INSERT INTO app_navigation VALUES(?,?,?,?)',
                      [(product,row[0],row[1],row[-1] if len(row)==3 else row[0]) for row in entries])
    c.executemany('INSERT INTO benefit_offers VALUES(?,?,?,?,?,?,?,?,?)',content['offers'])
    c.executemany('INSERT INTO plan_variants VALUES(?,?,?,?,?,?,?,?)',
                  [(*row[:-1],json.dumps(row[-1],ensure_ascii=False)) for row in content['plans']])
    c.executemany('INSERT INTO help_documents VALUES(?,?,?,?,?,?)',content['articles'])
    c.executemany('INSERT INTO help_topics VALUES(?,?,?,?)',content['siblings'])
