"""Feishu Mobile App Surface (/m) — Authentic 390px iOS/Android Feishu layout on shared SQLite."""

from __future__ import annotations

from flask import Blueprint, abort, render_template, request

from db import get_conn

mobile_bp = Blueprint("mobile", __name__, url_prefix="/m")


def _helpers():
    from app import WEEK_DAYS, WORKPLACE_APPS, _load_conversations, _load_messages, get_current_user, parse_bitable
    return WEEK_DAYS, WORKPLACE_APPS, _load_conversations, _load_messages, get_current_user, parse_bitable


@mobile_bp.route("/")
@mobile_bp.route("")
def mobile_messages():
    _, _, _load_conversations, _, _, _ = _helpers()
    conn = get_conn()
    try:
        convs = _load_conversations(conn)
        pinned_convs = [c for c in convs if c["is_pinned"]]
        return render_template("mobile/home.html", m_tab="messenger", conversations=convs, pinned_convs=pinned_convs)
    finally:
        conn.close()


@mobile_bp.route("/chat/<int:conv_id>")
def mobile_chat(conv_id: int):
    _, _, _load_conversations, _load_messages, _, _ = _helpers()
    conn = get_conn()
    try:
        convs = _load_conversations(conn)
        conv = next((c for c in convs if c["id"] == conv_id), None)
        if not conv:
            abort(404)
        msgs = _load_messages(conn, conv_id)
        return render_template("mobile/chat.html", m_tab="messenger", conv=conv, messages=msgs)
    finally:
        conn.close()


@mobile_bp.route("/docs")
def mobile_docs():
    tab = request.args.get("tab", "recent").strip()
    conn = get_conn()
    try:
        sql = """SELECT d.*, u.name AS owner_name,
                        (SELECT COUNT(*) FROM doc_comments c WHERE c.doc_id = d.id AND c.is_resolved = 0) AS open_comments
                 FROM docs d JOIN users u ON u.uid = d.owner_uid"""
        if tab == "starred":
            sql += " WHERE d.is_starred = 1"
        elif tab == "bitable":
            sql += " WHERE d.doc_type = 'bitable'"
        elif tab == "wiki":
            sql += " WHERE d.folder LIKE '%知识库%'"
        elif tab == "minutes":
            sql += " WHERE d.doc_type = 'minutes'"
        sql += " ORDER BY d.is_pinned DESC, d.updated_at DESC"
        docs = [dict(r) for r in conn.execute(sql).fetchall()]
        return render_template("mobile/docs.html", m_tab="docs", docs=docs, active_tab=tab)
    finally:
        conn.close()


@mobile_bp.route("/docs/<doc_id>")
def mobile_doc_editor(doc_id: str):
    _, _, _, _, _, parse_bitable = _helpers()
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT d.*, u.name AS owner_name FROM docs d JOIN users u ON u.uid = d.owner_uid WHERE d.id = ?",
            (doc_id,),
        ).fetchone()
        if not row:
            abort(404)
        doc = dict(row)
        comments = [
            dict(r)
            for r in conn.execute(
                """SELECT c.*, u.name AS author_name, u.avatar_bg, u.avatar_text, u.avatar_url
                   FROM doc_comments c JOIN users u ON u.uid = c.author_uid
                   WHERE c.doc_id = ? ORDER BY c.is_resolved ASC, c.created_at DESC""",
                (doc_id,),
            ).fetchall()
        ]
        return render_template("mobile/doc_editor.html", m_tab="docs", doc=doc, bitable_rows=parse_bitable(doc), comments=comments)
    finally:
        conn.close()


@mobile_bp.route("/calendar")
def mobile_calendar():
    WEEK_DAYS, _, _, _, _, _ = _helpers()
    day_arg = (request.args.get("day") or "2026-12-08").strip()
    conn = get_conn()
    try:
        events = [
            dict(r)
            for r in conn.execute(
                """SELECT e.*, u.name AS organizer_name
                   FROM calendar_events e JOIN users u ON u.uid = e.organizer_uid
                   WHERE e.day_str = ? ORDER BY e.start_hour ASC""",
                (day_arg,),
            ).fetchall()
        ]
        all_days_counts = {
            r["day_str"]: r["cnt"]
            for r in conn.execute("SELECT day_str, COUNT(*) AS cnt FROM calendar_events GROUP BY day_str").fetchall()
        }
        return render_template("mobile/calendar.html", m_tab="calendar", active_day=day_arg, events=events, day_counts=all_days_counts)
    finally:
        conn.close()


def _mobile_app_href(web_href: str) -> str:
    h = (web_href or "").strip()
    if h.startswith("/base"):
        return "/m/docs?tab=bitable"
    if h.startswith("/approvals"):
        return "/m/approvals"
    if h.startswith("/wiki"):
        return "/m/docs?tab=wiki"
    if h.startswith("/okr"):
        return "/m/okr"
    if h.startswith("/tasks"):
        return "/m/tasks"
    if h.startswith("/calendar"):
        return "/m/calendar"
    if h.startswith("/minutes"):
        return "/m/docs?tab=minutes"
    if h.startswith("/contacts"):
        return "/m/contacts"
    if h.startswith("/meetings"):
        return "/m/meetings"
    if h.startswith("/mail"):
        return "/m/mail"
    if h.startswith("/docs"):
        return "/m" + h
    return "/m/workplace"


