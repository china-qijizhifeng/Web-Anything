import ast
import difflib
import hashlib
import io
import os
import re
import threading
import zipfile
from datetime import date

from flask import Flask, abort, g, redirect, render_template, request, send_file
from markupsafe import Markup, escape
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_for_filename
from pygments.util import ClassNotFound

import db
from db import ME

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2_000_000
mutex = threading.RLock()
if not db.SEED.exists():
    db.seed()
if not db.LIVE.exists():
    db.reset()

CONFIG = db.json.loads((db.ROOT / "site_config.json").read_text())
ICONS = db.json.loads((db.ROOT / "static/captured/icons.json").read_text())


def today():
    return CONFIG["baseline_clock"][:10]


def execute(sql, *args):
    return g.db.execute(sql, args)


def rows(sql, *args):
    return execute(sql, *args).fetchall()


def one(sql, *args):
    return execute(sql, *args).fetchone()


def require(sql, *args):
    return one(sql, *args) or abort(404)


def value(key, default=""):
    return request.values.get(key, default).strip()


def field(key):
    return value(key) or abort(400, f"{key} is required")


def identifier(key):
    name = field(key)
    if not re.fullmatch(r"[\w.-]{1,100}", name) or name in (".", ".."):
        abort(
            400, "Choose a name with letters, digits, periods, hyphens or underscores."
        )
    return name


@app.before_request
def start():
    if request.endpoint in ("static", "health", "reset"):
        return
    mutex.acquire()
    g.locked = True
    g.db = db.connect()


@app.after_request
def finish(response):
    if "db" in g and response.status_code < 400:
        g.db.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; form-action 'self'"
    )
    return response


@app.teardown_request
def close(error):
    if "db" in g:
        g.db.close()
    if g.pop("locked", False):
        mutex.release()


@app.get("/_health")
def health():
    return dict(ok=True, site_id="github")


@app.route("/_reset", methods=["GET", "POST"])
def reset():
    with mutex:
        return dict(health(), runtime_sha256=db.reset())


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(409)
def problem(err):
    if "db" not in g:
        return err
    return render_template(
        "error.html", title=err.name, error=err.description
    ), err.code


@app.errorhandler(db.sqlite3.IntegrityError)
def duplicate(err):
    return render_template(
        "error.html",
        title="Conflict",
        error="This name is already taken. Choose another name.",
    ), 409


@app.template_global()
def icon(name, size=16):
    view, paths = ICONS[name]
    return Markup(f'<svg aria-hidden="true" viewBox="{view}" width="{size}" height="{size}" fill="currentColor"><use href="#oct-{name}"></use></svg>')


@app.template_filter()
def md(text, media=None):
    parts = []
    for i, block in enumerate(str(escape(text or "")).split("```")):
        if i % 2:
            parts.append("<pre>" + block.partition("\n")[2] + "</pre>")
            continue
        for line in block.splitlines():
            line = re.sub(
                r"\[([^\]]+)\]\((/(?!/)[\w./-]+)\)", r'<a href="\2">\1</a>', line
            )
            line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", line)
            line = re.sub(r"`([^`]+)`", r"<code>\1</code>", line)
            # Preserve literal inline command arguments and allow copying them.
            line = re.sub(r"(?:webanything preview )?&lt;[^&]{1,90}&gt;",
                          lambda m: '<code>'+m[0]+'<button class="quiet" data-clipboard="'+m[0]+'" aria-label="Copy code">'+str(icon("copy",12))+'</button></code>', line)
            h = re.match(r"^(#{1,4}) (.*)", line)
            if h:
                n = len(h[1])
                parts.append(f"<h{n}>{h[2]}</h{n}>")
            elif line.startswith("- "):
                parts.append("<li>" + line[2:] + "</li>")
            elif line:
                parts.append("<p>" + line + "</p>")
    for image in reversed(media or []):
        parts.insert(image["position"],str(Markup('<img class="readme-media" src="/static/captured/{}" alt="{}" width="{}">').format(image["asset"],image["alt"],image["width"])))
    return Markup("".join(parts))


@app.template_filter()
def syntax(body, path):
    try:
        lexer = get_lexer_for_filename(path)
    except ClassNotFound:
        lexer = TextLexer()
    return Markup(highlight(body, lexer, HtmlFormatter(nowrap=True, noclasses=True)))


@app.template_filter()
def short(n):
    return (("%g" % (round(n / 1000, 1))) + "k") if n >= 1000 else str(n)


@app.template_filter()
def sha(rev):
    return hashlib.sha1(str(rev).encode()).hexdigest()[:7]


REPOS = """SELECT r.*,owner||'/'||r.name slug,u.avatar,
 (SELECT count(*) FROM subscriptions WHERE repo=r.id AND kind='star') starred,
 (SELECT count(*) FROM subscriptions WHERE repo=r.id AND kind='watch') watching,
 (SELECT count(*) FROM repos WHERE parent=r.id) forked
 FROM current_repos r JOIN users u ON r.owner=u.login """
THREADS = """SELECT t.*,
 (SELECT opened FROM ticket_metadata WHERE thread=t.id) opened,
 (SELECT checks FROM ticket_metadata WHERE thread=t.id) checks,
 owner||'/'||r.name slug,
 (SELECT group_concat(name) FROM thread_labels WHERE thread=t.id) tags,
 (SELECT count(*) FROM comments WHERE thread=t.id) replies
 FROM threads t JOIN repos r ON r.id=t.repo """
