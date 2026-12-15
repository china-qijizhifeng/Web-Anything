import io
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
import zipfile

from flask import Flask, abort, g, redirect, render_template, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import db
import typeset
from modules import editorial

app = Flask(__name__, root_path=str(db.ROOT))
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
db.init()
editorial.install(app, lambda: g.c)
CLOCK=json.loads((db.ROOT/"site_config.json").read_text())["baseline_clock"]
START=time.monotonic()
views = {
    "all": "All projects",
    "owned": "Your projects",
    "shared": "Shared with you",
    "archived": "Archive",
    "trashed": "Trash",
    "library": "Library",
}
docs = {k: v[0][1] for k, v in db.public["pages"].items() if k.startswith("/docs/")}


def rows(sql, *args):
    return [dict(r) for r in g.c.execute(sql, args)]


def one(sql, *args):
    r = g.c.execute(sql, args).fetchone()
    if r is None:
        abort(404, "Item not found")
    return dict(r)


def change(sql, *args):
    x = g.c.execute(sql, args)
    if x.rowcount == 0:
        abort(404, "Item not found")
    return x.lastrowid


def now():
    return CLOCK + int(time.monotonic()-START)


def data(key, default=""):
    val = g.data.get(key, default)
    if not isinstance(val, str) or any(0xD800 <= ord(ch) <= 0xDFFF for ch in val):
        abort(400)
    return val


def required(k):
    val = data(k).strip()
    if not val or len(val) > 320 or "\x00" in val:
        abort(400, "Enter a valid " + k)
    return val


def email():
    v = required("email")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
        abort(400, "Enter a valid email address")
    return v


def choice(k, values):
    v = data(k)
    if v not in values:
        abort(400)
    return v


@app.before_request
def open_db():
    if request.endpoint in ("static", "health", "reset"):
        return
    db.lock.acquire()
    g.locked = True
    g.c = sqlite3.connect(db.DB)
    g.c.row_factory = sqlite3.Row
    g.c.execute("pragma foreign_keys=on")
    g.user = one(
        "select first_name as first,last_name as last,affiliation,theme,consent,promo,ai,logged_in from account"
    )
    g.user["name"] = g.user["first"] + " " + g.user["last"]
    g.data = request.get_json(silent=True) or {}
    if not isinstance(g.data, dict) or any(
        not isinstance(v, (str, bool, int, type(None))) for v in g.data.values()
    ):
        abort(400)
    if not g.user["logged_in"] and request.path not in ("/login", "/api/account/login"):
        return redirect("/login") if request.method == "GET" else abort(403)


@app.after_request
def finish(response):
    if g.get("c") and response.status_code < 400:
        g.c.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.teardown_request
def close_db(error):
    if g.get("c"):
        g.c.close()
    if g.get("locked"):
        db.lock.release()


@app.errorhandler(sqlite3.IntegrityError)
def duplicate(e):
    return {"error": "That name or address is already in use."}, 409


@app.errorhandler(HTTPException)
def http_error(e):
    return {"error": e.description}, e.code


@app.get("/_health")
def health():
    return dict(ok=True, site_id="overleaf")


@app.route("/_reset", methods=["POST", "GET"])
def reset():
    return dict(ok=True, site_id="overleaf", runtime_sha256=db.reset())


@app.context_processor
def context():
    help_pages=docs.copy()
    if request.path.startswith('/docs'):
        help_pages.update(dict(g.c.execute("select path,title from guides")))
    saved=g.c.execute("select value from preferences where key='docs_theme'").fetchone()
    return dict(docs_theme=saved[0] if saved else "system",
        user=g.user, preferred_email=one("select email from emails order by preferred desc limit 1")["email"], docs=help_pages, categories=db.public["categories"], path=request.path
    )


@app.template_filter("age")
def age(stamp):
    diff = now() - stamp
    for period, label in [
        (31536000, "year"),
        (2592000, "month"),
        (86400, "day"),
        (3600, "hour"),
        (60, "minute"),
    ]:
        n = diff // period
        if n:
            return (
                ("an " if label == "hour" else "a ") + label
                if n == 1
                else f"{n} {label}s"
            ) + " ago"
    return "just now"


