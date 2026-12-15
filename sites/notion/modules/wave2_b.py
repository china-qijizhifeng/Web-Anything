import json
from flask import abort, jsonify, render_template, request
from .wave2_a import surface

def install(app, get_conn):
    def members(name):
        return get_conn().execute("""SELECT l.* FROM academy_lessons AS l JOIN academy_sections AS s
            ON s.lesson=l.slug WHERE section=? ORDER BY position""", (name,)).fetchall()

    @app.get('/academy')
    def academy():
        return render_template('academy.html', title='Notion Academy', courses=members('badges'),
                               lessons=members('featured'),
                               resources=get_conn().execute('SELECT * FROM academy_resources ORDER BY rowid'))

    @app.get('/academy/<path:slug>')
    def academy_view(slug):
        c = get_conn()
        page = c.execute('SELECT * FROM academy_pages WHERE slug=?',(slug,)).fetchone()
        activity = {x[0] for x in c.execute('SELECT action FROM academy_activity WHERE slug=?',(slug,))}
        if page:
            lessons = members(slug)
            groups = []
            if page['mode']=='catalog':
                levels = ('Beginner','Intermediate','Advanced')
                languages = ('English','Français','Deutsch','日本語','한국어','Português','Español')
                filters = [('Language',languages)]
                if slug=='page/all-learning':
                    filters.extend([('Learning level',levels),('Ways to learn',('Lesson','Badged Path','Certification'))])
                else:
                    filters.append(('Type of Credential',('Badged Path','Certification')))
                tags = [json.loads(x['tags']) for x in lessons]
                for name, options in filters:
                    groups.append((name,[(o,sum(o in t for t in tags)) for o in options]))
            return render_template('academy_catalog.html', title=page['title'], page=page, lessons=lessons,
                                   activity=activity, groups=groups, paragraphs=json.loads(page['body']))
        lesson=c.execute('SELECT * FROM academy_lessons WHERE slug=?',(slug,)).fetchone()
        if not lesson:
            abort(404)
        parent=c.execute("""SELECT p.title,p.slug FROM academy_pages AS p JOIN academy_sections AS s
            ON s.section=p.slug WHERE lesson=? ORDER BY p.mode='catalog',position LIMIT 1""",(slug,)).fetchone()
        related = []
        if parent:
            tags = set(json.loads(lesson['tags']))
            for peer in members(parent['slug']):
                if peer['slug']==slug:
                    continue
                if parent['slug']=='page/all-learning' and not tags.intersection(json.loads(peer['tags'])):
                    continue
                related.append(peer)
                if len(related)==3:
                    break
        return render_template('academy_lesson.html',title=lesson['title'],lesson=lesson,related=related,
                               parent=parent,activity=activity)

    @app.post('/api/academy/activity')
    def academy_activity():
        data=request.get_json(silent=True)
        if not isinstance(data,dict) or not isinstance(data.get('slug'),str):
            abort(400)
        slug,action=data['slug'],data.get('action')
        if action not in ('saved','complete','purchase') or type(data.get('active')) is not bool:
            abort(400)
        c=get_conn()
        lesson=c.execute('SELECT price FROM academy_lessons WHERE slug=?',(slug,)).fetchone()
        if not lesson or (action=='purchase' and not lesson['price']):
            abort(400)
        with c:
            if data['active']:
                c.execute('INSERT OR IGNORE INTO academy_activity VALUES(?,?,?)',
                          (slug,action,app.config['BASELINE_CLOCK']))
            else:
                c.execute('DELETE FROM academy_activity WHERE slug=? AND action=?',(slug,action))
        return jsonify(ok=True,active=data['active'])

    @app.get('/developers/guides/notion-api/quick-start')
    def developers():
        return surface(get_conn(), request.path)