FILES = """SELECT f.path,c.id rev,c.body,c.message,c.author,c.created FROM files f JOIN commits c ON c.id=f.revision WHERE f.branch=? """
EVENTS = """SELECT e.*,u.avatar,r.owner||'/'||r.name slug FROM events e JOIN repos r ON r.id=e.repo JOIN users u ON u.login=e.actor """


def event(r, summary, url, reason=""):
    execute(
        "INSERT INTO events(repo,actor,summary,url,created) VALUES(?,?,?,?,?)",
        r["id"],
        ME,
        summary,
        url,
        today(),
    )
    if reason and prefs().get("notifications", "All activity") in (
        "All activity",
        reason,
    ):
        execute(
            "INSERT INTO notifications(repo,title,url,reason,created) VALUES(?,?,?,?,?)",
            r["id"],
            summary,
            url,
            reason,
            today(),
        )
    return redirect(url)


def repo(owner, name):
    r = require(REPOS + "WHERE owner=? AND r.name=?", owner, name)
    if request.method == "POST" and request.endpoint != "repository_policy" and prefs().get(f"repo-{r['id']}archive")=="1":
        abort(403, "This repository has been archived and is now read-only.")
    return r


def prefs():
    return dict(rows("SELECT key,value FROM preferences"))


@app.template_filter()
def relative_age(raw):
    from datetime import datetime
    try:
        days=(date.fromisoformat(today())-datetime.strptime(raw,"%b %d, %Y").date()).days
    except ValueError:
        return raw
    if days>340:
        return "last year" if days<730 else f"{days//365} years ago"
    if days>=45:
        return f"{round(days/30.44)} months ago"
    if days>=25:
        return "last month"
    return f"{days} days ago"


@app.template_global()
def reading_blocks(page):
    return [db.json.loads(row[0]) for row in rows(
        "SELECT content FROM reading_blocks WHERE page=? ORDER BY position",page)]


@app.context_processor
def common():
    catalog = rows(REPOS + "ORDER BY r.id")
    counts = {}
    if request.view_args and "owner" in request.view_args:
        counts = dict(
            rows(
                "SELECT kind,count(*) FROM threads t JOIN repos r ON t.repo=r.id WHERE owner=? AND name=? AND state='open' AND t.id NOT IN (SELECT thread FROM historical_threads) GROUP BY kind",
                request.view_args["owner"],
                request.view_args["name"],
            )
        )
    return dict(
        help_articles=rows("SELECT * FROM articles ORDER BY rowid"),
        following={x[0] for x in rows("SELECT login FROM follows")},
        news=[
            (
                "7 hours ago",
                "npm to end direct publishing with bypass-2FA tokens",
                "Package maintainers can review their publishing workflows and move to trusted publishing.",
            ),
            (
                "9 hours ago",
                "Package firewall now supports Python packages",
                "Dependency reviews now cover packages listed in Python project manifests.",
            ),
            (
                "2 days ago",
                "Decision models in GitHub Copilot",
                "Review model preferences in Copilot settings.",
            ),
            (
                "3 days ago",
                "GPT-6.3 Astra in GitHub Copilot",
                "Model availability depends on your organization settings.",
            ),
        ],
        stars=sum(x["starred"] for x in catalog),
        all_repos=catalog,
        nav_repos=catalog[:8],
        counts=counts,
        me=require("SELECT * FROM users WHERE login=?", ME),
        pref=prefs(),
        unread=one("SELECT count(*) FROM notifications WHERE seen=0 AND done=0")[0],
        here=request.full_path.rstrip("?"),
        q=value("q"),
        users={x["login"]: x for x in rows("SELECT * FROM users")},
    )


def back():
    path = value("return", "/")
    return redirect(path if re.match(r"^/(?![/\\])", path) else "/")


@app.post("/preferences/<key>")
def preference(key):
    execute("INSERT OR REPLACE INTO preferences VALUES(?,?)", key, field("value"))
    return back()


@app.get("/")
@app.get("/dashboard")
@app.get("/feed")
def home():
    if request.path == "/" and prefs().get("pin") == "Feed":
        return redirect("/feed")
    feed = request.path == "/feed"
    return render_template(
        "home.html",
        personal=rows(THREADS+"WHERE (author=? OR assignee=?) AND state='open' ORDER BY t.id DESC",ME,ME) if request.path=="/dashboard" else [],
        title="Feed" if feed else "Dashboard",
        feed=feed,
        repos=rows(REPOS + "ORDER BY CASE WHEN r.id>(SELECT max(repo) FROM pinned) THEN -r.id ELSE r.id END"),
        events=rows(EVENTS + "ORDER BY e.id DESC LIMIT 24"),
        pulls=rows(
            THREADS + "WHERE kind='pulls' AND state='open' ORDER BY t.id DESC LIMIT 5"
        ),
    )


@app.get("/explore")
def explore():
    return render_template(
        "explore.html",
        title="Explore",
        page="explore",
        items=rows(REPOS + "ORDER BY r.id NOT IN (11,12),r.id"),
        trending=rows(REPOS + "WHERE r.id BETWEEN 13 AND 16"),
    )


@app.get("/collections")
def collections():
    return render_template(
        "collections.html",
        title="Collections",
        page="collections",
        groups=rows(
            "SELECT topic, count(*) n FROM topics GROUP BY topic HAVING n>1 ORDER BY n DESC"
        ),
        items=rows(
            REPOS
            + "JOIN subscriptions s ON s.repo=r.id WHERE s.login=? AND s.kind='star'",
            ME,
        ),
    )


