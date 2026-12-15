import csv
import html
import io
import json
import os
import re
from datetime import datetime, timedelta

from flask import Flask, abort, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException

import db

app = Flask(__name__)
CONFIG = json.loads((db.ROOT / "site_config.json").read_text())
BASELINE = datetime.fromisoformat(CONFIG["baseline_clock"])
app.jinja_env.globals.update(baseline_clock=CONFIG['baseline_clock'], marks=CONFIG['marks'], profile=db.PROFILE)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024
def drive_navigation(c):
    return dict(c.execute("SELECT section,label FROM app_navigation WHERE product='drive' ORDER BY rowid"))


with db.connect() as connection:
    PAGES = drive_navigation(connection) | {
        "search": "Search results",
        "settings": "Settings",
        "plans": "Google One",
        "backups": "Backups",
    }
TYPES = {
    "folder": "Folders",
    "doc": "Documents",
    "sheet": "Spreadsheets",
    "slide": "Presentations",
    "pics": "Pics",
    "vids": "Vids",
    "markdown": "Markdown",
    "html": "HTML",
    "gems": "Gemini Gems",
    "conversations": "Gemini Conversations",
    "forms": "Forms",
    "image": "Photos & images",
    "pdf": "PDFs",
    "videos": "Videos",
    "zip": "Archives (zip)",
    "audio": "Audio",
    "drawings": "Drawings",
    "sites": "Sites",
    "shortcuts": "Shortcuts"
}
PREFS = {
    "view": "list",
    "density": "Comfortable",
    "theme": "Light",
    "tree": "closed",
    "computers": "closed",
    "rail": "open",
    "suggested": "open",
    "sort": "name",
    "direction": "asc",
    "start": "home",
    "pdf": "Preview", "uploads": "closed", "offline": "closed", "cards": "open",
    "sounds": "closed", "restart": "open", "notifications": "closed", "privacy": "closed",
    "workspace_smart": "closed", "other_smart": "closed",
    "workspace_history": "closed", "workspace_months": "18",
    "language": "English (United States)",
}
OPTIONS = {
    "workspace_months": ["3", "18", "36", "0"],
    "pdf": ["Preview", "New tab"],
    "language": ["English (United States)", "English (United Kingdom)"],
    "view": ["list", "grid"],
    "density": ["Comfortable", "Cozy", "Compact"],
    "theme": ["Light", "Dark", "System default"],
    "sort": ["name", "modified", "size", "opened"],
    "direction": ["asc", "desc"],
    "start": ["home", "my-drive"],
}
CAPACITY = 15 * 1024**3


@app.after_request
def local(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'self'"
    )
    return response


@app.errorhandler(HTTPException)
def invalid(e):
    return jsonify(error=e.description), e.code


@app.get("/_health")
def health():
    return jsonify(ok=True, site_id="gdrive")


@app.route("/_reset", methods=["GET", "POST"])
def reset():
    return jsonify(ok=True, site_id="gdrive", runtime_sha256=db.reset())


def now(c):
    tick = c.execute("SELECT COALESCE(MAX(id),0)+1 FROM activity").fetchone()[0]
    return (BASELINE + timedelta(microseconds=tick)).isoformat(" ", timespec="microseconds")


def require(ok, reason="Invalid value"):
    if not ok:
        abort(400, reason)


def get(c, i):
    require(type(i) == int and 0 < i < 2**63)
    row = c.execute("SELECT * FROM catalog WHERE id=?", (i,)).fetchone()
    if not row:
        abort(404, "Item not found")
    return dict(row)


def log(c, i, event):
    c.execute("INSERT INTO activity(item,actor,event,stamp) VALUES(?,1,?,?)", (i, event, now(c)))


def prefs(c):
    return PREFS | dict(c.execute("SELECT key,value FROM preferences"))


def rows(c, sql, args=()):
    return [dict(r) for r in c.execute(sql, args)]


def chain(c, parent, exclude=None):
    result = []
    while parent is not None:
        require(parent != exclude, "A folder cannot be moved into itself or its descendants.")
        folder = get(c, parent)
        require(folder["kind"] == "folder" and folder["state"] == "live", "Choose an available folder.")
        result.insert(0, folder)
        parent = folder["parent"]
    return result


def quota(c):
    return c.execute("SELECT coalesce(sum(size),0)+(SELECT bytes FROM account_usage) FROM catalog WHERE owner=1").fetchone()[0]


@app.template_filter("size")
def size(n):
    for unit in ["bytes", "KB", "MB", "GB"]:
        if n < 1024 or unit == "GB":
            return f"{round(n, 1 if unit=='MB' else 2):g} {unit}"
        n /= 1024


