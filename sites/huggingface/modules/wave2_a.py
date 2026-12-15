from flask import request, g, redirect, abort, render_template
from .surfaces import register

def install(app,get_conn):
    register(app,['/inference/models','/languages','/endpoints','/kernels','/support','/chat','/posts','/new-container','/stepfun-ai'],'apps')
    @app.post('/messages')
    def message():
        origin=request.form.get('origin')
        if origin not in ('/chat','/papers/2611.22790','/docs/hub/containers'):abort(400)
        text=request.form.get('body','').strip()
        if not text:return redirect(origin)
        conn=get_conn()
        conn.execute("INSERT INTO messages(origin,actor,body,model) VALUES(?,?,?,?)",
                     (origin,g.me['handle'],text,g.prefs.get('model','Omni')))
        if origin=='/chat':conn.execute("INSERT OR REPLACE INTO preferences VALUES(?,?,?)",(g.me['handle'],'chat_intro','done'))
        return redirect(origin)
    @app.get('/chat/models')
    @app.get('/chat/settings/application')
    @app.get('/chat/settings/omni')
    @app.get('/endpoints/catalog')
    def model_picker():
        search=request.args.get('q','')
        return render_template('model_picker.html',q=search,models=get_conn().execute(
            "SELECT * FROM items WHERE kind='model' AND private=0 AND instr(lower(title),lower(?)) ORDER BY rowid",(search,)))
    @app.post('/choose')
    def choose():
        key=request.form['key']
        if key not in ['model','chat_intro','welcome_role','mcp','chat_theme','intern','notice','billing_cycle','chat_mode']:abort(400)
        value=request.form['value'][:128]
        get_conn().execute('INSERT OR REPLACE INTO preferences VALUES(?,?,?)',(g.me['handle'],key,value))
        if key=='model':return redirect('/chat')
        return {'ok':True}

    @app.post('/dataset/visibility')
    def dataset_visibility():
        path = request.form['path']
        visibility = request.form['visibility']
        if visibility not in ('public', 'private'):
            abort(400)
        result = get_conn().execute(
            "UPDATE items SET private=? WHERE path=? AND owner=? AND kind='dataset'",
            (int(visibility == 'private'), path, g.me['handle']),
        )
        if result.rowcount != 1:
            abort(403)
        return redirect(path, code=303)
