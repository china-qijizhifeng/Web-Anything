from flask import render_template,request,redirect

def install(app,get_conn):
    @app.get('/docs/en')
    @app.get('/docs/en/<path:article>')
    def documentation(article=''):
        conn=get_conn()
        q=request.args.get('q','').strip()
        articles=conn.execute("SELECT * FROM articles").fetchall()
        doc=next((x for x in articles if x['route']==request.path),None)
        blocks=conn.execute('SELECT * FROM paragraphs WHERE article=? ORDER BY rowid',(request.path,)).fetchall()
        groups={}
        for row in conn.execute('SELECT * FROM products ORDER BY rowid'):
            groups.setdefault(row['section'],[]).append(row['title'])
        results=conn.execute("""SELECT a.title,a.route,p.body FROM articles a JOIN paragraphs p ON p.article=a.route
            WHERE p.body LIKE ? OR a.title LIKE ? GROUP BY a.route ORDER BY a.title""",('%'+q+'%','%'+q+'%')).fetchall() if q else []
        if article and not doc:
            return render_template('docs.html',title='GitHub Docs',article=article)
        import json
        navigation=[(x['category'],json.loads(x['links'])) for x in conn.execute("SELECT * FROM doc_navigation WHERE article=?",(request.path,))]
        return render_template('documentation.html',navigation=navigation,title='GitHub Docs',doc=doc,articles=articles,blocks=blocks,
            groups=groups,results=results,docs_shell=True)