@app.template_filter("date")
def datefmt(d):
    dt = datetime.fromisoformat(d)
    return dt.strftime("%b %-d" if dt.year == BASELINE.year else "%b %-d, %Y")


def listing(c, page, parent, p):
    args = request.args
    filters = {
        "home": "kind!='folder' AND opened IS NOT NULL",
        "recent": "kind!='folder' AND opened IS NOT NULL",
        "my-drive": 'parent IS NULL AND owner=1 AND source="Drive"',
        "computers": 'parent IS NULL AND source="Computer"',
        "shared-with-me": "owner!=1 AND shared=1",
        "starred": "starred=1",
        "quota": "owner=1 AND kind!='folder'",
        "backups": "source='Computer' AND kind!='folder'",
    }
    where = [filters.get(page, "1")]
    params = []
    if parent:
        where = ["parent=?"]
        params.append(parent)
    if page in ("spam", "trash"):
        where.append("state=?")
        params.append(page)
    elif page == "search" and args.get("location") in ("trash", "spam", "all"):
        if args["location"] != "all":
            where.append("state=?")
            params.append(args["location"])
    else:
        where.append("state='live' AND id NOT IN (SELECT id FROM hidden)")
    if args.get("type"):
        where.append("kind=?")
        params.append(args["type"])
    if args.get("owner"):
        if args["owner"]=="anyone":
            where.append("access='Anyone with the link'")
        else:
            where.append("owner=?")
            params.append(args["owner"])
    if args.get("source"):
        where.append("source=?")
        params.append(args["source"])
    if args.get("location") in ("mine", "shared", "starred"):
        where.append({"mine": "owner=1", "shared": "shared=1", "starred": "starred=1"}[args["location"]])
    if args.get("days") in ("1", "7", "30", "365"):
        where.append("modified>=?")
        params.append((BASELINE - timedelta(days=int(args["days"]) - 1)).date().isoformat())
    if args.get('days') in ('year','previous'):
        where.append("substr(modified,1,4)=?")
        params.append(str(BASELINE.year-int(args['days']=='previous')))
    if args.get('days')=='custom':
        for key,op in [('after','>='),('before','<=')]:
            if args.get(key):
                where.append('substr(modified,1,10)'+op+'?')
                params.append(args[key])
    if args.get('filename'):
        where.append("instr(lower(name),lower(?))")
        params.append(args["filename"])
    if args.get('recipient'):
        where.append("id IN (SELECT item FROM permissions JOIN people ON people.id=permissions.person WHERE instr(lower(email), lower(?)) OR instr(lower(people.name),lower(?)))")
        params.extend([args["recipient"]]*2)
    q = args.get("q", "").strip()
    if q:
        where.append("""(instr(lower(name),lower(?)) OR instr(lower(description),lower(?))
                     OR id IN (SELECT item FROM contents WHERE instr(lower(body),lower(?))))""")
        params.extend([q] * 3)
    default = {
        "home": "-opened",
        "recent": "-opened",
        "shared-with-me": "-modified",
        "quota": "-size",
        "trash": "-modified",
    }
    order = args.get("sort", default.get(page, ("-" if p["direction"] == "desc" else "") + p["sort"]))
    if order.lstrip("-") not in OPTIONS["sort"]:
        order = "name"
    sort = order.lstrip("-") + " COLLATE NOCASE " + ("DESC" if order.startswith("-") else "ASC")
    if page == "search" and args.get("location") == "all":
        where.append("(state!='live' OR id NOT IN (SELECT id FROM hidden))")
    if page in ("my-drive", "computers", "starred"):
        sort = "kind!='folder', " + sort
    sql = (
        """WITH RECURSIVE hidden(id) AS (SELECT id FROM items WHERE state!='live'
           UNION ALL SELECT i.id FROM items i JOIN hidden h ON i.parent=h.id)
           SELECT * FROM catalog WHERE """
        + " AND ".join(where)
        + " ORDER BY "
        + sort
        + ", id DESC"
    )
    results = rows(c, sql, params)
    if page=="shared-with-me" and not parent:
        stamps = dict(c.execute("SELECT item,stamp FROM share_dates"))
        for f in results:
            f["date_shared"] = stamps.get(f["id"],f["modified"])
        if order.lstrip("-")=="modified":
            results.sort(key=lambda f:f["date_shared"],reverse=order.startswith("-"))
    if p["view"] == "grid":
        for f in results:
            if f["kind"] in ("doc", "text", "sheet", "slide"):
                raw = c.execute("SELECT body FROM contents WHERE item=?", (f["id"],)).fetchone()[0]
                if f["kind"] in ("doc", "text"):
                    f["excerpt"] = (
                        html.unescape(re.sub("<[^>]*>", " ", raw))[:400]
                        if f["kind"] == "doc"
                        else raw[:400]
                    )
                elif f["kind"] == "sheet":
                    f["cells"] = [row[:4] for row in json.loads(raw)[:7]]
                else:
                    f["cover"] = json.loads(raw)[0][:2]
    return results, order