@app.get("/search")
@app.get("/repos")
@app.get("/trending")
@app.get("/topics")
@app.get("/topics/<topic>")
def directory(topic=None):
    page = request.path.split("/")[1]
    query = value("q", value("keyword"))
    like = "%" + query + "%"
    kind = value("type", "repositories").lower()
    items = rows(
        REPOS
        + """WHERE (owner||'/'||r.name LIKE ? OR description LIKE ? OR language LIKE ?)
        AND (?='' OR EXISTS (SELECT 1 FROM topics WHERE repo=r.id AND topic=?))
        AND (?='' OR language=?)"""
        + (
            " ORDER BY stars DESC"
            if page == "trending" or value("sort") == "stars"
            else " ORDER BY r.id DESC"
        ),
        like,
        like,
        like,
        topic or "",
        topic or "",
        value("language"),
        value("language"),
    )
    if kind in ("issues", "pulls"):
        items = rows(
            THREADS
            + 'WHERE kind=? AND (title LIKE ? OR body LIKE ? OR owner||"/"||r.name LIKE ?) ORDER BY t.id DESC',
            kind,
            like,
            like,
            like,
        )
    if kind == "users":
        items = rows(
            "SELECT * FROM users WHERE login LIKE ? OR name LIKE ? OR bio LIKE ?",
            like,
            like,
            like,
        )
    if kind == "code":
        items = rows(
            """SELECT r.owner||'/'||r.name slug,f.path,c.body FROM files f JOIN commits c ON c.id=f.revision
            JOIN branches b ON f.branch=b.id JOIN repos r ON r.id=b.repo WHERE b.name='main' AND (c.body LIKE ? OR f.path LIKE ?)""",
            like,
            like,
        )
    return render_template(
        "directory.html",
        title={"repos": "Repositories", "search": "Search results"}.get(
            page, page.title()
        ),
        page=page,
        topic=topic,
        kind=kind,
        items=items,
        q=query,
        trending=rows(REPOS + "WHERE r.id BETWEEN 13 AND 16"),
        topics=rows(
            "SELECT topic,count(*) n FROM topics GROUP BY topic ORDER BY n DESC,topic"
        ),
    )


@app.route("/new", methods=["GET", "POST"])
def new():
    if request.method == "GET":
        return render_template("new.html", title="New repository")
    name = identifier("name")
    owner = value("owner", ME)
    if owner not in (ME, "china-qijizhifeng") or name.lower() in (
        "settings",
        "repositories",
        "stars",
    ):
        abort(400)
    rid = db.repository(
        g.db,
        owner,
        name,
        value("description")[:350],
        value("visibility", "Public"),
        algorithm=value("algorithm", "SHA-1"),
    )
    bid = db.branch(g.db, rid, "main")
    for key, path, body in [
        ("readme", "README.md", "# " + name + "\n\n" + value("description")),
        (
            "ignore",
            ".gitignore",
            "__pycache__/\n.venv/"
            if value("ignore") == "Python"
            else "node_modules/\ndist/",
        ),
        ("license", "LICENSE", value("license") + "\nCopyright " + owner),
    ]:
        if value(key):
            db.commit(g.db, bid, path, body, "Initial commit", ME, today())
    return event(dict(id=rid), "created " + name, f"/{owner}/{name}")


@app.route("/settings", methods=["GET", "POST"])
@app.route("/settings/<path:tab>", methods=["GET", "POST"])
def settings(tab="profile"):
    if tab == "copilot/features":
        tab = "copilot"
    if tab not in (
        "profile",
        "appearance",
        "notifications",
        "education/benefits",
        "copilot",
    ):
        abort(404)
    if request.method == "POST":
        if tab == "appearance":
            execute("UPDATE users SET theme=? WHERE login=?", field("theme"), ME)
        elif tab == "profile":
            execute(
                "UPDATE users SET name=?,bio=?,location=? WHERE login=?",
                field("name"),
                value("bio"),
                value("location"),
                ME,
            )
        else:
            execute(
                "INSERT OR REPLACE INTO preferences VALUES(?,?)",
                tab,
                field("selection"),
            )
        return redirect(request.path + "?saved=1")
    return render_template("account_options.html" if tab in ("copilot","education/benefits") else "profile.html", title="Settings", tab=tab,
        options=rows("SELECT * FROM options WHERE scope='copilot' AND section IN ('Features','Privacy')"))


@app.get("/notifications")
def notifications():
    notes = rows(
        """SELECT n.*,owner||'/'||r.name slug FROM notifications n JOIN repos r ON n.repo=r.id
        WHERE (title LIKE ? OR owner||'/'||r.name LIKE ?) ORDER BY n.id DESC""",
        *(["%" + value("q") + "%"] * 2),
    )
    view = value("view", "Inbox")
    notes = [
        n
        for n in notes
        if (
            n["saved"]
            if view == "Saved"
            else n["done"]
            if view == "Done"
            else not n["done"] and view in ("Inbox", n["reason"])
        )
        and (not value("unread") or not n["seen"])
    ]
    if value("sort") == "oldest":
        notes.reverse()
    if value("group") == "repository":
        notes.sort(key=lambda n: n["slug"])
    return render_template(
        "notifications.html",
        title="Notifications",
        notes=notes,
        view=view,
        filters=rows("SELECT * FROM preferences WHERE key LIKE 'filter-%'"),
    )


@app.post("/notifications/update")
def update_notes():
    action = field("action")
    col = {
        "read": "seen",
        "unread": "seen",
        "save": "saved",
        "unsave": "saved",
        "done": "done",
        "restore": "done",
        "open": "seen",
    }.get(action)
    ids = request.form.getlist("id")
    if not col or not ids:
        abort(400)
    for i in ids:
        note = require("SELECT * FROM notifications WHERE id=?", i)
        execute(
            f"UPDATE notifications SET {col}=? WHERE id=?",
            action not in ("unread", "unsave", "restore"),
            i,
        )
    return redirect(note["url"]) if action == "open" else back()


