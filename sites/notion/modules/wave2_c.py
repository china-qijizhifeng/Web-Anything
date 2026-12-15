from flask import render_template,request

def install(app, get_conn):
    @app.get('/p/notion/Notion-Community-04f306fbf59a413fae15f42e2a1ab029')
    def community():
        return render_template('community.html', email=app.config['ACCOUNT'],messages=[r[0] for r in get_conn().execute("SELECT body FROM web_events WHERE path=? AND action='support' ORDER BY id",(request.path,))])