def context(c):
    return {
        "nav": drive_navigation(c),
        "types": TYPES,
        "p": prefs(c),
        "people": rows(c, "SELECT * FROM people ORDER BY id"),
        "used": quota(c),
        "capacity": CAPACITY,
        "profile": db.PROFILE,
        "folders": rows(
            c,
            """WITH RECURSIVE tree AS (
                  SELECT id,parent,name,source,owner,name AS path FROM items WHERE kind='folder' AND parent IS NULL AND state='live'
                  UNION ALL SELECT i.id,i.parent,i.name,i.source,i.owner,t.path||' / '||i.name FROM items i
                  JOIN tree t ON i.parent=t.id WHERE i.kind='folder' AND i.state='live')
                  SELECT * FROM tree ORDER BY path""",
        ),
    }


from types import SimpleNamespace
from modules import references, accounts, wave2_a, wave2_b, wave2_c

app.extensions["drive"] = SimpleNamespace(
    context=context, chain=chain, listing=listing, prefs=prefs, now=now, BASELINE=BASELINE, PAGES=PAGES
)

wave2_a.install(app, db.connect)
accounts.install(app, db.connect)
references.install(app, db.connect)
wave2_b.install(app, db.connect)
wave2_c.install(app, db.connect)


@app.get("/drive/file/<int:i>")
def editor(i):
    with db.connect() as c:
        f = get(c, i)
        require(f["kind"] != "folder" and f["state"] == "live")
        chain(c, f["parent"])
        content = dict(
            c.execute("SELECT body,mime,rotation FROM contents WHERE item=?", (i,)).fetchone()
        )
        return render_template("editor.html", item=f, title=f["name"], content=content, **context(c))


@app.get("/media/<int:i>")
def media(i):
    with db.connect() as c:
        f = get(c, i)
        r = c.execute("SELECT * FROM contents WHERE item=?", (i,)).fetchone()
        if not r:
            abort(404)
        data, mime, name = r["media"], r["mime"], f["name"]
        if data is None:
            data = r["body"]
            if f["kind"] == "sheet":
                out = io.StringIO()
                csv.writer(out).writerows(json.loads(data))
                data = out.getvalue()
                name += ".csv"
            elif f["kind"] == "doc":
                name += ".html"
            elif f["kind"] == "slide":
                name += ".json"
            data = data.encode()
        return send_file(
            io.BytesIO(data),
            download_name=name.replace("\n", "").replace("\r", ""),
            mimetype=mime or "application/octet-stream",
            as_attachment=f["kind"] not in ["pdf", "image"] or "download" in request.args,
        )


@app.get("/api/details/<int:i>")
def details(i):
    with db.connect() as c:
        f = get(c, i) if i else None
        activity = rows(
            c,
            """SELECT a.*, p.name AS who,items.name FROM activity a JOIN people p ON p.id=a.actor
                       JOIN items ON items.id=a.item WHERE ?=0 OR item=? OR items.parent=? ORDER BY stamp DESC,a.id DESC LIMIT 100""",
            (i, i, i),
        )
        permissions = rows(
            c, "SELECT p.*,role FROM people p JOIN permissions ON p.id=person WHERE item=?", (i,)
        )
        return jsonify(item=f, activity=activity, permissions=permissions)


def clean(value):
    require(
        isinstance(value, str)
        and 0 < len(value.strip()) <= 255
        and not re.search(r"[\x00-\x1f]", value),
        "Enter a valid name.",
    )
    return value.strip()


