from flask import request,render_template,g,redirect,abort
from .surfaces import register

def install(app,get_conn):
    register(app,['/blog','/containers','/enterprise','/docs/hub/containers','/hardware','/Yuliang','/pro'],'library')
    @app.post('/respond')
    def respond():
        path=request.form['path']
        r=get_conn().execute('select * from items where path=?',(path,)).fetchone()
        if not r:abort(404)
        text=request.form['body'].strip()
        if text:
            get_conn().execute('insert into comments(item,actor,body) values(?,?,?)',(path,g.me['handle'],text))
            get_conn().execute("insert into events(actor,verb,item,detail) values(?,'commented on',?,?)",(g.me['handle'],path,text))
        return redirect(path+'#community')

    @app.post('/request-access')
    def access():
        path=request.form['path']
        if not get_conn().execute("SELECT 1 FROM screens WHERE route=? AND shell LIKE '%request-access%'",(path,)).fetchone():abort(404)
        get_conn().execute("insert into requests(category,actor,detail) values('access',?,?)",(g.me['handle'],path))
        return redirect(path)

    @app.post('/paper/metadata')
    def metadata():
        key=request.form['label']
        value=request.form['value'].strip()[:300]
        if not key.startswith(('Set the URL','Edit organization','Add media')):abort(400)
        get_conn().execute("insert or replace into preferences values(?,?,?)",(g.me['handle'],'paper_'+key,value))
        return {'ok':True}