@app.get("/login")
def login():
    return render_template("login.html", has_password=bool(one("select password_hash from account")["password_hash"]))


@app.get("/user/settings")
def settings():
    return render_template(
        "settings.html", git_keys=rows("select id,suffix from git_keys order by id"), integrations=rows("select * from setting_info order by rowid"), preferences=dict(g.c.execute("select key,value from preferences")), emails=rows("select * from emails order by preferred desc")
    )


@app.post("/api/account/<action>")
def account(action):
    if action == "profile":
        change("update account set first_name=?,last_name=?", required("first"), required("last"))
    elif action == "affiliation":
        change("update account set affiliation=?", required("affiliation"))
    elif action == "add":
        change("insert into emails values(?,0)", email())
    elif action == "remove":
        change("delete from emails where email=? and preferred=0", email())
    elif action == "primary":
        change("update emails set preferred=0")
        change("update emails set preferred=1 where email=?", email())
    elif action == "theme":
        change(
            "update account set theme=?", choice("theme", ["dark", "light", "system"])
        )
    elif action == "consent":
        change("update account set consent=?", choice("value", ["all", "essential"]))
    elif action == "ai":
        change("update account set ai=1-ai")
    elif action == "promo":
        change("update account set promo=0")
    elif action == "inquiry":
        change(
            "insert into enquiries(organization,email,message) values(?,?,?)",
            required("organization"),
            email(),
            required("message"),
        )
    elif action == "preference":
        key=choice("key",["Overleaf beta program","Overleaf Labs","Email preferences"])
        change("insert into preferences values(?, 'on') on conflict(key) do update set value=case value when 'on' then 'off' else 'on' end",key)
    elif action == "git-add":
        # This opaque reference is specific to the fixture. It grants no network access.
        result = g.c.execute("insert into git_keys(suffix) values('')")
        value = hashlib.sha256(f"{CLOCK}-offline-{result.lastrowid}".encode()).hexdigest()
        change("update git_keys set suffix=? where id=?", value[-6:], result.lastrowid)
        return dict(ok=True,value=value)
    elif action == "git-remove":
        key_id = g.data.get('id')
        if type(key_id) is not int:abort(400)
        change("delete from git_keys where id=?",key_id)
    elif action == "course":
        change(
            "insert into training values(?,1) on conflict(course) do update set registered=1-registered",
            required("name"),
        )
    elif action == "logout":
        change("update account set logged_in=0")
    elif action in ["password", "login"]:
        old = one("select password_hash from account")["password_hash"]
        if old and not check_password_hash(old, data("current")):
            abort(403, "Incorrect password.")
        if action == "password":
            if len(data("password")) < 8 or data("password") != data("confirm"):
                abort(400, "Use at least eight characters and match both passwords.")
            change(
                "update account set password_hash=?",
                generate_password_hash(data("password")),
            )
        else:
            change("update account set logged_in=1")
    else:
        abort(404)
    return dict(ok=True)


@app.get("/")
@app.get("/project")
@app.get("/library")
@app.get("/project/tag/<int:tag>")
def dashboard(tag=None, view="all"):
    if request.path == "/library":
        view = "library"
    label = (
        views[view] if not tag else one("select name from tags where id=?", tag)["name"]
    )
    status = view if view in ["archived", "trashed"] else "active"
    projects = rows(
        "select * from projects where status=? order by modified desc,rowid desc",
        status,
    )
    for p in projects:
        p["tags"] = [
            t["tag"]
            for t in rows("select tag from project_tags where project=?", p["id"])
        ]
    if tag:
        projects = [p for p in projects if tag in p["tags"]]
    if view in ["owned", "shared"]:
        projects = [p for p in projects if (p["owner"] == "You") == (view == "owned")]
    return render_template(
        "dashboard.html",
        projects=projects,
        tags=rows("select * from tags order by name"),
        tag=tag,
        label=label,
        view=view,
        refs=rows("select * from refs where trashed=?", int(view == "trashed")),
    )


@app.post("/api/tags/<action>")
def tags(action):
    if action == "create":
        return dict(id=change("insert into tags(name) values(?)", required("name")))
    tid = required("id")
    if action == "delete":
        change("delete from tags where id=?", tid)
    elif action == "rename":
        change("update tags set name=? where id=?", required("name"), tid)
    elif action == "assign":
        p = required("project")
        if g.data.get("on"):
            change("insert into project_tags values(?,?)", p, tid)
        else:
            change("delete from project_tags where project=? and tag=?", p, tid)
    else:
        abort(404)
    return dict(ok=True)


