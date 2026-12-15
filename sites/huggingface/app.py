"""Hugging Face Hub, single-person offline workspace."""

import json
import os
import re
import threading
from urllib.parse import urlencode

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request
from markupsafe import Markup, escape

import db
from modules.icons import inline_symbols
from modules import wave2_a, wave2_b, wave2_c
from modules.surfaces import show, compose
from db import ROOT, USER

app = Flask(__name__)
app.url_map.strict_slashes = False
app.config["MAX_CONTENT_LENGTH"] = 2_000_000
if not db.SEED.exists():
    db.build_seed()
if not db.LIVE.exists():
    db.restore()
design = json.loads((ROOT / "design.json").read_text())
design["icons"].update(json.loads((ROOT/"ui_icons.json").read_text()))
config=json.loads((ROOT/"site_config.json").read_text())
baseline=config['baseline_clock'][:10]
gate = threading.RLock()
KINDS = {
    "models": "model",
    "datasets": "dataset",
    "spaces": "space",
    "papers": "paper",
    "organizations": "organization",
    "collections": "collection",
    "users": "user",
    "docs": "doc",
}
NEW = {
    "new": "model",
    "new-space": "space",
    "new-dataset": "dataset",
    "organizations/new": "organization",
    "collections/new": "collection",
    "papers/submit": "paper",
    "new-bucket": "bucket",
}
ORDERS = {
    "Trending": "i.rowid",
    "Relevance": "i.rowid",
    "Most likes": "votes desc,i.rowid",
    "Most downloads": "downloads desc,i.rowid",
    "Recently updated": "updated desc,i.rowid",
    "Name": "title collate nocase",
}
FACETS = [
    "pipeline_tag",
    "library",
    "format",
    "modality",
    "language",
    "license",
    "other",
    "inference_provider",
    "benchmark",
    "type",
    "task_categories",
]
Q = """SELECT i.*, i.likes+EXISTS(SELECT 1 FROM reactions WHERE item=i.path AND action='like') votes,
 EXISTS(SELECT 1 FROM reactions WHERE item=i.path AND action='like') liked,
 EXISTS(SELECT 1 FROM reactions WHERE item=i.path AND action='save') saved,
 EXISTS(SELECT 1 FROM reactions WHERE item=i.path AND action='follow') following
 FROM items i """


def sql(query, *args):
    return g.conn.execute(query, args)


def one(query, *args):
    return sql(query, *args).fetchone()


def many(query, *args):
    return sql(query, *args).fetchall()


def item(path):
    r = one(Q + "WHERE i.path=?", path)
    if not r or r["private"] and not g.me["signed_in"]:
        abort(404)
    return r


def event(verb, path=None, detail=""):
    sql("INSERT INTO events(actor,verb,item,detail) VALUES(?,?,?,?)", USER, verb, path, detail)


@app.before_request
def begin():
    if request.endpoint in ("static", "health"):
        return
    gate.acquire()
    g.locked = True
    if request.endpoint == "reset":
        return
    g.conn = db.connect()
    g.me = one("SELECT * FROM profile")
    g.prefs = dict(many("SELECT key,value FROM preferences"))
    if request.method == "POST" and not g.me["signed_in"] and request.endpoint != "session":
        abort(403)


@app.teardown_request
def finish(error):
    if "conn" in g:
        g.conn.close()
    if g.pop("locked", False):
        gate.release()


@app.after_request
def response_headers(res):
    if "conn" in g and res.status_code < 400:
        g.conn.commit()
    if res.mimetype=='text/html' and res.status_code==200 and not res.direct_passthrough:
        res.set_data(inline_symbols(res.get_data(as_text=True)))
    res.headers["Cache-Control"] = "no-store"
    res.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-src 'none'"
    )
    return res


@app.get("/_health")
def health():
    return jsonify(ok=True, site_id="huggingface")


@app.route("/_reset", methods=["POST", "GET"])
def reset():
    return jsonify(ok=True, site_id="huggingface", runtime_sha256=db.restore())


def change(**kwargs):
    values = {**request.args.to_dict(), **kwargs}
    return request.path + (
        "?" + urlencode({k: v for k, v in values.items() if v is not None and v != ""})
        if any(values.values())
        else ""
    )


def short(x):
    for n, u in [(1e9, "B"), (1e6, "M"), (1e3, "k")]:
        if x >= n:
            return ("%.3g" % (x / n)) + u
    return str(x)


@app.template_filter("readme_code")
def readme_code(body):
    """Provide keyboard and click copying for commands, paths and expressions."""
    def decorate(m):
        text=m[1]
        if not re.search(r"(?:^uv |^pip |^git |/|\s(?:&gt;|&lt;|[=<>])\s)",text):
            return m[0]
        return '<code title="Copy code" role="button" tabindex="0" data-command="copy">'+text+'</code>'
    return Markup(re.sub(r'<code>([^<]+)</code>', decorate, body or ''))


