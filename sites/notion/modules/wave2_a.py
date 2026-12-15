"""Render captured public components from the catalog. Never evaluate markup as Jinja."""
import json
import re
from html import escape

from flask import abort, jsonify, render_template, request
from markupsafe import Markup

SLOT = re.compile(r'<slot name="(\w+)-([a-f0-9]{16})"></slot>')
CARD = re.compile('@@(id|label|description|href|image)@@')


def part(conn, key):
    return conn.execute('SELECT markup FROM web_parts WHERE id=?',(key,)).fetchone()[0]


def entry(conn, key, featured=False):
    item = conn.execute('SELECT * FROM web_cards WHERE id=?',(key,)).fetchone()
    template = part(conn,item['layout'])
    if featured and 'RXWX3a_wrapper' not in template:
        # One consultant can appear in both the featured grid and the list.
        variant = conn.execute("SELECT markup FROM web_parts WHERE instr(markup,?)>0 AND instr(markup,'RXWX3a_wrapper')>0",
                               ('alt="'+escape(item['label'])+'的个人资料图片"',)).fetchone()
        if variant:
            template = variant[0]
    return CARD.sub(lambda m:escape(item[m[1]] or ''),template)


def surface(conn, path):
    page = conn.execute('SELECT * FROM web_pages WHERE path=?',(path,)).fetchone()
    if not page:
        abort(404)
    layout = part(conn,page['layout'])
    if page['family']=='market':
        # Market wordmark and mobile menu lead to the catalog, not its first category.
        layout=layout.replace('class="pxElYa_wordmark" href="/zh-cn/templates/category/school"', 'class="pxElYa_wordmark" href="/zh-cn/explore-templates"')
        layout=layout.replace('<main class="sf3SsW_main">','<main class="sf3SsW_main" id="catalog">')
    parts = []
    page_number=request.args.get('page',1,type=int)
    if request.path.startswith('/zh-cn/templates/category/'):
        category=request.path.split('/')[-1]
        sections=re.split('(?=<section class="_3t7snq_section")',layout)
        if len(sections)==4:
            start=sections[-1].rfind('</section>')+len('</section>')
            selected=sections[{'school':1,'work':2,'personal':3}[category]]
            layout=sections[0]+selected[:selected.rfind('</section>')+len('</section>')]+sections[-1][start:]
    if path.endswith('/explore-consultants'):
        layout=layout.replace('QAth-a_span3"><slot name="entry-', 'QAth-a_span3"><slot name="featured-')
    if page_number in range(2,6) and path.endswith('/explore-consultants'):
        entries=conn.execute("SELECT markup FROM web_parts WHERE id LIKE ? ORDER BY CAST(substr(id,14) AS INT)",(f"consultant-{page_number}-%",)).fetchall()
        keys=iter([r[0] for r in entries])
        layout=re.sub(r'<slot name="entry-([a-f0-9]+)"></slot>',lambda m:('<slot name="entry-'+val+'"></slot>' if (val:=next(keys,None)) else ''),layout)
    if page_number>1 and '/help/guides' in path:
        cards=[r[0] for r in conn.execute("SELECT min(id) FROM web_cards WHERE kind='guide' GROUP BY href ORDER BY href")]
        offset=(page_number-1)*10
        group=cards[offset:offset+10]
        if group:
            replacements=iter(group)
            layout=re.sub(r'<slot name="entry-[a-f0-9]+"></slot>',lambda m:'<slot name="entry-'+val+'"></slot>' if (val:=next(replacements,None)) else '',layout)
    end = 0
    for slot in SLOT.finditer(layout):
        kind,key = slot.groups()
        parts.append(('content',Markup(layout[end:slot.start()])))
        if kind in ('entry', 'featured'):
            parts.append(('entry', Markup(entry(conn,key,featured=kind=='featured'))))
        else:
            parts.append((kind,Markup(part(conn,key))))
        end = slot.end()
    parts.append(('content',Markup(layout[end:])))
    prices = {}
    if page['family']=='zh_cn_pricing':
        prices={k:json.loads(v) for k,v in conn.execute('SELECT * FROM web_prices')}
    events = [dict(x) for x in conn.execute('SELECT action,body FROM web_events WHERE path=? ORDER BY id',(request.path,))]
    family = page['family']
    template = ('developer' if family=='developers' else 'customer' if family.startswith('customers_')
                else 'help' if path.startswith('/zh-cn/help') else 'directory' if family=='explore_consultants' else 'marketing')
    return render_template(template+'.html',page=page,parts=parts,css=json.loads(page['css']),
                           rules=Markup(part(conn,page['rules'])),icons_used=set(json.loads(page['icons'])),
                           data={'prices':prices,'history':events,'family':family})


