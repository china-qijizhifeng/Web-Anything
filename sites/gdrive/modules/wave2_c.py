import html
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from flask import current_app, request, render_template, abort, jsonify
from .wave2_b import render_resource


def install(app, get_conn):
    with get_conn() as c:
        for route, in c.execute("SELECT route FROM resources WHERE family IN ('one','privacy')"):
            app.add_url_rule(route, route, lambda: render_resource(get_conn))

    @app.get('/one/benefits/<slug>')
    def benefit(slug):
        with get_conn() as c:
            item = c.execute("SELECT * FROM sections WHERE slug=?",(slug,)).fetchone()
            if not item:
                abort(404)
            offer = c.execute('SELECT * FROM benefit_offers WHERE slug=?',(slug,)).fetchone()
            return render_template('benefit.html', item=item, offer=offer)

    @app.get('/one/ai')
    def ai_membership():
        with get_conn() as c:
            plans = [dict(row) for row in c.execute('SELECT * FROM plan_variants ORDER BY rowid')]
            for plan in plans:
                plan['features'] = json.loads(plan['features'])
            return render_template('ai.html', plans=plans, selected=request.args.get('tier'))

    @app.get('/myactivity/product/gemini')
    def history():
        with get_conn() as c:
            return render_template('history.html', opts=dict(c.execute('SELECT key,value FROM options')),
                                   prompts=c.execute('SELECT * FROM prompts ORDER BY id').fetchall())

    @app.post('/api/options/<key>')
    def option(key):
        value=str(request.get_json()['value'])
        if value not in (['3','18','36','0'] if key=='retention' else ['0','1']):
            abort(400)
        with get_conn() as c:
            if not c.execute('UPDATE options SET value=? WHERE key=?',(value,key)).rowcount:
                abort(404)
            return jsonify(key=key,value=value)

    @app.post('/api/history/delete')
    def delete_history():
        data=request.get_json()
        with get_conn() as c:
            if data.get('turnOff') is True:
                c.execute("UPDATE options SET value='0' WHERE key='history'")
            period=data.get('period')
            if period in ('hour','day','custom'):
                now=current_app.extensions['drive'].BASELINE
                try:
                    start=datetime.fromisoformat(data['after']) if period=='custom' else now-timedelta(hours=1 if period=='hour' else 24)
                    end=datetime.fromisoformat(data['before'])+timedelta(days=1) if period=='custom' else now
                    if start>=end:abort(400)
                except (KeyError,ValueError,TypeError):
                    abort(400)
                ids=[]
                for item in c.execute('SELECT id,day,stamp FROM prompts'):
                    dt=datetime.strptime(str(now.year)+' '+item['day']+' '+item['stamp'],'%Y %B %d %I:%M %p')
                    if start<=dt<end:ids.append((item['id'],))
                cur=c.executemany("DELETE FROM prompts WHERE id=?",ids)
            elif data.get('all') is True or period=='all':
                cur=c.execute("DELETE FROM prompts")
            elif 'day' in data:
                cur=c.execute('DELETE FROM prompts WHERE day=?',(data['day'],))
            else:
                cur=c.execute('DELETE FROM prompts WHERE id=?',(data['id'],))
            return jsonify(deleted=cur.rowcount)

    @app.get('/myactivity/product/workspace')
    def workspace_search_history():
        core = current_app.extensions['drive']
        with get_conn() as c:
            settings = core.prefs(c)
            entries = c.execute("SELECT id,text,due FROM organizer WHERE kind='workspace_search' ORDER BY id DESC").fetchall()
            faq = json.loads((Path(current_app.root_path) / 'seeds/workspace_faq.json').read_text())
            return render_template('workspace_history.html', workspace=True, opts=settings,
                                   entries=entries, faq=faq)

    @app.get('/api/workspace/status')
    def workspace_status():
        with get_conn() as c:
            return jsonify(workspace_history=current_app.extensions['drive'].prefs(c)['workspace_history'])

    @app.post('/api/workspace/searches')
    def workspace_search():
        core = current_app.extensions['drive']
        q = request.get_json().get('query')
        if not isinstance(q,str) or not q.strip():
            abort(400)
        with get_conn() as c:
            if core.prefs(c)['workspace_history'] != 'open':
                return jsonify(saved=False)
            row = c.execute("INSERT INTO organizer(kind,text,due) VALUES('workspace_search',?,?)",
                            (q.strip(),core.now(c)))
            return jsonify(saved=True,id=row.lastrowid)

    @app.post('/api/workspace/delete')
    def delete_workspace_searches():
        data = request.get_json()
        with get_conn() as c:
            if data.get('all') is True:
                cur = c.execute("DELETE FROM organizer WHERE kind='workspace_search'")
            elif type(data.get('id')) is int:
                cur = c.execute("DELETE FROM organizer WHERE kind='workspace_search' AND id=?", (data['id'],))
            else:
                abort(400)
            return jsonify(deleted=cur.rowcount)