def card(r):
    s = r["card"].replace("__LIKES__", short(r["votes"]))
    if r['kind'] in ('model','dataset'):
        s=re.sub(r'(<h4[^>]*>)[^<]*(</h4>)',lambda m:m[1]+str(escape(r['title']))+m[2],s,count=1)
    if r["kind"] == "paper":
        if r["liked"]:
            s = s.replace('class="paper-vote"', 'class="paper-vote selected"')
        if not g.me["signed_in"]:
            s = s.replace('<button class="paper-vote"', '<button disabled class="paper-vote"')
        count = one("SELECT count(*) FROM comments WHERE item=?", r["path"])[0]
        if count:
            s = re.sub(
                r'(#community"[^>]*>.*?</svg>\s*)(\d+)',
                lambda m: m[1] + str(int(m[2]) + count),
                s,
                flags=re.DOTALL,
            )
    return Markup(s)


def members(path):
    return many(
        Q
        + "JOIN membership m ON i.path=m.item WHERE collection=? AND (i.private=0 OR ?) ORDER BY m.rowid",
        path,
        g.me["signed_in"],
    )


@app.context_processor
def context():
    return {
        "me": g.me,
        "prefs": g.prefs,
        "icons": design["icons"],
        "change": change,
        "short": short,
        "card": card,
        "members": members,
        "orders": ORDERS,
        "unread": one("select (select count(*) from events where seen=0)+(select count(*) from announcements where seen=0)")[0],
        "kinds": KINDS,
    }


@app.get("/")
def home():
    section = request.args.get("activityType", "all")
    section = {"update-model": "model", "update-dataset": "dataset"}.get(section, section)
    trend = request.args.get("trend", "all")
    events = (
        many(
            """SELECT e.*,i.title,i.kind FROM events e LEFT JOIN items i ON i.path=e.item
    WHERE (?='all' OR i.kind=? OR e.verb=?) ORDER BY e.id DESC LIMIT 15""",
            section,
            section,
            section,
        )
        if g.me["signed_in"]
        else []
    )
    feed = many(
        Q
        + """WHERE (private=0 OR ?) AND kind in ('model','dataset','paper','collection','space')
      AND (?='all' OR kind=?) ORDER BY CASE path WHEN '/datasets/harness-hub/UltraTerminal' THEN 1
      WHEN '/papers/2611.22790' THEN 2 WHEN '/papers/2612.18501' THEN 3 ELSE 4 END,i.rowid LIMIT 12""",
        g.me["signed_in"],
        section,
        section,
    )
    trending = []
    for key, limit in [("model", 4), ("dataset", 4), ("space", 5)]:
        if trend in [key, "all"]:
            trending += many(
                Q + "WHERE kind=? AND private=0 ORDER BY featured,i.rowid LIMIT ?",
                key,
                limit if trend == "all" else 14,
            )
    people = many(
        Q + "WHERE kind='user' ORDER BY i.rowid LIMIT 3 OFFSET ?", int(g.prefs.get("people", 0)) % 24
    )
    if g.me['signed_in'] and section in ('all','model','dataset') and trend=='all':
        url = '/' if section=='all' else '/?activityType=update-'+section+'&feedType=for-you'
        return show(url,people=people,events=events,section=section,personal=item('/datasets/demo-user/research-data'))
    return render_template(
        "home.html",
        events=events,
        feed=feed,
        section=section,
        trend=trend,
        trending=trending,
        people=people,
    )


def find(kind=None, q="", limit=200):
    a = request.args
    wh = ["(private=0 or ?)"]
    args = [g.me["signed_in"]]
    if kind:
        wh.append("kind=?")
        args.append(kind)
    for token in q.split()[:8]:
        wh.append("""(instr(lower(title||' '||path||' '||coalesce(description,'')||' '||coalesce(owner,'')),lower(?))>0 OR
        EXISTS (select 1 from facets where item=i.path and instr(lower(value),lower(?))>0))""")
        args.extend([token, token])
    for k in FACETS:
        alias = {"pipeline_tag": "task", "library": "lib"}.get(k, k)
        v = a.get(k, a.get(alias))
        if k == "pipeline_tag" and kind == "dataset" and v:
            k = "task_categories"
        if v:
            wh.append("exists(select 1 from facets where item=i.path and facet=? and value=?)")
            args.extend([k, v.split(":")[-1]])
    if a.get("base"):
        wh.append(
            "kind='model' and instr(lower(path),'gguf')=0 and instr(lower(path),'comfy')=0 and instr(lower(path),'uncensored')=0 and instr(lower(path),'mlx')=0"
        )
    if a.get("inference"):
        wh.append("exists(select 1 from facets where item=i.path and facet='inference_provider')")
    if a.get("max", type=float) is not None:
        wh.append("size<=?")
        args.append(10 ** min(15, max(0, a.get("max", type=float))))
    if a.get("billions", type=int) is not None:
        wh.append("size BETWEEN 1 AND ?")
        args.append(min(1000, max(0, a.get("billions", type=int))) * 10**9)
    if a.get("min", type=float) is not None:
        wh.append("size>=?")
        args.append(10 ** min(15, max(0, a.get("min", type=float))))
    if a.get("saved"):
        wh.append("saved=1")
    if a.get("liked"):
        wh.append("liked=1")
    if a.get("period") == "daily":
        wh.append("(card!='' or owner='demo-user')")
    if a.get("period") == "weekly":
        wh.append("updated>='2026-12-08'")
    aliases = {
        "downloads": "Most downloads",
        "likes": "Most likes",
        "modified": "Recently updated",
        "trending": "Trending",
        "name": "Name",
    }
    order = ORDERS.get(
        aliases.get(a.get("sort"), a.get("sort")),
        "case when i.owner='demo-user' then 0 else 1 end,i.rowid",
    )
    return many(Q + "WHERE " + " AND ".join(wh) + " ORDER BY " + order + " LIMIT ?", *args, limit)