def upload_data(file):
    blob = file.read()
    for prefix, kind, mime in [
        (b"%PDF-", "pdf", "application/pdf"),
        (b"\x89PNG", "image", "image/png"),
        (b"\xff\xd8\xff", "image", "image/jpeg"),
        (b"GIF8", "image", "image/gif"),
        (b"PK\x03\x04", "zip", "application/zip"),
    ]:
        if blob.startswith(prefix):
            return kind, "", blob, mime
    if blob[0:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image", "", blob, "image/webp"
    if file.filename.lower().endswith((".txt", ".md", ".csv", ".json", ".py", ".log")):
        try:
            return "text", blob.decode(), None, None
        except UnicodeDecodeError:
            pass
    return "binary", "", blob, "application/octet-stream"


def change_share(c, f, d):
    email = d.get("email", "")
    if email:
        email = clean(email).lower()
        require(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email), "Enter an email address.")
        role = d.get("role")
        require(role in ["Viewer", "Commenter", "Editor", "Remove"])
        person = c.execute("SELECT id FROM people WHERE email=?", (email,)).fetchone()
        uid = (
            person[0]
            if person
            else c.execute(
                "INSERT INTO people(name,email,color) VALUES(?,?,?)",
                (email.split("@")[0], email, "#6851ad"),
            ).lastrowid
        )
        require(uid not in [f["owner"], 1], "This person already has access.")
        if role == "Remove":
            require(
                c.execute("DELETE FROM permissions WHERE item=? AND person=?", (f["id"], uid)).rowcount
            )
        else:
            c.execute("INSERT OR REPLACE INTO permissions VALUES(?,?,?)", (f["id"], uid, role))
        log(c, f["id"], f"{role} · {email}")
    else:
        access = d.get("access")
        require(access in ["Restricted", "Anyone with the link"])
        c.execute("UPDATE items SET access=? WHERE id=?", (access, f["id"]))
        log(c, f["id"], "changed general access to " + access)


@app.post("/api/items")
def create():
    d = request.form if request.files else request.get_json()
    require(hasattr(d, "get"))
    parent = d.get("parent") or None
    require(parent is None or re.fullmatch(r"[1-9][0-9]{0,14}", str(parent)))
    parent = int(parent) if parent else None
    kind = d.get("kind")
    media = mime = None
    if request.files:
        file = request.files["file"]
        name = clean(file.filename)
        kind, body, media, mime = upload_data(file)
    else:
        require(kind in ("folder", "doc", "sheet", "slide"))
        name = clean(d.get("name"))
        body = {"sheet": "[[]]", "slide": '[["","","blue"]]'}.get(kind, "")
    with db.connect() as c:
        path = chain(c, parent)
        if kind == "text" and prefs(c)["uploads"] == "open":
            if name.lower().endswith(".csv"):
                rows_in = [row[:26] for row in csv.reader(io.StringIO(body))][:200]
                body = json.dumps(rows_in or [[]])
                kind = "sheet"
            else:
                body = "".join("<p>" + html.escape(line) + "</p>" for line in body.splitlines())
                kind = "doc"
        stamp = now(c)
        i = c.execute(
            """INSERT INTO items(parent,name,kind,owner,created,modified,opened,source)
                    VALUES(?,?,?,1,?,?,?,?)""",
            (parent, name, kind, stamp, stamp, stamp, path[0]["source"] if path else "Drive"),
        ).lastrowid
        if kind != "folder":
            c.execute(
                "INSERT INTO contents(item,body,media,mime) VALUES(?,?,?,?)", (i, body, media, mime)
            )
        log(c, i, ("uploaded " if request.files else "created ") + name)
        return jsonify(get(c, i)), 201


