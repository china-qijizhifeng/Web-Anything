import re
import json
from pathlib import Path
import db

def apply_seed(conn):
    d=json.loads(Path(__file__).with_name('public.json').read_text())
    conn.executescript("""
    CREATE TABLE pinned(repo INTEGER PRIMARY KEY REFERENCES repos,rank INT,stats TEXT);
    CREATE TABLE directory_entries(id INTEGER PRIMARY KEY,repo INT REFERENCES repos,path TEXT,is_dir INT,message TEXT,modified TEXT);
    CREATE TABLE community(login TEXT PRIMARY KEY REFERENCES users,repo INT REFERENCES repos,info TEXT);
    CREATE TABLE languages(repo INT REFERENCES repos,name TEXT,color TEXT,percentage REAL);
    CREATE TABLE weekly_commits(repo INT REFERENCES repos,week INT,total INT);
    CREATE TABLE follows(login TEXT PRIMARY KEY REFERENCES users);
    CREATE TABLE source_projects(repo INTEGER PRIMARY KEY REFERENCES repos);
    """)
    sql=conn.execute
    def rid(slug):
        row=sql("SELECT id FROM repos WHERE owner||'/'||name=?",(slug,)).fetchone()
        return row[0] if row else None
    def project(slug,visibility,desc,readme,lang='Python',stars=0):
        owner,name=slug.split('/')
        sql("INSERT OR IGNORE INTO users(login,name,avatar) VALUES(?,?,?)",(owner,owner,'blue'))
        key=rid(slug)
        if not key:
            key=db.repository(conn,owner,name,desc,visibility,lang,stars)
            db.branch(conn,key,'main')
        sql("UPDATE repos SET visibility=?,description=coalesce(nullif(?,''),description) WHERE id=?",(visibility,desc,key))
        if readme:
            branch=sql("SELECT id FROM branches WHERE repo=? AND name='main'",(key,)).fetchone()[0]
            db.commit(conn,branch,'README.md',readme,'README.md',db.ME,db.DATE)
        return key
    for row in d['projects']:
        sql("INSERT INTO source_projects VALUES(?)",(project(*row),))
    for rank,(slug,desc,stats) in enumerate(d['pins']):
        lang=stats.split()[0] if stats[0].isalpha() else ''
        key=project(slug,'Public',desc,'',lang,int(re.search(r'\d+k?',stats)[0].replace('k','000')))
        sql("INSERT INTO pinned VALUES(?,?,?)",(key,rank,stats))
    for slug,path,folder,message,modified in d['files']:
        sql("INSERT INTO directory_entries(repo,path,is_dir,message,modified) VALUES(?,?,?,?,?)",(rid(slug),path,folder,message,modified))
    for slug,topic in d['topics']:
        sql("INSERT OR IGNORE INTO topics VALUES(?,?)",(rid(slug),topic))
    web=rid('china-qijizhifeng/Web-Anything')
    sql("UPDATE repos SET parent=? WHERE id=?",(web,rid('octomori/Web-Anything')))
    for user,avatar,loc in d['people']:
        loc=re.sub(r'^(.+) \1$',r'\1',loc)
        sql("INSERT OR IGNORE INTO users(login,name,avatar,location) VALUES(?,?,?,?)",(user,user,avatar,loc))
        sql("INSERT INTO community VALUES(?,?,?)",(user,web,loc))
    for item in d['languages']:
        sql('INSERT INTO languages VALUES(?,?,?,?)',(web,item['name'],item['color'],item['percentage']))
    conn.executemany('INSERT INTO weekly_commits VALUES(?,?,?)',[(web,43,4),(web,44,11),(web,45,3)])
    # Keep the earlier scenario threads and their revisions accessible by id.
    sql("UPDATE threads SET number=number+100,state='closed' WHERE repo=?",(web,))
    sql("INSERT OR IGNORE INTO users(login,name,avatar) VALUES('dependabot','dependabot','duck')")
    head=sql("SELECT id FROM branches WHERE repo=? AND name='dev'",(web,)).fetchone()[0]
    for kind,num,title in d['tickets']:
        author='dependabot' if title.startswith('chore(') else db.ME if kind=='pulls' else 'Aafimalek'
        tid=sql("INSERT INTO threads(repo,number,kind,title,body,author,head) VALUES(?,?,?,?,?,?,?)",(web,num,kind,title,'',author,head if kind=='pulls' else None)).lastrowid
        if author=='dependabot':
            for tag in ('dependencies','github_actions' if 'actions/' in title else 'python'):
                sql("INSERT OR IGNORE INTO labels VALUES(?,?,?)",(web,tag,'0969da'))
                sql("INSERT INTO thread_labels VALUES(?,?)",(tid,tag))
    sql("UPDATE users SET avatar='631d93e626dde44fd4ae641f.png' WHERE login='china-qijizhifeng'")
    sql("CREATE TABLE org_members(login TEXT PRIMARY KEY REFERENCES users)")
    for user,avatar in json.loads(Path(__file__).with_name('members.json').read_text()):
        sql("INSERT OR IGNORE INTO users(login,name,avatar) VALUES(?,?,?)",(user,user,avatar))
        sql("INSERT OR IGNORE INTO org_members VALUES(?)",(user,))
    sql("UPDATE threads SET author='ngquangtrung57' WHERE repo=? AND number=9",(web,))