@app.get("/issues")
@app.get("/issues/<view>")
@app.get("/pulls")
@app.get("/pulls/<view>")
def inbox(view=None):
    kind = request.path.split("/")[1]
    view = view or ("assigned" if kind == "issues" else "inbox")
    filters = {
        "assigned": ("assignee=?", ME),
        "authored": ("author=?", ME),
        "created": ("author=?", ME),
        "mentioned": ("body LIKE ?", "%@" + ME + "%"),
        "involves": ("author=? OR assignee=? OR t.id IN (SELECT thread FROM comments WHERE author=?)", ME, ME, ME),
        "reviews": ("assignee=?", ME),
        "inbox": ("author=? OR assignee=?", ME, ME),
        "recent": ("1",),
    }
    if view not in filters:
        abort(404)
    cond, *args = filters[view]
    items = rows(
        THREADS + "WHERE t.id NOT IN (SELECT thread FROM historical_threads) AND kind=? AND (" + cond + ") ORDER BY t.id DESC", kind, *args
    )
    return listing(kind, items, view=view)


def listing(kind, items, r=None, view=None):
    state = value("state", "open")
    query = value("q")
    for term in query.split():
        if term.startswith(("is:", "state:")) and term.split(":")[1] in (
            "open",
            "closed",
            "merged",
        ):
            state = term.split(":")[1]
        elif term=="assignee:none":
            items=[x for x in items if not x["assignee"]]
        elif term.startswith("milestone:"):
            milestone=term.partition(":")[2]
            assignments=dict(rows("SELECT thread, milestone FROM ticket_milestones"))
            items=[x for x in items if str(assignments.get(x["id"],"none"))==milestone]
        elif term=="project:none":
            # No project links exist in the captured ticket lists.
            continue
        elif term.startswith("review:"):
            verdict=term.split(":",1)[1]
            reviews=dict(rows("SELECT thread,verdict FROM comments WHERE verdict IN ('Approve','Request changes') ORDER BY id"))
            target={"approved":"Approve","changes_requested":"Request changes"}.get(verdict)
            items=[x for x in items if reviews.get(x["id"])==target]
        elif term.startswith(("assignee:", "author:", "repo:")):
            key, _, needle = term.partition(":")
            column = "slug" if key == "repo" else key
            items = [
                x for x in items if x[column] == (ME if needle == "@me" else needle)
            ]
        elif term.startswith("label:"):
            items = [x for x in items if term[6:] in (x["tags"] or "").split(",")]
        elif term.startswith("#") and term[1:].isdigit():
            items = [x for x in items if str(x["number"]) == term[1:]]
        elif ":" not in term:
            items = [
                x
                for x in items
                if term.lower()
                in (x["title"] + " " + x["body"] + " " + x["slug"]).lower()
            ]
    if value("who") in ("assigned","reviews"):
        items=[i for i in items if i["assignee"]==ME]
    if value("who") in ("created","authored"):
        items=[i for i in items if i["author"]==ME]
    if value("who")=="mentioned":
        items=[i for i in items if "@"+ME in i["body"]]
    if value("who")=="involves":
        participants={x[0] for x in rows("SELECT thread FROM comments WHERE author=?",ME)}
        items=[i for i in items if i["id"] in participants or i["author"]==ME]
    if value("label"):
        items = [x for x in items if value("label") in (x["tags"] or "").split(",")]
    if value("repo"):
        items = [x for x in items if x["slug"] == value("repo")]
    if not r and kind=="pulls":
        items.sort(key=lambda x: x["opened"]=="Jul 17")
    if r and r["slug"]=="china-qijizhifeng/Web-Anything" and kind=="pulls":
        order={n:i for i,n in enumerate((12,10,8,6,5,4,2,3,1))}
        items.sort(key=lambda x:order.get(x["number"],-1))
    if value("sort") == "oldest" or "sort:created-asc" in query:
        items.reverse()
    return render_template(
        "listing.html",
        title="Issues" if kind == "issues" else "Pull requests",
        kind=kind,
        view=view,
        r=r,
        tab=kind,
        items=items,
        authors=sorted({i["author"] for i in items}),
        milestones=rows("SELECT * FROM milestones WHERE repo=? AND state='open' ORDER BY id",r["id"]) if r else [],
        state=state,
        labels=rows("SELECT * FROM labels WHERE repo=?", r["id"]) if r else [],
        repos=rows(REPOS),
        saved=rows("SELECT * FROM preferences WHERE key LIKE ?", kind + "-%"),
    )


@app.get("/<login>")
def profile(login):
    user = require("SELECT * FROM users WHERE login=?", login)
    tab = value("tab", "overview")
    return render_template(
        "profile.html",
        title=login,
        user=user,
        tab=tab,
        items=rows(
            REPOS
            + (
                "JOIN subscriptions s ON s.repo=r.id WHERE s.login=? AND s.kind='star'"
                if tab == "stars"
                else """WHERE owner=? ORDER BY
                    coalesce((SELECT value FROM preferences WHERE key='pinrepo-'||r.id),
                    (SELECT cast(pin as text) FROM overview WHERE repo=r.id),'0') DESC,r.id"""
                if tab=="overview" and login==ME else "WHERE owner=?"
            ),
            login,
        ),
        activity=rows(EVENTS + "WHERE actor=? ORDER BY e.id DESC", login),
    )