@app.get("/search")
@app.get("/search/full-text")
def search():
    q = request.args.get("q", request.args.get("keyword", ""))
    kind = request.args.get("kind")
    if request.path=='/search' and not q and not kind:
        return redirect('/search/full-text')
    if request.path=='/search/full-text':
        types=('model','dataset','space')
        chosen=request.args.getlist('kind') if 'kind' in request.args or 'types' in request.args else list(types)
        chosen=[k for k in chosen if k in types]
        scope=request.args.get('scope','').strip().strip('/')
        results=[]
        if q.strip() and chosen:
            marks=','.join('?' for k in chosen)
            matches=many("""SELECT i.path,i.title,i.kind,f.name,f.content FROM files f JOIN items i ON f.item=i.path
                WHERE (i.private=0 OR ?) AND i.kind IN ("""+marks+""")
                AND (instr(lower(i.owner),lower(?)) OR instr(lower(i.path),lower(?)))
                AND instr(lower(f.content),lower(?)) ORDER BY i.rowid, f.name LIMIT 100""",g.me['signed_in'],*chosen,scope,scope,q)
            for row in matches:
                offset=max(0,row['content'].lower().find(q.lower())-75)
                results.append(dict(row,excerpt=row['content'][offset:offset+len(q)+155]))
        return render_template("fulltext.html",q=q,scope=scope,chosen=chosen,results=results,title="Full Text Search")
    results=find(kind,q)
    if q and not kind:
        paths={r['path'] for r in results}
        for r in many(Q+" WHERE i.path IN (select item from article_sections where instr(lower(content),lower(?)))",q):
            if r['path'] not in paths:results.append(r)
    return render_template("search.html",q=q,kind=kind,results=results,excerpts={})


@app.get("/api/suggest")
def suggest():
    return jsonify(
        [
            {"path": r["path"], "title": r["title"], "kind": r["kind"]}
            for r in find(q=request.args.get("q", ""), limit=8)
        ]
    )


@app.get("/models")
@app.get("/datasets")
@app.get("/spaces")
@app.get("/papers")
@app.get("/papers/date/<date>")
@app.get("/collections")
@app.get("/organizations")
@app.get("/users")
@app.get("/docs")
def directory(date=None):
    name = request.path.split("/")[1]
    kind = KINDS[name]
    if name in ('docs','collections','users','organizations') and not any(request.args.get(k) for k in ('q','type','search','sort')):
        return show(owned=many(Q+"where owner=? and kind=? and (private=0 or ?)",USER,kind,g.me['signed_in']))
    q = request.args.get("search", request.args.get("q", ""))
    results = find(kind, q)
    if name == "papers" and not date and not q and "period" not in request.args:
        results = [r for r in results if r["card"] or r["owner"] == USER]
    if date == baseline:
        results = [r for r in results if r["card"]]
    elif date:
        results = [r for r in results if r["updated"].startswith(date)]
    facets = {}
    for r in many(
        "select facet,value,count(*) n from facets join items on path=item where kind=? group by facet,value order by n desc,value",
        kind,
    ):
        facets.setdefault(r["facet"], []).append(r["value"])
    groups = {}
    for key, v, label, icon in design["filters"].get(name, []):
        groups.setdefault(key, []).append((v, label.replace("google-tensorflow ", ""), icon))
    for key, values in facets.items():
        for v in values:
            if not any(x[0] == v for x in groups.get(key, [])):
                groups.setdefault(key, []).append((v, v.replace("-", " ").title(), ""))
    template = {
        "models": "repos.html",
        "datasets": "repos.html",
        "spaces": "spaces.html",
        "papers": "papers.html",
        "docs": "docs.html",
        "collections": "collections.html",
    }.get(name, "people.html")
    running = []
    if kind == "space":
        order = {path: i for i, path in enumerate(design["space_order"])}
        running = sorted(
            (x for x in results if x["owner"] == USER or x["path"] in order),
            key=lambda r: order.get(r["path"], -1),
        )
    total=len(results)
    page=max(1, request.args.get('p',1,type=int))
    if kind in ('model','dataset'):
        results=results[(page-1)*30:page*30]
    return render_template(
        template, total=total,page=page,
        taxonomy=many("SELECT * FROM model_tasks ORDER BY rowid") if kind=="model" else [],
        running=running,
        name=name,
        kind=kind,
        q=q,
        results=results,
        groups=groups,
        facets=facets,
        date=date,
        filtered=bool(set(request.args) - {"tab", "sort", "expand"}),
        title=name.title(),
    )


@app.post("/session/<action>")
def session(action):
    if action == "login" and g.prefs.get("removed"):
        return redirect("/")
    if action not in ("login", "logout"):
        abort(404)
    if g.me["signed_in"] == int(action == "login"):
        abort(409)
    sql("update profile set signed_in=?", int(action == "login"))
    return redirect("/")


