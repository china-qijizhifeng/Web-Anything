from flask import render_template,request,redirect,abort

def install(app,get_conn):
    @app.get('/china-qijizhifeng')
    def organization():
        from app import REPOS
        query=request.args.get('q','')
        visibility=request.args.get('type','')
        language=request.args.get('language','')
        order={'stars':'stars desc','name':'r.name'}.get(request.args.get('sort'),'r.id desc')
        conn=get_conn()
        chosen=conn.execute("SELECT repo,stats FROM pinned ORDER BY rank").fetchall()
        repos=conn.execute(REPOS+"""WHERE owner=? AND r.name LIKE ?
            AND (?='' OR visibility=?) AND (?='' OR language=?) ORDER BY """+order,
            ('china-qijizhifeng','%'+query+'%',visibility,visibility,language,language)).fetchall()
        return render_template('organization.html',title='china-qijizhifeng',pinned=chosen,items=repos,
            people=conn.execute('SELECT login FROM org_members').fetchall(),
            tags=conn.execute('SELECT topic FROM organization_topics ORDER BY rowid').fetchall())

    @app.post('/people/<login>/follow')
    def follow(login):
        db=get_conn()
        if not db.execute('SELECT 1 FROM users WHERE login=?',(login,)).fetchone():
            abort(404)
        if not db.execute('DELETE FROM follows WHERE login=?',(login,)).rowcount:
            db.execute('INSERT INTO follows VALUES(?)',(login,))
        from app import back
        return back()

    @app.get('/<owner>/<name>/entry/<int:entry>')
    def entry_details(owner,name,entry):
        from app import repo,require
        r=repo(owner,name)
        item=require("SELECT * FROM directory_entries WHERE repo=? AND id=?",r['id'],entry)
        return render_template('entry.html',title=item['path'],r=r,tab='code',entry=item,
            related=get_conn().execute("SELECT * FROM directory_entries WHERE repo=? AND message=?",(r['id'],item['message'])).fetchall())

    @app.post('/<owner>/<name>/rename')
    def rename(owner,name):
        from app import repo,identifier
        r=repo(owner,name)
        target=identifier('name')
        conn=get_conn()
        conn.execute("UPDATE repos SET name=? WHERE id=?",(target,r['id']))
        for table in ('events','notifications'):
            conn.execute('UPDATE '+table+' SET url=replace(url,?,?) WHERE repo=?',('/'+r['slug'],'/'+owner+'/'+target,r['id']))
        return redirect('/'+owner+'/'+target+'/settings')

    @app.route('/<owner>/<name>/preview',methods=['GET','POST'])
    def preview(owner,name):
        from app import repo
        from flask import Response
        r=repo(owner,name)
        conn=get_conn()
        key=f"repo-{r['id']}image"
        if request.method=='POST':
            data=request.files['image'].read()
            if not data.startswith((b'\x89PNG\r\n\x1a\n',b'\xff\xd8\xff')):
                abort(400)
            conn.execute('INSERT OR REPLACE INTO preferences VALUES(?,?)',(key,data))
            return redirect('/'+r['slug']+'/settings')
        record=conn.execute('SELECT value FROM preferences WHERE key=?',(key,)).fetchone()
        if not record or not isinstance(record[0],bytes):
            abort(404)
        return Response(record[0],mimetype='image/png' if record[0][0]==137 else 'image/jpeg',headers={'X-Content-Type-Options':'nosniff'})

    @app.get('/china-qijizhifeng/repositories/new')
    @app.get('/china-qijizhifeng/readme/new')
    def org_create():
        return render_template('org_create.html',title='New repository',readme=request.path.endswith('/readme/new'))

    @app.post('/china-qijizhifeng/<name>/settings/<operation>')
    def repository_policy(name, operation):
        from app import repo, field, identifier, ME
        r = repo('china-qijizhifeng', name)
        if field('confirm') != r['slug']:
            abort(400, 'Type the full repository name to confirm.')
        conn = get_conn()
        rid = r['id']
        if operation in ('archive','protection'):
            key = f'repo-{rid}{operation}'
            conn.execute("""INSERT INTO preferences VALUES(?, '1')
                ON CONFLICT(key) DO UPDATE SET value=CASE value WHEN '1' THEN '0' ELSE '1' END""", (key,))
        elif operation == 'transfer':
            target = identifier('owner')
            if target != ME:
                abort(400, 'Choose your personal account.')
            if conn.execute('SELECT 1 FROM repos WHERE owner=? AND name=?', (target, name)).fetchone():
                abort(409, 'This account already has a repository with this name.')
            conn.execute('UPDATE repos SET owner=? WHERE id=?', (target,rid))
            new = target + '/' + name
            conn.execute('UPDATE overview SET slug=? WHERE repo=?', (new,rid))
            for table in ('events', 'notifications'):
                conn.execute('UPDATE '+table+' SET url=replace(url,?,?) WHERE repo=?', ('/'+r['slug'],'/'+new,rid))
            return redirect('/'+new)
        elif operation == 'delete':
            conn.execute('INSERT INTO repository_trash VALUES(?)', (rid,))
            return redirect('/china-qijizhifeng')
        else:
            abort(404)
        return redirect('/'+r['slug']+'/settings?saved=1')

    @app.route('/china-qijizhifeng/<name>/milestones', methods=['GET','POST'])
    def milestones(name):
        from app import repo, field, value
        r = repo('china-qijizhifeng', name)
        db = get_conn()
        if request.method == 'POST':
            if value('toggle'):
                db.execute("""UPDATE milestones SET state=CASE state WHEN 'open' THEN 'closed' ELSE 'open' END
                              WHERE id=? AND repo=?""", (field('toggle'), r['id']))
            else:
                db.execute('INSERT OR IGNORE INTO milestones(repo,title) VALUES(?,?)',(r['id'],field('title')))
            return redirect(request.path)
        return render_template('milestones.html',r=r,tab='pulls',title='Milestones',
            items=db.execute('SELECT * FROM milestones WHERE repo=? ORDER BY id DESC',(r['id'],)).fetchall())

    @app.post('/<owner>/<name>/notifications/watch')
    def watch_options(owner,name):
        from app import repo, field, ME, back
        r=repo(owner,name)
        mode=field('mode')
        if mode not in ('Participating and @mentions','All Activity','Ignore','Custom'):
            abort(400)
        db=get_conn()
        rid=r['id']
        key=f'watch-{rid}'
        db.execute('INSERT OR REPLACE INTO preferences VALUES(?,?)',(key,mode))
        events=[e for e in request.form.getlist('event') if e in ('Issues','Pull requests','Releases','Discussions')]
        if mode=='Custom':
            db.execute('INSERT OR REPLACE INTO preferences VALUES(?,?)',(key+'-events',','.join(events)))
        if mode in ('Custom','All Activity'):
            db.execute("INSERT OR IGNORE INTO subscriptions VALUES(?,?,'watch')",(rid,ME))
        else:
            db.execute("DELETE FROM subscriptions WHERE repo=? AND login=? AND kind='watch'",(rid,ME))
        return back()

    @app.template_filter('project_age')
    def project_age(value):
        from app import relative_age, today
        from datetime import date
        if value==today():
            return 'now'
        return relative_age(date.fromisoformat(value).strftime('%b %d, %Y'))

    @app.post('/<owner>/<name>/setup/<operation>')
    def project_setup(owner,name,operation):
        from app import repo,today,ME,field
        import db
        r=repo(owner,name)
        conn=get_conn()
        sql=conn.execute
        rid=r['id']
        shell=sql('SELECT * FROM project_shells WHERE repo=?',(rid,)).fetchone()
        if not shell:
            abort(404)
        if operation=='description' and shell['can_admin']:
            sql('UPDATE repos SET description=? WHERE id=?',(request.form.get('description','').strip()[:350],rid))
            return redirect('/'+r['slug'])
        if operation=='codespace':
            bid=sql("SELECT id FROM branches WHERE repo=? AND name='main'",(rid,)).fetchone()[0]
            if not sql('SELECT 1 FROM files WHERE branch=?',(bid,)).fetchone():
                db.commit(conn,bid,'README.md','# '+name+'\n','Create README.md',ME,today())
            sql("INSERT OR IGNORE INTO workspaces(branch,created) VALUES(?,?)",(bid,today()))
            return redirect('/codespaces')
        if operation in ('invite','cancel'):
            user=field('login')
            if user==ME or not shell['can_admin'] or not sql('SELECT 1 FROM users WHERE login=?',(user,)).fetchone():
                abort(400)
            if operation=='invite':
                sql('INSERT OR IGNORE INTO project_invites VALUES(?,?)',(rid,user))
            else:
                sql('DELETE FROM project_invites WHERE repo=? AND login=?',(rid,user))
            return redirect('/'+r['slug']+'?access=1')
        if operation in ('list','unlist'):
            title=field('title').strip()
            if not title or len(title)>64:
                abort(400)
            if operation=='list':
                sql('INSERT OR IGNORE INTO project_lists VALUES(?,?)',(rid,title))
                sql("INSERT OR IGNORE INTO subscriptions VALUES(?,?,'star')",(rid,ME))
            else:
                sql('DELETE FROM project_lists WHERE repo=? AND title=?',(rid,title))
            return redirect('/'+r['slug']+'?lists=1')
        abort(404)