@app.get("/<owner>/<name>")
@app.get("/<owner>/<name>/tree/<ref>")
@app.get("/<owner>/<name>/tree/<ref>/<path:path>")
@app.get("/<owner>/<name>/blob/<ref>/<path:path>")
@app.get("/<owner>/<name>/edit/<ref>/<path:path>")
@app.get("/<owner>/<name>/new/<ref>")
@app.get("/<owner>/<name>/commit/<int:revision>")
def code(owner, name, ref="main", path="", revision=None):
    r = repo(owner, name)
    b = require("SELECT * FROM branches WHERE repo=? AND name=?", r["id"], ref)
    parts = request.path.split("/")
    mode = parts[3] if len(parts) > 3 else "tree"
    files = rows(FILES + "ORDER BY lower(f.path)", b["id"])
    entries = {}
    file = None
    prefix = path + "/" if path else ""
    for f in files:
        if f["path"] == path or f["path"] == prefix + "README.md":
            file = f
        if f["path"].startswith(prefix):
            child, sep, _ = f["path"][len(prefix) :].partition("/")
            entries[child] = dict(f, folder=bool(sep), link=prefix + child)
    if mode in ("blob", "edit") and file and file["path"] != path:
        abort(404)
    if mode == "commit":
        file = require(
            "SELECT c.*,c.id rev FROM commits c JOIN branches b ON c.branch=b.id WHERE c.id=? AND b.repo=?",
            revision,
            r["id"],
        )
        path = file["path"]
    if (mode in ("blob", "edit") and not file) or (
        path and mode == "tree" and not entries
    ):
        abort(404)
    index = rows("SELECT * FROM directory_entries WHERE repo=? ORDER BY id",r["id"]) if mode=="tree" and not path and ref=="main" else []
    project = one("SELECT * FROM project_shells WHERE repo=?", r["id"]) if mode=="tree" and not path else None
    return render_template(
        "code.html",
        project=project,
        contributors=[f["author"] for f in rows("SELECT DISTINCT author FROM commits WHERE branch=? ORDER BY author",b["id"])] if project else [],
        collaborators=rows("SELECT login FROM project_invites WHERE repo=? ORDER BY login",r["id"]) if project else [],
        star_lists=rows("SELECT title FROM project_lists WHERE repo=? ORDER BY title",r["id"]) if project else [],
        fresh_commits=one("SELECT count(*) FROM commits WHERE branch=? AND id>?",b["id"],project["baseline"])[0] if project else 0,
        directory_index=index,
        overview=one("SELECT * FROM overview WHERE repo=?",r["id"]) if index else None,
        public_topics=rows("SELECT DISTINCT topic FROM overview_topics WHERE repo=?",r["id"]) if index else [],
        
        media=rows("SELECT * FROM readme_media WHERE repo=? ORDER BY position",r["id"]),
        upstream=one(REPOS+"WHERE r.id=?",7) if r["slug"]=="octomori/lmms-eval-fork" else None,
        languages=rows("SELECT * FROM languages WHERE repo=?",r["id"]),
        r=r,
        parent=one(REPOS + "WHERE r.id=?", r["parent"]),
        commit_count=one(
            "SELECT count(*) FROM commits c JOIN branches b ON c.branch=b.id WHERE b.repo=?",
            r["id"],
        )[0],
        title=name,
        tab="code",
        mode=mode,
        ref=ref,
        path=path,
        file=file,
        files=files,
        branch_paths={
            x["name"]
            for x in rows(
                """SELECT DISTINCT b.name FROM branches b JOIN files f ON b.id=f.branch WHERE repo=? AND (f.path=? OR instr(f.path,?)=1)""",
                r["id"],
                path,
                path + "/",
            )
        },
        branches=rows("SELECT * FROM branches WHERE repo=?", r["id"]),
        entries=sorted(entries.items(), key=lambda a: not a[1]["folder"]),
        latest=max(files, key=lambda x: x["rev"], default=None),
        topics=rows("SELECT topic FROM topics WHERE repo=?", r["id"]),
        releases=rows("SELECT * FROM releases WHERE repo=? ORDER BY id DESC", r["id"]),
    )


@app.get("/<owner>/<name>/archive/<ref>.zip")
def archive(owner, name, ref):
    r = repo(owner, name)
    b = require("SELECT id FROM branches WHERE repo=? AND name=?", r["id"], ref)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for f in rows(FILES, b[0]):
            z.writestr(name + "-" + ref + "/" + f["path"], f["body"])
    out.seek(0)
    return send_file(out, download_name=name + "-" + ref + ".zip", as_attachment=True)


def validate(r, branch, rev, attempt=1):
    errors = []
    for f in rows(FILES, branch):
        if f["path"].endswith(".py"):
            try:
                ast.parse(f["body"])
            except (ValueError, SyntaxError, RecursionError) as exc:
                errors.append(f["path"] + ": " + str(exc))
    return db.run(g.db, r["id"], rev, today(), attempt, "\n".join(errors))


