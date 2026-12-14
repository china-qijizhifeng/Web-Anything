"""Bilibili Web Application — Source-grounded local Flask + SQLite site with full login state."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any

from flask import Flask, abort, jsonify, make_response, redirect, render_template, request, url_for
from markupsafe import Markup, escape

from db import (
    DEFAULT_ACTIVE_UID,
    ensure_runtime_db,
    get_conn,
    hash_password,
    record_sync_event,
    reset_runtime_db,
    verify_password,
)
from captured_data import get_captured_vertical, get_in_page_triggers, load_captured_catalog
from urllib.parse import urlencode
from desktop_surface import desktop_bp
from ogv import LABELS, portal
from mobile_surface import mobile_bp
from triple_workbench import triple_bp


ROOT = Path(__file__).resolve().parent
SITE_ID = "bilibili"

CHANNEL_ROWS = [
    ["番剧", "国创", "综艺", "动画", "鬼畜", "舞蹈", "娱乐", "科技数码", "美食", "汽车", "体育运动"],
    ["电影", "电视剧", "纪录片", "游戏", "音乐", "影视", "知识", "资讯", "小剧场", "时尚美妆", "VLOG"],
]
ALL_CHANNELS = [c for row in CHANNEL_ROWS for c in row]

# Map finer Bilibili partitions onto our seeded macro channels so every partition pill renders real videos
CHANNEL_ALIAS = {"番剧": "动画", "国创": "动画", "综艺": "影视", "电影": "影视",
                 "电视剧": "影视", "纪录片": "知识", "运动": "体育运动", "时尚": "时尚美妆",
                 "VLOG": "娱乐", "生活": "娱乐", "科技": "科技数码"}


def page_number():
    return max(1, request.args.get("page", 1, type=int) or 1)


def page_link(number, **changes):
    args = request.args.to_dict()
    args.update(changes, page=number)
    return request.path + "?" + urlencode(args)


app = Flask(
    __name__,
    template_folder=str(ROOT / "templates"),
    static_folder=str(ROOT / "static"),
)


def fmt_count(num: int | float | None) -> str:
    n = int(num or 0)
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    return str(n)


def fmt_duration(sec: int | float | None) -> str:
    s = max(0, int(sec or 0))
    m, r = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}:{r:02d}"
    return f"{m:02d}:{r:02d}"


def fmt_date(ts: int | None) -> str:
    if not ts:
        return "12月1日"
    dt = datetime.fromtimestamp(int(ts))
    return f"{dt.month}月{dt.day}日"


_COVER_RGB_CACHE: dict[str, str] = {}


def _cover_bottom_rgb(cover_url: str) -> str:
    """Sample dominant bottom-band color of a cover image so carousel slides melt seamlessly into their footer."""
    if cover_url in _COVER_RGB_CACHE:
        return _COVER_RGB_CACHE[cover_url]
    default = "28, 34, 48"
    if not cover_url.startswith("/static/"):
        _COVER_RGB_CACHE[cover_url] = default
        return default
    img_path = ROOT / cover_url.lstrip("/")
    if not img_path.exists():
        _COVER_RGB_CACHE[cover_url] = default
        return default
    try:
        from PIL import Image

        with Image.open(img_path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            band = rgb.crop((0, int(h * 0.72), w, h)).resize((24, 8))
            pixels = list(band.getdata())
            r = sum(p[0] for p in pixels) / len(pixels)
            g = sum(p[1] for p in pixels) / len(pixels)
            b = sum(p[2] for p in pixels) / len(pixels)
            # Keep footer dark enough for crisp white text contrast while preserving slide hue
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            if lum > 82:
                scale = 76.0 / max(lum, 1.0)
                r, g, b = r * scale, g * scale, b * scale
            elif lum < 24:
                r, g, b = max(r, 22), max(g, 24), max(b, 32)
            result = f"{int(r)}, {int(g)}, {int(b)}"
    except Exception:
        result = default
    _COVER_RGB_CACHE[cover_url] = result
    return result


def fmt_datetime(ts: int | None) -> str:
    if not ts:
        return "2026-12-01 12:00"
    return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")


def highlight_kw(text: str | None, keyword: str | None) -> Markup:
    raw = str(text or "")
    kw = str(keyword or "").strip()
    if not kw:
        return Markup(escape(raw))
    tokens = [t for t in kw.split() if t]
    if not tokens:
        return Markup(escape(raw))
    pattern = re.compile("(" + "|".join(re.escape(t) for t in tokens) + ")", re.IGNORECASE)
    parts = pattern.split(raw)
    out: list[str] = []
    for idx, part in enumerate(parts):
        esc = str(escape(part))
        if idx % 2 == 1:
            out.append(f'<em class="kw-hl">{esc}</em>')
        else:
            out.append(esc)
    return Markup("".join(out))


app.jinja_env.filters["fmt_count"] = fmt_count
app.jinja_env.filters["fmt_duration"] = fmt_duration
app.jinja_env.filters["fmt_date"] = fmt_date
app.jinja_env.filters["fmt_datetime"] = fmt_datetime
app.jinja_env.filters["highlight_kw"] = highlight_kw


def get_current_user(conn: Any) -> dict[str, Any] | None:
    """Resolve authenticated user from SQLite session cookie, respecting explicit logout."""
    if request.cookies.get("bili_logged_out") == "1":
        return None
    token = request.cookies.get("bili_session", "").strip()
    if token:
        row = conn.execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.uid = s.uid WHERE s.token = ?""",
            (token,),
        ).fetchone()
        if row:
            return dict(row)
    # Default signed-in state when user has not explicitly logged out
    row = conn.execute("SELECT * FROM users WHERE uid = ?", (DEFAULT_ACTIVE_UID,)).fetchone()
    return dict(row) if row else None


def _user_stats(conn: Any, uid: int) -> dict[str, int]:
    following = conn.execute("SELECT COUNT(*) FROM follows WHERE follower_uid = ?", (uid,)).fetchone()[0]
    dynamics_cnt = conn.execute("SELECT COUNT(*) FROM dynamics WHERE uid = ?", (uid,)).fetchone()[0]
    unread_msgs = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE receiver_uid = ? AND is_read = 0", (uid,)
    ).fetchone()[0]
    fav_cnt = conn.execute(
        "SELECT COUNT(DISTINCT bvid) FROM favorite_items WHERE uid = ?", (uid,)
    ).fetchone()[0]
    wl_cnt = conn.execute(
        "SELECT COUNT(*) FROM user_video_actions WHERE uid = ? AND is_watch_later = 1", (uid,)
    ).fetchone()[0]
    hist_cnt = conn.execute("SELECT COUNT(*) FROM watch_history WHERE uid = ?", (uid,)).fetchone()[0]
    return {
        "following": following,
        "dynamics": dynamics_cnt,
        "unread_msgs": unread_msgs,
        "fav": fav_cnt,
        "watch_later": wl_cnt,
        "history": hist_cnt,
    }


def _attach_preview_frames(conn: Any, videos: list[dict[str, Any]], uid: int | None = None) -> list[dict[str, Any]]:
    if not videos:
        return videos
    bvids = [v["bvid"] for v in videos]
    placeholders = ",".join("?" for _ in bvids)
    rows = conn.execute(
        f"SELECT bvid, src FROM video_frames WHERE bvid IN ({placeholders}) ORDER BY bvid, seq",
        bvids,
    ).fetchall()
    by_bvid: dict[str, list[str]] = {}
    for r in rows:
        by_bvid.setdefault(r["bvid"], []).append(r["src"])

    wl_set: set[str] = set()
    if uid is not None:
        wl_rows = conn.execute(
            f"SELECT bvid FROM user_video_actions WHERE uid = ? AND is_watch_later = 1 AND bvid IN ({placeholders})",
            [uid, *bvids],
        ).fetchall()
        wl_set = {r["bvid"] for r in wl_rows}

    for v in videos:
        v["preview_frames"] = by_bvid.get(v["bvid"], [v["cover"]])[:6]
        v["is_watch_later"] = v["bvid"] in wl_set
    return videos