def install(app,get_conn):
    def public_page():
        path = request.path
        role = request.args.get('role')
        if path=='/zh-cn/help/guides' and role in ('design','engineering'):
            path+='?role='+role
        elif path=='/zh-cn/contact-sales' and request.args.get('help_center_entrypoint')=='home_card':
            path+='?help_center_source=%2Fhelp&help_center_entrypoint=home_card'
        return surface(get_conn(),path)

    with app.app_context():
        paths = [r[0] for r in get_conn().execute("SELECT path FROM web_pages WHERE path LIKE '/zh-cn%' AND instr(path,'?')=0")]
    for path in paths:
        app.add_url_rule(path,view_func=public_page)

    @app.get('/zh-cn/help/<path:slug>')
    def linked_article(slug):
        c=get_conn()
        if slug.endswith('/all'):
            row=c.execute('SELECT title,layout FROM web_pages WHERE path=?',(request.path[:-4],)).fetchone()
            if not row:abort(404)
            keys=[key for kind,key in SLOT.findall(part(c,row['layout'])) if kind=='entry']
            entries=[c.execute('SELECT * FROM web_cards WHERE id=?',(key,)).fetchone() for key in keys]
            return render_template('reading.html',title=row['title'],entries=entries)
        row=c.execute('SELECT * FROM web_articles WHERE path=?',(request.path,)).fetchone()
        if not row:abort(404)
        return render_template('reading.html',title=row['title'],blocks=json.loads(row['blocks'])[1:])

    @app.get('/zh-cn/customers')
    def customers():
        return render_template('reading.html', title='客户故事', entries=get_conn().execute(
            "SELECT path AS href,title AS label FROM web_pages WHERE path LIKE '/zh-cn/customers/%'"))

    @app.get('/zh-cn/@<slug>')
    def consultant(slug):
        c=get_conn()
        item=c.execute("SELECT * FROM web_cards WHERE kind='consultant' AND href=? ORDER BY length(description) DESC LIMIT 1",(request.path,)).fetchone()
        if not item:abort(404)
        booked=c.execute("SELECT 1 FROM web_events WHERE action='book' AND path=?",(request.path,)).fetchone()
        return render_template('profile.html',title=item['label'],item=item,booked=booked,booking=request.args.get('book')=='true')

    @app.get('/zh-cn/templates/category/<category>')
    def template_category(category):
        if category not in ('school','personal','work'):abort(404)
        return surface(get_conn(),'/zh-cn/explore-templates')

    @app.get('/zh-cn/templates/<slug>')
    def template_page(slug):
        item=get_conn().execute("SELECT * FROM web_cards WHERE kind='template' AND href=?",(request.path,)).fetchone()
        if not item:abort(404)
        return render_template('market_detail.html',item=item,title=item['label'])

    @app.get('/zh-cn/templates/author/<slug>')
    def creator(slug):
        cards=get_conn().execute("""SELECT web_cards.* FROM web_cards JOIN web_parts ON web_parts.id=web_cards.layout
            WHERE kind='template' AND instr(markup,?)>0""",(request.path+'"',)).fetchall()
        if not cards:abort(404)
        return render_template('reading.html',title=cards[0]['description'],entries=cards)

    @app.get('/api/directory')
    def directory():
        c=get_conn()
        q=request.args.get('q','').casefold().strip()
        group=request.args.get('group','')
        results={}
        for href,label,kind,desc in c.execute("""
            SELECT href,label,kind,description FROM web_cards
            UNION ALL SELECT path,title,'page','' FROM web_pages
            UNION ALL SELECT path,title,'article',blocks FROM web_articles
        """):
            if not group or group==kind:
                rank=0 if q in label.casefold() or q in href.casefold() else 1 if q in desc.casefold() else 2
                if rank<2 and href not in results:results[href]=dict(href=href,label=label,rank=rank)
        return jsonify(sorted(results.values(),key=lambda x:x['rank'])[:32])

    @app.post('/api/public-actions')
    def public_action():
        data=request.get_json(silent=True)
        if not isinstance(data,dict):abort(400)
        action,path,subject,body=(data.get(k,'') for k in ('action','path','subject','body'))
        if not all(isinstance(v,str) and len(v)<=4000 for v in (action,path,subject,body)):abort(400)
        c=get_conn()
        if action=='book':
            if not c.execute("SELECT 1 FROM web_cards WHERE kind='consultant' AND href=?",(path,)).fetchone():abort(400)
        elif action=='message':
            if path!='/developers/guides/notion-api/quick-start':abort(400)
        elif action=='contact':
            if path!='/zh-cn/contact-sales':abort(400)
        elif action in ('feedback','support','cookies'):
            if path!='/p/notion/Notion-Community-04f306fbf59a413fae15f42e2a1ab029' and not c.execute('SELECT 1 FROM web_pages WHERE path=?',(path,)).fetchone():abort(400)
        else:abort(400)
        if not body.strip():abort(400)
        if action in ('contact','book'):
            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',body):abort(400)
            body='team@local.invalid'
        with c:
            if action in ('book','contact','feedback','cookies'):
                c.execute("DELETE FROM web_events WHERE path=? AND action=?",(path,action))
            cur=c.execute("INSERT INTO web_events(action,path,subject,body,created) VALUES(?,?,?,?,?)",
                          (action,path,subject,body.strip(),app.config['BASELINE_CLOCK']))
        return jsonify(ok=True,id=cur.lastrowid)

    from . import webinars
    webinars.install(app, get_conn)