@app.post("/action/<action>")
def react(action):
    if action not in ("like", "save", "follow", "watch"):
        abort(404)
    r = item(request.form["path"])
    path = r["path"]
    removed = sql(
        "delete from reactions where actor=? and item=? and action=?", USER, path, action
    ).rowcount
    if not removed:
        sql("insert into reactions values(?,?,?)", USER, path, action)
    verb = {
        "like": "upvoted" if r["kind"] == "paper" else "liked",
        "save": "bookmarked",
        "follow": "followed",
        "access": "requested access to",
        "watch": "started watching",
    }[action]
    event("removed " + action + " from" if removed else verb, path)
    return jsonify(active=not removed, count=item(path)["votes"])


@app.post("/preferences/<key>")
def preference(key):
    if key == "theme":
        sql("update profile set theme=case when theme='dark' then 'light' else 'dark' end")
    elif key == "digest":
        sql("update profile set digest=1-digest")
    elif key in ["news", "suggestions", "people", "welcome"]:
        v = str(int(g.prefs.get(key, 0)) + 3) if key == "people" else str(1 - int(g.prefs.get(key, 0)))
        sql("insert or replace into preferences values(?,?,?)", USER, key, v)
    else:
        abort(404)
    return jsonify(ok=True)


@app.route("/settings", methods=["GET", "POST"])
@app.route("/settings/<page>", methods=["GET", "POST"])
def settings(page="profile"):
    if not g.me["signed_in"]:
        return redirect("/")
    if page not in ("profile", "account", "billing", "hardware", "jobs", "notifications"):
        abort(404)
    if request.method == "POST":
        if page == "profile":
            sql(
                "update profile set name=?,bio=?,location=?",
                request.form["name"].strip() or USER,
                request.form.get("bio", ""),
                request.form.get("location", ""),
            )
            for key in ('github','twitter','linkedin','bluesky','homepage'):
                if key in request.form:
                    sql("INSERT OR REPLACE INTO preferences VALUES(?,?,?)",USER,key,request.form[key].strip())
        elif page == "account":
            action = request.form.get("action")
            if action == "username":
                value = request.form.get("username", "").strip()
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", value):
                    return show("/settings/account", error="Invalid username")
                if value != USER and one("SELECT 1 FROM items WHERE path=? COLLATE NOCASE", "/" + value):
                    return show("/settings/account", error="Username already taken")
            elif action in ("publishing", "kernels"):
                value = "0" if g.prefs.get(action) == "1" else "1"
            elif action == "alias":
                value = request.form.get("alias", "").strip()
                if value and not re.fullmatch(r"[A-Za-z0-9._+-]{1,64}", value):
                    return show("/settings/account", error="Invalid alias")
            elif action == "delete":
                # This account exists only in the resettable local workspace.
                sql("update profile set signed_in=0,name='',bio='',location=''")
                sql("delete from preferences where actor=?",USER)
                sql("insert into preferences values(?,?,?)",USER,"removed","1")
                return redirect("/")
            else:
                abort(400)
            sql("INSERT OR REPLACE INTO preferences VALUES(?,?,?)", USER, action, value)
        elif page == "billing":
            amount=request.form.get('credits',type=int)
            if amount not in (5,10,25,50,100):abort(400)
            sql("insert into requests(category,actor,detail) values('credits',?,?)",USER,str(amount))
            return redirect('/settings/billing')
        elif page == "hardware":
            if request.form.get("hardware"):
                sql("update profile set hardware=?", request.form["hardware"])
        elif page == "notifications":
            sql("update profile set digest=?", int("digest" in request.form))
        else:
            abort(405)
        event("updated " + page)
        return redirect(request.path + "?saved=1")
    if page!='notifications':
        return show('/settings/'+page, runs=many("select * from runs order by id desc"))
    return render_template("settings.html", page=page, runs=many("select * from runs order by id desc"))


@app.route("/notifications", methods=["GET", "POST"])
def notifications():
    if not g.me["signed_in"]:
        return redirect("/")
    if request.method == "POST":
        mark=int(request.form.get('mark','read')!='unread')
        if request.form.get('bulk') or request.form.get('mark'):
            for path in request.form.getlist('paper'):
                sql("UPDATE announcements SET seen=? WHERE item=?",mark,path)
            for event_id in request.form.getlist('event'):
                sql("UPDATE events SET seen=? WHERE id=?",mark,event_id)
        else:
            sql("UPDATE events SET seen=1 WHERE seen=0")
            sql("UPDATE announcements SET seen=1 WHERE seen=0")
        return redirect(request.full_path.rstrip('?'))
    mode=request.args.get('filter','all')
    group=request.args.get('group','all')
    paper=request.args.get('paper','')
    events=many("""SELECT e.*,i.title FROM events e LEFT JOIN items i ON e.item=i.path
                   WHERE (?='' OR e.item=?) ORDER BY e.id DESC""",paper,paper)
    papers=many("""SELECT i.path, i.title, a.seen, a.posted FROM announcements a JOIN items i
                   ON i.path=a.item ORDER BY a.rowid""")
    history=[r for r in papers if (not paper or r['path']==paper) and group=='all']
    if group=='participating':
        events=[r for r in events if r['verb'] in ('commented on','opened a discussion on')]
    elif group=='mentions':
        events=[r for r in events if '@'+USER in (r['detail'] or '')]
    if mode=='unread':
        history=[r for r in history if not r['seen']]
        events=[r for r in events if not r['seen']]
    return render_template("notifications.html",mode=mode,group=group,papers=papers,history=history,events=events,title='Notifications')