@app.context_processor
def stage2_context():
    vertical = request.path.strip("/")
    if vertical == "bangumi": vertical = "anime"
    if vertical.startswith("game/"): vertical = "game"
    if vertical == "music/rank": vertical = "music"
    if vertical.startswith("blackboard/x/act_list"): vertical = "activity"
    catalog = load_captured_catalog().get("verticals", {})
    items = list(catalog.get(vertical, []))
    view = {}
    if vertical in {"game", "manga"}:
        view["collection"] = list(items)
    if vertical in LABELS:
        view = portal(vertical, items, request.args)
        items = view.pop("results")
        view["hide_banner_logo"] = True
    else:
        query = request.args.get("catalog_q", "").strip().casefold()
        if query:
            items = [x for x in items if query in (x['title']+' '+x.get('subtitle','')).casefold()]
    if request.path in {"/game/ranks", "/music/rank"}:
        items.sort(key=lambda x: float(re.match(r'[0-9.]+', str(x.get('extra',{}).get('score',0)))[0]) if re.match(r'[0-9.]+', str(x.get('extra',{}).get('score',0))) else 0, reverse=True)
    page = min(page_number(), max(1, (len(items)+23)//24))
    return dict(view, page_link=page_link, catalog_vertical=vertical, catalog_page=page,
                catalog_pages=max(1,(len(items)+23)//24), catalog_total=len(items),
                catalog_slice=items[(page-1)*24:page*24])


@app.context_processor
def inject_globals() -> dict[str, Any]:
    conn = get_conn()
    try:
        user = get_current_user(conn)
        hot_rows = [dict(r) for r in conn.execute("SELECT rank, keyword, badge FROM hot_searches ORDER BY rank LIMIT 10").fetchall()]
        search_hist: list[str] = []
        stats = {"following": 0, "dynamics": 0, "unread_msgs": 0, "fav": 0, "watch_later": 0, "history": 0}
        if user:
            stats = _user_stats(conn, user["uid"])
            h_rows = conn.execute(
                "SELECT keyword FROM search_history WHERE uid = ? ORDER BY searched_at DESC LIMIT 8",
                (user["uid"],),
            ).fetchall()
            search_hist = [r["keyword"] for r in h_rows]
        default_placeholder = hot_rows[0]["keyword"] if hot_rows else "搜索你感兴趣的视频"
        return {
            "site_id": SITE_ID,
            "current_user": user,
            "user_stats": stats,
            "channel_rows": CHANNEL_ROWS,
            "hot_searches": hot_rows,
            "search_history": search_hist,
            "default_search_placeholder": default_placeholder,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Auth APIs (Real SQLite session login, register, SMS login, logout, profile)
# ---------------------------------------------------------------------------

@app.route("/api/auth/me")
def api_auth_me():
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": True, "logged_in": False, "user": None})
        return jsonify(
            {
                "ok": True,
                "logged_in": True,
                "user": {
                    "uid": user["uid"],
                    "uname": user["uname"],
                    "avatar": user["avatar"],
                    "level": user["level"],
                    "coins": user["coins"],
                    "b_coins": user["b_coins"],
                    "is_vip": bool(user["is_vip"]),
                    "vip_label": user["vip_label"],
                    "bio": user["bio"],
                },
                "stats": _user_stats(conn, user["uid"]),
            }
        )
    finally:
        conn.close()


@app.route("/api/auth/send-code", methods=["POST"])
def api_auth_send_code():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone") or "").strip()
    if len(phone) < 6:
        return jsonify({"ok": False, "error": "请输入正确的手机号"}), 400
    return jsonify({"ok": True, "message": "验证码已发送，请输入短信验证码"})


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    data = request.get_json(silent=True) or {}
    mode = str(data.get("mode") or "password").strip().lower()
    conn = get_conn()
    try:
        user_row = None
        if mode == "sms":
            phone = str(data.get("phone") or "").strip()
            code = str(data.get("code") or "").strip()
            if not phone or not code:
                return jsonify({"ok": False, "error": "请输入手机号和验证码"}), 400
            if code != "123456":
                return jsonify({"ok": False, "error": "验证码错误，请重新输入"}), 401
            user_row = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
            if not user_row:
                # Auto-provision new phone account seamlessly (standard Bilibili SMS login UX)
                now = int(time.time())
                next_uid = int(conn.execute("SELECT COALESCE(MAX(uid), 354672100) + 1 FROM users").fetchone()[0])
                uname = f"bili_{phone[-4:]}"
                conn.execute(
                    """INSERT INTO users(uid, username, phone, password_hash, uname, avatar, level, coins, b_coins, is_vip, vip_label, bio, follower_count, is_creator)
                       VALUES (?, ?, ?, ?, ?, '/static/avatars/user_alt.jpg', 2, 10, 0, 0, '', '这个人很懒，什么都没有写', 0, 0)""",
                    (next_uid, f"u_{phone}", phone, hash_password("bili2026"), uname),
                )
                conn.execute(
                    "INSERT INTO favorite_folders(uid, name, is_default, created_at) VALUES (?, '默认收藏夹', 1, ?)",
                    (next_uid, now),
                )
                conn.commit()
                user_row = conn.execute("SELECT * FROM users WHERE uid = ?", (next_uid,)).fetchone()
        else:
            account = str(data.get("account") or data.get("username") or "").strip()
            password = str(data.get("password") or "")
            if not account or not password:
                return jsonify({"ok": False, "error": "请输入账号和密码"}), 400
            user_row = conn.execute(
                "SELECT * FROM users WHERE username = ? OR phone = ? OR uname = ?",
                (account, account, account),
            ).fetchone()
            if not user_row or not verify_password(password, user_row["password_hash"]):
                return jsonify({"ok": False, "error": "账号或密码错误"}), 401

        token = secrets.token_urlsafe(24)
        conn.execute(
            "INSERT INTO sessions(token, uid, created_at) VALUES (?, ?, ?)",
            (token, int(user_row["uid"]), int(time.time())),
        )
        conn.commit()
        user = dict(user_row)
        resp = make_response(
            jsonify(
                {
                    "ok": True,
                    "user": {
                        "uid": user["uid"],
                        "uname": user["uname"],
                        "avatar": user["avatar"],
                        "level": user["level"],
                        "coins": user["coins"],
                    },
                }
            )
        )
        resp.set_cookie("bili_session", token, httponly=True, samesite="Lax", path="/")
        resp.delete_cookie("bili_logged_out", path="/")
        return resp
    finally:
        conn.close()


@app.route("/api/auth/register", methods=["POST"])
def api_auth_register():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    uname = str(data.get("uname") or username).strip()
    password = str(data.get("password") or "")
    if len(username) < 3 or len(password) < 6:
        return jsonify({"ok": False, "error": "用户名至少3位，密码至少6位"}), 400
    conn = get_conn()
    try:
        exists = conn.execute("SELECT 1 FROM users WHERE username = ? OR uname = ?", (username, uname)).fetchone()
        if exists:
            return jsonify({"ok": False, "error": "该账号或昵称已被注册"}), 409
        now = int(time.time())
        next_uid = int(conn.execute("SELECT COALESCE(MAX(uid), 354672200) + 1 FROM users").fetchone()[0])
        conn.execute(
            """INSERT INTO users(uid, username, phone, password_hash, uname, avatar, level, coins, b_coins, is_vip, vip_label, bio, follower_count, is_creator)
               VALUES (?, ?, NULL, ?, ?, '/static/avatars/user_alt.jpg', 2, 20, 0, 0, '', '你好，bilibili！', 0, 0)""",
            (next_uid, username, hash_password(password), uname),
        )
        conn.execute(
            "INSERT INTO favorite_folders(uid, name, is_default, created_at) VALUES (?, '默认收藏夹', 1, ?)",
            (next_uid, now),
        )
        token = secrets.token_urlsafe(24)
        conn.execute("INSERT INTO sessions(token, uid, created_at) VALUES (?, ?, ?)", (token, next_uid, now))
        conn.commit()
        resp = make_response(jsonify({"ok": True, "user": {"uid": next_uid, "uname": uname, "coins": 20}}))
        resp.set_cookie("bili_session", token, httponly=True, samesite="Lax", path="/")
        resp.delete_cookie("bili_logged_out", path="/")
        return resp
    finally:
        conn.close()


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    token = request.cookies.get("bili_session", "").strip()
    conn = get_conn()
    try:
        if token:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
    finally:
        conn.close()
    resp = make_response(jsonify({"ok": True, "logged_in": False}))
    resp.delete_cookie("bili_session", path="/")
    resp.set_cookie("bili_logged_out", "1", httponly=True, samesite="Lax", path="/")
    return resp


@app.route("/api/user/profile", methods=["POST"])
def api_update_profile():
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        data = request.get_json(silent=True) or {}
        uname = str(data.get("uname") or user["uname"]).strip()[:24]
        bio = str(data.get("bio") if data.get("bio") is not None else user["bio"]).strip()[:140]
        if not uname:
            return jsonify({"ok": False, "error": "昵称不能为空"}), 400
        conn.execute("UPDATE users SET uname = ?, bio = ? WHERE uid = ?", (uname, bio, user["uid"]))
        conn.commit()
        return jsonify({"ok": True, "uname": uname, "bio": bio})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Primary Bilibili Pages
# ---------------------------------------------------------------------------

@app.route("/")
@app.route("/channel/<channel_name>")
def home(channel_name: str = ""):
    active_channel = channel_name.strip()
    mapped_channel = CHANNEL_ALIAS.get(active_channel, active_channel)
    offset = max(0, request.args.get("offset", 0, type=int) or 0)
    page = page_number()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        uid = user["uid"] if user else None
        where, params = ("", []) if not active_channel or active_channel == "全部" else (" WHERE channel = ?", [mapped_channel])
        total = conn.execute("SELECT count(*) FROM videos" + where, params).fetchone()[0]
        pages = max(1, (total + 29) // 30)
        page = min(page, pages)
        start = ((page - 1) * 30 + offset) % max(total, 1)
        rows = [dict(r) for r in conn.execute("SELECT * FROM videos" + where + " ORDER BY pubdate DESC, bvid LIMIT 30 OFFSET ?", [*params, start])]
        _attach_preview_frames(conn, rows, uid=uid)
        carousel_items, hero_grid, feed_videos = rows[:5], rows[5:11], rows[11:]
        for item in carousel_items:
            item["slide_rgb"] = _cover_bottom_rgb(item.get("cover") or "")
        return render_template(
            "home.html",
            active_channel=active_channel,
            carousel_items=carousel_items,
            hero_grid=hero_grid,
            feed_videos=feed_videos,
            next_offset=(offset + 30) % max(1, total),
            page=page, pages=pages, total=total,
            query="",
        )
    finally:
        conn.close()


POPULAR_RANK_PARTITIONS = [
    "全部", "番剧", "国创", "纪录片", "电影", "电视剧", "综艺", "动画", "游戏",
    "鬼畜", "音乐", "舞蹈", "影视", "娱乐", "知识", "科技数码", "美食", "汽车", "时尚美妆", "体育运动", "动物",
]


@app.route("/popular")
@app.route("/v/popular/all")
@app.route("/v/popular/<tab_name>")
@app.route("/v/popular/rank/<channel_name>")
def popular(tab_name: str = "all", channel_name: str = ""):
    if request.path.startswith("/v/popular/rank"):
        active_tab = "rank"
        active_partition = "全部" if channel_name in {"", "all"} else channel_name
    else:
        active_tab = tab_name if tab_name in {"all", "weekly", "history", "rank", "music", "game"} else "all"
        active_partition = request.args.get("partition", "全部").strip() or "全部"

    mapped_channel = CHANNEL_ALIAS.get(active_partition, active_partition)
    conn = get_conn()
    try:
        user = get_current_user(conn)
        sql = "SELECT * FROM videos WHERE 1=1"
        params: list[Any] = []
        if active_tab == "music":
            sql += " AND (channel = '音乐' OR tname LIKE '%音乐%')"
        elif active_tab == "game":
            sql += " AND (channel = '游戏' OR tname LIKE '%游戏%')"
        elif active_tab == "rank" and active_partition != "全部":
            sql += " AND (channel = ? OR tname LIKE ?)"
            params.extend([mapped_channel, f"%{active_partition}%"])

        if active_tab == "weekly":
            sql += " ORDER BY likes DESC, views DESC"
        elif active_tab == "history":
            sql += " ORDER BY favorites DESC, views DESC"
        else:
            sql += " ORDER BY views DESC, likes DESC"

        total = conn.execute("SELECT count(*) FROM ("+sql+")",params).fetchone()[0]
        pages=max(1,(total+29)//30); page=min(page_number(),pages)
        videos = [dict(r) for r in conn.execute(sql+" LIMIT 30 OFFSET ?", [*params,(page-1)*30])]
        _attach_preview_frames(conn, videos, uid=user["uid"] if user else None)
        for v in videos:
            if v["views"] >= 1_000_000:
                v["pop_reason"] = "百万播放"
            elif v["likes"] >= 50_000:
                v["pop_reason"] = f"{v['likes'] // 10_000}万点赞"
            elif v["danmaku_count"] >= 1_500:
                v["pop_reason"] = "人气飙升"
            else:
                v["pop_reason"] = ""
        return render_template(
            "popular.html",
            page=page, pages=pages, total=total,
            videos=videos,
            active_tab=active_tab,
            active_partition=active_partition,
            rank_partitions=POPULAR_RANK_PARTITIONS,
            query="",
        )
    finally:
        conn.close()


@app.route("/search")
@app.route("/all")
def search():
    q = (request.args.get("q") or request.args.get("keyword") or "").strip()
    tab = request.args.get("tab", "all").strip()
    order = request.args.get("order", "default").strip()
    channel = request.args.get("channel", "全部").strip()
    duration_filter = request.args.get("duration", "0").strip()
    mapped_channel = CHANNEL_ALIAS.get(channel, channel)

    order_sql = {
        "views": "views DESC",
        "pubdate": "pubdate DESC",
        "danmaku": "danmaku_count DESC",
        "fav": "favorites DESC",
    }.get(order, "views DESC, likes DESC")

    conn = get_conn()
    try:
        user = get_current_user(conn)
        uid = user["uid"] if user else None
        if q and uid is not None:
            conn.execute("DELETE FROM search_history WHERE uid = ? AND keyword = ?", (uid, q))
            conn.execute(
                "INSERT INTO search_history(uid, keyword, searched_at) VALUES (?, ?, ?)",
                (uid, q, int(time.time())),
            )
            conn.commit()

        sql = "SELECT * FROM videos WHERE 1=1"
        params: list[Any] = []
        if q:
            for tok in q.split():
                like = f"%{tok}%"
                sql += " AND (title LIKE ? OR description LIKE ? OR owner_name LIKE ? OR channel LIKE ? OR tname LIKE ? OR bvid LIKE ?)"
                params.extend([like, like, like, like, like, like])
        if channel and channel != "全部":
            sql += " AND (channel = ? OR tname LIKE ?)"
            params.extend([mapped_channel, f"%{channel}%"])
        if duration_filter == "1":
            sql += " AND duration < 600"
        elif duration_filter == "2":
            sql += " AND duration >= 600 AND duration < 1800"
        elif duration_filter == "3":
            sql += " AND duration >= 1800 AND duration < 3600"
        elif duration_filter == "4":
            sql += " AND duration >= 3600"
        total = conn.execute("SELECT count(*) FROM (" + sql + ")", params).fetchone()[0]
        pages = max(1, (total + 29) // 30)
        page = min(page_number(), pages)
        sql += f" ORDER BY {order_sql}, bvid LIMIT 30 OFFSET ?"
        videos = [dict(r) for r in conn.execute(sql, [*params, (page-1)*30]).fetchall()]
        _attach_preview_frames(conn, videos, uid=uid)
        featured_card = None

        # Matching UP主
        if q:
            up_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM users WHERE uname LIKE ? OR bio LIKE ? ORDER BY follower_count DESC LIMIT 12",
                    (f"%{q}%", f"%{q}%"),
                ).fetchall()
            ]
        else:
            up_rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM users WHERE is_creator = 1 ORDER BY follower_count DESC LIMIT 10").fetchall()
            ]

        followed_uids: set[int] = set()
        if uid is not None:
            followed_uids = {
                r["target_uid"]
                for r in conn.execute("SELECT target_uid FROM follows WHERE follower_uid = ?", (uid,)).fetchall()
            }
        for u in up_rows:
            u["is_followed"] = u["uid"] in followed_uids

        return render_template(
            "search.html",
            query=q, page=page, pages=pages, total=total,
            active_tab=tab,
            active_order=order,
            active_channel=channel,
            active_duration=duration_filter,
            featured_card=featured_card,
            videos=videos,
            creators=up_rows,
            filter_channels=["全部", "游戏", "动画", "科技", "知识", "生活", "音乐", "美食", "影视"],
        )
    finally:
        conn.close()


@app.route("/api/search/history/clear", methods=["POST"])
def api_clear_search_history():
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        conn.execute("DELETE FROM search_history WHERE uid = ?", (user["uid"],))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@app.route("/video/<bvid>")
def video_detail(bvid: str):
    comment_sort = request.args.get("sort", "hot")
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM videos WHERE bvid = ?", (bvid,)).fetchone()
        if not row:
            abort(404)
        video = dict(row)
        user = get_current_user(conn)
        uid = user["uid"] if user else None

        resume_sec = 0
        user_action = {"is_liked": 0, "coin_count": 0, "is_favorited": 0, "is_watch_later": 0}
        is_followed = False
        user_folders: list[dict[str, Any]] = []
        liked_comment_ids: set[int] = set()

        if uid is not None:
            now = int(time.time())
            conn.execute(
                """INSERT INTO watch_history(uid, bvid, last_sec, watched_at) VALUES (?, ?, 0, ?)
                   ON CONFLICT(uid, bvid) DO UPDATE SET watched_at = excluded.watched_at""",
                (uid, bvid, now),
            )
            conn.commit()
            h_row = conn.execute(
                "SELECT last_sec FROM watch_history WHERE uid = ? AND bvid = ?", (uid, bvid)
            ).fetchone()
            resume_sec = int(h_row["last_sec"]) if h_row else 0

            act_row = conn.execute(
                "SELECT * FROM user_video_actions WHERE uid = ? AND bvid = ?", (uid, bvid)
            ).fetchone()
            if act_row:
                user_action = dict(act_row)
            is_followed = bool(
                conn.execute(
                    "SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, video["owner_mid"])
                ).fetchone()
            )
            user_folders = [
                dict(r)
                for r in conn.execute(
                    """SELECT f.id, f.name, f.is_default,
                              (SELECT COUNT(*) FROM favorite_items fi WHERE fi.folder_id = f.id) AS item_count,
                              EXISTS(SELECT 1 FROM favorite_items fi WHERE fi.folder_id = f.id AND fi.bvid = ?) AS has_video
                       FROM favorite_folders f WHERE f.uid = ? ORDER BY f.is_default DESC, f.id ASC""",
                    (bvid, uid),
                ).fetchall()
            ]
            liked_comment_ids = {
                r["comment_id"]
                for r in conn.execute("SELECT comment_id FROM comment_likes WHERE uid = ?", (uid,)).fetchall()
            }

        creator_row = conn.execute("SELECT * FROM users WHERE uid = ?", (video["owner_mid"],)).fetchone()
        creator = dict(creator_row) if creator_row else {
            "uid": video["owner_mid"],
            "uname": video["owner_name"],
            "avatar": video["owner_avatar"],
            "bio": f"{video['channel']}区创作者",
            "follower_count": 25000,
        }

        frames = [
            dict(r)
            for r in conn.execute(
                "SELECT seq, time_sec, src FROM video_frames WHERE bvid = ? ORDER BY seq", (bvid,)
            ).fetchall()
        ]
        danmaku_list = [
            dict(r)
            for r in conn.execute(
                "SELECT id, time_sec, text, color, mode, author, created_at FROM danmaku WHERE bvid = ? ORDER BY time_sec, id",
                (bvid,),
            ).fetchall()
        ]
        order_clause = "created_at DESC, id DESC" if comment_sort == "new" else "likes DESC, id DESC"
        top_comments = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM comments WHERE bvid = ? AND parent_id IS NULL ORDER BY {order_clause}", (bvid,)
            ).fetchall()
        ]
        reply_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM comments WHERE bvid = ? AND parent_id IS NOT NULL ORDER BY created_at ASC", (bvid,)
            ).fetchall()
        ]
        user_levels = {
            r["uid"]: int(r["level"] or 5)
            for r in conn.execute("SELECT uid, level FROM users").fetchall()
        }
        replies_by_parent: dict[int, list[dict[str, Any]]] = {}
        for rep in reply_rows:
            rep["is_liked"] = rep["id"] in liked_comment_ids
            rep["author_level"] = user_levels.get(rep.get("author_uid"), 4 + (rep["id"] % 3))
            replies_by_parent.setdefault(int(rep["parent_id"]), []).append(rep)
        for cm in top_comments:
            cm["is_liked"] = cm["id"] in liked_comment_ids
            cm["author_level"] = user_levels.get(cm.get("author_uid"), 4 + (cm["id"] % 3))
            cm["replies"] = replies_by_parent.get(int(cm["id"]), [])

        related = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM videos WHERE bvid != ? ORDER BY (channel = ?) DESC, views DESC LIMIT 10",
                (bvid, video["channel"]),
            ).fetchall()
        ]
        from local_videos import resolve_local_video

        video_media = resolve_local_video(bvid)
        return render_template(
            "video.html",
            video=video,
            video_media=video_media,
            creator=creator,
            user_action=user_action,
            is_followed=is_followed,
            user_folders=user_folders,
            frames=frames,
            danmaku_list=danmaku_list,
            comments=top_comments,
            total_comments=len(top_comments) + len(reply_rows),
            comment_sort=comment_sort,
            related=related,
            resume_sec=resume_sec,
            query="",
        )
    finally:
        conn.close()


