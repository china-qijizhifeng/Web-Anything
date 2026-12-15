"""Repository overview data from public code pages and the pull request lists."""
from pathlib import Path
import json

def apply_seed(conn):
    run=conn.execute
    run("""CREATE TABLE overview(
        repo INTEGER PRIMARY KEY REFERENCES repos, slug TEXT, branch_count INTEGER,
        tag_count INTEGER, commit_count INTEGER, latest_message TEXT, short_rev TEXT, age TEXT,
        baseline_rev INTEGER, pin INTEGER)""")
    run("CREATE TABLE overview_topics(repo INTEGER REFERENCES repos, topic TEXT)")
    run("CREATE TABLE ticket_metadata(thread INTEGER PRIMARY KEY REFERENCES threads, opened TEXT, checks TEXT)")
    run("CREATE TABLE organization_topics(topic TEXT PRIMARY KEY)")
    conn.executemany("INSERT INTO organization_topics VALUES(?)",[(x,) for x in
        ('agent-environments','agentic-ai','benchmark','browser-automation','computer-use-agents')])
    def key(slug):
        return run("SELECT id FROM repos WHERE owner||'/'||name=?",(slug,)).fetchone()[0]
    for slug,topic in json.loads(Path(__file__).with_name('public.json').read_text())['topics']:
        run('INSERT INTO overview_topics VALUES(?,?)',(key(slug),topic))
    web='china-qijizhifeng/Web-Anything'
    for slug,stars,watchers,forks,starred,pin,branches,tags,total,message,sha,age in (
        (web,846,1,4,0,0,12,1,18,'fix: update builder Pillow dependency','aa82ea1','2 months ago'),
        ('china-qijizhifeng/NexSight',0,0,0,0,0,3,0,5,'Simplify project README and link paper on arXiv','ba6b0e8','last month'),
        ('octomori/Web-Anything',0,0,0,0,1,14,1,18,'fix: update builder Pillow dependency','aa82ea1','2 months ago'),
        ('octomori/paper-reading-companion',6,0,1,0,1,1,0,12,'feat: improve paper navigation and figure parsing','68c941f','2 months ago'),
        ('octomori/VAA-LLM',1,0,0,1,1,1,0,2,'Add files via upload','6b49aef','7 months ago'),
        ('octomori/lmms-eval-fork',0,0,0,0,0,1,0,1831,'style: auto-fix lint (black + isort)','2ceebab','4 months ago'),
        ('octomori/CCTV-Pipe-Harness',0,0,0,0,0,1,0,4,'Keep model thinking enabled during inference','7950e2c','4 months ago')):
        rid=key(slug)
        run('UPDATE repos SET stars=?,watchers=?,forks=?-(SELECT count(*) FROM repos WHERE parent=?) WHERE id=?',
            (stars-starred,watchers,forks,rid,rid))
        if starred:
            run("INSERT OR IGNORE INTO subscriptions VALUES(?,'octomori','star')",(rid,))
        rev=run("SELECT max(c.id) FROM commits c JOIN branches b ON c.branch=b.id WHERE b.repo=?",(rid,)).fetchone()[0]
        run("INSERT INTO overview VALUES(?,?,?,?,?,?,?,?,?,?)",(rid,slug,branches,tags,total,message,sha,age,rev,pin))
    # Keep the previous demonstration PR under an unused number.
    fora=key('zrui239/FORA')
    run("UPDATE threads SET number=102 WHERE repo=? AND number=2 AND kind='pulls'",(fora,))
    tid=run("""INSERT INTO threads(repo,number,kind,title,body,author)
        VALUES(?,2,'pulls','Release reproducible training code','','octomori')""",(fora,)).lastrowid
    run("INSERT INTO ticket_metadata VALUES(?, 'Jul 17','')",(tid,))
    for number,opened in [(12,'2 weeks ago'),(10,'on Nov 2'),(8,'on Oct 30'),(6,'on Oct 30'),(5,'on Oct 30'),(4,'on Oct 30'),(2,'on Oct 30'),(3,'on Oct 30'),(1,'on Oct 30')]:
        tid=run("SELECT id FROM threads WHERE repo=? AND number=?",(key(web),number)).fetchone()[0]
        run("INSERT INTO ticket_metadata VALUES(?,?,'2/2')",(tid,opened))
        if number==6:
            run("INSERT OR IGNORE INTO labels VALUES(?, 'javascript','fbca04')",(key(web),))
            run("UPDATE thread_labels SET name='javascript' WHERE thread=? AND name='python'",(tid,))