@app.get("/storage")
@app.get("/storage/<int:bid>")
def storage(bid=None):
    if not g.me["signed_in"]:
        return redirect("/")
    if not bid and not one('select 1 from buckets'):
        return show('/storage')
    return render_template(
        "storage.html",
        buckets=many("select * from buckets"),
        bid=bid,
        files=many("select * from copies where bucket=?", bid),
    )


@app.route("/new", methods=["GET", "POST"])
@app.route("/new-dataset", methods=["GET", "POST"])
@app.route("/new-space", methods=["GET", "POST"])
def create_repo():
    return create() or show(error=g.error)


@app.route("/new-bucket", methods=["GET", "POST"])
def create_bucket():
    return create() or show(error=g.error)


@app.route("/organizations/new", methods=["GET", "POST"])
@app.route("/papers/submit", methods=["GET", "POST"])
@app.route("/collections/new", methods=["GET", "POST"])
@app.route("/collections/demo-user/new", methods=["GET", "POST"])
def create_community():
    result=create()
    if result:return result
    if g.kind=='organization':return show(error=g.error)
    return render_template("community_new.html", kind=g.kind, error=g.error)


def create():
    if not g.me["signed_in"]:
        return redirect("/")
    kind = NEW[request.path.strip("/").replace("demo-user/", "")]
    error = ""
    if request.method == "POST":
        f = request.form
        title = f["name"].strip()
        slug = re.sub(r"\s+", "-", title)
        desc = f.get("description", "").strip()
        path = (
            {"model": "/", "organization": "/", "bucket": "/storage/"}.get(kind, "/" + kind + "s/")
            + ("" if kind in ("organization", "paper") else USER + "/")
            + slug
        )
        if (
            (kind == "collection" and slug == "new")
            or not re.fullmatch(r"[\w][\w.-]{0,95}", slug)
            or ".." in slug
            or "--" in slug
        ):
            error = "Use letters, numbers, hyphens or underscores for the name."
        elif kind == "paper" and not re.fullmatch(r"\d{4}\.\d{4,5}", slug):
            error = "Enter an arXiv identifier such as 2612.18501."
        elif (
            one("select 1 from items where lower(path)=lower(?)", path)
            or (
                kind == "organization"
                and (
                    slug in KINDS
                    or slug == USER
                    or any(rule.rule == path for rule in app.url_map.iter_rules())
                )
            )
            or (kind == "bucket" and one("select 1 from buckets where name=?", slug))
        ):
            error = "This name is already in use."
        elif kind == "bucket":
            key = sql("insert into buckets(name,actor) values(?,?)", slug, USER).lastrowid
            event("created bucket " + slug)
            return redirect("/storage/" + str(key))
        else:
            sql(
                """insert into items(path,kind,title,owner,description,updated,private) values(?,?,?,?,?,CURRENT_TIMESTAMP,?)""",
                path,
                kind,
                USER + "/" + slug if kind in ["model", "dataset"] else title,
                USER,
                desc,
                int(f.get("visibility") == "private"),
            )
            for k in ["license", "library", "pipeline_tag", "language"]:
                if f.get(k):
                    sql(
                        "insert into facets values(?,?,?)",
                        path,
                        "task_categories" if kind == "dataset" and k == "pipeline_tag" else k,
                        f[k],
                    )
            if kind in ("model", "dataset", "space"):
                db.populate_files(
                    g.conn,
                    path,
                    kind,
                    title,
                    desc,
                    {
                        "id": USER + "/" + slug,
                        **{k: f[k] for k in ["license", "library", "pipeline_tag"] if f.get(k)},
                    },
                )
            if kind == "organization":
                sql("insert into facets values(?,?,?)", path, "type", "Community")
            event("created a " + kind, path)
            return redirect(path)
    g.kind, g.error = kind, error


@app.post("/post")
def post():
    body = request.form["body"].strip()
    if not body:
        abort(400)
    event("posted", None, body)
    return redirect("/")


@app.post("/discussion")
def discussion():
    path = item(request.form["path"])["path"]
    title = request.form["title"].strip()
    if not title:
        abort(400)
    key=one("""select 1+max(n) from (select coalesce(max(id),0) n from discussions union all
       select coalesce(max(cast(substr(path,instr(path,'/discussions/')+13) as integer)),0) from items where kind='thread_entry')""")[0]
    sql("insert into discussions(id,item,title,actor,is_pull) values(?,?,?,?,?)",key,path,title,USER,
        int(request.form.get("type")=="pull"))
    if request.form.get("body", "").strip():
        sql(
            "insert into comments(item,thread,actor,body) values(?,?,?,?)",
            path,
            key,
            USER,
            request.form["body"],
        )
    event("opened a discussion on", path, title)
    return redirect(path + "/discussions/" + str(key))


