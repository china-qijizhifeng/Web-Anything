import hashlib
import json
import os
import sqlite3
from datetime import date
from html import escape
from html.parser import HTMLParser

from flask import Flask, abort, g, render_template, request

import db
from db import TEMPLATES, document, rows, snapshot, write_blocks

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
db.init()
icons = json.loads((db.ROOT / "static/captured/icons.json").read_text())
config = json.loads((db.ROOT / "site_config.json").read_text())


@app.after_request
def policy(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.get("/_health")
def health():
    return {"ok": True, "site_id": "notion"}


@app.route("/_reset", methods=["POST", "GET"])
def reset():
    return dict(**health(), runtime_sha256=db.reset())


def connection():
    if "conn" not in g:
        db.LOCK.acquire()
        g.conn = db.connect()
    return g.conn


@app.teardown_appcontext
def close(error):
    if "conn" in g:
        g.pop("conn").close()
        db.LOCK.release()


def prefs(c):
    return dict(c.execute("SELECT key,value FROM preferences"))


def page(c, pid):
    data = rows(c, "SELECT * FROM pages WHERE id=?", pid)
    if not data:
        abort(404)
    return data[0]


def context(pid=None, public=False):
    c = connection()
    settings = prefs(c)
    space = int(settings["space"])
    state = {
        "generation": db.LIVE.stat().st_ino,
        "settings": {} if public else settings,
        "route": request.path,
        "icons": icons,
        "baseline": config["baseline_clock"],
        "public": public,
        "query": request.args.get("q", request.args.get("keyword", "")),
    }
    if pid:
        p = page(c, pid)
        if public and (not p["published"] or p["trash"]):
            abort(404)
        space = p["space"]
        state.update(doc=document(c, pid), id=pid, rev=p["rev"])
        if not public:
            state.update(
                comments=rows(c, "SELECT * FROM comments WHERE page=?", pid),
                permissions=rows(c, "SELECT * FROM permissions WHERE page=?", pid),
                versions=rows(
                    c,
                    "SELECT id,created FROM versions WHERE page=? ORDER BY id DESC",
                    pid,
                ),
            )
    if not public:
        pages = rows(c, "SELECT * FROM pages WHERE space=? ORDER BY id", space)
        for item in pages:
            item["text"] = " ".join(
                x[0]
                for x in c.execute(
                    """SELECT body||' '||detail FROM blocks WHERE page=?
                UNION ALL SELECT title||' '||notes FROM items JOIN blocks ON blocks.id=items.block WHERE page=?""",
                    (item["id"], item["id"]),
                )
            )
        state["tasks"] = rows(
            c,
            """SELECT p.id page,p.title parent,b.position block,i.position slot,
             i.title,i.notes,i.tag,i.assignee,i.status FROM items i JOIN blocks b ON i.block=b.id
             JOIN pages p ON b.page=p.id WHERE p.space=? AND p.trash IS NULL ORDER BY p.id,b.position,i.position""",
            space,
        )
        state.update(
            space=space,
            spaces=rows(c, "SELECT * FROM spaces"),
            pages=pages,
            templates=list(TEMPLATES),
            inbox=rows(
                c,
                "SELECT n.* FROM notifications n JOIN pages p ON p.id=n.page WHERE p.space=? AND p.trash IS NULL",
                space,
            ),
        )
    return state


def workspace(pid=None, public=False):
    return render_template("workspace.html", state=context(pid, public))


@app.get("/")
def home():
    c = connection()
    first = c.execute(
        "SELECT id FROM pages WHERE space=? AND trash IS NULL ORDER BY id LIMIT 1",
        (prefs(c)["space"],),
    ).fetchone()
    return workspace(first[0] if first else None)


@app.get("/search")
def search():
    return render_template("search.html", state=context(), heading="搜索")


@app.get("/templates")
def templates():
    return render_template("templates.html", state=context(), heading="模板")


@app.get("/inbox")
def inbox():
    return render_template("inbox.html", state=context(), heading="收件箱")


@app.get("/trash")
def trash():
    return render_template("trash.html", state=context(), heading="垃圾箱")


@app.get("/settings")
def settings():
    return render_template("settings.html", state=context(), heading="设置")


@app.get("/p/<path:key>")
def detail(key):
    # Keep opaque route compatibility without embedding private slugs or identifiers.
    if key.isdecimal() and len(key) < 16:
        return workspace(int(key))
    alias = hashlib.sha256(request.path.encode()).hexdigest()[:16]
    pid = {"2f93e8c6054edc9c": 1, "50f082d2f326f1ee": 2, "8ce6fd1449bf0982": 4}.get(
        alias
    )
    if not pid:
        abort(404)
    return workspace(pid)


@app.get("/published/<int:pid>")
def published(pid):
    return workspace(pid, True)


@app.get("/api/version/<int:vid>")
def version(vid):
    v = (
        connection()
        .execute("SELECT snapshot FROM versions WHERE id=?", (vid,))
        .fetchone()
    )
    if not v:
        abort(404)
    return json.loads(v[0])


class Inline(HTMLParser):
    tags = frozenset({"b", "i", "u", "strong", "em", "s", "strike", "code", "br"})

    def __init__(self):
        super().__init__()
        self.output = []

    def handle_starttag(self, tag, attrs):
        if tag in self.tags:
            self.output.append(f"<{tag}>")
        elif tag in ("div", "p"):
            self.output.append("<br>")

    def handle_endtag(self, tag):
        if tag in self.tags and tag != "br":
            self.output.append(f"</{tag}>")

    def handle_data(self, s):
        self.output.append(escape(s, quote=False))


def clean(value):
    parser = Inline()
    parser.feed(value)
    parser.close()
    return "".join(parser.output)


def validate(doc):
    for key in ("title", "icon", "cover"):
        if not isinstance(doc[key], str):
            abort(400)
    if doc["cover"] not in ("", "dawn", "sea", "forest", "night", "sand"):
        abort(400)
    if not isinstance(doc["blocks"], list):
        abort(400)
    for b in doc["blocks"]:
        if b["kind"] not in [
            "paragraph",
            "h1",
            "h2",
            "h3",
            "bullet",
            "number",
            "todo",
            "toggle",
            "callout",
            "code",
            "quote",
            "divider",
            "grid",
            "database",
        ]:
            abort(400)
        b["body"] = clean(b.get("body", ""))
        if b["kind"] == "grid":
            try:
                rows = json.loads(b.get("detail", ""))
            except (ValueError, TypeError):
                abort(400)
            if (not isinstance(rows, list) or not 1 <= len(rows) <= 500
                    or not isinstance(rows[0], list) or not 1 <= len(rows[0]) <= 64
                    or any(not isinstance(row, list) or len(row) != len(rows[0])
                           or any(not isinstance(cell, str) for cell in row) for row in rows)):
                abort(400)
            b["detail"] = json.dumps(rows, ensure_ascii=False)
        else:
            b["detail"] = clean(b.get("detail", ""))
        if b["kind"] == "database":
            if b["view"] not in ["table", "board", "gallery", "calendar"]:
                abort(400)
            for item in b["items"]:
                if item["status"] not in ["未开始", "进行中", "已完成"]:
                    abort(400)
                if item.get("due"):
                    date.fromisoformat(item["due"])
                if not all(isinstance(x, str) for x in item.values()):
                    abort(400)


def now():
    return config["baseline_clock"]


def create(c, space, parent, area, title, blocks, icon="", cover=""):
    pid = c.execute(
        "INSERT INTO pages(space,parent,area,title,icon,cover,updated) VALUES(?,?,?,?,?,?,?)",
        (space, parent, area, title, icon, cover, now()),
    ).lastrowid
    write_blocks(c, pid, blocks)
    snapshot(c, pid)
    if parent:
        c.execute("UPDATE pages SET expanded=1 WHERE id=?", (parent,))
    return pid


def duplicate(c, p, parent, root=True):
    pid = create(
        c,
        p["space"],
        parent,
        p["area"],
        p["title"] + (" 副本" if root else ""),
        document(c, p["id"])["blocks"],
        p["icon"],
        p["cover"],
    )
    for child in rows(
        c, "SELECT * FROM pages WHERE parent=? AND trash IS NULL", p["id"]
    ):
        duplicate(c, child, pid, False)
    return pid


@app.get("/api/assistant")
def assistant():
    c=connection()
    return [json.loads(row[0]) for row in c.execute("SELECT body FROM web_events WHERE action='ask' AND subject=? ORDER BY id",(prefs(c)['space'],))]


def mutate(c, action, d):
    settings = prefs(c)
    if action == "assistant":
        import re
        q=d["q"].strip()[:400]
        if not q:abort(400)
        words=set(re.findall(r"[a-z0-9]+|[一-鿿]{2}",q.casefold()))
        results=[]
        for doc in context()["pages"]:
            if doc["trash"]:continue
            body=re.sub("<[^>]*>","",doc["text"])
            score=sum(w in (doc["title"]+" "+body).casefold() for w in words)
            if score:results.append((score,dict(id=doc["id"],title=doc["title"],excerpt=body[:180])))
        data=dict(q=q,matches=[row for _,row in sorted(results,key=lambda x:-x[0])[:3]])
        c.execute("INSERT INTO web_events(action,path,subject,body,created) VALUES('ask','/',?,?,?)",(settings["space"],json.dumps(data),now()))
        return data
    if action == "settings":
        for k, v in d.items():
            if k not in settings or not isinstance(v, str) or not v.strip():
                abort(400)
            if k == "collapsed" and v not in ("0", "1"):
                abort(400)
            if k == "theme" and v not in ("深色", "浅色", "跟随系统"):
                abort(400)
            if (
                k == "space"
                and not c.execute("SELECT 1 FROM spaces WHERE id=?", (v,)).fetchone()
            ):
                abort(400)
            c.execute("UPDATE preferences SET value=? WHERE key=?", (v.strip(), k))
        return {}
    if action == "workspace":
        name = d["name"].strip()
        if not name:
            abort(400)
        if d.get("new"):
            sid = c.execute("INSERT INTO spaces VALUES(NULL,?,'📒')", (name,)).lastrowid
            create(c, sid, None, "私人", "欢迎加入 " + name, TEMPLATES["项目计划"])
            c.execute("UPDATE preferences SET value=? WHERE key='space'", (str(sid),))
        else:
            c.execute("UPDATE spaces SET name=? WHERE id=?", (name, settings["space"]))
        return {}
    if action == "use-template":
        item=c.execute("SELECT * FROM web_cards WHERE kind='template' AND id=?",(d['id'],)).fetchone()
        if not item:abort(404)
        blocks=[db.block('quote',escape(item['description'])), db.block('paragraph')]
        return {"id":create(c, settings['space'], None, "私人",item["label"],blocks)}
    if action == "new":
        parent = d.get("parent")
        area = d.get("area", "私人")
        space = settings["space"]
        if parent:
            p = page(c, parent)
            if p["trash"]:
                abort(409)
            space, area = p["space"], p["area"]
        if area not in ("私人", "共享", "团队空间"):
            abort(400)
        template = d.get("template", "空白页")
        return {
            "id": create(
                c,
                space,
                parent,
                area,
                "" if template == "空白页" else template,
                TEMPLATES[template],
            )
        }
    if action == "read":
        if not c.execute(
            "UPDATE notifications SET seen=1-seen WHERE id=?", (d["id"],)
        ).rowcount:
            abort(404)
        return {}
    pid = int(d["id"])
    p = page(c, pid)
    if action == "restore":
        if p["parent"] and page(c, p["parent"])["trash"]:
            c.execute("UPDATE pages SET parent=NULL WHERE id=?", (pid,))
        if not c.execute("UPDATE pages SET trash=NULL WHERE trash=?", (pid,)).rowcount:
            abort(409)
        return {"id": pid}
    if p["trash"]:
        abort(409)
    if action in ("save", "rename", "revert"):
        # A reload can race the final in-flight save from the same document.
        # Only that document may finish its queued edits over its own revision.
        writer = d.get("writer", "") if action == "save" else ""
        if d.get("generation", db.LIVE.stat().st_ino) != db.LIVE.stat().st_ino:
            abort(409)
        resume = action == "save" and p["writer"] and d.get("resume") == p["writer"]
        if p["rev"] != d["rev"] and not resume:
            abort(409)
        if action == "revert":
            v = c.execute(
                "SELECT snapshot FROM versions WHERE id=? AND page=?",
                (d["version"], pid),
            ).fetchone()
            if not v:
                abort(404)
            doc = json.loads(v[0])
        elif action == "rename":
            doc = document(c, pid)
            doc["title"] = d["title"]
        else:
            doc = d["doc"]
            validate(doc)
        c.execute(
            "UPDATE pages SET title=?,icon=?,cover=?,updated=?,writer=?,rev=rev+1 WHERE id=?",
            (doc["title"], doc["icon"], doc["cover"], now(), writer, pid),
        )
        write_blocks(c, pid, doc["blocks"])
        snapshot(c, pid)
        return {
            "rev": p["rev"] + 1,
            "version": rows(
                c,
                "SELECT id,created FROM versions WHERE page=? ORDER BY id DESC LIMIT 1",
                pid,
            )[0],
        }
    if action == "duplicate":
        return {"id": duplicate(c, p, p["parent"])}
    if action in ("favorite", "published", "expanded"):
        c.execute(f"UPDATE pages SET {action}=1-{action} WHERE id=?", (pid,))
    elif action == "trash":
        c.execute(
            """WITH RECURSIVE subtree(id) AS (SELECT ? UNION SELECT pages.id FROM pages JOIN subtree ON pages.parent=subtree.id)
        UPDATE pages SET trash=? WHERE id IN subtree AND trash IS NULL""",
            (pid, pid),
        )
    elif action == "comment":
        body = d["body"].strip()
        if not body:
            abort(400)
        c.execute(
            "INSERT INTO comments(page,author,body,created) VALUES(?,?,?,?)",
            (pid, settings["name"], body, now()),
        )
    elif action == "resolve":
        if not c.execute(
            "UPDATE comments SET resolved=1-resolved WHERE id=? AND page=?",
            (d["comment"], pid),
        ).rowcount:
            abort(404)
    elif action == "share":
        member = d["member"].strip()
        if not member:
            abort(400)
        if d["role"] == "移除":
            if not c.execute(
                "DELETE FROM permissions WHERE page=? AND member=?", (pid, member)
            ).rowcount:
                abort(404)
        elif d["role"] in ["可查看", "可评论", "可编辑"]:
            c.execute(
                "INSERT OR REPLACE INTO permissions VALUES(?,?,?)",
                (pid, member, d["role"]),
            )
        else:
            abort(400)
    else:
        abort(404)
    return {}


@app.post("/api/<action>")
def update(action):
    data = request.get_json()
    if not isinstance(data, dict) or not data:
        abort(400)
    c = connection()
    try:
        with c:
            return dict(ok=True, **mutate(c, action, data))
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
        sqlite3.IntegrityError,
        sqlite3.ProgrammingError,
    ):
        abort(400)


from modules import wave2_a, wave2_b, wave2_c

app.config.update(BASELINE_CLOCK=config["baseline_clock"], ACCOUNT=config["account"])
for module in (wave2_a, wave2_b, wave2_c):
    module.install(app, connection)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5213")))
