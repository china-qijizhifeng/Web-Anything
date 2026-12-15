"""Reuse the existing Chinese navigation, announcement and footer slots."""
import json
import re

from flask import abort, redirect, render_template, request
from markupsafe import Markup


def install(app, get_conn):
    @app.get('/zh-cn/webinars')
    @app.route('/zh-cn/webinars/<slug>',methods=['GET','POST'])
    def webinar(slug=None):
        from .wave2_a import part, SLOT
        c = get_conn()
        data = {}
        if slug:
            row = c.execute("SELECT * FROM webinars WHERE slug=?", (slug,)).fetchone()
            if not row:
                abort(404)
            item = dict(row)
            for field in ('body','fields','times'):
                item[field] = json.loads(item[field])
            if request.method == 'POST':
                day = request.form.get('time','').replace('\r\n','\n')
                if day not in (item['times'] or ['']):
                    abort(400)
                if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',request.form.get('field0','')):
                    abort(400)
                if any(not request.form.get('field'+str(i),'').strip()
                       for i,x in enumerate(item['fields']) if '可选' not in x):
                    abort(400)
                # Do not retain contact details.
                with c:
                    c.execute("INSERT OR REPLACE INTO webinar_entries VALUES(?,?,?)",
                              (slug,day,app.config['BASELINE_CLOCK']))
                return redirect(request.path,code=303)
            data.update(item=item,enrolled=c.execute(
                "SELECT session_time FROM webinar_entries WHERE slug=?", (slug,)).fetchone())
        else:
            data['events'] = c.execute('SELECT * FROM webinars ORDER BY rowid').fetchall()

        page = dict(c.execute("SELECT * FROM web_pages WHERE family='market'").fetchone())
        page.update(family='webinar',title=item['detail'] if slug else 'Notion Webinars')
        layout = part(c,page['layout'])
        start = layout[:layout.index('<main ')]
        end = layout[layout.rindex('</main>')+7:]
        parts = []
        for fragment in [start,end]:
            pos = 0
            for section in SLOT.finditer(fragment):
                kind,key = section.groups()
                parts.extend([('content',Markup(fragment[pos:section.start()])),
                              (kind,Markup(part(c,key)))])
                pos = section.end()
            parts.append(('content',Markup(fragment[pos:])))
            if fragment == start:
                parts.append(('content',Markup(render_template('webinars.html',**data))))
        return render_template('marketing.html',page=page,parts=parts,
            css=json.loads(page['css'])+['/static/webinars.css'],
            rules=Markup(part(c,page['rules'])),icons_used=set(json.loads(page['icons'])),
            data={'prices':{},'history':[],'family':'webinar'})