@app.post("/comment")
def comment():
    r = item(request.form["path"])
    path = r["path"]
    thread = request.form.get("thread", type=int)
    if r["kind"] == "paper":
        thread = None
    if r["kind"] != "paper" and not one(
        "select 1 from discussions where id=? and item=? and closed=0", thread, path
    ):
        abort(400)
    body = request.form["body"].strip()
    if not body:
        abort(400)
    sql("insert into comments(item,thread,actor,body) values(?,?,?,?)", path, thread, USER, body)
    event("commented on", path, body)
    return redirect(path + ("/discussions/" + str(thread) if thread else "#community"))


@app.post("/close/<int:key>")
def close(key):
    thread = one("select * from discussions where id=? and actor=?", key, USER)
    if not thread:
        abort(404)
    sql("update discussions set closed=1-closed where id=?", key)
    event("reopened a discussion on" if thread["closed"] else "closed a discussion on", thread["item"])
    return redirect(thread["item"] + "/discussions/" + str(key))


@app.post("/add")
def add():
    path = item(request.form["path"])["path"]
    coll = item(request.form["collection"])
    if coll["owner"] != USER or coll["kind"] != "collection" or path == coll["path"]:
        abort(400)
    if not sql("delete from membership where collection=? and item=?", coll["path"], path).rowcount:
        sql("insert into membership values(?,?)", coll["path"], path)
        event("added to " + coll["title"], path)
    else:
        event("removed from " + coll["title"], path)
    return redirect(coll["path"])


@app.post("/copy")
def copy_files():
    path = item(request.form["path"])["path"]
    bid = request.form.get("bucket", type=int)
    if not one("select 1 from buckets where id=?", bid):
        abort(400)
    sql("insert or replace into copies select ?,item,name,content from files where item=?", bid, path)
    event("copied files from", path)
    return redirect("/storage/" + str(bid))


@app.post("/file")
def write_file():
    f = request.form
    r = item(f["path"])
    if r["owner"] != USER or r["kind"] not in ["dataset", "model", "space"]:
        abort(403)
    name = f["name"].strip()
    body = f["content"]
    if (
        not re.fullmatch(r"[\w./ -]{1,160}", name)
        or ".." in name
        or name.startswith("/")
        or name.endswith("/")
    ):
        abort(400)
    if one(
        "select 1 from files where item=? and (instr(name,?||'/')=1 or instr(?,name||'/')=1)",
        r["path"],
        name,
        name,
    ):
        abort(409)
    if r["kind"] == "dataset" and name.endswith(".jsonl"):
        try:
            records = [json.loads(line) for line in body.splitlines() if line.strip()]
            if not all(isinstance(x, dict) and x for x in records):
                abort(400)
        except ValueError:
            abort(400)
        sql("delete from samples where item=?", r["path"])
        for i, row in enumerate(records):
            sql("insert into samples values(?,?,?)", r["path"], i, json.dumps(row))
        sql("update items set size=? where path=?", len(records), r["path"])
    sql(
        "insert into revisions(item,name,content,author) select item,name,content,? from files where item=? and name=?",
        USER,
        r["path"],
        name,
    )
    sql(
        "insert into files values(?,?,?) on conflict(item,name) do update set content=excluded.content",
        r["path"],
        name,
        body,
    )
    sql("update items set updated=CURRENT_TIMESTAMP where path=?", r["path"])
    if name == "README.md":
        sql("update items set description=? where path=?", body, r["path"])
    event("updated " + name + " in", r["path"])
    return redirect(r["path"] + "/tree/main")


@app.post("/run")
def run():
    r = item(request.form["path"])
    prompt = request.form["prompt"].strip()
    if not prompt or r["kind"] not in ("model", "space"):
        abort(400)
    words = set(re.findall(r"\w{3,}", prompt.lower()))
    if r["kind"] == "model":
        doc = one("select content from files where item=? and name='README.md'", r["path"])[0]
        parts = [t for t in re.split(r"\n+|(?<=\.) ", doc) if len(t) > 10]
        ranked = sorted(
            parts, key=lambda t: len(words.intersection(re.findall(r"\w+", t.lower()))), reverse=True
        )
        result = "\n".join(ranked[:3])[:900] or r["title"]
    elif "leaderboard" in r["path"].lower():
        result = (
            "\n".join(
                f"{x['title']}  ·  {x['votes']} likes  ·  {x['downloads']} downloads"
                for x in many(
                    Q
                    + "where kind='model' and instr(lower(title),lower(?)) order by votes desc limit 15",
                    prompt if prompt != "*" else "",
                )
            )
            or "No matching models."
        )
    elif "svg" in r["path"].lower() or "image" in r["path"].lower() or "ideogram" in r["path"].lower():
        from hashlib import sha256

        colors = sha256(prompt.encode()).hexdigest()
        result = f'<svg viewBox="0 0 600 260"><rect width="600" height="260" fill="#{colors[:6]}"/><circle cx="{int(colors[8:10], 16) + 150}" cy="100" r="124" fill="#{colors[10:16]}"/><text x="300" y="150" text-anchor="middle" fill="white" font-size="25">{escape(prompt[:38])}</text></svg>'
    else:
        from collections import Counter

        tokens = re.findall(r"\w+", prompt.lower())
        result = (
            f"{len(tokens)} words · {len(prompt)} characters · {len(set(tokens))} unique words\n"
            + "\n".join(f"{word}   {count}" for word, count in Counter(tokens).most_common(10))
        )
    sql("insert into runs(item,actor,prompt,result) values(?,?,?,?)", r["path"], USER, prompt, result)
    event("ran", r["path"], prompt[:120])
    return redirect(r["path"] + "#preview")