@app.post("/api/items/<int:i>/<action>")
def mutate(i, action):
    d = request.get_json()
    require(isinstance(d, dict))
    with db.connect() as c:
        f = get(c, i)
        name = f["name"]
        kind = f["kind"]
        stamp = now(c)
        if action == "delete":
            require(f["state"] in ["trash", "spam"])
            c.execute("DELETE FROM items WHERE id=?", (i,))
            return jsonify(deleted=i)
        if action == "restore":
            require(f["state"] != "live")
            parent = f["parent"]
            ancestor = parent
            while ancestor:
                folder = get(c, ancestor)
                if folder["state"] != "live":
                    parent = None
                    break
                ancestor = folder["parent"]
            c.execute("UPDATE items SET state='live',parent=? WHERE id=?", (parent, i))
            log(c, i, "restored " + name)
            return jsonify(get(c, i))
        require(f["state"] == "live")
        chain(c, f["parent"])
        if action == "open":
            c.execute("UPDATE items SET opened=? WHERE id=?", (stamp, i))
            log(c, i, "opened " + name)
        elif action == "star":
            c.execute("UPDATE items SET starred=1-starred WHERE id=?", (i,))
            log(c, i, ("removed star from " if f["starred"] else "starred ") + name)
        elif action == "rename":
            new = clean(d.get("name"))
            c.execute("UPDATE items SET name=?,modified=? WHERE id=?", (new, stamp, i))
            log(c, i, "renamed " + name + " to " + new)
        elif action == "move":
            parent = d.get("parent")
            require(parent is None or type(parent) == int and 0 < parent < 10**15)
            path = chain(c, parent, i)
            source = path[0]["source"] if path else "Drive"
            c.execute("UPDATE items SET parent=?,modified=? WHERE id=?", (parent, stamp, i))
            c.execute(
                """WITH RECURSIVE branch(id) AS (SELECT ? UNION ALL SELECT items.id FROM items JOIN branch ON items.parent=branch.id)
                       UPDATE items SET source=? WHERE id IN branch""",
                (i, source),
            )
            log(c, i, "moved to " + (path[-1]["name"] if path else "My Drive"))
        elif action == "copy":
            require(kind != "folder")
            i = c.execute(
                """INSERT INTO items(name,kind,parent,owner,created,modified,opened,source)
                         VALUES(?,?,?,1,?,?,?,?)""",
                ("Copy of " + name, kind, f["parent"], stamp, stamp, stamp, f["source"]),
            ).lastrowid
            c.execute(
                "INSERT INTO contents SELECT ?,body,media,mime,rotation FROM contents WHERE item=?",
                (i, f["id"]),
            )
            log(c, i, "made a copy of " + name)
        elif action in ("trash", "spam"):
            c.execute("UPDATE items SET state=?,modified=? WHERE id=?", (action, stamp, i))
            log(c, i, "moved to " + action)
        elif action == "share":
            change_share(c, f, d)
        elif action == "save":
            body = d.get("body")
            require(kind not in ("folder", "binary", "zip") and isinstance(body, str))
            if kind in ("sheet", "slide"):
                try:
                    data = json.loads(body)
                except (ValueError, RecursionError):
                    abort(400)
                require(
                    isinstance(data, list)
                    and data
                    and all(isinstance(r, list) and all(isinstance(v, str) for v in r) for r in data)
                )
                if kind == "slide":
                    require(
                        all(len(r) == 3 and r[2] in ["blue", "green", "sand", "white"] for r in data)
                    )
            rotation = d.get("rotation", 0)
            require(rotation in (0, 90, 180, 270))
            c.execute("UPDATE contents SET body=?,rotation=? WHERE item=?", (body, rotation, i))
            c.execute("UPDATE items SET modified=? WHERE id=?", (stamp, i))
            log(c, i, "edited " + name)
        elif action == "describe":
            require(isinstance(d.get("description"), str))
            c.execute("UPDATE items SET description=? WHERE id=?", (d["description"], i))
            log(c, i, "updated the description")
        else:
            abort(404)
        return jsonify(get(c, i))


@app.post("/api/empty/<state>")
def empty(state):
    require(state in ("trash", "spam"))
    with db.connect() as c:
        return jsonify(deleted=c.execute("DELETE FROM items WHERE state=?", (state,)).rowcount)


@app.post("/api/preferences")
def settings():
    d = request.get_json()
    require(isinstance(d, dict) and d)
    with db.connect() as c:
        for k, v in d.items():
            require(k in PREFS and v in OPTIONS.get(k, ["open", "closed"]))
            c.execute("INSERT OR REPLACE INTO preferences VALUES(?,?)", (k, v))
        if "workspace_months" in d and d["workspace_months"] != "0":
            c.execute("DELETE FROM organizer WHERE kind='workspace_search' AND due < datetime(?,?)",
                      (BASELINE.isoformat(), "-"+d["workspace_months"]+" months"))
        return jsonify(prefs(c))


@app.route("/api/organizer/<kind>", methods=["GET", "POST"])
def organizer(kind):
    require(kind in ["tasks", "calendar", "keep"])
    with db.connect() as c:
        if request.method == "POST":
            d = request.get_json()
            require(isinstance(d, dict))
            if "id" in d:
                sql = "DELETE FROM organizer" if d.get("delete") else "UPDATE organizer SET done=1-done"
                require(
                    type(d["id"]) == int
                    and 0 < d["id"] < 2**63
                    and c.execute(sql + " WHERE id=? AND kind=?", (d["id"], kind)).rowcount
                )
            else:
                due = d.get("due", "")
                pattern = r"\d{4}-\d\d-\d\d" + (r"(?:T\d\d:\d\d)?" if kind == "calendar" else "")
                require(isinstance(due, str) and (not due or re.fullmatch(pattern, due)))
                if due:
                    try:
                        datetime.fromisoformat(due)
                    except ValueError:
                        require(False)
                c.execute(
                    "INSERT INTO organizer(kind,text,due) VALUES(?,?,?)",
                    (kind, clean(d.get("text")), due),
                )
        return jsonify(rows(c, "SELECT * FROM organizer WHERE kind=? ORDER BY due,id", (kind,)))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5214")))