@app.route("/space/<int:uid>")
@app.route("/space/<int:uid>/<subtab>")
def user_space(uid: int, subtab: str = ""):
    subtab_map = {
        "video": "videos",
        "videos": "videos",
        "dynamic": "dynamic",
        "favlist": "fav",
        "fans": "following",
        "follow": "following",
    }
    tab = subtab_map.get(subtab.strip().lower(), request.args.get("tab", "home").strip())
    kw = request.args.get("kw", "").strip()
    conn = get_conn()
    try:
        profile_row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
        if not profile_row:
            abort(404)
        profile = dict(profile_row)
        viewer = get_current_user(conn)
        is_self = bool(viewer and viewer["uid"] == uid)
        is_followed = bool(
            viewer
            and not is_self
            and conn.execute(
                "SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (viewer["uid"], uid)
            ).fetchone()
        )
        p_stats = _user_stats(conn, uid)
        if kw:
            uploaded = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM videos WHERE owner_mid = ? AND (title LIKE ? OR description LIKE ?) ORDER BY pubdate DESC",
                    (uid, f"%{kw}%", f"%{kw}%"),
                ).fetchall()
            ]
        else:
            uploaded = [
                dict(r)
                for r in conn.execute("SELECT * FROM videos WHERE owner_mid = ? ORDER BY pubdate DESC", (uid,)).fetchall()
            ]
        _attach_preview_frames(conn, uploaded, uid=viewer["uid"] if viewer else None)
        # Channel collection so creator space always shows a rich "合集推荐" row like real space.bilibili.com
        primary_ch = uploaded[0]["channel"] if uploaded else "知识"
        # Real Bilibili space: only show collections composed of this creator's OWN videos (never inject other creators' videos!)
        collection_videos = uploaded[3:8] if len(uploaded) >= 4 else []
        _attach_preview_frames(conn, collection_videos, uid=viewer["uid"] if viewer else None)
        fav_videos = [
            dict(r)
            for r in conn.execute(
                """SELECT DISTINCT v.* FROM favorite_items fi JOIN videos v ON v.bvid = fi.bvid
                   WHERE fi.uid = ? ORDER BY fi.added_at DESC LIMIT 12""",
                (uid,),
            ).fetchall()
        ]
        _attach_preview_frames(conn, fav_videos, uid=viewer["uid"] if viewer else None)
        dyn_rows = [
            dict(r)
            for r in conn.execute(
                """SELECT d.*, u.uname, u.avatar, v.title AS video_title, v.cover AS video_cover
                   FROM dynamics d JOIN users u ON u.uid = d.uid
                   LEFT JOIN videos v ON v.bvid = d.bvid
                   WHERE d.uid = ? ORDER BY d.created_at DESC LIMIT 20""",
                (uid,),
            ).fetchall()
        ]
        following_list = [
            dict(r)
            for r in conn.execute(
                """SELECT u.* FROM follows f JOIN users u ON u.uid = f.target_uid
                   WHERE f.follower_uid = ? ORDER BY f.created_at DESC""",
                (uid,),
            ).fetchall()
        ]
        total_likes = sum(int(v.get("likes") or 0) for v in uploaded) + 12800
        return render_template(
            "space.html",
            profile=profile,
            p_stats=p_stats,
            active_tab=tab,
            space_kw=kw,
            is_self=is_self,
            is_followed=is_followed,
            uploaded=uploaded,
            collection_videos=collection_videos,
            primary_channel=primary_ch,
            fav_videos=fav_videos,
            dynamics=dyn_rows,
            following_list=following_list,
            total_likes=total_likes,
            query="",
        )
    finally:
        conn.close()


@app.route("/dynamic")
@app.route("/t")
def dynamic_page():
    scope = request.args.get("scope", "all").strip()
    filter_up = request.args.get("up", "").strip()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        uid = user["uid"] if user else None
        followed_users: list[dict[str, Any]] = []
        liked_dyn_ids: set[int] = set()
        if uid is not None:
            followed_users = [
                dict(r)
                for r in conn.execute(
                    """SELECT u.* FROM follows f JOIN users u ON u.uid = f.target_uid
                       WHERE f.follower_uid = ? ORDER BY f.created_at DESC""",
                    (uid,),
                ).fetchall()
            ]
            liked_dyn_ids = {
                r["dynamic_id"]
                for r in conn.execute("SELECT dynamic_id FROM dynamic_likes WHERE uid = ?", (uid,)).fetchall()
            }
        # Fallback showcase UP strip when logged out or few follows so avatar bar looks lively
        strip_users = list(followed_users)
        if len(strip_users) < 8:
            seen = {u["uid"] for u in strip_users}
            extra_ups = [
                dict(r)
                for r in conn.execute("SELECT * FROM users WHERE is_creator = 1 ORDER BY follower_count DESC LIMIT 12").fetchall()
            ]
            for u in extra_ups:
                if u["uid"] not in seen and len(strip_users) < 9:
                    strip_users.append(u)
                    seen.add(u["uid"])

        if filter_up.isdigit():
            dyn_rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT d.*, u.uname, u.avatar, u.vip_label, v.title AS video_title, v.cover AS video_cover, v.views AS video_views, v.duration AS video_duration
                       FROM dynamics d JOIN users u ON u.uid = d.uid
                       LEFT JOIN videos v ON v.bvid = d.bvid
                       WHERE d.uid = ?
                       ORDER BY d.created_at DESC LIMIT 30""",
                    (int(filter_up),),
                ).fetchall()
            ]
        elif scope == "following" and uid is not None:
            dyn_rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT d.*, u.uname, u.avatar, u.vip_label, v.title AS video_title, v.cover AS video_cover, v.views AS video_views, v.duration AS video_duration
                       FROM dynamics d JOIN users u ON u.uid = d.uid
                       LEFT JOIN videos v ON v.bvid = d.bvid
                       WHERE d.uid = ? OR d.uid IN (SELECT target_uid FROM follows WHERE follower_uid = ?)
                       ORDER BY d.created_at DESC LIMIT 30""",
                    (uid, uid),
                ).fetchall()
            ]
        elif scope == "video":
            dyn_rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT d.*, u.uname, u.avatar, u.vip_label, v.title AS video_title, v.cover AS video_cover, v.views AS video_views, v.duration AS video_duration
                       FROM dynamics d JOIN users u ON u.uid = d.uid
                       LEFT JOIN videos v ON v.bvid = d.bvid
                       WHERE d.bvid IS NOT NULL AND d.bvid != ''
                       ORDER BY d.created_at DESC LIMIT 30"""
                ).fetchall()
            ]
        else:
            dyn_rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT d.*, u.uname, u.avatar, u.vip_label, v.title AS video_title, v.cover AS video_cover, v.views AS video_views, v.duration AS video_duration
                       FROM dynamics d JOIN users u ON u.uid = d.uid
                       LEFT JOIN videos v ON v.bvid = d.bvid
                       ORDER BY d.created_at DESC LIMIT 30"""
                ).fetchall()
            ]
        for d in dyn_rows:
            d["is_liked"] = d["id"] in liked_dyn_ids
        return render_template(
            "dynamic.html",
            dynamics=dyn_rows,
            followed_users=followed_users,
            strip_users=strip_users,
            active_scope=scope,
            active_up=int(filter_up) if filter_up.isdigit() else 0,
            query="",
        )
    finally:
        conn.close()


class LoginRequired(Exception):
    """A private HTML view needs the in-place login dialog."""


@app.errorhandler(LoginRequired)
def login_gate(error):
    title, prompt = error.args
    return render_template("auth_required.html", page_title=title, prompt=prompt, query="")


def require_user(conn, title, prompt):
    user = get_current_user(conn)
    if not user:
        raise LoginRequired(title, prompt)
    return user


