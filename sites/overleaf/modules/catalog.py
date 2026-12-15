from flask import request, abort, render_template, send_from_directory
import typeset
import db

def install(app,get_conn):
    def query(sql,*params):
        return [dict(r) for r in get_conn().execute(sql,params)]
    def preview(item):
        files = [dict(id=i, name=name, content=data, folder=False)
                 for i,(name,data) in enumerate([('main.tex',item['source']),
                     ('results.tex',db.RESULTS),('references.bib',db.BIB)],1)]
        return typeset.render(files)['html']
    fields='select t.*,d.description,d.author,d.cover,d.updated,d.license,p.width,p.height,p.official from templates t left join preview_sizes p on p.path=t.path left join template_details d on t.path=d.path'
    @app.get('/gallery')
    @app.get('/articles')
    @app.get('/latex/examples')
    @app.get('/latex/templates')
    @app.get('/gallery/tagged/<category>')
    @app.get('/articles/tagged/<category>')
    @app.get('/latex/examples/tagged/<category>')
    @app.get('/latex/templates/tagged/<category>')
    @app.get('/gallery/recent/page/<int:page>')
    @app.get('/latex/templates/tagged/<category>/page/<int:page>')
    @app.get('/latex/templates/recent/page/<int:page>')
    def gallery(category=None,page=1):
        route=request.path
        if page < 1:abort(404)
        recent=('/recent/page/' in route)
        if recent and page==1:route=route.split('/recent/page/')[0]
        if category and page>1:route=route.rsplit('/page/',1)[0]
        if route.startswith('/gallery/recent/'):route=route.replace('/gallery/','/latex/templates/',1)
        prefix=route.split('/tagged/')[0].split('/recent/')[0]
        kind={'/gallery':'','/articles':'article','/latex/examples':'example','/latex/templates':'template'}[prefix]
        q=request.args.get('q',request.args.get('query','')).strip()
        categories={r['slug']:r for r in query('select * from gallery_categories order by rowid')}
        if category and category not in categories:
            labels=query("select label from template_tags where slug=? limit 1",category)
            if not labels:labels=query('select label from related_tags where slug=? limit 1',category)
            if not labels:abort(404)
            categories[category]=dict(title=labels[0]['label'],summary='')
        header=query('select * from gallery_pages where route=?',route)
        if not header and not category:abort(404)
        title=header[0]['title'] if header else categories[category]['title']
        summary=header[0]['summary'] if header else categories[category]['summary']
        if q:title='Search results'
        sections={}
        if not q:
            for r in query(fields.replace('select t.*','select g.section,t.*')+' join gallery_sections g on g.path=t.path where g.route=? order by g.rowid',route):
                group=r.pop('section')
                if not recent or group=='Recent':sections.setdefault(group,[]).append(r)
        related=query('select slug,label from related_tags where category=? order by rowid',category)
        page_count=3 if not q and not category and prefix in ('/gallery','/latex/templates') else 1
        page_base=(prefix+'/recent' if not category else route)
        if not q and category and sections and related:
            current=sections['Recent']
            existing={row['path'] for row in current}
            more=query(fields+''' where t.kind=? and (t.category=? or exists
                (select 1 from template_tags s where s.path=t.path and s.slug=?))
                order by t.rowid''',kind,category,category)
            current.extend(r for r in more if r['path'] not in existing and not r['path'].endswith('/starter'))
            page_count=(len(current)+8)//9
            sections['Recent']=current[(page-1)*9:page*9]
        if page>page_count:abort(404)
        if not sections:
            matches=query(fields+""" where (t.kind=? or ?='') and (t.category=? or ? is null or exists (select 1 from template_tags s where s.path=t.path and s.slug=?))
                 and instr(lower(t.name||' '||t.category||' '||coalesce(d.description,'')),lower(?))
                 order by t.rowid""",kind,kind,category,category,category,q)
            if not matches and category and not q:
                matches=query(fields+''' where (t.kind=? or ?='') and
                         instr(lower(t.name||' '||coalesce(d.description,'')),lower(?))
                         order by t.rowid''',kind,kind,categories[category]['title'])
            sections['Search results' if q else 'Recent']=matches
        for items in sections.values():
            for item in items:
                if not item['cover']:item['thumbnail']=preview(item)
        return render_template('gallery.html',title=title,summary=summary,kind=kind,q=q,
            prefix=prefix,sections=sections,page=page,cats=categories,category=category,related=related,page_count=page_count,page_base=page_base)

    @app.get('/articles/<slug>')
    @app.get('/latex/examples/<slug>/<code>')
    @app.get('/latex/templates/<slug>/<code>')
    def template_detail(slug,code=None):
        rows=query(fields+' where t.path=?',request.path)
        if not rows:abort(404)
        item=rows[0]
        item['document']=get_conn().execute(
            'select filename,pages from template_documents where path=?',(request.path,)
        ).fetchone()
        if not item['cover']:
            item['thumbnail']=preview(item)
        return render_template('detail.html',item=item,tags=query('select * from template_tags where path=? order by rowid',request.path))

    @app.get('/latex/templates/<slug>/<code>.pdf')
    def public_document(slug,code):
        doc=get_conn().execute(
            'select filename from template_documents where path=?',
            (request.path.removesuffix('.pdf'),)
        ).fetchone()
        if not doc:
            abort(404)
        return send_from_directory(db.ROOT / 'static' / 'documents',doc['filename'],
                                   mimetype='application/pdf',as_attachment=False,
                                   download_name=slug+'.pdf')
