import html
import json
import re
from flask import abort, render_template, request, redirect


def link_article(c, path, markup):
    targets = {r['position']: r for r in c.execute(
        'SELECT * FROM references_by_page WHERE page=?',(path,))}
    if not targets:
        return markup
    index = -1
    def anchor(match):
        nonlocal index
        index += 1
        tag = match[0]
        if index in targets:
            item = targets[index]
            href = item['destination']
            if 'title-link' in tag and path.startswith('/support/'):
                href = path + '#sibling-nav-title'
            marker = ' class="outbound"' if item['new_window'] and 'class=' not in tag else ''
        elif 'data-lookup=' in tag:
            href = '/accounts/SignOutOptions' if 'local.invalid' in tag else path+'#article'
            marker = ''
        else:
            return tag
        tag = re.sub(r""" (?:data-lookup|href)=(?:"[^"]*"|'[^']*')""", '', tag)
        tag = re.sub(r" (?:data-lookup|href)='[^']*'", '', tag)
        return tag[:-1]+' href="'+html.escape(href,quote=True)+'"'+marker+'>'
    return re.sub(r'<a\b[^>]*>',anchor,markup)


def install(app, get_conn):
    @app.context_processor
    def locale_picker():
        with get_conn() as c:
            lang=c.execute("SELECT locale FROM session_status").fetchone()[0]
            topic = c.execute('SELECT parent FROM help_documents WHERE route=?',(request.path,)).fetchone() if request.path.startswith('/reference/') else None
            langs=c.execute("SELECT code,label FROM languages WHERE page=? ORDER BY rowid",(topic[0] if topic else request.path,)).fetchall()
            navigation=c.execute("SELECT '/one/'||section,label,icon FROM app_navigation WHERE product='one' ORDER BY rowid").fetchall()
        return {'one_navigation':navigation,'locales':langs,'chosen_language':'en' if lang=='en-US' else lang}

    @app.get('/one/storage')
    def storage_page():
        with get_conn() as c:
            services = c.execute('''SELECT service,route,bytes+CASE WHEN service='Google Drive'
                THEN (SELECT coalesce(sum(size),0) FROM catalog WHERE owner=1) ELSE 0 END AS used
                FROM storage_services ORDER BY rowid''').fetchall()
        return render_template('storage.html', services=services, used=sum(row['used'] for row in services))

    @app.get('/reference/<key>')
    def reference(key=None):
        with get_conn() as c:
            item=c.execute('SELECT * FROM destinations WHERE route=?',(request.path,)).fetchone()
            if not item:
                abort(404)
            article=c.execute("SELECT * FROM help_documents WHERE route=?", (request.path,)).fetchone()
            if article:
                siblings=c.execute("SELECT route,heading FROM help_documents WHERE parent=? ORDER BY rowid",
                                   (article['parent'],)).fetchall()
                topics=c.execute("SELECT route,heading FROM help_topics WHERE parent=? ORDER BY position",
                                 (article['parent'],)).fetchall()
                if any(row['route']==article['route'] for row in topics):
                    siblings=topics
                opts=dict(c.execute("SELECT key,value FROM options"))
                origin=c.execute("SELECT * FROM resources WHERE route=?",(article['parent'],)).fetchone()
                return render_template("help_document.html", article=article, origin=origin, siblings=siblings, opts=opts,
                                       related=any(row['route']==origin['route'] for row in siblings),
                                       product=article['parent'].split('/')[2])
            blocks=json.loads(item['blocks'])
            section=request.path.removeprefix('/support/').partition('/')[0]
            links=c.execute('SELECT route,title FROM resources WHERE route LIKE ? ORDER BY title',
                            ('/support/'+section+'/%',)).fetchall() if request.path.startswith('/support/') else []
            return render_template('reference.html',item=item,blocks=blocks,links=links)
    with get_conn() as c:
        for path, in c.execute("SELECT route FROM destinations WHERE route NOT LIKE '/reference/%' AND route != '/one/ai'"):
            app.add_url_rule(path,'doc'+path,reference)