@app.get("/welcome")
def welcome():
    return show()


@app.get("/changelog")
def changelog():
    return render_template(
        "changelog.html",
        updates=many(Q + "where kind='model' and updated!='' order by updated desc limit 6"),
    )


@app.get("/discuss/community")
def forum():
    return render_template(
        "forum.html",
        threads=many(
            "select d.* from discussions d join items i on d.item=i.path where private=0 or ? order by id desc",
            g.me["signed_in"],
        ),
        topics=many(Q + "where body!='' and kind in ('model','dataset')"),
    )


@app.get("/demo-user")
def profile():
    return author(
        {
            "path": "/" + USER,
            "owner": USER,
            "title": g.me["name"],
            "description": g.me["bio"],
            "image": "",
            "kind": "user",
        }
    )


def author(r):
    handle = r["path"][1:]
    tab = request.args.get("tab", "overview")
    content = many(
        Q + "where owner=? and path!=? and (private=0 or ?) order by i.rowid desc",
        handle,
        r["path"],
        g.me["signed_in"],
    )
    if tab in ("liked", "saved", "following") and handle == USER and g.me["signed_in"]:
        content = many(Q + "where " + tab + "=1")
    elif tab != "overview":
        content = [x for x in content if x["kind"] == tab]
    return render_template("profile.html", r=r, content=content, tab=tab,
        activity=many("SELECT e.*,i.title FROM events e LEFT JOIN items i ON e.item=i.path ORDER BY e.id DESC LIMIT 5") if handle==USER and g.me['signed_in'] else [],
        papers=many(Q+"where path='/papers/2611.22790'") if handle==USER and tab=='overview' else [])


