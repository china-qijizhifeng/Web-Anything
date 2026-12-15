import re
import html
from .references import link_article
from flask import request, render_template, abort, jsonify


def render_resource(get_conn):
    with get_conn() as c:
        page = c.execute('SELECT * FROM resources WHERE route=?',(request.path,)).fetchone()
        if not page:
            abort(404)
        def include(match):
            return c.execute("SELECT markup FROM sections WHERE ref=?", (match[1],)).fetchone()[0]
        body = re.sub(r'\[\[block:([\w-]+)\]\]',include,page['markup'])
        body = link_article(c,request.path,body)
        if '/product-documentation/' in request.path:
            body=body.replace("Google Health app  from", 'Google Health app <img src="/static/captured/health.png" width="18" height="18" alt=""> from')
        opts = dict(c.execute('SELECT key,value FROM options'))
        if page['sheet'] in ('support_googleone','support_meet_answer_14925782') and opts.get('recovery','1')=='1':
            notice=render_template('_recovery.html')
            body=body.replace('<div class="main-content">','<div class="main-content">'+notice,1)
        signed=c.execute('SELECT signed_in FROM session_status').fetchone()[0]
        guide=request.path=='/support/accounts/answer/1350409' and request.args.get('ai1hc')=='1'
        return render_template('resource.html',guide=guide,product=request.path.split('/')[2],page=page,body=body,opts=opts,signed=signed)


def install(app, get_conn):
    with get_conn() as c:
        for route, in c.execute("SELECT route FROM resources WHERE family IN ('research','support')"):
            app.add_url_rule(route, route, lambda: render_resource(get_conn))

    @app.get('/api/help')
    def help_search():
        q = request.args.get('q','').strip().lower()
        with get_conn() as c:
            results=[]
            for r in c.execute("SELECT * FROM resources ORDER BY title"):
                chunks = re.findall(r'\[\[block:([\w-]+)\]\]',r['markup'])
                copy = ' '.join(c.execute('SELECT markup FROM sections WHERE ref=?',(i,)).fetchone()[0] for i in chunks)
                text = ' '.join(html.unescape(re.sub('<[^>]*>', ' ', copy+' '+r['markup'])).split())
                pos = text.lower().find(q)
                if not q or pos >= 0 or q in r['title'].lower():
                    snippet = text[max(0,pos-52):pos+115] if q else ''
                    results.append(dict(route=r['route'],title=r['title'],excerpt=snippet))
            for doc in c.execute("SELECT route,heading,markup FROM help_documents ORDER BY heading"):
                body = ' '.join(html.unescape(re.sub('<[^>]+>', ' ', doc['markup'])).split())
                pos = body.lower().find(q)
                if pos >= 0 or q in doc['heading'].lower():
                    results.append(dict(route=doc['route'], title=doc['heading'],
                                        excerpt=body[max(0,pos-48):pos+110] if q else ''))
            return jsonify(results)

    @app.post('/api/feedback')
    def feedback():
        d=request.get_json()
        if not d.get('message','').strip():
            abort(400)
        with get_conn() as c:
            row=c.execute('INSERT INTO feedback(route,message) VALUES(?,?)',(d['route'],d['message'][:5000]))
            return jsonify(id=row.lastrowid)