@app.route("/favorites")
@app.route("/favlist")
def favorites_page():
    tab = request.args.get("tab", "fav").strip()
    folder_id_raw = request.args.get("folder_id", "").strip()
    conn = get_conn()
    try:
        user = require_user(conn, "我的收藏", "登录后即可查看和管理你的收藏夹与稍后再看")
        uid = user["uid"]
        folders = [
            dict(r)
            for r in conn.execute(
                """SELECT f.*, (SELECT COUNT(*) FROM favorite_items fi WHERE fi.folder_id = f.id) AS item_count
                   FROM favorite_folders f WHERE f.uid = ? ORDER BY f.is_default DESC, f.id ASC""",
                (uid,),
            ).fetchall()
        ]
        active_folder = None
        if tab == "watch_later":
            videos = [
                dict(r)
                for r in conn.execute(
                    """SELECT v.* FROM user_video_actions a JOIN videos v ON v.bvid = a.bvid
                       WHERE a.uid = ? AND a.is_watch_later = 1 ORDER BY a.updated_at DESC""",
                    (uid,),
                ).fetchall()
            ]
        else:
            if folder_id_raw.isdigit():
                active_folder = next((f for f in folders if f["id"] == int(folder_id_raw)), None)
            if active_folder is None and folders:
                active_folder = folders[0]
            if active_folder:
                videos = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT v.*, fi.added_at FROM favorite_items fi JOIN videos v ON v.bvid = fi.bvid
                           WHERE fi.folder_id = ? AND fi.uid = ? ORDER BY fi.added_at DESC""",
                        (active_folder["id"], uid),
                    ).fetchall()
                ]
            else:
                videos = []
        _attach_preview_frames(conn, videos, uid=uid)
        return render_template(
            "favorites.html",
            folders=folders,
            active_folder=active_folder,
            active_tab=tab,
            videos=videos,
            query="",
        )
    finally:
        conn.close()


@app.route("/history")
@app.route("/account/history")
def history_page():
    kw = request.args.get("kw", "").strip()
    conn = get_conn()
    try:
        user = require_user(conn, "历史记录", "登录后即可多端同步查看历史播放记录")
        uid = user["uid"]
        sql = """SELECT v.*, h.last_sec, h.watched_at
                 FROM watch_history h JOIN videos v ON v.bvid = h.bvid
                 WHERE h.uid = ?"""
        params: list[Any] = [uid]
        if kw:
            sql += " AND (v.title LIKE ? OR v.owner_name LIKE ?)"
            params.extend([f"%{kw}%", f"%{kw}%"])
        sql += " ORDER BY h.watched_at DESC"
        videos = [dict(r) for r in conn.execute(sql, params).fetchall()]
        _attach_preview_frames(conn, videos, uid=uid)
        return render_template("history.html", videos=videos, kw=kw, query="")
    finally:
        conn.close()


@app.route("/message")
def message_page():
    tab = request.args.get("tab", "reply").strip()
    to_uid_raw = request.args.get("to", "").strip()
    conn = get_conn()
    try:
        user = require_user(conn, "消息中心", "登录后即可查看回复、点赞通知和私信消息")
        uid = user["uid"]
        if to_uid_raw.isdigit():
            tab = "chat"

        # Mark messages in current viewed tab as read
        if tab in {"reply", "like", "system", "chat"}:
            conn.execute(
                "UPDATE messages SET is_read = 1 WHERE receiver_uid = ? AND category = ?",
                (uid, tab),
            )
            conn.commit()

        unread_by_cat = {
            r["category"]: r["cnt"]
            for r in conn.execute(
                "SELECT category, COUNT(*) AS cnt FROM messages WHERE receiver_uid = ? AND is_read = 0 GROUP BY category",
                (uid,),
            ).fetchall()
        }
        if tab == "chat":
            msgs = [
                dict(r)
                for r in conn.execute(
                    """SELECT m.*, su.uname AS sender_name, su.avatar AS sender_avatar,
                              ru.uname AS receiver_name, ru.avatar AS receiver_avatar
                       FROM messages m
                       JOIN users su ON su.uid = m.sender_uid
                       JOIN users ru ON ru.uid = m.receiver_uid
                       WHERE m.category = 'chat' AND (m.receiver_uid = ? OR m.sender_uid = ?)
                       ORDER BY m.created_at DESC LIMIT 40""",
                    (uid, uid),
                ).fetchall()
            ]
        else:
            msgs = [
                dict(r)
                for r in conn.execute(
                    """SELECT m.*, su.uname AS sender_name, su.avatar AS sender_avatar, v.title AS video_title
                       FROM messages m JOIN users su ON su.uid = m.sender_uid
                       LEFT JOIN videos v ON v.bvid = m.related_bvid
                       WHERE m.receiver_uid = ? AND m.category = ?
                       ORDER BY m.created_at DESC LIMIT 40""",
                    (uid, tab),
                ).fetchall()
            ]

        contacts = [
            dict(r)
            for r in conn.execute(
                "SELECT uid, uname, avatar FROM users WHERE uid != ? ORDER BY is_creator ASC, follower_count DESC LIMIT 12",
                (uid,),
            ).fetchall()
        ]
        selected_to = int(to_uid_raw) if to_uid_raw.isdigit() else (contacts[0]["uid"] if contacts else 0)
        return render_template(
            "message.html",
            active_tab=tab,
            messages=msgs,
            unread_by_cat=unread_by_cat,
            contacts=contacts,
            selected_to=selected_to,
            query="",
        )
    finally:
        conn.close()


@app.route("/creator")
@app.route("/creator/<subpage>")
@app.route("/member/platform/home")
@app.route("/member/platform/<path:subpath>")
def creator_page(subpage: str = "", subpath: str = ""):
    active_creator_tab = (subpage or subpath or "home").strip("/").split("/")[0] or "home"
    conn = get_conn()
    try:
        user = require_user(conn, "创作中心", "登录后即可投稿视频并管理稿件数据")
        my_videos = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM videos WHERE owner_mid = ? ORDER BY pubdate DESC", (user["uid"],)
            ).fetchall()
        ]
        sample_covers = [
            r["cover"]
            for r in conn.execute("SELECT cover FROM videos ORDER BY pubdate DESC LIMIT 6").fetchall()
        ]
        creator_metrics = {
            "views": sum(int(v.get("views") or 0) for v in my_videos),
            "likes": sum(int(v.get("likes") or 0) for v in my_videos),
            "coins": sum(int(v.get("coins") or 0) for v in my_videos),
            "followers": int(user.get("follower_count") or 0),
        }
        return render_template(
            "creator.html",
            creator_comments=[dict(r) for r in conn.execute("SELECT c.*,v.title FROM comments c JOIN videos v ON v.bvid=c.bvid WHERE v.owner_mid=? ORDER BY c.id DESC", (user["uid"],))],
            creator_income=[dict(r) for r in conn.execute("SELECT * FROM wallet_transactions WHERE uid=? ORDER BY id DESC",(user["uid"],))],
            my_videos=my_videos,
            sample_covers=sample_covers,
            creator_metrics=creator_metrics,
            active_creator_tab=active_creator_tab,
            channels=["生活", "游戏", "科技", "知识", "动画", "音乐", "美食", "影视"],
            query="",
        )
    finally:
        conn.close()


def _portal_videos(conn: Any, limit: int = 24) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY views DESC LIMIT ?", (limit,)).fetchall()]


@app.route("/anime")
@app.route("/bangumi")
@app.route("/guochuang")
def bangumi_portal():
    return render_template("bangumi_portal.html", query="")


def _bangumi_catalog_data() -> list[dict[str, Any]]:
    return [
        {
            "ep_id": "ep8468422", "md_id": "md28228775", "title": "葬送的芙莉莲", "ep_label": "全28话",
            "score": "9.9", "chase_label": "1770万追番", "chase_short": "1770万", "views_label": "15.3亿播放",
            "views_short": "15.3亿", "dm_label": "3.1亿弹幕", "dm_short": "3.1亿", "raters": "184920人评",
            "badge": "大会员", "badge_cls": "vip", "cover": "/static/portals/anime_hero.jpg",
            "poster": "/static/portals/anime_hero.jpg", "bvid": "BV15e1BzeEoj", "year": "2024",
            "air_date": "2023年9月29日开播", "update_note": "全28话 已完结",
            "tags": ["奇幻", "治愈", "冒险", "漫画改"],
            "cast": "芙莉莲：种崎敦美 · 菲伦：市之濑加那 · 修塔尔克：小林千晃 · 辛美尔：冈本信彦",
            "cast_list": ["芙莉莲：种崎敦美", "菲伦：市之濑加那", "修塔尔克：小林千晃", "辛美尔：冈本信彦", "海塔：东地宏树", "艾泽：上田耀司"],
            "staff_list": ["原作：山田钟人 / 阿部司", "导演：斋藤圭一郎", "系列构成：铃木智寻", "音乐：Evan Call", "动画制作：MADHOUSE"],
            "synopsis": "打倒魔王之后，勇者小队凯旋归来。作为寿命悠长的精灵魔法使，芙莉莲在送别昔日伙伴后，踏上了重新理解人类与时间意义的温柔旅途。",
            "long_reviews": 418, "short_reviews": 38920,
        },
        {
            "ep_id": "ep8468423", "md_id": "md539346884", "title": "孤独摇滚！", "ep_label": "全12话",
            "score": "9.9", "chase_label": "1668万追番", "chase_short": "1668万", "views_label": "9.8亿播放",
            "views_short": "9.8亿", "dm_label": "1.9亿弹幕", "dm_short": "1.9亿", "raters": "142310人评",
            "badge": "独家", "badge_cls": "excl", "cover": "/static/portals/anime_poster_alt.jpg",
            "poster": "/static/portals/anime_poster_alt.jpg", "bvid": "BV1zJ1ez4Egt", "year": "2023",
            "air_date": "2022年10月9日开播", "update_note": "全12话 已完结",
            "tags": ["音乐", "日常", "校园", "漫画改"],
            "cast": "后藤一里：青山吉能 · 伊地知虹夏：铃代纱弓 · 山田凉：水野朔 · 喜多郁代：长谷川育美",
            "cast_list": ["后藤一里：青山吉能", "伊地知虹夏：铃代纱弓", "山田凉：水野朔", "喜多郁代：长谷川育美"],
            "staff_list": ["原作：滨路晶", "导演：斋藤圭一郎", "系列构成：吉田惠里香", "动画制作：CloverWorks"],
            "synopsis": "极度怕生的吉他少女后藤一里梦想组建乐队，却一直只能独自在壁橱里录弹奏视频。某天被急缺吉他手的伊地知虹夏拉入「结束乐队」，青春摇滚物语就此展开。",
            "long_reviews": 312, "short_reviews": 29410,
        },
        {
            "ep_id": "ep8468424", "md_id": "md28228776", "title": "牧神记", "ep_label": "更新至第18话",
            "score": "9.8", "chase_label": "1510.6万追番", "chase_short": "1510万", "views_label": "8.4亿播放",
            "views_short": "8.4亿", "dm_label": "1.2亿弹幕", "dm_short": "1.2亿", "raters": "96500人评",
            "badge": "独家", "badge_cls": "excl", "cover": "/static/portals/guochuang_hero.jpg",
            "poster": "/static/portals/guochuang_hero.jpg", "bvid": "BV1Y11kzrEMd", "year": "2026",
            "air_date": "2025年10月27日开播", "update_note": "每周日11:00更新",
            "tags": ["国创", "玄幻", "热血", "小说改"],
            "cast": "秦牧：张若瑜 · 司婆婆：李欣 · 村长：程玉珠",
            "cast_list": ["秦牧：张若瑜", "司婆婆：李欣", "残老村村长：程玉珠", "灵毓秀：陈婷婷"],
            "staff_list": ["原作：宅猪", "出品：哔哩哔哩", "制作：玄机科技"],
            "synopsis": "大墟祖训说天黑别出门。残老村里身世神秘的少年秦牧，在九位身怀绝技的奇人抚养下长大，走出大墟踏上波澜壮阔的修行之路。",
            "long_reviews": 225, "short_reviews": 21800,
        },
        {
            "ep_id": "ep8468425", "md_id": "md28228777", "title": "鬼灭之刃 柱训练篇", "ep_label": "全8话",
            "score": "9.7", "chase_label": "1464.4万追番", "chase_short": "1464万", "views_label": "12.1亿播放",
            "views_short": "12.1亿", "dm_label": "2.4亿弹幕", "dm_short": "2.4亿", "raters": "158200人评",
            "badge": "大会员", "badge_cls": "vip", "cover": "/static/covers/BV15e1BzeEoj.jpg",
            "poster": "/static/covers/BV15e1BzeEoj.jpg", "bvid": "BV15e1BzeEoj", "year": "2025",
            "air_date": "2024年5月12日开播", "update_note": "全8话 已完结",
            "tags": ["热血", "战斗", "奇幻", "漫画改"],
            "cast": "灶门炭治郎：花江夏树 · 灶门祢豆子：鬼头明里",
            "cast_list": ["灶门炭治郎：花江夏树", "灶门祢豆子：鬼头明里", "我妻善逸：下野纮", "嘴平伊之助：松冈祯丞"],
            "staff_list": ["原作：吾峠呼世晴", "导演：外崎春雄", "动画制作：ufotable"],
            "synopsis": "为了迎接最终决战，鬼杀队全体剑士与柱级强者集结开展严酷的联合特训，羁绊与信念再次燃烧。",
            "long_reviews": 284, "short_reviews": 27650,
        },
        {
            "ep_id": "ep8468426", "md_id": "md28228778", "title": "间谍过家家 第三季", "ep_label": "全13话",
            "score": "9.7", "chase_label": "1362.9万追番", "chase_short": "1362万", "views_label": "10.6亿播放",
            "views_short": "10.6亿", "dm_label": "2.0亿弹幕", "dm_short": "2.0亿", "raters": "131040人评",
            "badge": "大会员", "badge_cls": "vip", "cover": "/static/covers/BV1MZkvzzESB.jpg",
            "poster": "/static/covers/BV1MZkvzzESB.jpg", "bvid": "BV1MZkvzzESB", "year": "2026",
            "air_date": "2025年10月4日开播", "update_note": "全13话 已完结",
            "tags": ["喜剧", "日常", "动作", "漫画改"],
            "cast": "劳埃德：江口拓也 · 阿尼亚：种崎敦美 · 约尔：早见沙织",
            "cast_list": ["劳埃德·福杰：江口拓也", "阿尼亚·福杰：种崎敦美", "约尔·福杰：早见沙织"],
            "staff_list": ["原作：远藤达哉", "动画制作：WIT STUDIO × CloverWorks"],
            "synopsis": "间谍父亲、杀手母亲与读心术女儿组成的临时家庭，在维护世界和平的秘密任务中继续上演温馨爆笑的日常。",
            "long_reviews": 198, "short_reviews": 24110,
        },
        {
            "ep_id": "ep8468427", "md_id": "md28228779", "title": "咒术回战 涩谷事变", "ep_label": "全23话",
            "score": "9.6", "chase_label": "1353.1万追番", "chase_short": "1353万", "views_label": "11.4亿播放",
            "views_short": "11.4亿", "dm_label": "2.3亿弹幕", "dm_short": "2.3亿", "raters": "124800人评",
            "badge": "大会员", "badge_cls": "vip", "cover": "/static/covers/BV1u91kzKEBj.jpg",
            "poster": "/static/covers/BV1u91kzKEBj.jpg", "bvid": "BV1u91kzKEBj", "year": "2024",
            "air_date": "2023年7月6日开播", "update_note": "全23话 已完结",
            "tags": ["热血", "战斗", "奇幻", "漫画改"],
            "cast": "虎杖悠仁：榎木淳弥 · 五条悟：中村悠一",
            "cast_list": ["虎杖悠仁：榎木淳弥", "伏黑惠：内田雄马", "五条悟：中村悠一"],
            "staff_list": ["原作：芥见下下", "动画制作：MAPPA"],
            "synopsis": "万圣节之夜的涩谷被神秘帐幕笼罩，咒术师们与特级咒灵展开空前激烈的全面对决。",
            "long_reviews": 266, "short_reviews": 25900,
        },
        {
            "ep_id": "ep8468428", "md_id": "md28228780", "title": "迷宫饭", "ep_label": "全24话",
            "score": "9.8", "chase_label": "1298.1万追番", "chase_short": "1298万", "views_label": "6.5亿播放",
            "views_short": "6.5亿", "dm_label": "1.1亿弹幕", "dm_short": "1.1亿", "raters": "89200人评",
            "badge": "独家", "badge_cls": "excl", "cover": "/static/covers/BV1KB1rztE4P.jpg",
            "poster": "/static/covers/BV1KB1rztE4P.jpg", "bvid": "BV1KB1rztE4P", "year": "2024",
            "air_date": "2024年1月4日开播", "update_note": "全24话 已完结",
            "tags": ["奇幻", "美食", "冒险", "喜剧"],
            "cast": "莱欧斯：熊谷健太郎 · 玛露西尔：千本木彩花",
            "cast_list": ["莱欧斯：熊谷健太郎", "玛露西尔：千本木彩花", "齐尔查克：泊明日菜", "先西：中博史"],
            "staff_list": ["原作：九井谅子", "动画制作：TRIGGER"],
            "synopsis": "冒险小队在地下城深处失去补给，为营救同伴毅然决定就地取材——将魔物烹饪成令人垂涎的美味料理！",
            "long_reviews": 182, "short_reviews": 19540,
        },
        {
            "ep_id": "ep8468429", "md_id": "md28228781", "title": "凡人修仙传 星海飞驰", "ep_label": "更新至第132话",
            "score": "9.7", "chase_label": "1120.5万追番", "chase_short": "1120万", "views_label": "14.2亿播放",
            "views_short": "14.2亿", "dm_label": "2.6亿弹幕", "dm_short": "2.6亿", "raters": "112400人评",
            "badge": "独家", "badge_cls": "excl", "cover": "/static/covers/BV1Y11kzrEMd.jpg",
            "poster": "/static/covers/BV1Y11kzrEMd.jpg", "bvid": "BV1Y11kzrEMd", "year": "2026",
            "air_date": "2020年7月25日开播", "update_note": "每周六11:00更新",
            "tags": ["国创", "修仙", "热血", "小说改"],
            "cast": "韩立：钱文青 · 南宫婉：李诗萌",
            "cast_list": ["韩立：钱文青", "南宫婉：李诗萌", "紫灵：乔诗语"],
            "staff_list": ["原作：忘语", "制作：原力数字 × 万维猫动画"],
            "synopsis": "普通山村穷小子韩立偶然踏入江湖小门派，凭借沉稳心智与不懈坚持，在弱肉强食的修仙界一步步成就大道。",
            "long_reviews": 340, "short_reviews": 31200,
        },
        {
            "ep_id": "ep8468430", "md_id": "md28228782", "title": "灵笼：落子无悔", "ep_label": "全16话",
            "score": "9.6", "chase_label": "948.2万追番", "chase_short": "948万", "views_label": "7.9亿播放",
            "views_short": "7.9亿", "dm_label": "1.6亿弹幕", "dm_short": "1.6亿", "raters": "104500人评",
            "badge": "独家", "badge_cls": "excl", "cover": "/static/covers/BV1tBkezYELo.jpg",
            "poster": "/static/covers/BV1tBkezYELo.jpg", "bvid": "BV1tBkezYELo", "year": "2025",
            "air_date": "2025年5月23日开播", "update_note": "全16话 已完结",
            "tags": ["科幻", "末日", "悬疑", "原创"],
            "cast": "马克：李元韬 · 冉冰：陶典 · 白月魁：夏一可",
            "cast_list": ["马克：李元韬", "冉冰：陶典", "白月魁：夏一可"],
            "staff_list": ["制作：艺画开天", "出品：哔哩哔哩"],
            "synopsis": "末日废土之上，灯塔与地面幸存者的命运交汇，关于玛娜生态终极秘密的棋局正式落子。",
            "long_reviews": 215, "short_reviews": 22300,
        },
        {
            "ep_id": "ep8468431", "md_id": "md28228783", "title": "雾山五行", "ep_label": "全7话",
            "score": "9.9", "chase_label": "895.3万追番", "chase_short": "895万", "views_label": "5.4亿播放",
            "views_short": "5.4亿", "dm_label": "9800万弹幕", "dm_short": "9800万", "raters": "98600人评",
            "badge": "独家", "badge_cls": "excl", "cover": "/static/covers/BV12CyUzVEBP.jpg",
            "poster": "/static/covers/BV12CyUzVEBP.jpg", "bvid": "BV12CyUzVEBP", "year": "2023",
            "air_date": "2020年7月26日开播", "update_note": "全7话 已完结",
            "tags": ["国风", "动作", "奇幻", "原创"],
            "cast": "闻人翊悬：郭盛 · 苏小安：郝祥海",
            "cast_list": ["闻人翊悬：郭盛", "苏小安：郝祥海"],
            "staff_list": ["导演：林魂", "制作：六道无鱼动画工作室"],
            "synopsis": "上古时期妖兽纵横，一位神秘道人授予阴阳五行使者特殊能力，火行闻人翊悬为救母私开巨阙神盾，卷入惊天纷争。",
            "long_reviews": 195, "short_reviews": 18400,
        },
    ]


@app.route("/anime/index")
def anime_index_page():
    active_sort = request.args.get("sort", "chase").strip() or "chase"
    active_style = request.args.get("style", "").strip()
    active_year = request.args.get("year", "").strip()
    active_pay = request.args.get("pay", "").strip()
    active_region = request.args.get("region", "").strip()
    items = _bangumi_catalog_data()
    if active_year:
        items = [x for x in items if x["year"] == active_year] or items
    if active_pay == "大会员":
        items = [x for x in items if x["badge"] == "大会员"] or items
    elif active_pay == "独家":
        items = [x for x in items if x["badge"] == "独家"] or items
    if active_sort == "score":
        items = sorted(items, key=lambda x: float(x["score"]), reverse=True)
    elif active_sort == "year":
        items = sorted(items, key=lambda x: int(x["year"]), reverse=True)
    filter_groups = [
        ("类型", "style", ["全部", "正片", "电影", "其他"], active_style),
        ("配音", "dub", ["全部", "原声", "中文配音"], ""),
        ("地区", "region", ["全部", "日本", "中国大陆", "美国", "其他"], active_region),
        ("状态", "status", ["全部", "完结", "连载"], ""),
        ("版权", "copy", ["全部", "独家", "其他"], ""),
        ("付费", "pay", ["全部", "免费", "大会员", "独家"], active_pay),
        ("季度", "season", ["全部", "1月", "4月", "7月", "10月"], ""),
        ("年份", "year", ["全部", "2026", "2025", "2024", "2023", "2022", "2021", "2020"], active_year),
    ]
    return render_template(
        "anime_index.html",
        items=items,
        filter_groups=filter_groups,
        active_sort=active_sort,
        active_style=active_style,
        active_year=active_year,
        active_pay=active_pay,
        query="",
    )


@app.route("/bangumi/play/<ep_id>")
def bangumi_play_page(ep_id: str):
    catalog = _bangumi_catalog_data()
    bangumi = next((x for x in catalog if x["ep_id"] == ep_id or x["md_id"] == ep_id), catalog[0])
    episodes = [
        {"ep_id": f"{bangumi['ep_id']}_{i}" if i > 1 else bangumi["ep_id"], "num": i, "short_label": f"第{i}话", "title": f"第{i}话 启程之章", "vip": i >= 3}
        for i in range(1, 21)
    ]
    bangumi_ctx = {**bangumi, "episodes": episodes}
    current_ep = next((e for e in episodes if e["ep_id"] == ep_id), episodes[0])
    comments = [
        {"author": "星辰追番菌", "avatar": "/static/portals/anime_hero.jpg", "time": "2小时前", "text": "这一话的分镜和配乐衔接太神了，二刷依然鸡皮疙瘩起一身！"},
        {"author": "弹幕礼仪观察员", "avatar": "/static/portals/anime_poster_alt.jpg", "time": "5小时前", "text": "ED响起的那一刻直接泪目，年度必看神作预定。"},
        {"author": "深夜补番人", "avatar": "/static/portals/guochuang_hero.jpg", "time": "昨天", "text": "连刷十集停不下来，B站1080P60高码率画质真的顶！"},
    ]
    return render_template(
        "bangumi_play.html",
        bangumi=bangumi_ctx,
        current_ep=current_ep,
        comments=comments,
        related_bangumi=[x for x in catalog if x["ep_id"] != bangumi["ep_id"]][:5],
        query="",
    )


@app.route("/bangumi/media/<md_id>")
def bangumi_media_page(md_id: str):
    catalog = _bangumi_catalog_data()
    bangumi = next((x for x in catalog if x["md_id"] == md_id or x["ep_id"] == md_id), catalog[0])
    episodes = [
        {"ep_id": f"{bangumi['ep_id']}_{i}" if i > 1 else bangumi["ep_id"], "num": i, "title": f"第{i}话 精彩剧情", "vip": i >= 3}
        for i in range(1, 13)
    ]
    reviews = [
        {"author": "漫评老饕", "time": "3天前", "text": "叙事节奏极为克制而动人，配乐与光影氛围把原作精髓放大了十倍，值得反复回味。"},
        {"author": "周末追番派", "time": "1周前", "text": "人物塑造立体饱满，哪怕是配角也有完整的情感弧光，强烈推荐给所有动画爱好者！"},
    ]
    return render_template(
        "bangumi_media.html",
        bangumi={**bangumi, "episodes": episodes, "reviews": reviews},
        query="",
    )


def _manga_catalog_data() -> list[dict[str, Any]]:
    cap_manga = get_captured_vertical("manga", limit=0)
    genres = ["奇幻", "校园", "古风", "悬疑", "都市", "科幻", "热血", "日常",
              "玄幻", "武侠仙侠", "悬疑灵异", "历史", "游戏竞技", "青春"]
    if cap_manga:
        out = []
        for idx, row in enumerate(cap_manga):
            ex = row.get("extra") or {}
            g = ex.get("genre") or (row.get("subtitle") if row.get("subtitle") in genres + ["西幻", "现代", "架空"] else "未标注")
            if g == "未标注":
                for genre, pattern in [("历史", "黄金神威|战国千年"), ("青春", "青之箱|跳跃和乐福鞋"),
                                       ("游戏竞技", "排球少年|蓝色监狱|香格里拉边境"), ("悬疑", "湖村怪物|愚者之夜")]:
                    if re.search(pattern, row["title"]):
                        g = genre
                        break
            mc_id = f"mc{row['id']}"
            out.append({
                "mc_id": mc_id,
                "title": row["title"],
                "author": ex.get("author") or "作者未标注",
                "genre": g,
                "status": ex.get("status") or "章节信息未标注",
                "cover": row["cover"],
                "desc": row.get("subtitle") or f"正版高人气{g}漫画《{row['title']}》，每日持续更新中。",
                "score": ex.get("score") or "0",
                "captured_rank": ex.get("captured_rank"),
                "schedule_source": ex.get("schedule_source"),
                "weekday": ex.get("weekday") or "未标注",
            })
        return out
    return [
        {"mc_id": "mc26444", "title": "星穹旅人与白银之塔", "author": "青羽工作室", "genre": "奇幻", "status": "更新至142话", "cover": "/static/portals/anime_hero.jpg", "desc": "穿越星海的年轻绘师与沉睡千年的魔法少女携手解开白银之塔的古老预言。", "score": "9.8", "weekday": "周一"},
    ]


@app.route("/manga")
@app.route("/manga/eden")
@app.route("/manga/blackboard")
@app.route("/manga/detail/<mc_id>")
@app.route("/manga/<mc_id>")
def manga_portal(mc_id: str | None = None):
    path = request.path.rstrip("/")
    if path.endswith("/classify"):
        active_tab = "classify"
    elif path.endswith("/ranking"):
        active_tab = "ranking"
    elif path.endswith("/updates"):
        active_tab = "updates"
    elif path.endswith("/account-center"):
        active_tab = "account"
    elif path.endswith("/app-download"):
        active_tab = "download"
    else:
        active_tab = request.args.get("tab", "home").strip() or "home"
    active_genre = request.args.get("genre", "").strip()
    catalog = _manga_catalog_data()
    filtered = [m for m in catalog if not active_genre or m["genre"] == active_genre] or catalog
    detail_manga = None
    if mc_id and mc_id.lower().startswith("mc"):
        m = next((x for x in catalog if x["mc_id"] == mc_id.lower()), catalog[0])
        detail_manga = {
            **m,
            "chapters": [{"num": i, "title": f"第{i:03d}话 冒险启程"} for i in range(1, 25)],
        }
    return render_template(
        "manga_portal.html",
        active_tab=active_tab,
        active_genre=active_genre,
        manga_list=filtered,
        detail_manga=detail_manga,
        query="",
    )


@app.route("/game")
@app.route("/game/ranks")
@app.route("/game/discover")
@app.route("/game/mine")
def game_portal():
    return render_template("game_portal.html", query="")


@app.route("/account/coin")
def account_coin_page():
    conn=get_conn()
    try:
        user=get_current_user(conn)
        uid=user['uid'] if user else 0
        rows=[dict(r) for r in conn.execute("SELECT created_at,coins AS amount,'公益支持' AS reason FROM charity_donations WHERE uid=? UNION ALL SELECT updated_at,coin_count,'为视频投币' FROM user_video_actions WHERE uid=? AND coin_count>0 ORDER BY created_at DESC",(uid,uid))]
        return render_template("coin.html",coin_rows=rows,query="")
    finally:
        conn.close()


@app.route("/account/home")
@app.route("/account/setting")
@app.route("/account/official")
@app.route("/account/dynamic")
def account_setting_page():
    p = request.path.rstrip("/")
    if p == "/account/home":
        active_sub = "home"
    elif p.endswith("/realname"):
        active_sub = "realname"
    elif p.endswith("/answer"):
        active_sub = "answer"
    elif p.endswith("/official"):
        active_sub = "official"
    elif "passport" in p:
        active_sub = "security"
    else:
        active_sub = "setting"
    return render_template("account_setting.html", active_sub=active_sub, query="")


@app.route("/pay")
@app.route("/pay/wallet")
@app.route("/pay/bcoin")
def pay_wallet_page():
    conn = get_conn()
    try:
        user = get_current_user(conn)
        uid = user["uid"] if user else DEFAULT_ACTIVE_UID
        txs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM wallet_transactions WHERE uid = ? ORDER BY created_at DESC, id DESC LIMIT 20",
                (uid,),
            ).fetchall()
        ]
        return render_template("pay_wallet.html", transactions=txs, query="")
    finally:
        conn.close()


@app.route("/api/pay/recharge", methods=["POST"])
def api_pay_recharge():
    data = request.get_json(silent=True) or {}
    try:
        amount = int(data.get("amount", 6))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "充值金额无效"}), 400
    if amount <= 0 or amount > 5000:
        return jsonify({"ok": False, "error": "单次充值范围 1~5000 B币"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        conn.execute("UPDATE users SET b_coins = b_coins + ? WHERE uid = ?", (amount, user["uid"]))
        conn.execute(
            "INSERT INTO wallet_transactions(uid, kind, amount, title, created_at) VALUES (?, 'recharge', ?, ?, ?)",
            (user["uid"], amount, "B币余额在线充值", int(time.time())),
        )
        record_sync_event(conn, "web", "bcoin_recharge", f"充值 +{amount} B币", uid=user["uid"])
        conn.commit()
        new_bal = int(conn.execute("SELECT b_coins FROM users WHERE uid = ?", (user["uid"],)).fetchone()[0])
        return jsonify({"ok": True, "b_coins": new_bal, "added": amount})
    finally:
        conn.close()


@app.route("/live/<room_id>")
def live_room_page(room_id: str):
    conn = get_conn()
    try:
        all_rooms = _live_rooms_catalog(conn)
        room = next((r for r in all_rooms if str(r["room_id"]) == str(room_id)), all_rooms[0])
        host = conn.execute("SELECT r.*,u.uname,u.avatar FROM live_host_rooms r JOIN users u ON u.uid=r.uid WHERE room_id=?",(room_id,)).fetchone()
        if host:
            room = dict(room, room_id=room_id, title=host['title'], host=host['uname'], avatar=host['avatar'], area=host['area'])

        dm_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM live_danmaku WHERE room_id IN (?, 'default') ORDER BY id ASC LIMIT 60",
                (str(room["room_id"]),),
            ).fetchall()
        ]
        other_rooms = [r for r in all_rooms if r["room_id"] != room["room_id"]][:5]
        return render_template("live_room.html", room=room, danmaku_list=dm_rows, other_rooms=other_rooms, query="")
    finally:
        conn.close()


@app.route("/api/live/<room_id>/danmaku", methods=["POST"])
def api_live_danmaku(room_id: str):
    data = request.get_json(silent=True) or {}
    gift_name = str(data.get("gift_name") or "").strip()[:32]
    cost = int(data.get("cost") or 0)
    content = str(data.get("content") or "").strip()[:120]
    conn = get_conn()
    try:
        user = get_current_user(conn)
        author = user["uname"] if user else "游客观众"
        uid = user["uid"] if user else 0
        coins_left = user["coins"] if user else 0
        if gift_name:
            if user and cost > 0:
                if int(user["coins"]) < cost:
                    return jsonify({"ok": False, "error": "硬币余额不足"}), 400
                conn.execute("UPDATE users SET coins = coins - ? WHERE uid = ?", (cost, uid))
                coins_left = int(user["coins"]) - cost
            content = f"投喂了 {gift_name} ×1（{cost}硬币）"
        if not content:
            return jsonify({"ok": False, "error": "弹幕内容不能为空"}), 400
        conn.execute(
            "INSERT INTO live_danmaku(room_id, uid, author, content, gift_name, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (str(room_id), uid, author, content, gift_name, int(time.time())),
        )
        conn.commit()
        return jsonify({"ok": True, "author": author, "content": content, "gift_name": gift_name, "coins": coins_left})
    finally:
        conn.close()


@app.route("/music")
@app.route("/music/rank")
def music_rank_page():
    return render_template("music_rank.html", query="")


@app.route("/opus")
@app.route("/opus/<opus_id>")
def opus_detail_page(opus_id: str | None = None):
    conn = get_conn()
    try:
        import json
        selected = conn.execute("SELECT * FROM opus_posts WHERE id=?", (opus_id or "1131342502318571528",)).fetchone()
        if selected is None: abort(404)
        selected = dict(selected)
        selected["paragraphs"] = json.loads(selected["paragraphs"])
        selected["likes"] = conn.execute("SELECT count(*) FROM opus_likes WHERE opus_id=?", (selected["id"],)).fetchone()[0]
        user = get_current_user(conn)
        selected["liked"] = bool(user and conn.execute("SELECT 1 FROM opus_likes WHERE opus_id=? AND uid=?", (selected["id"],user["uid"])).fetchone())
        comments = [dict(r) for r in conn.execute("SELECT c.*, u.uname FROM opus_comments c JOIN users u ON u.uid=c.uid WHERE opus_id=? ORDER BY c.id DESC", (selected["id"],))]
        more = [dict(r) for r in conn.execute("SELECT * FROM opus_posts WHERE id != ?", (selected["id"],))]
        return render_template("opus_detail.html", opus=selected, more_opus=more, opus_comments=comments, query="")
    finally:
        conn.close()


@app.route("/list")
@app.route("/list/<list_id>")
def playlist_view_page(list_id: str | None = None):
    lid = list_id or "popular-mix"
    bvid_q = request.args.get("bvid", "").strip()
    conn = get_conn()
    try:
        vids = _portal_videos(conn, 16)
        if lid == 'favorites':
            user=get_current_user(conn)
            vids=[dict(r) for r in conn.execute("SELECT DISTINCT v.* FROM favorite_items f JOIN videos v ON v.bvid=f.bvid WHERE f.uid=? ORDER BY v.pubdate DESC",(user['uid'] if user else 0,))]
            if not vids: return render_template("auth_required.html",page_title="收藏播单",prompt="收藏视频后可在这里连续浏览",query="")
            playlist_title = "我的收藏播单"
        elif lid.startswith("up-") and lid[3:].isdigit():
            up_uid = int(lid[3:])
            up_vids = [dict(r) for r in conn.execute("SELECT * FROM videos WHERE owner_mid = ? ORDER BY pubdate DESC", (up_uid,)).fetchall()]
            if up_vids:
                vids = up_vids
                playlist_title = f"{up_vids[0]['owner_name']} 的投稿合集"
            else:
                playlist_title = "高能精选合集 · 热门连播单"
        else:
            playlist_title = "高能精选合集 · 热门连播单"
        current_v = next((v for v in vids if v["bvid"] == bvid_q), vids[0])
        playlist = {"id": lid, "title": playlist_title}
        return render_template("playlist_view.html", playlist=playlist, current_video=current_v, videos=vids, query="")
    finally:
        conn.close()


@app.route("/judgement")
@app.route("/judgement/index")
def judgement_page():
    conn = get_conn()
    try:
        user = get_current_user(conn)
        uid = user["uid"] if user else DEFAULT_ACTIVE_UID
        base_cases = [
            {"id": "JC-9041", "scene": "视频评论区", "reason": "恶意刷屏广告", "excerpt": "加群领免费内部资源 xxx8888 限时有效！！！", "context": "该评论在 10 分钟内于 14 个热门科技视频评论区重复发布相同引流文案。", "base_guilty": 84, "base_clean": 6},
            {"id": "JC-9042", "scene": "番剧弹幕", "reason": "恶意剧透 / 引战", "excerpt": "剧透警告：下集主角直接领便当，没看漫画的别瞎猜了", "context": "在当季新番第 1 话正片高潮处连续发送原著结局剧透并嘲讽动画党观众。", "base_guilty": 71, "base_clean": 18},
            {"id": "JC-9043", "scene": "动态评论区", "reason": "人身攻击争议", "excerpt": "这个评测的测试方法不够严谨，建议补一下室温对照数据", "context": "观众就数码测评方法提出质疑，语气直接但未含脏话或人格侮辱。", "base_guilty": 9, "base_clean": 76},
        ]
        votes_rows = conn.execute("SELECT case_id, uid, verdict FROM judgement_votes").fetchall()
        cases = []
        for c in base_cases:
            my_vote = ""
            g_add = 0
            cl_add = 0
            for vr in votes_rows:
                if vr["case_id"] == c["id"]:
                    if vr["verdict"] == "guilty":
                        g_add += 1
                    elif vr["verdict"] == "clean":
                        cl_add += 1
                    if vr["uid"] == uid:
                        my_vote = vr["verdict"]
            cases.append({
                **c,
                "guilty_votes": c["base_guilty"] + g_add,
                "clean_votes": c["base_clean"] + cl_add,
                "my_vote": my_vote,
            })
        return render_template("judgement.html", cases=cases, query="")
    finally:
        conn.close()


@app.route("/api/judgement/vote", methods=["POST"])
def api_judgement_vote():
    data = request.get_json(silent=True) or {}
    case_id = str(data.get("case_id") or "").strip()[:32]
    verdict = str(data.get("verdict") or "").strip()
    if not case_id or verdict not in ("guilty", "clean", "abstain"):
        return jsonify({"ok": False, "error": "参数无效"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        uid = user["uid"] if user else DEFAULT_ACTIVE_UID
        conn.execute(
            "INSERT INTO judgement_votes(case_id, uid, verdict, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(case_id, uid) DO UPDATE SET verdict = excluded.verdict, created_at = excluded.created_at",
            (case_id, uid, verdict, int(time.time())),
        )
        conn.commit()
        base_map = {"JC-9041": (84, 6), "JC-9042": (71, 18), "JC-9043": (9, 76)}
        bg, bc = base_map.get(case_id, (20, 10))
        g_add = conn.execute("SELECT COUNT(*) FROM judgement_votes WHERE case_id = ? AND verdict = 'guilty'", (case_id,)).fetchone()[0]
        c_add = conn.execute("SELECT COUNT(*) FROM judgement_votes WHERE case_id = ? AND verdict = 'clean'", (case_id,)).fetchone()[0]
        return jsonify({"ok": True, "case_id": case_id, "verdict": verdict, "guilty_votes": bg + g_add, "clean_votes": bc + c_add})
    finally:
        conn.close()


@app.route("/api/account/profile", methods=["POST"])
def api_account_profile():
    data = request.get_json(silent=True) or {}
    uname = str(data.get("uname") or "").strip()[:32]
    bio = str(data.get("bio") or "").strip()[:200]
    if not uname:
        return jsonify({"ok": False, "error": "昵称不能为空"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        conn.execute("UPDATE users SET uname = ?, bio = ? WHERE uid = ?", (uname, bio, user["uid"]))
        conn.commit()
        return jsonify({"ok": True, "uname": uname, "bio": bio})
    finally:
        conn.close()


@app.route("/topic")
@app.route("/topic/<topic_id>")
@app.route("/v/topic/detail")
def topic_detail_page(topic_id: str | None = None):
    tid = topic_id or request.args.get("topic_id", "134242").strip() or "134242"
    active_sort = request.args.get("sort", "hot").strip() or "hot"
    topics = {
        "134242": {
            "id": "134242", "title": "上B站聊推理", "initiator": "好奇星人知识喵",
            "avatar": "/static/avatars/user_alt.jpg", "views": "1.2亿", "discussions": "13.4万",
            "likes": 22, "favs": 46, "shares": 3,
            "campaign_title": "推理多重宇宙 · 冬季征稿", "campaign_deadline": "2027-01-15 23:59",
            "desc": "B站人文读书「推理季」高能集结！无论你痴迷本格、新本格、社会派还是硬核悬疑解说，这里都是你的专属讨论主场。",
            "channels": ("知识", "影视", "动画"),
        },
        "135221": {
            "id": "135221", "title": "科技数码年度好物大赏", "initiator": "科技探索君",
            "avatar": "/static/avatars/user_default.jpg", "views": "8640万", "discussions": "9.2万",
            "likes": 85, "favs": 140, "shares": 24,
            "campaign_title": "2026 硬核评测激励计划", "campaign_deadline": "2027-01-31 23:59",
            "desc": "分享你今年最满意的数码装备、AI 效率工具与极客 DIY 作品，一起盘点年度最值得关注的科技趋势。",
            "channels": ("科技数码", "游戏", "知识"),
        },
    }
    topic = topics.get(tid, topics["134242"])
    conn = get_conn()
    try:
        order = "pubdate DESC" if active_sort == "new" else "views DESC"
        ch_tuple = topic["channels"]
        placeholders = ",".join("?" for _ in ch_tuple)
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM videos WHERE channel IN ({placeholders}) ORDER BY {order} LIMIT 12",
                ch_tuple,
            ).fetchall()
        ]
        if not rows:
            rows = _portal_videos(conn, 10)
        return render_template("topic_detail.html", topic=topic, videos=rows, active_sort=active_sort, query="")
    finally:
        conn.close()


@app.route("/blackroom")
@app.route("/blackroom/ban")
def blackroom_page(subkind: str | None = None):
    active_tab = "notice" if "/notice" in request.path else "ban"
    cases = [
        {
            "user": "违规账号_8421", "reason": "在私信中发布违规引流信息", "punishment": "永久封禁",
            "source": "私信举报", "date": "2026-12-09",
            "detail": "经核实，该账号通过批量私信向其他用户发送站外不明链接并诱导下载非官方应用，严重违反《哔哩哔哩社区公约》，已依法依规予以永久封禁处理。提醒广大用户切勿轻信站外陌生链接。",
        },
        {
            "user": "违规账号_3910", "reason": "在评论区批量发布刷屏广告", "punishment": "封禁 30 天",
            "source": "评论区风纪", "date": "2026-12-08",
            "detail": "该账号在多个热门分区视频评论区高频发布与视频内容无关的商业推广及重复刷屏文案，干扰正常社区讨论秩序，经核实予以 30 天封禁并清理全部违规评论。",
        },
        {
            "user": "违规账号_5512", "reason": "在弹幕中发布引战与人身攻击言论", "punishment": "封禁 15 天",
            "source": "弹幕举报", "date": "2026-12-07",
            "detail": "该账号在番剧与赛事直播弹幕中持续发送辱骂、恶意剧透与人身攻击内容，破坏观影氛围。经风纪委员会众裁与审核复核，处以 15 天封禁并扣除社区节操值。",
        },
        {
            "user": "违规账号_1208", "reason": "搬运他人原创稿件冒充自制", "punishment": "封禁 14 天",
            "source": "版权申诉", "date": "2026-12-06",
            "detail": "未经原作者授权擅自搬运站内外原创视频并勾选「自制」声明参加激励活动，核实后已下架侵权稿件并取消活动资格。",
        },
        {
            "user": "违规账号_7743", "reason": "恶意诱导互动与虚假抽奖信息", "punishment": "永久封禁",
            "source": "动态举报", "date": "2026-12-05",
            "detail": "发布虚假抽奖动态骗取关注并引导用户添加站外联系方式，存在较高诈骗风险，平台已第一时间封禁处置。",
        },
        {
            "user": "违规账号_6029", "reason": "多次违规发布不实资讯误导观众", "punishment": "封禁 7 天",
            "source": "资讯核查", "date": "2026-12-04",
            "detail": "在资讯分区多次拼接旧闻并编造夸大标题误导社区讨论，提醒后仍未整改，现按社区规范予以 7 天封禁公示。",
        },
    ]
    source=request.args.get('source','')
    if source: cases=[x for x in cases if source in x['source']]
    return render_template("blackroom.html", active_tab=active_tab, cases=cases, query="")


@app.route("/activity")
@app.route("/blackboard/x/act_list")
@app.route("/blackboard/x/act_list/")
def activity_list_page():
    return render_template("activity_list.html", query="")


@app.route("/customer-service")
@app.route("/v/customer-service")
@app.route("/v/customer-service/")
def customer_service_page():
    services = [
        ("🕒", "消息中心", "#fff5e6", "/message"),
        ("🔁", "账号找回申诉", "#ffedf2", "/customer-service/recover"),
        ("💬", "社区违规申诉", "#ffedf2", "/customer-service/community"),
        ("📄", "稿件申诉", "#fff5e6", "/creator"),
        ("📱", "手机换绑", "#ffedf2", "/customer-service/phone"),
        ("🎮", "游戏常见问题", "#eaf7fd", "/game"),
        ("⭐", "大会员续费", "#ffedf2", "/vip"),
        ("👤", "账号安全管理", "#fff5e6", "/passport"),
        ("❓", "帮助中心", "#fff5e6", "/blackroom/notice"),
        ("🔒", "账号封禁申诉", "#ffedf2", "/customer-service/appeal"),
    ]
    faqs = [
        {"cat": "account", "q": "我要如何投稿视频或专栏稿件？", "a": "点击页面右上角粉色「投稿」按钮进入创作中心，填写稿件标题、选择分区与封面，点击「立即投稿」即可发布并自动同步至个人空间与动态。"},
        {"cat": "account", "q": "如何修改昵称、个人签名与账号信息？", "a": "进入「个人中心 → 我的信息」（/account/setting），修改昵称或个人签名后点击「保存」即可实时生效。"},
        {"cat": "account", "q": "哔哩哔哩游戏账号如何查询与管理？", "a": "在顶部导航栏进入「游戏中心 → 我的」，即可统一查看已玩游戏、预约记录与历史下载。"},
        {"cat": "vip", "q": "大会员有哪些核心权益？", "a": "开通大会员可畅享正版番剧/国创/电影抢先看、1080P60/4K 杜比视界高码率画质、每月 B币券返还与会员购专属折扣。"},
        {"cat": "vip", "q": "硬币怎么获取与使用？", "a": "每日登录可获得 1 枚登录硬币，可在视频/番剧播放页给喜欢的作品投币支持，也可在「个人中心 → 我的硬币」查看近一周明细。"},
        {"cat": "vip", "q": "会员购预售商品和漫展门票什么时候发货/出票？", "a": "展演电子票购票成功后实时出票；预售周边将按商品详情页标注的预计出货月份依次安排发货。"},
    ]
    return render_template("customer_service.html", services=services, faqs=faqs, query="")


@app.route("/match")
@app.route("/match/competition")
@app.route("/match/detail/<match_id>")
def match_portal(match_id: str | None = None):
    tournaments = [
        {"slug": "pgl-major", "name": "2026 PGL 新加坡 Major", "period": "12.05 - 12.18", "status": "淘汰赛直播中"},
        {"slug": "vct-inv", "name": "2026 无畏契约源能国际邀请赛", "period": "12.08 - 12.22", "status": "半决赛"},
        {"slug": "ivl-autumn", "name": "第五人格 2026 IVL 秋季赛", "period": "10.01 - 01.04", "status": "常规赛"},
        {"slug": "sh-masters", "name": "2026 上海电竞大师赛", "period": "12.14 - 12.20", "status": "即将开赛"},
    ]
    matches = [
        {
            "id": "37893", "tournament": "2026 英雄联盟冬季邀请赛", "stage": "循环赛", "time": "12-09 17:00",
            "team_a": "BLG", "region_a": "LPL", "team_b": "T1", "region_b": "LCK", "score": "2 : 1", "bvid": "BV1tBkezYELo",
            "stats": [("总击杀", "38", "29"), ("经济领先", "+6.4k", "-6.4k"), ("控龙数", "7", "4"), ("推塔数", "19", "11"), ("场均时长", "31:42", "31:42")],
        },
        {
            "id": "37894", "tournament": "PGL 新加坡 Major", "stage": "淘汰赛 BO3", "time": "12-10 17:00",
            "team_a": "G2", "region_a": "EU", "team_b": "NAVI", "region_b": "EU", "score": "2 : 0", "bvid": "BV1u91kzKEBj",
            "stats": [("总回合胜场", "26", "17"), ("ADR 场均伤害", "86.4", "74.1"), ("首杀成功率", "61%", "39%"), ("残局胜率", "58%", "42%")],
        },
        {
            "id": "37895", "tournament": "无畏契约源能邀请赛", "stage": "半决赛", "time": "12-10 19:00",
            "team_a": "EDG", "region_a": "CN", "team_b": "PRX", "region_b": "APAC", "score": "VS", "bvid": "BV1Y11kzrEMd",
            "stats": [("近期胜率", "78%", "71%"), ("图池胜率", "69%", "65%"), ("战队积分", "1840", "1795")],
        },
        {
            "id": "37896", "tournament": "第五人格 2026 IVL 秋季赛", "stage": "常规赛", "time": "12-11 16:00",
            "team_a": "Wolves", "region_a": "IVL", "team_b": "GG", "region_b": "IVL", "score": "VS", "bvid": "BV15e1BzeEoj",
            "stats": [("监管者四抓率", "32%", "27%"), ("求生者三跑率", "41%", "38%"), ("积分榜排名", "#1", "#2")],
        },
    ]
    active_match = next((m for m in matches if m["id"] == match_id), None) if match_id else None
    if match_id and not active_match:
        active_match = matches[0]
    return render_template(
        "match_portal.html",
        tournaments=tournaments,
        matches=matches,
        active_match=active_match,
        query="",
    )


@app.route("/movie")
@app.route("/tv")
@app.route("/documentary")
@app.route("/variety")
def movie_portal():
    return render_template("movie_portal.html", query="")


def _live_rooms_catalog(conn: Any) -> list[dict[str, Any]]:
    live_categories = ["娱乐", "虚拟主播", "游戏", "电台", "生活", "知识", "购物", "团播", "聊天室", "赛事", "帮我玩", "互动玩法"]
    cap_live = get_captured_vertical("live", limit=20)
    vids = _portal_videos(conn, 20)
    rooms: list[dict[str, Any]] = []
    if cap_live:
        for idx, item in enumerate(cap_live):
            ex = item.get("extra") or {}
            v = vids[idx % len(vids)]
            rid = str(ex.get("roomid") or ex.get("id") or f"{210000 + idx * 137}")
            host = str(ex.get("uname") or v["owner_name"])
            area = str(ex.get("area_v2_name") or item.get("subtitle") or "热门直播")
            parent_area = str(ex.get("area_v2_parent_name") or live_categories[idx % len(live_categories)])
            cat = parent_area if parent_area in live_categories else live_categories[idx % len(live_categories)]
            online = str(ex.get("watched_text") or fmt_count(int(ex.get("online") or max(1800, v["views"] // 8))))
            rooms.append({
                "room_id": rid,
                "title": item["title"],
                "host": host,
                "avatar": v["owner_avatar"],
                "cover": item["cover"],
                "bvid": v["bvid"],
                "area": area,
                "online": online,
                "cat": cat,
            })
    else:
        for idx, v in enumerate(vids[:12]):
            rooms.append({
                "room_id": str(210000 + idx * 137),
                "title": v["title"], "host": v["owner_name"], "avatar": v["owner_avatar"],
                "cover": v["cover"], "bvid": v["bvid"], "area": v["channel"],
                "online": fmt_count(max(1200, v["views"] // 8)), "cat": live_categories[idx % len(live_categories)],
            })
    return rooms


@app.route("/live")
def live_portal():
    active_cat = request.args.get("cat", "全部").strip() or "全部"
    live_categories = ["全部", "娱乐", "虚拟主播", "游戏", "电台", "生活", "知识", "购物", "团播", "聊天室", "赛事", "帮我玩", "互动玩法"]
    conn = get_conn()
    try:
        all_rooms = _live_rooms_catalog(conn)
        rooms = [r for r in all_rooms if active_cat == "全部" or r["cat"] == active_cat] or all_rooms[:10]
        return render_template(
            "live_portal.html",
            live_categories=live_categories,
            active_cat=active_cat,
            active_room=rooms[0],
            followed_rooms=all_rooms[1:3],
            side_rooms=all_rooms[2:6],
            rooms=rooms[:15],
            query="",
        )
    finally:
        conn.close()


@app.route("/mall")
def mall_portal():
    from mobile_surface import load_mall_goods

    tab = request.args.get("tab", "all").strip()
    q = (request.args.get("catalog_q") or request.args.get("q") or "").strip()
    goods = list(load_mall_goods())
    if tab and tab != "all":
        goods = [g for g in goods if g.get("cat") == tab]
    if q:
        low = q.lower()
        goods = [g for g in goods if low in g["title"].lower() or low in g.get("tag", "").lower() or low in g.get("badge", "").lower()]
    return render_template(
        "mall_portal.html",
        query="",
        active_tab=tab,
        mall_q=q,
        goods=goods,
        catalog_total=len(goods),
        catalog_slice=[],
    )


@app.route("/read")
@app.route("/read/home")
def read_portal():
    active_cat = request.args.get("cat", "推荐").strip() or "推荐"
    active_sort = request.args.get("sort", "hot").strip()
    categories = ["推荐", "科技", "游戏", "动画", "知识", "美食", "音乐", "生活"]
    conn = get_conn()
    try:
        vids = _portal_videos(conn, 16)
        articles = []
        for idx, v in enumerate(vids[:12]):
            articles.append({
                "title": f"【深度专栏】{v['title']}",
                "collection": "来自文集" if idx % 3 == 0 else "",
                "excerpt": (v.get("description") or v["title"])[:110],
                "body": f"{v.get('description') or v['title']}\n\n本文整理自 UP 主 {v['owner_name']} 的深度分享与观众高频讨论要点，涵盖背景解析、关键细节拆解与后续延伸参考，欢迎在评论区继续交流。",
                "author": v["owner_name"],
                "avatar": v["owner_avatar"],
                "category": v["channel"],
                "views": max(320, v["views"] // 12),
                "likes": max(24, v["likes"] // 30),
                "comments": max(6, v["danmaku_count"] // 10),
                "cover": v["cover"],
                "bvid": v["bvid"],
            })
        if active_cat != "推荐":
            filtered = [a for a in articles if a["category"] == active_cat] or articles
        else:
            filtered = articles
        if active_sort == "new":
            filtered = list(reversed(filtered))
        return render_template(
            "read_portal.html",
            categories=categories,
            active_cat=active_cat,
            active_sort=active_sort,
            articles=filtered,
            query="",
        )
    finally:
        conn.close()


@app.route("/cheese")
def cheese_portal():
    return render_template("cheese_portal.html", query="")


@app.route("/vip")
@app.route("/big")
def vip_page():
    conn = get_conn()
    try:
        vids = _portal_videos(conn, 16)
        vip_meta = [
            ("欢迎来龙餐馆", "院线独播 · 4K臻彩视听", "全片 118分钟", "9.2", "/static/portals/movie_hero.jpg", "BV1Mr1ezGEva"),
            ("凡人修仙传：星海飞驰", "大会员抢先看1集", "更新至132话", "9.7", "/static/portals/guochuang_hero.jpg", "BV1Y11kzrEMd"),
            ("葬送的芙莉莲", "高分殿堂级奇幻番剧", "全28话", "9.9", "/static/portals/anime_hero.jpg", "BV15e1BzeEoj"),
            ("孤独摇滚！", "4K超清杜比音质专享", "全12话", "9.9", "/static/portals/anime_poster_alt.jpg", "BV1zJ1ez4Egt"),
            ("牧神记", "每周日11:00抢先更新", "更新至18话", "9.8", "/static/covers/BV1Y11kzrEMd.jpg", "BV1Y11kzrEMd"),
            ("中国奇谭", "B站出品国风动画精选", "全8话", "9.8", "/static/covers/BV1tBkezYELo.jpg", "BV1tBkezYELo"),
            ("长安三万里", "院线高分国漫免费看", "全片 168分钟", "9.7", "/static/covers/BV12CyUzVEBP.jpg", "BV12CyUzVEBP"),
            ("迷宫饭", "全集畅看 · 会员专享", "全24话", "9.8", "/static/covers/BV1KB1rztE4P.jpg", "BV1KB1rztE4P"),
            ("时光代理人", "悬疑治愈口碑佳作", "全24话", "9.8", "/static/covers/BV1u91kzKEBj.jpg", "BV1u91kzKEBj"),
            ("罗小黑战记", "4K修复版独家放送", "全40话", "9.9", "/static/covers/BV15e1BzeEoj.jpg", "BV15e1BzeEoj"),
            ("赛博音浪嘉年华", "Live现场4K杜比全景声", "全片 96分钟", "9.6", "/static/portals/mall_hero.jpg", "BV1zJ1ez4Egt"),
            ("人生一串 第4季", "B站出品深夜美食纪录片", "全6集", "9.6", "/static/covers/BV1ZZ1azQEkJ.jpg", "BV1ZZ1azQEkJ"),
        ]
        by_bvid = {v["bvid"]: v for v in vids}
        vip_shows = []
        for idx, (t, sub, ep, sc, cover_url, bvid) in enumerate(vip_meta):
            v = by_bvid.get(bvid, vids[idx % len(vids)])
            vip_shows.append({
                "title": t,
                "subtitle": sub,
                "ep_label": ep,
                "score": sc,
                "cover": cover_url,
                "bvid": v["bvid"],
            })
        return render_template("vip.html", vip_shows=vip_shows, query="")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Stateful Account-Scoped Write APIs (All require signed-in session!)
# ---------------------------------------------------------------------------

@app.route("/api/video/<bvid>/action", methods=["POST"])
def api_video_action(bvid: str):
    data = request.get_json(silent=True) or {}
    action = str(data.get("action") or "").strip()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        uid = user["uid"]
        v_row = conn.execute("SELECT * FROM videos WHERE bvid = ?", (bvid,)).fetchone()
        if not v_row:
            return jsonify({"ok": False, "error": "视频不存在"}), 404
        v = dict(v_row)
        now = int(time.time())

        act_row = conn.execute(
            "SELECT * FROM user_video_actions WHERE uid = ? AND bvid = ?", (uid, bvid)
        ).fetchone()
        if not act_row:
            conn.execute(
                "INSERT INTO user_video_actions(uid, bvid, updated_at) VALUES (?, ?, ?)", (uid, bvid, now)
            )
            act = {"is_liked": 0, "coin_count": 0, "is_favorited": 0, "is_watch_later": 0}
        else:
            act = dict(act_row)

        already_coined = False
        if action == "like":
            new_val = 0 if act["is_liked"] else 1
            delta = 1 if new_val else -1
            conn.execute("UPDATE user_video_actions SET is_liked = ?, updated_at = ? WHERE uid = ? AND bvid = ?", (new_val, now, uid, bvid))
            conn.execute("UPDATE videos SET likes = MAX(0, likes + ?) WHERE bvid = ?", (delta, bvid))
        elif action == "coin":
            amount = max(1, min(2, int(data.get("amount") or 1)))
            if act["coin_count"] >= 2:
                already_coined = True
            else:
                add_amt = min(amount, 2 - act["coin_count"])
                if user["coins"] < add_amt:
                    return jsonify({"ok": False, "error": "硬币余额不足"}), 400
                conn.execute("UPDATE users SET coins = coins - ? WHERE uid = ?", (add_amt, uid))
                conn.execute(
                    "UPDATE user_video_actions SET coin_count = coin_count + ?, is_liked = 1, updated_at = ? WHERE uid = ? AND bvid = ?",
                    (add_amt, now, uid, bvid),
                )
                like_delta = 0 if act["is_liked"] else 1
                conn.execute(
                    "UPDATE videos SET coins = coins + ?, likes = likes + ? WHERE bvid = ?",
                    (add_amt, like_delta, bvid),
                )
        elif action == "favorite":
            folder_id = data.get("folder_id")
            if folder_id is not None and str(folder_id).isdigit():
                fid = int(folder_id)
                exists = conn.execute(
                    "SELECT 1 FROM favorite_items WHERE folder_id = ? AND bvid = ?", (fid, bvid)
                ).fetchone()
                if exists:
                    conn.execute("DELETE FROM favorite_items WHERE folder_id = ? AND bvid = ?", (fid, bvid))
                else:
                    conn.execute(
                        "INSERT OR IGNORE INTO favorite_items(folder_id, uid, bvid, added_at) VALUES (?, ?, ?, ?)",
                        (fid, uid, bvid, now),
                    )
            else:
                def_f = conn.execute(
                    "SELECT id FROM favorite_folders WHERE uid = ? ORDER BY is_default DESC, id ASC LIMIT 1", (uid,)
                ).fetchone()
                if def_f:
                    fid = int(def_f["id"])
                    if act["is_favorited"]:
                        conn.execute("DELETE FROM favorite_items WHERE uid = ? AND bvid = ?", (uid, bvid))
                    else:
                        conn.execute(
                            "INSERT OR IGNORE INTO favorite_items(folder_id, uid, bvid, added_at) VALUES (?, ?, ?, ?)",
                            (fid, uid, bvid, now),
                        )
            still_fav = 1 if conn.execute("SELECT 1 FROM favorite_items WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone() else 0
            delta = still_fav - int(act["is_favorited"])
            conn.execute("UPDATE user_video_actions SET is_favorited = ?, updated_at = ? WHERE uid = ? AND bvid = ?", (still_fav, now, uid, bvid))
            if delta:
                conn.execute("UPDATE videos SET favorites = MAX(0, favorites + ?) WHERE bvid = ?", (delta, bvid))
        elif action == "watch_later":
            new_val = 0 if act["is_watch_later"] else 1
            conn.execute("UPDATE user_video_actions SET is_watch_later = ?, updated_at = ? WHERE uid = ? AND bvid = ?", (new_val, now, uid, bvid))
        elif action == "share":
            conn.execute("UPDATE videos SET shares = shares + 1 WHERE bvid = ?", (bvid,))
        elif action == "follow":
            target_uid = int(v["owner_mid"])
            exists = conn.execute(
                "SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, target_uid)
            ).fetchone()
            if exists:
                conn.execute("DELETE FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, target_uid))
                conn.execute("UPDATE users SET follower_count = MAX(0, follower_count - 1) WHERE uid = ?", (target_uid,))
            else:
                conn.execute(
                    "INSERT INTO follows(follower_uid, target_uid, created_at) VALUES (?, ?, ?)", (uid, target_uid, now)
                )
                conn.execute("UPDATE users SET follower_count = follower_count + 1 WHERE uid = ?", (target_uid,))
        elif action == "triple":
            # Atomic 一键三连 (Like + Coin + Favorite) synced across Web / Desktop / Mobile
            like_delta = 0 if act["is_liked"] else 1
            coin_add = 1 if (act["coin_count"] < 2 and user["coins"] >= 1) else 0
            if coin_add:
                conn.execute("UPDATE users SET coins = coins - ? WHERE uid = ?", (coin_add, uid))
            def_f = conn.execute(
                "SELECT id FROM favorite_folders WHERE uid = ? ORDER BY is_default DESC, id ASC LIMIT 1", (uid,)
            ).fetchone()
            fav_delta = 0
            if def_f and not act["is_favorited"]:
                conn.execute(
                    "INSERT OR IGNORE INTO favorite_items(folder_id, uid, bvid, added_at) VALUES (?, ?, ?, ?)",
                    (int(def_f["id"]), uid, bvid, now),
                )
                fav_delta = 1
            conn.execute(
                """UPDATE user_video_actions
                   SET is_liked = 1, coin_count = coin_count + ?, is_favorited = 1, updated_at = ?
                   WHERE uid = ? AND bvid = ?""",
                (coin_add, now, uid, bvid),
            )
            conn.execute(
                "UPDATE videos SET likes = likes + ?, coins = coins + ?, favorites = favorites + ? WHERE bvid = ?",
                (like_delta, coin_add, fav_delta, bvid),
            )
        else:
            return jsonify({"ok": False, "error": "未知操作"}), 400

        surface = str(data.get("surface") or request.headers.get("X-Bili-Surface") or "web")
        act_cn = {"like": "点赞", "coin": "投币", "favorite": "收藏", "watch_later": "稍后再看", "share": "分享", "follow": "关注", "triple": "一键三连"}.get(action, action)
        record_sync_event(conn, surface, action, f"{act_cn}《{v['title'][:14]}》", bvid=bvid, uid=uid)
        conn.commit()
        updated_v = dict(conn.execute("SELECT * FROM videos WHERE bvid = ?", (bvid,)).fetchone())
        updated_act = dict(conn.execute("SELECT * FROM user_video_actions WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone())
        is_followed = bool(
            conn.execute("SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, v["owner_mid"])).fetchone()
        )
        coins_left = int(conn.execute("SELECT coins FROM users WHERE uid = ?", (uid,)).fetchone()[0])
        return jsonify(
            {
                "ok": True,
                "already_coined": already_coined,
                "coins_left": coins_left,
                "is_followed": is_followed,
                "video": {**updated_v, **updated_act},
            }
        )
    finally:
        conn.close()


@app.route("/api/users/<int:target_uid>/follow", methods=["POST"])
def api_follow_user(target_uid: int):
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        uid = user["uid"]
        if uid == target_uid:
            return jsonify({"ok": False, "error": "不能关注自己"}), 400
        exists = conn.execute(
            "SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, target_uid)
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, target_uid))
            conn.execute("UPDATE users SET follower_count = MAX(0, follower_count - 1) WHERE uid = ?", (target_uid,))
            followed = False
        else:
            conn.execute(
                "INSERT INTO follows(follower_uid, target_uid, created_at) VALUES (?, ?, ?)",
                (uid, target_uid, int(time.time())),
            )
            conn.execute("UPDATE users SET follower_count = follower_count + 1 WHERE uid = ?", (target_uid,))
            followed = True
        conn.commit()
        fc = int(conn.execute("SELECT follower_count FROM users WHERE uid = ?", (target_uid,)).fetchone()[0])
        return jsonify({"ok": True, "is_followed": followed, "follower_count": fc})
    finally:
        conn.close()


@app.route("/api/video/<bvid>/danmaku", methods=["POST"])
def api_send_danmaku(bvid: str):
    data = request.get_json(silent=True) or {}
    text = str(data.get("text") or "").strip()[:60]
    color = str(data.get("color") or "#ffffff").strip()
    time_sec = max(0, int(data.get("time_sec") or 0))
    if not text:
        return jsonify({"ok": False, "error": "弹幕内容不能为空"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录后发送弹幕"}), 401
        if not conn.execute("SELECT 1 FROM videos WHERE bvid = ?", (bvid,)).fetchone():
            return jsonify({"ok": False, "error": "视频不存在"}), 404
        now = int(time.time())
        cur = conn.execute(
            """INSERT INTO danmaku(bvid, time_sec, text, color, mode, author_uid, author, created_at)
               VALUES (?, ?, ?, ?, 'scroll', ?, ?, ?)""",
            (bvid, time_sec, text, color, user["uid"], user["uname"], now),
        )
        conn.execute("UPDATE videos SET danmaku_count = danmaku_count + 1 WHERE bvid = ?", (bvid,))
        surface = str(data.get("surface") or request.headers.get("X-Bili-Surface") or "web")
        record_sync_event(conn, surface, "danmaku", f"发送弹幕「{text[:14]}」", bvid=bvid, uid=user["uid"])
        conn.commit()
        dm_count = int(conn.execute("SELECT danmaku_count FROM videos WHERE bvid = ?", (bvid,)).fetchone()[0])
        return jsonify(
            {
                "ok": True,
                "danmaku_count": dm_count,
                "danmaku": {
                    "id": cur.lastrowid,
                    "time_sec": time_sec,
                    "text": text,
                    "color": color,
                    "author": user["uname"],
                },
            }
        )
    finally:
        conn.close()


@app.route("/api/video/<bvid>/comments", methods=["POST"])
def api_post_comment(bvid: str):
    data = request.get_json(silent=True) or {}
    content = str(data.get("content") or "").strip()[:500]
    parent_id = data.get("parent_id")
    if parent_id is not None and str(parent_id).isdigit():
        parent_id = int(parent_id)
    else:
        parent_id = None
    if not content:
        return jsonify({"ok": False, "error": "评论内容不能为空"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录后发表评论"}), 401
        if not conn.execute("SELECT 1 FROM videos WHERE bvid = ?", (bvid,)).fetchone():
            return jsonify({"ok": False, "error": "视频不存在"}), 404
        now = int(time.time())
        cur = conn.execute(
            """INSERT INTO comments(bvid, parent_id, author_uid, author, author_avatar, content, likes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
            (bvid, parent_id, user["uid"], user["uname"], user["avatar"], content, now),
        )
        surface = str(data.get("surface") or request.headers.get("X-Bili-Surface") or "web")
        record_sync_event(conn, surface, "comment", f"发表评论「{content[:14]}」", bvid=bvid, uid=user["uid"])
        conn.commit()
        return jsonify(
            {
                "ok": True,
                "comment": {
                    "id": cur.lastrowid,
                    "parent_id": parent_id,
                    "author_uid": user["uid"],
                    "author": user["uname"],
                    "author_avatar": user["avatar"],
                    "content": content,
                    "likes": 0,
                    "created_str": fmt_datetime(now),
                },
            }
        )
    finally:
        conn.close()