@app.get("/<path:slug>")
def detail(slug):
    match = re.fullmatch(
        r"(.+?)/(tree/main|blob/main|resolve/main|discussions|viewer|edit/main)(?:/(.*))?",
        slug.rstrip("/"),
    )
    if match and one("select 1 from items where path=?", "/" + slug.rstrip("/")):
        match = None
    path, section, sub = match.groups() if match else (slug.rstrip("/"), "", "")
    if section in ('tree/main','blob/main') and sub:
        dest='/'+slug.rstrip('/')
        entry=one('select * from repo_index where destination=?',dest)
        if entry and not one('select 1 from files where item=? and name=?',entry['item'],sub):
            return render_template('repository_file.html',entry=entry,r=item(entry['item']),folder=section=='tree/main')
    r = item("/" + path)
    path = r["path"]
    kind = r["kind"]
    provider=request.args.get("inference_provider","")
    if provider and not section and kind in ("model","model_ref"):
        from modules.surfaces import record_markup
        offer=one("""SELECT fields,markup FROM panel_rows p JOIN row_templates t ON p.layout=t.key
            WHERE screen='inference_models' AND entity=? AND instr(fields,?)>0 LIMIT 1""",path,"inference_provider="+provider+'"')
        if offer:
            return render_template("provider.html",r=r,provider=provider,offer=Markup(record_markup(offer)))
    if section and kind not in ("model", "space", "dataset"):
        abort(404)
    if path=='/papers/2611.22790':
        return show(path,r=r)
    if kind not in ('user','author','organization','doc','guide','collection','paper','model','space','dataset'):
        heading=path.split('/')[1]
        parent='/'+heading if heading in ('blog','tasks','learn','posts','docs','hardware','discuss','kernels','datasets','spaces','collections','papers','endpoints') else '/models'
        if kind=='post':parent='/posts'
        if kind=='thread_entry':
            parent=path.rsplit('/',1)[0]
            heading='Community'
        related=many(Q+"where path!=? and private=0 and owner=? and kind in ('model','dataset','space','paper','article','post') limit 6",path,r['owner'])
        return render_template('entry.html',r=r,
            sections=many("select element,content from article_sections where item=? order by position",path),heading=parent[1:].title(),parent=parent,related=related,comments=many('select * from comments where item=?',path))
    if kind in ("user", "author", "organization"):
        return author(r)
    if kind in ("doc", "guide"):
        return render_template(
            "guide.html", r=r, related=find(q=r["title"].split()[0], limit=10), docs=find("doc")
        )
    if kind == "collection":
        return render_template(
            "collection.html",
            r=r,
            content=members(path),
            choices=find(q=request.args.get("q", ""), limit=20),
        )
    if section == "viewer" and kind != "dataset":
        abort(404)
    if section == "edit/main" and (r["owner"] != USER or not g.me["signed_in"]):
        abort(403)
    if kind == "paper":
        return render_template(
            "paper.html", r=r, comments=many("select * from comments where item=?", path)
        )
    sub = sub or ""
    entries = {}
    content = None
    if section == "tree/main":
        prefix = sub + "/" if sub else ""
        for f in many("select name,length(content) size from files where item=? order by name", path):
            if not f["name"].startswith(prefix):
                continue
            name = f["name"][len(prefix) :]
            entries[name.split("/")[0]] = None if "/" in name else f["size"]
        if not entries:
            abort(404)
    if section in ("blob/main", "resolve/main", "edit/main"):
        f = one("select content from files where item=? and name=?", path, sub)
        if "revision" in request.args:
            f = one(
                "select content from revisions where item=? and name=? and id=?",
                path,
                sub,
                request.args["revision"],
            )
        if not f and section != "edit/main":
            abort(404)
        content = f[0] if f else ""
        if section == "resolve/main":
            return Response(
                content, mimetype="text/plain", headers={"Content-Disposition": "attachment"}
            )
    threads = many(
        "select d.*,(select count(*) from comments where thread=d.id) replies from discussions d where item=? order by id desc",
        path,
    )
    thread = next((t for t in threads if str(t["id"]) == sub), None)
    if section == "discussions" and sub and sub != "new" and not thread:
        abort(404)
    comments = many("select * from comments where thread=? order by id", thread["id"]) if thread else []
    tags = {}
    for tag in many("select facet,value from facets where item=? order by rowid", path):
        tags.setdefault(tag["facet"], []).append(tag["value"])
    samples = [
        json.loads(x[0]) for x in many("select cells from samples where item=? order by position", path)
    ]
    linked = many(
        Q + "join membership m on i.path=m.collection where m.item=? and (i.private=0 or ?)",
        path,
        g.me["signed_in"],
    )
    siblings = many(
        Q + "where owner=? and kind=? and path!=? and (private=0 or ?) limit 4",
        r["owner"],
        kind,
        path,
        g.me["signed_in"],
    )
    layout=None
    if kind in ('model','dataset') and one("SELECT 1 FROM screens where route=?",path):
        following=one("select 1 from reactions where action='follow' and item=?",'/'+r['owner'])
        header=compose(path, LIKE='♥ Liked' if r['liked'] else 'Like', VOTES=short(r['votes']),
                       FOLLOW='Following' if following else 'Follow')[0]
        if one("select 1 from requests where category='access' and detail=?",path):
            header=Markup(re.sub(r'<form[^>]*action="/request-access".*?</form>','<p>Access requested</p>',str(header),flags=re.S))
        if section:
            active = path + '/' + (section if section in ('viewer','discussions') else 'tree/main')
            top = str(header).split('</header>', 1)[0].replace('tab-alternate active', 'tab-alternate')
            top = top.replace('class="tab-alternate" href="'+active+'"','class="tab-alternate active" href="'+active+'"')
            layout = [Markup(top.replace("%%BOOKMARK%%","")+'</header></div></main>')]
        else:
            layout=header.split('%%README%%')
    board = []
    if section=='discussions' and not sub:
        board = [dict(t, path=path+'/discussions/'+str(t['id']), author=t['actor'],
                      age=t['created'], avatar='') for t in threads]
        board += [dict(x) for x in many('''SELECT i.title,i.path,s.author,s.age,s.avatar,s.is_pull,s.closed,
                   s.replies+(SELECT count(*) FROM comments WHERE item=i.path) replies
                   FROM items i JOIN subject_details s ON s.path=i.path
                   WHERE i.owner=? AND substr(i.path,1,?)=? ORDER BY s.rowid''',
                   r['owner'],len(path)+13,path+'/discussions/')]
        if request.args.get('order')=='replies':
            board.sort(key=lambda x:x['replies'],reverse=True)
        elif request.args.get('order')=='oldest':
            board.reverse()
    return render_template(
        "detail.html", layout=layout,
        remote_index=many("select ri.*,a.* from repo_index ri join file_annotations a using(destination) where item=? order by ri.rowid",path) if section=='tree/main' and not sub else [],
        latest=one("select * from repo_activity where item=?",path) if section=='tree/main' else None,
        board=board,watching=bool(one("select 1 from reactions where actor=? and item=? and action='watch'",USER,path)),
        standalone_repo=kind=='space' and not section,
        r=r,
        linked=linked,
        siblings=siblings,
        owner=one(Q + "where path=?", "/" + r["owner"]),
        section=section,
        sub=sub,
        entries=entries,
        inventory=many("SELECT name,length(cast(content as blob)) bytes FROM files WHERE item=? ORDER BY name",path)
            if kind=="dataset" and not section and r["owner"]==USER else [],
        content=content,
        revisions=many(
            "select id,author,created from revisions where item=? and name=? order by id desc", path, sub
        ),
        tags=tags,
        samples=samples,
        threads=threads,
        thread=thread,
        comments=comments,
        runs=many("select * from runs where item=? order by id desc limit 10", path)
        if g.me["signed_in"]
        else [],
        buckets=many("select * from buckets"),
        collections=many(
            "select *,exists(select 1 from membership where collection=path and item=?) included from items where kind='collection' and owner=?",
            path,
            USER,
        ),
    )


for module in (wave2_a,wave2_b,wave2_c):
    module.install(app,lambda:g.conn)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5211")))
