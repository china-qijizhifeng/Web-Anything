import json
from flask import abort, request, render_template, redirect

def install(app,get_conn):
    @app.get('/blog')
    @app.get('/blog/tagged/<tag>')
    @app.get('/blog/page/<int:page>')
    def blog(tag=None,page=1):
        conn=get_conn()
        posts=[]
        for row in conn.execute('select * from blog_posts order by rowid'):
            p=dict(row)
            for k in ('tags','summary'):
                p[k]=json.loads(p[k])
            if not tag or tag.casefold() in [v.casefold() for v in p['tags']]:
                posts.append(p)
        tags=[r[0] for r in conn.execute('select tag from blog_tags order by rowid')]
        count = 1 if tag else (len(posts)+4)//5
        if not 1<=page<=count:abort(404)
        if not tag:posts=posts[(page-1)*5:page*5]
        return render_template('blog.html',posts=posts,tags=tags,tag=tag,page=page,count=count)

    @app.get('/blog/<slug>')
    @app.get('/about/customer-story/<slug>')
    def story(slug):
        conn=get_conn()
        row=conn.execute('select * from stories where path=?',(request.path,)).fetchone()
        if not row:abort(404)
        return render_template('story.html',story=row,blocks=json.loads(row['blocks']),
                               listing='/blog' if request.path.startswith('/blog/') else '/about/customer-stories')

    @app.get('/user/subscription/new')
    def plan_review():
        plan=request.args.get('planCode','')
        name='Pro' if 'professional' in plan else 'Student' if 'student' in plan else 'Standard'
        return render_template('review.html',name=name,annual='annual' in plan)

    @app.post('/api/docs/feedback')
    def feedback():
        data=request.get_json()
        if data.get('rating') not in ['yes','neutral','no'] or not data.get('path','').startswith('/docs/'):abort(400)
        get_conn().execute('insert or replace into feedback values(?,?)',(data['path'],data['rating']))
        return {'ok':True}

    @app.get('/docs')
    def guide_index():
        return render_template('docs.html',page_name='index',title='Overleaf docs',rating='')

    @app.post('/api/docs/theme')
    def docs_theme():
        mode=request.get_json().get('mode')
        if mode not in ('light','dark','system'):abort(400)
        get_conn().execute("insert or replace into preferences values ('docs_theme',?)",(mode,))
        return {'ok':True}