@mobile_bp.route("/workplace")
def mobile_workplace():
    _, WORKPLACE_APPS, _, _, get_current_user, _ = _helpers()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        pending_approvals = [
            dict(r)
            for r in conn.execute(
                """SELECT a.*, u1.name AS applicant_name, u1.avatar_bg, u1.avatar_text
                   FROM approvals a JOIN users u1 ON u1.uid = a.applicant_uid
                   WHERE a.status = 'pending' ORDER BY a.created_at DESC"""
            ).fetchall()
        ]
        my_tasks = [
            dict(r)
            for r in conn.execute(
                """SELECT t.*, a.name AS assignee_name
                   FROM tasks t JOIN users a ON a.uid = t.assignee_uid
                   ORDER BY (t.status = 'done') ASC, t.priority ASC, t.updated_at DESC LIMIT 8"""
            ).fetchall()
        ]
        mobile_apps = []
        for a in WORKPLACE_APPS[:8]:
            item = dict(a)
            item["mobile_href"] = _mobile_app_href(a.get("href", ""))
            item["short_name"] = (
                "知识库" if a["name"] == "飞书知识库"
                else ("飞书 OKR" if a["name"] == "飞书OKR" else a["name"])
            )
            mobile_apps.append(item)
        return render_template(
            "mobile/workplace.html",
            m_tab="workplace",
            apps=mobile_apps,
            pending_approvals=pending_approvals,
            my_tasks=my_tasks,
            me=user,
        )
    finally:
        conn.close()


@mobile_bp.route("/approvals")
def mobile_approvals():
    _, _, _, _, get_current_user, _ = _helpers()
    tab = request.args.get("tab", "pending").strip()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        sql = """SELECT a.*, u1.name AS applicant_name, u1.department AS applicant_dept,
                        u1.avatar_bg, u1.avatar_text, u2.name AS approver_name
                 FROM approvals a
                 JOIN users u1 ON u1.uid = a.applicant_uid
                 JOIN users u2 ON u2.uid = a.approver_uid"""
        params = []
        if tab == "pending":
            sql += " WHERE a.status = 'pending'"
        elif tab == "mine":
            sql += " WHERE a.applicant_uid = ?"
            params.append(user["uid"])
        elif tab == "done":
            sql += " WHERE a.status != 'pending'"
        sql += " ORDER BY a.updated_at DESC, a.id DESC"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return render_template("mobile/approvals.html", m_tab="workplace", active_tab=tab, approvals=rows)
    finally:
        conn.close()


@mobile_bp.route("/tasks")
def mobile_tasks():
    _, _, _, _, get_current_user, _ = _helpers()
    scope = request.args.get("scope", "all").strip()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        sql = """SELECT t.*, a.name AS assignee_name
                 FROM tasks t JOIN users a ON a.uid = t.assignee_uid"""
        params = []
        if scope == "mine":
            sql += " WHERE t.assignee_uid = ? AND t.status != 'done'"
            params.append(user["uid"])
        elif scope == "done":
            sql += " WHERE t.status = 'done'"
        sql += " ORDER BY (t.status = 'done') ASC, t.priority ASC, t.updated_at DESC"
        tasks = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return render_template("mobile/tasks.html", m_tab="workplace", active_scope=scope, tasks=tasks)
    finally:
        conn.close()


@mobile_bp.route("/okr")
def mobile_okr():
    _, _, _, _, _, parse_bitable = _helpers()
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM docs WHERE id = 'doc_okrs_q4'").fetchone()
        rows = parse_bitable(dict(row)) if row else []
        objectives = {}
        for r in rows or []:
            objectives.setdefault(r.get("objective", "核心目标"), []).append(r)
        total_krs = len(rows or [])
        avg_progress = int(round(sum(int(r.get("progress") or 0) for r in (rows or [])) / max(1, total_krs)))
        risk_count = sum(1 for r in (rows or []) if r.get("status") == "风险中")
        return render_template(
            "mobile/okr.html",
            m_tab="workplace",
            objectives=objectives,
            total_krs=total_krs,
            avg_progress=avg_progress,
            risk_count=risk_count,
        )
    finally:
        conn.close()


@mobile_bp.route("/meetings")
def mobile_meetings():
    conn = get_conn()
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                """SELECT m.*, u.name AS host_name, u.avatar_bg, u.avatar_text
                   FROM meetings m JOIN users u ON u.uid = m.host_uid
                   ORDER BY (m.status = 'live') DESC, m.id DESC"""
            ).fetchall()
        ]
        return render_template("mobile/meetings.html", m_tab="workplace", meetings=rows)
    finally:
        conn.close()


@mobile_bp.route("/mail")
def mobile_mail():
    folder = request.args.get("folder", "inbox").strip()
    conn = get_conn()
    try:
        if folder == "starred":
            mails = [dict(r) for r in conn.execute("SELECT * FROM mails WHERE is_starred = 1 ORDER BY created_at DESC").fetchall()]
        elif folder == "sent":
            mails = [dict(r) for r in conn.execute("SELECT * FROM mails WHERE folder = 'sent' ORDER BY created_at DESC").fetchall()]
        else:
            folder = "inbox"
            mails = [dict(r) for r in conn.execute("SELECT * FROM mails WHERE folder = 'inbox' ORDER BY created_at DESC").fetchall()]
        return render_template("mobile/mail.html", m_tab="workplace", folder=folder, mails=mails)
    finally:
        conn.close()


@mobile_bp.route("/contacts")
def mobile_contacts():
    dept = request.args.get("dept", "").strip()
    conn = get_conn()
    try:
        all_members = [dict(r) for r in conn.execute("SELECT * FROM users WHERE is_bot = 0 ORDER BY uid").fetchall()]
        depts = sorted({m["department"] for m in all_members if m.get("department")})
        members = [m for m in all_members if not dept or m.get("department") == dept]
        return render_template("mobile/contacts.html", m_tab="contacts", members=members, depts=depts, active_dept=dept)
    finally:
        conn.close()