@app.post("/api/refs/<action>")
def references(action):
    if action == "add":
        change(
            "insert into refs(citekey,title,author,year) values(?,?,?,?)",
            required("key"),
            required("title"),
            required("author"),
            required("year"),
        )
    elif action == "delete":
        change("delete from refs where trashed=1 and id=?", required("id"))
    elif action in ("trash", "restore"):
        change(
            "update refs set trashed=? where id=?",
            int(action == "trash"),
            required("id"),
        )
    else:
        abort(404)
    return dict(ok=True)


def project(p):
    return one("select * from projects where id=?", p)


def render_snapshot(files, main):
    # The published PDF matches only the pristine gallery files. Any change to
    # source, dependencies or the selected root goes through the TeX renderer.
    if main == "main.tex" and len(files) == 3 and all(not f["parent"] and not f["folder"] for f in files):
        contents = {f["name"]: f["content"] for f in files}
        if (contents.get("references.bib") == db.BIB and contents.get("results.tex") == db.RESULTS
                and main in contents):
            digest = hashlib.sha256(contents[main].encode()).hexdigest()
            document = g.c.execute(
                """SELECT pdf.filename,pdf.pages,t.name,d.cover,p.width,p.height
                   FROM template_documents pdf JOIN templates t USING(path)
                   JOIN template_details d USING(path) JOIN preview_sizes p USING(path)
                   WHERE pdf.source_hash=? AND t.source=?""", (digest, contents[main])
            ).fetchone()
            if document:
                return dict(html=render_template("_published_pages.html", document=document),
                            logs=[], inputs=[main], publication=document["filename"])
    return typeset.render(files, main)


def preview(p):
    s = rows(
        "select main,tree from snapshots where project=? order by id desc limit 1", p
    )
    if s:
        return render_snapshot(json.loads(s[0]["tree"]), s[0]["main"])
    return render_snapshot(db.tree(g.c, p), project(p)["main"])


@app.get("/project/<p>")
def editor(p):
    if p in views:
        return dashboard(view=p)
    if p == "68ed047938f9a80eb320e5b5":
        return redirect("/project/sample-paper")
    return render_template(
        "editor.html",
        project=project(p),
        files=db.tree(g.c, p),
        preview=preview(p),
        refs=rows("select * from refs where not trashed"),
    )


@app.get("/read/<link>")
def shared(link):
    item = one(
        "select * from projects where share_id=? and sharing!='Off' and status!='trashed'",
        link,
    )
    if item["sharing"] == "Edit":
        return redirect("/project/" + item["id"])
    return render_template("reader.html", project=item, preview=preview(item["id"]))


@app.get("/project/<p>/download")
def source(p):
    name = project(p)["name"]
    f = io.BytesIO()
    files = db.tree(g.c, p)
    names = typeset.paths(files)
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        for x in files:
            z.writestr(names[x["id"]], x["content"])
    f.seek(0)
    return send_file(
        f, as_attachment=True, download_name=re.sub(r"[^\w .-]", "_", name) + ".zip"
    )


@app.post("/api/projects")
def create_project():
    name = required("name")
    p = uuid.uuid4().hex[:24]
    main = "main.tex"
    if data("copy"):
        main = project(data("copy"))["main"]
        items = db.tree(g.c, data("copy"))
    elif data("template"):
        src = one("select source from templates where path=?", data("template"))[
            "source"
        ]
        items = [
            dict(name=main, content=src),
            dict(name="references.bib", content=db.BIB),
            dict(name="results.tex", content=db.RESULTS),
        ]
    else:
        items = [dict(name=main, content=db.blank(name, g.user["name"]))]
    change(
        "insert into projects(id,name,owner,modified,main) values(?,?,'You',?,?)",
        p,
        name,
        now(),
        main,
    )
    db.insert_tree(g.c, p, items)
    db.snapshot(g.c, p, now())
    return dict(id=p)