@app.route("/api/comments/<int:comment_id>/like", methods=["POST"])
def api_like_comment(comment_id: int):
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        uid = user["uid"]
        row = conn.execute("SELECT * FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "error": "评论不存在"}), 404
        exists = conn.execute(
            "SELECT 1 FROM comment_likes WHERE uid = ? AND comment_id = ?", (uid, comment_id)
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM comment_likes WHERE uid = ? AND comment_id = ?", (uid, comment_id))
            conn.execute("UPDATE comments SET likes = MAX(0, likes - 1) WHERE id = ?", (comment_id,))
            liked = False
        else:
            conn.execute("INSERT INTO comment_likes(uid, comment_id) VALUES (?, ?)", (uid, comment_id))
            conn.execute("UPDATE comments SET likes = likes + 1 WHERE id = ?", (comment_id,))
            liked = True
        conn.commit()
        likes = int(conn.execute("SELECT likes FROM comments WHERE id = ?", (comment_id,)).fetchone()[0])
        return jsonify({"ok": True, "comment": {"id": comment_id, "likes": likes, "is_liked": liked}})
    finally:
        conn.close()


@app.route("/api/comments/<int:comment_id>/delete", methods=["POST"])
def api_delete_comment(comment_id: int):
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        row = conn.execute("SELECT author_uid FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "error": "评论不存在"}), 404
        if int(row["author_uid"]) != user["uid"]:
            return jsonify({"ok": False, "error": "只能删除自己的评论"}), 403
        conn.execute("DELETE FROM comments WHERE id = ? OR parent_id = ?", (comment_id, comment_id))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@app.route("/api/video/<bvid>/progress", methods=["POST"])
def api_save_progress(bvid: str):
    data = request.get_json(silent=True) or {}
    sec = max(0, int(data.get("time_sec") or 0))
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": True, "persisted": False})
        now = int(time.time())
        conn.execute(
            """INSERT INTO watch_history(uid, bvid, last_sec, watched_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(uid, bvid) DO UPDATE SET last_sec = excluded.last_sec, watched_at = excluded.watched_at""",
            (user["uid"], bvid, sec, now),
        )
        conn.commit()
        return jsonify({"ok": True, "persisted": True, "time_sec": sec})
    finally:
        conn.close()


@app.route("/api/favorites/folders", methods=["POST"])
def api_create_folder():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()[:24]
    if not name:
        return jsonify({"ok": False, "error": "收藏夹名称不能为空"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        cur = conn.execute(
            "INSERT INTO favorite_folders(uid, name, is_default, created_at) VALUES (?, ?, 0, ?)",
            (user["uid"], name, int(time.time())),
        )
        conn.commit()
        return jsonify({"ok": True, "folder": {"id": cur.lastrowid, "name": name}})
    finally:
        conn.close()


@app.route("/api/history/clear", methods=["POST"])
def api_clear_history():
    data = request.get_json(silent=True) or {}
    bvid = str(data.get("bvid") or "").strip()
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        if bvid:
            conn.execute("DELETE FROM watch_history WHERE uid = ? AND bvid = ?", (user["uid"], bvid))
        else:
            conn.execute("DELETE FROM watch_history WHERE uid = ?", (user["uid"],))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@app.route("/api/dynamics", methods=["POST"])
def api_post_dynamic():
    data = request.get_json(silent=True) or {}
    content = str(data.get("content") or "").strip()[:400]
    if not content:
        return jsonify({"ok": False, "error": "动态内容不能为空"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录后发布动态"}), 401
        now = int(time.time())
        cur = conn.execute(
            "INSERT INTO dynamics(uid, content, bvid, likes, created_at) VALUES (?, ?, NULL, 0, ?)",
            (user["uid"], content, now),
        )
        surface = str(data.get("surface") or request.headers.get("X-Bili-Surface") or "web")
        record_sync_event(conn, surface, "dynamic", f"发布动态「{content[:14]}」", uid=user["uid"])
        conn.commit()
        return jsonify(
            {
                "ok": True,
                "dynamic": {
                    "id": cur.lastrowid,
                    "uid": user["uid"],
                    "uname": user["uname"],
                    "avatar": user["avatar"],
                    "content": content,
                    "likes": 0,
                    "created_str": fmt_datetime(now),
                },
            }
        )
    finally:
        conn.close()


@app.route("/api/dynamics/<int:dyn_id>/like", methods=["POST"])
def api_like_dynamic(dyn_id: int):
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        uid = user["uid"]
        exists = conn.execute("SELECT 1 FROM dynamic_likes WHERE uid = ? AND dynamic_id = ?", (uid, dyn_id)).fetchone()
        if exists:
            conn.execute("DELETE FROM dynamic_likes WHERE uid = ? AND dynamic_id = ?", (uid, dyn_id))
            conn.execute("UPDATE dynamics SET likes = MAX(0, likes - 1) WHERE id = ?", (dyn_id,))
            liked = False
        else:
            conn.execute("INSERT INTO dynamic_likes(uid, dynamic_id) VALUES (?, ?)", (uid, dyn_id))
            conn.execute("UPDATE dynamics SET likes = likes + 1 WHERE id = ?", (dyn_id,))
            liked = True
        conn.commit()
        likes = int(conn.execute("SELECT likes FROM dynamics WHERE id = ?", (dyn_id,)).fetchone()[0])
        return jsonify({"ok": True, "likes": likes, "is_liked": liked})
    finally:
        conn.close()


@app.route("/api/messages/send", methods=["POST"])
def api_send_message():
    data = request.get_json(silent=True) or {}
    to_uid = int(data.get("to_uid") or 0)
    content = str(data.get("content") or "").strip()[:400]
    if not to_uid or not content:
        return jsonify({"ok": False, "error": "请选择收件人并输入消息内容"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录"}), 401
        target = conn.execute("SELECT uid, uname, avatar FROM users WHERE uid = ?", (to_uid,)).fetchone()
        if not target:
            return jsonify({"ok": False, "error": "目标用户不存在"}), 404
        now = int(time.time())
        cur = conn.execute(
            """INSERT INTO messages(sender_uid, receiver_uid, category, content, related_bvid, is_read, created_at)
               VALUES (?, ?, 'chat', ?, NULL, 0, ?)""",
            (user["uid"], to_uid, content, now),
        )
        conn.commit()
        return jsonify(
            {
                "ok": True,
                "message": {
                    "id": cur.lastrowid,
                    "sender_name": user["uname"],
                    "sender_avatar": user["avatar"],
                    "receiver_name": target["uname"],
                    "content": content,
                    "created_str": fmt_datetime(now),
                },
            }
        )
    finally:
        conn.close()


@app.route("/api/creator/publish", methods=["POST"])
def api_creator_publish():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title") or "").strip()[:80]
    channel = str(data.get("channel") or "生活").strip()
    desc = str(data.get("description") or "").strip()[:400]
    cover = str(data.get("cover") or "").strip()
    if not title:
        return jsonify({"ok": False, "error": "请填写稿件标题"}), 400
    conn = get_conn()
    try:
        user = get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "auth_required": True, "error": "请先登录后投稿"}), 401
        if not cover.startswith("/static/") or not (ROOT / cover.lstrip("/")).is_file() or not (ROOT / cover.lstrip("/")).resolve().is_relative_to(ROOT / "static"):
            row = conn.execute("SELECT cover FROM videos ORDER BY pubdate DESC LIMIT 1").fetchone()
            cover = row["cover"] if row else "/static/banners/header_banner.jpg"
        now = int(time.time())
        bvid = f"BV1u{secrets.token_hex(4).upper()}"
        conn.execute(
            """INSERT INTO videos(
                bvid, aid, cid, title, description, channel, tname, duration, pubdate,
                cover, owner_mid, owner_name, owner_avatar, views, danmaku_count,
                likes, coins, favorites, shares
            ) VALUES (?, 0, 0, ?, ?, ?, ?, 180, ?, ?, ?, ?, ?, 1, 0, 0, 0, 0, 0)""",
            (bvid, title, desc, channel, channel, now, cover, user["uid"], user["uname"], user["avatar"]),
        )
        conn.execute("INSERT INTO video_frames(bvid, seq, time_sec, src) VALUES (?, 0, 0, ?)", (bvid, cover))
        conn.execute(
            "INSERT INTO dynamics(uid, content, bvid, likes, created_at) VALUES (?, ?, ?, 0, ?)",
            (user["uid"], f"发布了新投稿《{title}》，欢迎三连支持！", bvid, now),
        )
        surface = str(data.get("surface") or request.headers.get("X-Bili-Surface") or "web")
        record_sync_event(conn, surface, "publish", f"新投稿《{title[:14]}》", bvid=bvid, uid=user["uid"])
        conn.commit()
        return jsonify({"ok": True, "bvid": bvid, "url": f"/video/{bvid}"})
    finally:
        conn.close()


@app.route("/_reset", methods=["POST", "GET"])
@app.route("/api/reset", methods=["POST", "GET"])
def reset_site():
    digest = reset_runtime_db()
    resp = make_response(jsonify({"ok": True, "site_id": SITE_ID, "runtime_sha256": digest}))
    resp.delete_cookie("bili_session", path="/")
    resp.delete_cookie("bili_logged_out", path="/")
    return resp


@app.route("/_health")
def health():
    ensure_runtime_db()
    conn = get_conn()
    try:
        v_count = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
        f_count = conn.execute("SELECT COUNT(*) FROM video_frames").fetchone()[0]
        u_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        return jsonify({"ok": True, "site_id": SITE_ID, "videos": v_count, "keyframes": f_count, "users": u_count})
    finally:
        conn.close()


@app.route("/favicon.ico")
def favicon():
    return ("", 204)


ensure_runtime_db()

app.register_blueprint(desktop_bp)
app.register_blueprint(mobile_bp)
app.register_blueprint(triple_bp)


from stage2_surfaces import register_stage2
register_stage2(app, get_current_user, _manga_catalog_data)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5188")), debug=False)
