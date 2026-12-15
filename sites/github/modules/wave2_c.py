from flask import request,redirect,abort,render_template

def install(app,get_conn):
    @app.route('/copilot',methods=['GET','POST'])
    @app.route('/copilot/<area>',methods=['GET','POST'])
    def agents(area=''):
        from app import value,field,REPOS
        from urllib.parse import urlencode
        if area not in ('','spaces','automations','customize'):
            abort(404)
        conn=get_conn()
        if request.method=='POST':
            if value('id'):
                item=field('id')
                if value('action')=='delete':
                    conn.execute("DELETE FROM agent_items WHERE id=? AND kind=?",(item,area))
                else:
                    conn.execute("UPDATE agent_items SET starred=1-starred WHERE id=? AND kind=?",(item,area))
                return redirect(request.path)
            repo=conn.execute("SELECT id FROM repos WHERE owner||'/'||name=?",(value('repo'),)).fetchone()
            title=field('q') if not area else field('name')
            item=conn.execute("INSERT INTO agent_items(kind,name,repo,body,shared) VALUES(?,?,?,?,?)",
                (area,title,repo[0] if repo else None,value('body'),int(bool(value('shared'))))).lastrowid
            return redirect(request.path+'?'+urlencode({'item':item}))
        if value('mode') in ('Code','Issues'):
            return redirect('/search?'+urlencode(dict(type=value('mode'),q=value('q'))))
        tab=value('tab')
        rows=conn.execute("""SELECT a.*,r.owner||'/'||r.name slug FROM agent_items a LEFT JOIN repos r ON a.repo=r.id
        WHERE kind=? ORDER BY a.id DESC""",(area,)).fetchall()
        current=next((x for x in rows if str(x['id'])==value('item')),None)
        query=current['name'] if current and not area else value('q')
        scope=current['slug'] if current else value('repo')
        matches=conn.execute(REPOS+"WHERE (r.name LIKE ? OR description LIKE ? OR (r.owner||'/'||r.name)=?)",('%'+query+'%','%'+query+'%',scope or '')).fetchall() if query else []
        return render_template('copilot.html',title='Agents' if area else '',area=area,selected=tab,current=current,query=query,
            matches=matches,entries=rows,sessions=conn.execute("SELECT * FROM agent_items WHERE kind='' ORDER BY id DESC").fetchall())