@app.get("/api/project/<p>/<panel>")
def panel(p, panel):
    item = project(p)
    if panel == "share":
        return dict(
            sharing=item["sharing"],
            link=item["share_id"],
            members=rows("select * from collaborators where project=?", p),
        )
    if panel == "comments":
        return dict(
            items=rows("select * from comments where project=? order by id desc", p)
        )
    if panel == "history":
        return dict(
            items=rows(
                "select id,stamp,main from snapshots where project=? order by id desc",
                p,
            )
        )
    if panel == "version":
        s = one(
            "select * from snapshots where project=? and id=?",
            p,
            request.args.get("id"),
        )
        return render_snapshot(json.loads(s["tree"]), s["main"])
    abort(404)


@app.post("/api/project/<p>/<action>")
def mutate(p, action):
    item = project(p)
    key = data("id")
    if action == "rename":
        change(
            "update projects set name=?,modified=? where id=?",
            required("name"),
            now(),
            p,
        )
    elif action == "status":
        change(
            "update projects set status=?,selected=0 where id=?",
            choice("status", ["active", "archived", "trashed"]),
            p,
        )
    elif action == "delete":
        change("delete from projects where id=? and status='trashed'", p)
    elif action == "select":
        change("update projects set selected=? where id=?", bool(g.data.get("on")), p)
    elif action == "zoom":
        change(
            "update projects set zoom=? where id=?",
            choice("zoom", [str(x) for x in range(50, 201, 10)]),
            p,
        )
    elif action == "auto":
        change("update projects set auto=1-auto where id=?", p)
    elif action == "share":
        access = choice("sharing", ["Off", "View", "Edit"])
        link = uuid.uuid4().hex if access != "Off" else None
        change("update projects set sharing=?,share_id=? where id=?", access, link, p)
        return dict(link=link)
    elif action == "invite":
        change(
            "insert or replace into collaborators values(?,?,?)",
            p,
            email(),
            choice("permission", ["Can edit", "Can view", "Can review"]),
        )
    elif action == "revoke":
        change("delete from collaborators where project=? and email=?", p, email())
    elif action == "comment":
        change(
            "insert into comments(project,author,filename,line,body,stamp) values(?,?,?,?,?,?)",
            p,
            g.user["name"],
            data("filename"),
            data("line"),
            required("body"),
            now(),
        )
    elif action == "resolve":
        change(
            "update comments set resolved=1-resolved where project=? and id=?", p, key
        )
    elif action == "compile":
        db.snapshot(g.c, p, now())
        return preview(p)
    elif action == "restore":
        s = one("select * from snapshots where id=? and project=?", key, p)
        db.snapshot(g.c, p, now())
        change("delete from files where project=?", p)
        db.insert_tree(g.c, p, json.loads(s["tree"]))
        change("update projects set main=?,modified=? where id=?", s["main"], now(), p)
        db.snapshot(g.c, p, now())
    elif action in ["new", "save", "rename-file", "delete-file", "main"]:
        files = db.tree(g.c, p)
        names = typeset.paths(files)
        if action in ["new", "rename-file"]:
            name = required("name")
            if re.search(r"[/\\\x00-\x1f]", name) or name in (".", ".."):
                abort(400, "Choose a file name without slashes.")
        if action == "new":
            parent = data("parent") or None
            if parent:
                one(
                    "select id from files where id=? and project=? and folder=1",
                    parent,
                    p,
                )
            key = change(
                "insert into files(project,parent,name,folder,content) values(?,?,?,?,?)",
                p,
                parent,
                name,
                bool(g.data.get("folder")),
                data("content"),
            )
        elif action == "save":
            change(
                "update files set content=? where project=? and id=? and folder=0",
                data("content"),
                p,
                key,
            )
        else:
            f = one("select id,folder from files where project=? and id=?", p, key)
            old = names[f["id"]]
            if action == "main":
                if not old.endswith(".tex"):
                    abort(400, "Choose a .tex file")
                change("update projects set main=? where id=?", old, p)
            elif action == "rename-file":
                change("update files set name=? where project=? and id=?", name, p, key)
                if item["main"] == old or (
                    f["folder"] and item["main"].startswith(old)
                ):
                    new = typeset.paths(db.tree(g.c, p))[f["id"]]
                    change(
                        "update projects set main=? where id=?",
                        new + item["main"][len(old) :],
                        p,
                    )
            else:
                if old == item["main"] or (
                    f["folder"] and item["main"].startswith(old)
                ):
                    abort(
                        400,
                        "Choose a different main document before deleting this file.",
                    )
                change("delete from files where project=? and id=?", p, key)
        change("update projects set modified=? where id=?", now(), p)
        return (
            dict(id=key)
            if action == "save"
            else dict(id=key, files=db.tree(g.c, p), main=project(p)["main"])
        )
    else:
        abort(404)
    return dict(ok=True)