@app.post("/<owner>/<name>/manage/<action>")
def manage(owner, name, action):
    r = repo(owner, name)
    rid = r["id"]
    root = "/" + r["slug"]
    if action in ("watch", "star"):
        if (
            execute(
                "DELETE FROM subscriptions WHERE repo=? AND login=? AND kind=?",
                rid,
                ME,
                action,
            ).rowcount
            == 0
        ):
            execute("INSERT INTO subscriptions VALUES(?,?,?)", rid, ME, action)
            execute(
                "INSERT INTO events(repo,actor,summary,url,created) VALUES(?,?,?,?,?)",
                rid,
                ME,
                "starred " + name if action == "star" else "started watching " + name,
                root,
                today(),
            )
        if action=="star" and r["starred"]:
            execute("DELETE FROM project_lists WHERE repo=?",rid)
        return back()
    if action == "detach":
        if r["owner"] != ME or not r["parent"]:
            abort(409, "This repository is not your fork.")
        execute("UPDATE repos SET parent=NULL WHERE id=?", rid)
        return event(r, "detached " + name, root)
    if action == "fork":
        existing = one("SELECT name FROM repos WHERE parent=? AND owner=?", rid, ME)
        if existing:
            return redirect("/" + ME + "/" + existing[0])
        target = name
        while one("SELECT id FROM repos WHERE owner=? AND name=?", ME, target):
            target += "-fork"
        copy = db.repository(
            g.db,
            ME,
            target,
            r["description"],
            r["visibility"],
            r["language"],
            parent=rid,
        )
        for b in rows("SELECT * FROM branches WHERE repo=?", rid):
            dest = db.branch(g.db, copy, b["name"])
            for file in rows(FILES, b["id"]):
                db.commit(
                    g.db,
                    dest,
                    file["path"],
                    file["body"],
                    file["message"],
                    file["author"],
                    file["created"],
                )
        execute(
            """INSERT INTO branch_origins
            SELECT other.id,f.path,f.revision FROM branches other
            JOIN branches m ON other.repo=m.repo
            JOIN files f ON m.id=f.branch
            WHERE m.name='main' AND other.name!='main' AND m.repo=?""",
            copy,
        )
        execute("INSERT INTO topics SELECT ?,topic FROM topics WHERE repo=?", copy, rid)
        return event(dict(id=copy), "forked " + r["slug"], "/" + ME + "/" + target)
    if action == "bulk":
        for tid in request.form.getlist("ticket"):
            execute("UPDATE threads SET state=? WHERE id=? AND repo=? AND state!='merged'",
                    "closed" if value("operation")=="close" else "open",tid,rid)
        return back()
    if action == "settings":
        execute(
            "UPDATE repos SET description=?,visibility=? WHERE id=?",
            value("description"),
            field("visibility"),
            rid,
        )
        return redirect(root + "/settings?saved=1")
    if action == "label":
        execute(
            "INSERT INTO labels VALUES(?,?,?)",
            rid,
            field("name"),
            value("color", "0969da").strip("#"),
        )
        return redirect(root + "/labels")
    ref = value("ref", "main")
    bid = require("SELECT id FROM branches WHERE repo=? AND name=?", rid, ref)[0]
    if action == "branch":
        newname = identifier("branch")
        db.branch(g.db, rid, newname, bid)
        return redirect(root + "/tree/" + newname)
    if action == "commit":
        path = field("path")
        if any(
            p in ("", ".", "..") or not re.fullmatch(r"[\w. +@-]+", p)
            for p in path.split("/")
        ):
            abort(400, "Invalid file path")
        if any(
            p["path"].startswith(path + "/") or path.startswith(p["path"] + "/")
            for p in rows("SELECT path FROM files WHERE branch=?", bid)
        ):
            abort(409, "A file and directory cannot have the same path.")
        if value("new") and one(
            "SELECT 1 FROM files WHERE branch=? AND path=?", bid, path
        ):
            abort(409, "File already exists")
        rev = db.commit(
            g.db,
            bid,
            path,
            request.form.get("body", ""),
            value("message") or "Update " + path,
            ME,
            today(),
        )
        validate(r, bid, rev)
        return event(r, "committed " + path, root + "/blob/" + ref + "/" + path)
    if action == "release":
        tag = identifier("tag")
        execute(
            "INSERT INTO releases(repo,tag,title,body,revision) VALUES(?,?,?,?,(SELECT max(revision) FROM files WHERE branch=?))",
            rid,
            tag,
            field("title"),
            value("body"),
            bid,
        )
        return event(r, "released " + tag, root + "/releases/tag/" + tag, "release")
    if action == "rerun":
        run = require("SELECT * FROM runs WHERE repo=? AND id=?", rid, field("run"))
        source = require("SELECT branch FROM commits WHERE id=?", run["revision"])[0]
        runid = validate(r, source, run["revision"], run["attempt"] + 1)
        return event(
            r, "re-ran ci", root + "/actions/runs/" + str(runid), "ci activity"
        )
    abort(404)


@app.get("/<owner>/<name>/issues")
@app.get("/<owner>/<name>/pulls")
def tickets(owner, name):
    r = repo(owner, name)
    kind = request.path.split("/")[-1]
    return listing(
        kind,
        rows(THREADS + "WHERE repo=? AND kind=? AND t.id NOT IN (SELECT thread FROM historical_threads) ORDER BY number DESC", r["id"], kind),
        r,
    )


