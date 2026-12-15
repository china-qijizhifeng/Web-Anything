"""Composition of public Hub components from the seed and current user state."""
import json
import re
from collections import defaultdict
from flask import g, request, render_template, abort, redirect
from markupsafe import escape, Markup

def record_markup(row):
    values = json.loads(row['fields'])
    return re.sub(r'§(\d+)§',lambda m:values[int(m[1])],row['markup'])

def compose(route, **slots):
    db=g.conn
    screen=db.execute('SELECT * FROM screens WHERE route=?',(route,)).fetchone()
    if not screen:abort(404)
    key=screen['name']
    prefs=g.prefs
    groups=defaultdict(list)
    query="""SELECT p.*,t.markup, i.likes,i.title,i.kind, r.action
      FROM panel_rows p JOIN row_templates t ON p.layout=t.key
      LEFT JOIN items i ON p.entity=i.path
      LEFT JOIN reactions r ON p.entity=r.item AND r.action='like'
      WHERE screen=? ORDER BY section,position"""
    logos=dict(db.execute('SELECT label,src FROM partner_images')) if key=='endpoints' else {}
    covers = dict(db.execute("SELECT route,image FROM course_covers")) if key=='learn' else {}
    for row in db.execute(query,(key,)):
        fragment=record_markup(row)
        if covers:
            cover = covers.get(json.loads(row['fields'])[0])
            if cover:
                fragment = fragment.replace('background-image: none;', f"background-image: url('{cover}');")
        if logos:
            for label,url in logos.items():
                fragment=re.sub(r'<span alt="'+label+r'"([^>]*)></span>',
                    lambda m:'<img alt="'+label+'" src="'+url+'"'+m[1]+'>',fragment)
        if key=='inference_models' or (key.startswith('home') and row['section']==0):
            links=re.findall(r'<a [^>]*href="(/[^"]+)"',fragment)
            if key=='inference_models':
                target=next((url for url in links if 'inference_provider=' in url),None)
            else:
                target=next((url for url in links if url.count('/')>=2 and url!=row['entity'] and not url.startswith(('/settings/','/docs/'))),None)
            if target:
                fragment=re.sub(r'data-entry="[^"]*"',lambda m:'data-entry="'+target+'"',fragment,count=1)
        if key.startswith('home'):
            if 'data-news=' in fragment and prefs.get('news')=='1':continue
            if 'data-creators=' in fragment:
                if prefs.get('suggestions')=='1':continue
                if int(prefs.get('people','0')):
                    fragment='%%CREATORS%%'
        if key=='collections' and row['kind']=='collection':
            fragment=re.sub(r'(<a[^>]*>\s*<div[^>]*>\s*<div[^>]*>)[^<]+',lambda m:m[1]+str(escape(row['title'])),fragment,count=1)
            if row['action']:
                fragment=fragment.replace('data-vote=', 'aria-pressed="true" data-vote=')
                fragment=re.sub(r'(?<=>)\s*(\d+)\s*(?=<)',lambda m:str(int(m[1])+1),fragment,count=1)
        groups[row['section']].append(fragment)
    shell = re.sub('%%ROWS([0-9]+)%%',lambda m:''.join(groups[int(m[1])]),screen['shell'])
    me=g.me
    values={'NAME':escape(me['name']), 'BIO':escape(me['bio']), 'LOCATION':escape(me['location']),
            'HARDWARE':escape(me['hardware']),**slots}
    for f in ['github','linkedin','bluesky','twitter','homepage']:
        values['FIELD_'+f]=escape(prefs.get(f,''))
    def fill(match):
        name=match[1]
        if name in values:return str(values[name])
        return match[0]
    return Markup(re.sub('%%([A-Za-z_]+)%%',fill,shell)),key,screen['label']

def show(route=None,**context):
    route = route or request.path.rstrip('/')
    if route.startswith('/settings/') and not g.me['signed_in']:return redirect('/')
    if route in ('/settings/account','/settings/billing'):
        credits=g.conn.execute("SELECT coalesce(sum(CAST(detail AS INTEGER)),0) FROM requests WHERE category='credits' and actor=?",(g.me['handle'],)).fetchone()[0]
        usage=g.conn.execute('SELECT coalesce(sum(length(content)),0) FROM files JOIN items ON item=path WHERE owner=?',(g.me['handle'],)).fetchone()[0]
        context['panel']=render_template('_account.html',page=route.split('/')[-1],credits=credits,usage=usage,
            topography=g.conn.execute("SELECT src FROM partner_images WHERE label='container-topography'").fetchone()[0])
    if route=='/papers/2611.22790':
        context['comments']=g.conn.execute('select * from comments where item=? order by id',(route,)).fetchall()
    shell,key,title=compose(route,ACCOUNT=context.get('panel',''),BILLING=context.get('panel',''))
    if route=='/settings/account':
        shell=Markup(re.sub(r'<div class="mb-6"><div class="flex justify-between"><h1[^>]*> Account Settings</h1> </div> </div>', '', str(shell)))
    if route=='/settings/billing':
        shell=Markup(re.sub(r'<div class="mb-6"><div class="flex justify-between"><h1[^>]*> Billing</h1> </div> </div>', '', str(shell)))
    active=[tuple(r) for r in g.conn.execute("select item,action from reactions")]
    origin=route if route in ('/docs/hub/containers','/papers/2611.22790') else '/chat'
    messages=g.conn.execute("select * from messages where origin=? and actor=? order by id",(origin,g.me['handle'])).fetchall() if g.me['signed_in'] else []
    return render_template('surface.html',shell=shell,key=key,title=title,active=active,
                           messages=messages,standalone=key in ('chat','endpoints','discuss'),**context)

def register(app,paths,shard):
    for index,path in enumerate(paths):
        app.add_url_rule(path,shard+'_'+str(index),show,methods=['GET'])