from modules import catalog
catalog.install(app, lambda: g.c)

@app.get("/learn")
@app.get("/learn/calendar")
@app.get("/learn/course/<slug>")
def learn(slug=None):
    return render_template(
        "learn.html",
        courses=rows("select * from courses order by rowid"),
        course=one("select * from courses where slug=?",slug) if slug else None,
        events=rows("select e.*,c.title,coalesce(t.registered,0) as registered from events e join courses c on e.course=c.slug left join training t on t.course=c.title"),
        clock=CLOCK,
        registered=[
            r["course"] for r in rows("select course from training where registered=1")
        ],
    )


@app.get("/user/subscription/plans")
def plans():
    plan_type=request.args.get("plan","individual")
    rates={}
    for row in rows("select * from rates"):
        rates.setdefault(row['plan'],{})[row['seats']]=json.loads(row['prices'])
    return render_template("plans.html",rates=rates,plan_type=plan_type if plan_type in ("student","group") else "individual")


@app.get("/for/contact-sales-4")
@app.get("/for/contact-sales-2")
def sales():
    return render_template(
        "contact.html", requests=rows("select * from enquiries order by id desc")
    )


@app.get("/legal")
def legal():
    return render_template("legal.html")


@app.get("/about")
@app.get("/about/<topic>")
@app.get("/for/<topic>")
@app.get("/docs/<path:topic>")
def article(topic=None):
    if request.path.startswith('/docs/') and request.path not in docs:
        guide=one("select * from guides where path=?",request.path)
        return render_template("docs.html",title=guide["title"],page_name="guide",guide_blocks=json.loads(guide["blocks"]),rating="")
    blocks = db.public["pages"].get(request.path)
    if not blocks:
        abort(404)
    if request.path in docs:
        rating=g.c.execute("select rating from feedback where path=?",(request.path,)).fetchone()
        return render_template("docs.html", title=docs[request.path],rating=rating[0] if rating else "",page_name=request.path.rsplit("/",1)[1])
    return render_template("article.html",blocks=blocks,fragment="pages/"+request.path[1:].replace("/","_").replace("-","_")+".html")


@app.get("/project/<p>/output.pdf")
def pdf(p):
    from playwright.sync_api import sync_playwright

    project(p)
    doc = preview(p)
    static = db.ROOT / "static"
    if "publication" in doc:
        return send_from_directory(static / "documents", doc["publication"],
                                   as_attachment=True, download_name="output.pdf")
    import base64

    css = (static / "katex/katex.min.css").read_text()

    def font(m):
        raw = (static / "katex" / m[1]).read_bytes()
        return "url(data:font/woff2;base64," + base64.b64encode(raw).decode() + ")"

    css = re.sub(r"url\((fonts/[^)]+)\)", font, css)
    css += (static / "editor.css").read_text()
    css += "@page{size:A4;margin:24mm} .paper table, .paper aside{break-inside:avoid} .paper h2,.paper h3{break-after:avoid}"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/*", lambda route: route.abort())
        page.set_content(
            "<!doctype html><style>"
            + css
            + '</style><article class="paper">'
            + doc["html"]
            + "</article>"
        )
        page.add_script_tag(path=str(static / "katex/katex.min.js"))
        page.evaluate(
            """async()=>{for(const s of document.querySelectorAll('.formula'))katex.render(s.textContent,s,{displayMode:s.classList.contains('display'),throwOnError:false});await document.fonts.ready}"""
        )
        raw = page.pdf(format="A4", prefer_css_page_size=True)
        browser.close()
    return send_file(io.BytesIO(raw), download_name="output.pdf", as_attachment=True)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5212")))