@app.route("/<owner>/<name>/issues/new", methods=["GET", "POST"])
@app.route("/<owner>/<name>/compare", methods=["GET", "POST"])
def compose(owner, name):
    r = repo(owner, name)
    rid = r["id"]
    kind = "issues" if request.path.endswith("/new") else "pulls"
    branches = rows("SELECT * FROM branches WHERE repo=? AND name!='main'", rid)
    if request.method == "GET":
        return render_template(
            "thread.html",
            r=r,
            tab=kind,
            title="New issue" if kind == "issues" else "New pull request",
            branches=branches,
            milestones=rows("SELECT * FROM milestones WHERE repo=? AND state='open' ORDER BY id",rid),
            labels=rows("SELECT * FROM labels WHERE repo=?", rid),
        )
    number = one("SELECT coalesce(max(number),0)+1 FROM threads WHERE repo=?", rid)[0]
    head = base = None
    if kind == "pulls":
        head = require(
            "SELECT id FROM branches WHERE repo=? AND name=? AND name!='main'",
            rid,
            field("head"),
        )[0]
        base = one(
            "SELECT max(revision) FROM files f JOIN branches b ON f.branch=b.id WHERE b.repo=? AND b.name='main'",
            rid,
        )[0]
    tid = execute(
        "INSERT INTO threads(repo,number,kind,title,body,author,assignee,head,base_rev) VALUES(?,?,?,?,?,?,?,?,?)",
        rid,
        number,
        kind,
        field("title"),
        value("body"),
        ME,
        ME if value("assign") else None,
        head,
        base,
    ).lastrowid
    if value("milestone"):
        execute("INSERT INTO ticket_milestones SELECT ?,id FROM milestones WHERE id=? AND repo=? AND state='open'",tid,field("milestone"),rid)
    set_labels(tid, rid)
    return event(
        r,
        "opened " + field("title"),
        "/" + r["slug"] + ("/issues/" if kind == "issues" else "/pull/") + str(number),
        "Participating",
    )


def set_labels(tid, rid):
    execute("DELETE FROM thread_labels WHERE thread=?", tid)
    for label in request.form.getlist("label"):
        if one("SELECT 1 FROM labels WHERE repo=? AND name=?", rid, label):
            execute("INSERT OR IGNORE INTO thread_labels VALUES(?,?)", tid, label)


@app.route("/<owner>/<name>/issues/<int:number>", methods=["GET", "POST"])
@app.route("/<owner>/<name>/pull/<int:number>", methods=["GET", "POST"])
@app.get("/<owner>/<name>/pull/<int:number>/files")
def thread(owner, name, number):
    r = repo(owner, name)
    rid = r["id"]
    kind = "issues" if request.path.split("/")[3] == "issues" else "pulls"
    t = require(THREADS + "WHERE repo=? AND number=? AND kind=?", rid, number, kind)
    tid = t["id"]
    changes = []
    conflicts = []
    head = None
    if kind == "pulls" and t["head"]:
        main = require("SELECT id FROM branches WHERE repo=? AND name='main'", rid)[0]
        head = require("SELECT name FROM branches WHERE id=?", t["head"])[0]
        merged = t["state"] == "merged"
        edits = (
            rows(
                """SELECT m.path,m.before,c.body,c.id rev FROM merged_files m
            JOIN commits c ON c.id=m.after WHERE m.thread=?""",
                tid,
            )
            if merged
            else rows(FILES + "AND c.branch=f.branch", t["head"])
        )
        for f in edits:
            old = (
                one("SELECT id rev,body FROM commits WHERE id=?", f["before"])
                if merged
                else one(FILES + "AND f.path=?", main, f["path"])
            )
            before = old["body"] if old else ""
            if before == f["body"]:
                continue
            origin = one(
                "SELECT revision FROM branch_origins WHERE branch=? AND path=?",
                t["head"],
                f["path"],
            )
            if not merged and old and (not origin or old["rev"] != origin[0]):
                conflicts.append(f["path"])
            diff = list(
                difflib.unified_diff(
                    before.splitlines(), f["body"].splitlines(), lineterm=""
                )
            )
            changes.append(dict(f, diff=diff[2:], previous=old["rev"] if old else None))
    if request.method == "POST":
        action = field("action")
        if action in ("close", "reopen") and t["state"] != "merged":
            execute(
                "UPDATE threads SET state=? WHERE id=?",
                "closed" if action == "close" else "open",
                tid,
            )
        elif action == "labels":
            set_labels(tid, rid)
            execute(
                "UPDATE threads SET assignee=? WHERE id=?",
                ME if value("assign") else None,
                tid,
            )
        elif action == "merge" and head:
            if conflicts or not changes or t["state"] != "open":
                abort(409, "This branch cannot be merged automatically.")
            for f in changes:
                execute(
                    "INSERT INTO merged_files VALUES(?,?,?,?)",
                    tid,
                    f["path"],
                    f["previous"],
                    f["rev"],
                )
                rev = db.commit(
                    g.db,
                    main,
                    f["path"],
                    f["body"],
                    f"Merge pull request #{number} from {head}",
                    ME,
                    today(),
                )
                execute(
                    "INSERT OR REPLACE INTO branch_origins VALUES(?,?,?)",
                    t["head"],
                    f["path"],
                    rev,
                )
            validate(r, main, rev)
            execute("UPDATE threads SET state='merged' WHERE id=?", tid)
        elif action == "comment":
            execute(
                "INSERT INTO comments(thread,author,body,verdict,created) VALUES(?,?,?,?,?)",
                tid,
                ME,
                field("body"),
                value("verdict", "Comment"),
                today(),
            )
        else:
            abort(400)
        return event(
            r,
            {
                "comment": "commented on",
                "labels": "updated",
                "merge": "merged",
                "close": "closed",
                "reopen": "reopened",
            }[action]
            + " #"
            + str(number)
            + " "
            + t["title"],
            request.path,
            "Participating",
        )
    return render_template(
        "thread.html",
        title=t["title"],
        tab=kind,
        r=r,
        t=t,
        changes=changes,
        conflicts=conflicts,
        head=head,
        labels=rows("SELECT * FROM labels WHERE repo=?", rid),
        comments=rows("SELECT * FROM comments WHERE thread=? ORDER BY id", tid),
    )


