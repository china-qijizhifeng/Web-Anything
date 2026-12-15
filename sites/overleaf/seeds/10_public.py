"""Public editorial records and gallery positions from the authorized catalog."""
import json
from pathlib import Path

def read(name):
    return json.loads(Path(__file__).with_name(name + '.json').read_text())

def apply_seed(conn):
    from db import starter
    conn.executescript("""
    CREATE TABLE blog_posts(path TEXT PRIMARY KEY,title TEXT,published TEXT,summary TEXT,tags TEXT);
    CREATE TABLE stories(path TEXT PRIMARY KEY,title TEXT,blocks TEXT);
    CREATE TABLE blog_tags(tag TEXT PRIMARY KEY);
    CREATE TABLE gallery_sections(route TEXT,section TEXT,path TEXT REFERENCES templates,PRIMARY KEY(route,section,path));
    CREATE TABLE gallery_pages(route TEXT PRIMARY KEY,title TEXT,summary TEXT);
    CREATE TABLE gallery_categories(slug TEXT PRIMARY KEY,title TEXT,summary TEXT);
    CREATE TABLE template_details(path TEXT PRIMARY KEY REFERENCES templates,description TEXT,author TEXT,cover TEXT,updated TEXT,license TEXT);
    CREATE TABLE reading_list(path TEXT PRIMARY KEY REFERENCES stories);
    CREATE TABLE feedback(path TEXT PRIMARY KEY,rating TEXT);
    """)
    news = read('stories')
    conn.executemany('insert into blog_posts values(?,?,?,?,?)',[(p,t,d,json.dumps(s),json.dumps(tags)) for p,t,d,s,tags in news['blog']])
    conn.executemany('insert into stories values(?,?,?)',[(p,t,json.dumps(b)) for p,t,b in news['stories']])
    conn.executemany('insert into blog_tags values(?)',[(t,) for t in news['tags']])
    data=read('catalog')
    for path,name,category,kind,description,author,cover,updated,license_name in data['items']:
        conn.execute("insert into templates values(?,?,?,?,?) on conflict(path) do update set name=excluded.name,kind=excluded.kind",
                     (path,name,category,kind,starter(name,category)))
        conn.execute("insert into template_details values(?,?,?,?,?,?)",(path,description,author,cover,updated,license_name))
    conn.executemany("insert into gallery_sections values(?,?,?)",data['sections'])
    conn.executemany("insert into gallery_pages values(?,?,?)",data['headers'])
    conn.executemany("insert into gallery_categories values(?,?,?)",data['categories'])
    conn.execute('create table courses(slug text primary key,title text,description text,image text,kind text)')
    conn.executemany('insert into courses values(?,?,?,?,?)',read('courses'))
    conn.execute('create table events(id integer primary key,course text references courses,starts text)')
    conn.execute("insert into events values(425679,?,?)",(read('courses')[-1][0],'2027-01-07T22:30:00Z'))
    conn.execute('create table guides(path text primary key,title text,blocks text)')
    conn.executemany('insert into guides values(?,?,?)',[(k,v[0],json.dumps(v[1])) for k,v in read('guides').items()])
    conn.execute('create table preferences(key text primary key,value text)')
    conn.execute("create table template_tags(path text references templates,slug text,label text,primary key(path,slug))")
    for path,detail in read('details').items():
        if detail['source']:
            conn.execute("update templates set source=? where path=?",(detail['source'],path))
        conn.executemany("insert or ignore into template_tags values(?,?,?)",[(path,*pair) for pair in detail['tags']])
    conn.execute('create table setting_info(level integer,title text primary key,description text)')
    conn.executemany('insert into setting_info values (?,?,?)',read('settings'))
    conn.execute("create table rates(plan text,seats integer,prices text,primary key(plan,seats))")
    conn.executemany("insert into rates values(?,?,?)",[(plan,int(n),json.dumps(rate)) for plan,rates in read('rates')['rates'].items() for n,rate in rates.items()])
    conn.execute("alter table courses add column lead text default ''")
    conn.executemany("update courses set lead=? where title=?", [(v,k) for k,v in read('course_leads').items()])