@app.get("/<owner>/<name>/actions")
@app.get("/<owner>/<name>/actions/runs/<int:runid>")
@app.get("/<owner>/<name>/releases")
@app.get("/<owner>/<name>/releases/new")
@app.get("/<owner>/<name>/releases/tag/<tag>")
@app.get("/<owner>/<name>/graphs/commit-activity")
@app.get("/<owner>/<name>/network/dependencies")
@app.get("/<owner>/<name>/<section>")
def sections(owner, name, section=None, runid=None, tag=None):
    r = repo(owner, name)
    rid = r["id"]
    section = section or request.path.split("/")[3]
    if section not in (
        "settings",
        "labels",
        "stargazers",
        "forks",
        "watchers",
        "branches",
        "tags",
        "commits",
        "actions",
        "releases",
        "graphs",
        "network",
        "discussions",
        "projects",
        "security",
        "agents",
    ):
        abort(404)
    run = (
        require("SELECT * FROM runs WHERE repo=? AND id=?", rid, runid)
        if runid
        else None
    )
    if tag:
        require("SELECT id FROM releases WHERE repo=? AND tag=?", rid, tag)
    special=r["owner"]=="china-qijizhifeng" and section in ("forks","graphs","network","settings","stargazers")
    return render_template(
        "repository_admin.html" if special else "sections.html",
        options=rows("SELECT * FROM options WHERE scope='repository'"),
        community=rows("SELECT * FROM community WHERE repo=?",rid),
        weekly=rows("SELECT * FROM weekly_commits WHERE repo=?",rid),
        r=r,
        tab=section,
        title=section.title(),
        run=run,
        tag=tag,
        jobs=rows("SELECT * FROM jobs WHERE run=?", runid),
        runs=rows("SELECT * FROM runs WHERE repo=? ORDER BY id DESC", rid),
        labels=rows("SELECT * FROM labels WHERE repo=?", rid),
        forks=rows(REPOS + "WHERE parent=?", rid),
        members=rows(
            "SELECT login FROM subscriptions WHERE repo=? AND kind=?",
            rid,
            "star" if section == "stargazers" else "watch",
        ),
        releases=rows(
            "SELECT * FROM releases WHERE repo=? AND (? IS NULL OR tag=?) ORDER BY id DESC",
            rid,
            tag,
            tag,
        ),
        branches=rows("SELECT * FROM branches WHERE repo=?", rid),
        commits=rows(
            "SELECT c.*,b.name FROM commits c JOIN branches b ON b.id=c.branch WHERE b.repo=? ORDER BY c.id DESC",
            rid,
        ),
        issues=rows(THREADS + "WHERE repo=? AND kind='issues'", rid),
    )


@app.get("/projects")
@app.get("/discussions")
@app.get("/changelog")
@app.get("/events")
def activity():
    page = request.path.split("/")[1]
    return render_template(
        "activity.html",
        title=page.title(),
        page=page,
        events=rows(EVENTS + "ORDER BY e.id DESC"),
        items=rows(THREADS + "WHERE kind='issues' ORDER BY t.id DESC"),
    )


@app.get("/help")
def docs(article=""):
    return render_template("docs.html", title="GitHub Docs", article=article)


@app.route("/codespaces", methods=["GET", "POST"])
def codespaces():
    if request.method == "POST":
        if value("remove"):
            if not execute(
                "DELETE FROM workspaces WHERE id=?", field("remove")
            ).rowcount:
                abort(404)
        else:
            bid = require(
                "SELECT id FROM branches WHERE repo=? AND name='main'", field("repo")
            )[0]
            execute(
                "INSERT INTO workspaces(branch,created,starter) VALUES(?,?,?)", bid, today(), value("starter") or None
            )
        return redirect("/codespaces")
    return render_template(
        "workspaces.html",
        title="Codespaces",
        starters=rows("SELECT * FROM starters"),
        spaces=rows("""
        SELECT w.id,w.starter,w.created,b.name ref,r.owner||'/'||r.name slug,r.id rid
        FROM workspaces w JOIN branches b ON w.branch=b.id JOIN repos r ON r.id=b.repo"""),
    )


@app.get("/security")
def security():
    return render_template(
        "security.html",
        title="Security and quality",
        runs=rows("""
        SELECT a.*,owner||'/'||r.name slug FROM runs a JOIN repos r ON r.id=a.repo
        WHERE a.status='failure' ORDER BY a.id DESC"""),
    )


@app.get("/marketplace")
@app.get("/mcp")
def tools():
    mcp = request.path == "/mcp"
    listings = (
        [
            ("Repository reader", "Search source files", "/search?type=code"),
            ("Issue tracker", "Browse recent issues", "/issues/recent"),
            ("Pull request review", "Open review requests", "/pulls/reviews"),
        ]
        if mcp
        else [
            (
                "Code search",
                "Find symbols and files across repositories",
                "/search?type=code",
            ),
            ("Continuous integration", "Review failed workflow runs", "/security"),
            ("Project management", "Organize issues by status", "/projects"),
        ]
    )
    return render_template(
        "tools.html",
        title="MCP Registry" if mcp else "Marketplace",
        listings=[x for x in listings if value("q").lower() in " ".join(x).lower()],
    )


@app.get("/features/copilot/plans")
def plans():
    return render_template("plans.html", title="GitHub Copilot")


from modules import wave2_a, wave2_b, wave2_c, inventory

for shard in (wave2_a, wave2_b, wave2_c):
    shard.install(app, lambda: g.db)

inventory.install(app, lambda: g.db)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5210")))
