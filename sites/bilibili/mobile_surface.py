"""Bilibili Mobile App Surface (/m) — Calibrated to real Android APK (tv.danmaku.bili) captures.

Shares the exact same SQLite database (`instance/app.db`) and session cookies with Web (/) and Desktop (/desktop).
"""

from __future__ import annotations

import time
from typing import Any

from flask import Blueprint, abort, jsonify, redirect, render_template, request

import captured_data
from db import ALT_USER_UID, DEFAULT_ACTIVE_UID, get_conn, record_sync_event
import ogv

mobile_bp = Blueprint("mobile", __name__, url_prefix="/m")

MOBILE_TOP_TABS = [
    {"id": "live", "label": "直播", "href": "/m/channel/live"},
    {"id": "recommends", "label": "推荐", "href": "/m"},
    {"id": "popular", "label": "热门", "href": "/m/popular"},
    {"id": "anime", "label": "动画", "href": "/m/channel/anime"},
    {"id": "cinema", "label": "影视", "href": "/m/channel/cinema"},
]

MOBILE_CHANNEL_MAP = {
    "live": ("生活", "游戏", "音乐"),
    "anime": ("动画", "音乐"),
    "cinema": ("影视", "知识"),
    "game": ("游戏", "科技"),
    "tech": ("科技", "知识"),
    "music": ("音乐", "生活"),
    "life": ("生活", "美食"),
}

MALL_CATEGORIES = [
    {"id": "all", "label": "推荐", "thumb": "/static/portals/mall_hero.jpg"},
    {"id": "figure", "label": "手办", "thumb": "/static/portals/anime_hero.jpg"},
    {"id": "model", "label": "模型", "thumb": "/static/portals/guochuang_hero.jpg"},
    {"id": "ticket", "label": "漫展", "thumb": "/static/portals/festival.avif"},
    {"id": "blindbox", "label": "盲盒", "thumb": "/static/portals/cheese_hero.jpg"},
    {"id": "goods", "label": "周边", "thumb": "/static/portals/shangri.avif"},
]

MALL_GOODS = [
    {
        "id": "mg-101",
        "title": "哔哩哔哩 2233娘 幻梦礼服 1/7 比例涂装完成品手办",
        "cat": "figure",
        "badge": "预售",
        "price": 699,
        "orig_price": 799,
        "interest": "2.4万+人感兴趣",
        "img": "/static/portals/anime_hero.jpg",
        "tag": "官方正品 · 满减50",
    },
    {
        "id": "mg-102",
        "title": "BilibiliWorld 2026 上海国际动漫展 VIP 单日电子票",
        "cat": "ticket",
        "badge": "漫展",
        "price": 128,
        "orig_price": 168,
        "interest": "6.8万+人感兴趣",
        "img": "/static/portals/festival.avif",
        "tag": "独家票务 · 电子票",
    },
    {
        "id": "mg-103",
        "title": "香格里拉边境 桑乐 战斗姿态 景品手办 现货速发",
        "cat": "figure",
        "badge": "现货",
        "price": 159,
        "orig_price": 199,
        "interest": "1.6万+人感兴趣",
        "img": "/static/portals/shangri.avif",
        "tag": "48小时发货",
    },
    {
        "id": "mg-104",
        "title": "国创经典联名 机甲组装模型 特别电镀配色限定版",
        "cat": "model",
        "badge": "限定",
        "price": 268,
        "orig_price": 320,
        "interest": "9800+人感兴趣",
        "img": "/static/portals/guochuang_hero.jpg",
        "tag": "包邮 · 赠特典底座",
    },
    {
        "id": "mg-105",
        "title": "欧气一番赏 二次元热门角色随机毛绒盲盒（含隐藏款）",
        "cat": "blindbox",
        "badge": "盲盒",
        "price": 59,
        "orig_price": 69,
        "interest": "3.1万+人感兴趣",
        "img": "/static/portals/cheese_hero.jpg",
        "tag": "满3盒立减15",
    },
    {
        "id": "mg-106",
        "title": "名侦探柯南 剧场版 金属徽章+亚克力立牌珍藏礼盒",
        "cat": "goods",
        "badge": "现货",
        "price": 118,
        "orig_price": 148,
        "interest": "1.9万+人感兴趣",
        "img": "/static/portals/conan.avif",
        "tag": "官方授权",
    },
    {
        "id": "mg-107",
        "title": "明日方舟 周年纪念 角色Q版可动粘土人 豪华配件版",
        "cat": "figure",
        "badge": "预售",
        "price": 349,
        "orig_price": 399,
        "interest": "4.2万+人感兴趣",
        "img": "/static/portals/ark.webp",
        "tag": "定金¥50 · 赠挂件",
    },
    {
        "id": "mg-108",
        "title": "BML 哔哩哔哩大型线下演唱会 纪念应援荧光棒套装",
        "cat": "ticket",
        "badge": "展演",
        "price": 89,
        "orig_price": 109,
        "interest": "1.2万+人感兴趣",
        "img": "/static/portals/mall_hero.jpg",
        "tag": "24色可变光",
    },
    {
        "id": "mg-109",
        "title": "蔚蓝档案 校园日常系列 桌面大号加厚锁边鼠标垫",
        "cat": "goods",
        "badge": "现货",
        "price": 79,
        "orig_price": 99,
        "interest": "1.5万+人感兴趣",
        "img": "/static/portals/blue.webp",
        "tag": "800×400mm",
    },
    {
        "id": "mg-110",
        "title": "热门动漫 经典名场面 收藏级精装设定画集（含书签）",
        "cat": "goods",
        "badge": "上新",
        "price": 138,
        "orig_price": 168,
        "interest": "8600+人感兴趣",
        "img": "/static/portals/anime_poster_alt.jpg",
        "tag": "全彩铜版纸",
    },
]


def _get_current_user(conn: Any) -> dict[str, Any] | None:
    if request.cookies.get("bili_logged_out") == "1":
        return None
    token = request.cookies.get("bili_session", "").strip()
    if token:
        row = conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.uid = s.uid WHERE s.token = ?",
            (token,),
        ).fetchone()
        if row:
            return dict(row)
    row = conn.execute("SELECT * FROM users WHERE uid = ?", (DEFAULT_ACTIVE_UID,)).fetchone()
    return dict(row) if row else None


def _mobile_ctx(conn: Any, user: dict[str, Any] | None, *, bottom_tab: str = "home", top_tab: str = "recommends") -> dict[str, Any]:
    stats = {"following": 0, "dynamics": 0, "unread_msgs": 0, "favs": 0, "watch_later": 0, "history": 0, "caches": 0}
    if user:
        uid = user["uid"]
        stats = {
            "following": int(conn.execute("SELECT COUNT(*) FROM follows WHERE follower_uid = ?", (uid,)).fetchone()[0]),
            "dynamics": int(conn.execute("SELECT COUNT(*) FROM dynamics WHERE uid = ?", (uid,)).fetchone()[0]),
            "unread_msgs": int(conn.execute("SELECT COUNT(*) FROM messages WHERE receiver_uid = ? AND is_read = 0", (uid,)).fetchone()[0]),
            "favs": int(conn.execute("SELECT COUNT(DISTINCT bvid) FROM favorite_items WHERE uid = ?", (uid,)).fetchone()[0]),
            "watch_later": int(conn.execute("SELECT COUNT(*) FROM user_video_actions WHERE uid = ? AND is_watch_later = 1", (uid,)).fetchone()[0]),
            "history": int(conn.execute("SELECT COUNT(*) FROM watch_history WHERE uid = ?", (uid,)).fetchone()[0]),
            "caches": int(conn.execute("SELECT COUNT(*) FROM offline_caches WHERE uid = ?", (uid,)).fetchone()[0]),
        }
    alt_users = [
        dict(r)
        for r in conn.execute(
            "SELECT uid, username, uname, avatar, level, coins, is_vip, vip_label FROM users WHERE uid IN (?, ?) ORDER BY uid",
            (DEFAULT_ACTIVE_UID, ALT_USER_UID),
        ).fetchall()
    ]
    sample_covers = [dict(r) for r in conn.execute("SELECT bvid, title, cover FROM videos ORDER BY views DESC LIMIT 6").fetchall()]
    return {
        "surface": "mobile",
        "m_bottom_tab": bottom_tab,
        "m_top_tab": top_tab,
        "m_top_tabs": MOBILE_TOP_TABS,
        "m_user": user,
        "m_stats": stats,
        "m_alt_users": alt_users,
        "m_sample_covers": sample_covers,
    }


def _attach_mobile_flags(conn: Any, videos: list[dict[str, Any]], uid: int | None) -> list[dict[str, Any]]:
    if not videos or uid is None:
        for v in videos:
            v.setdefault("is_cached", False)
            v.setdefault("is_watch_later", False)
            v.setdefault("is_followed_up", False)
        return videos
    bvids = [v["bvid"] for v in videos]
    ph = ",".join("?" for _ in bvids)
    caches = {r["bvid"] for r in conn.execute(f"SELECT bvid FROM offline_caches WHERE uid = ? AND bvid IN ({ph})", [uid, *bvids]).fetchall()}
    wls = {r["bvid"] for r in conn.execute(f"SELECT bvid FROM user_video_actions WHERE uid = ? AND is_watch_later = 1 AND bvid IN ({ph})", [uid, *bvids]).fetchall()}
    followed = {int(r["target_uid"]) for r in conn.execute("SELECT target_uid FROM follows WHERE follower_uid = ?", (uid,)).fetchall()}
    for v in videos:
        v["is_cached"] = v["bvid"] in caches
        v["is_watch_later"] = v["bvid"] in wls
        v["is_followed_up"] = int(v.get("owner_mid") or 0) in followed
    return videos


@mobile_bp.route("/")
@mobile_bp.route("")
def mobile_home():
    offset = max(0, int(request.args.get("offset", "0") or 0))
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        all_videos = [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY views DESC, pubdate DESC").fetchall()]
        n = len(all_videos)
        rotated = (all_videos[offset % n:] + all_videos[: offset % n]) if n else []
        videos = _attach_mobile_flags(conn, rotated[:30], uid)
        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab="recommends")
        return render_template("mobile/home.html", videos=videos, next_offset=(offset + 30) % max(1, n), **ctx)
    finally:
        conn.close()


_MOBILE_OGV_EXCLUDE = ("康熙来了", "脱口秀", "非正式会谈", "招募", "种草激励", "跨年")


def _mobile_ogv_items(verticals: tuple[str, ...], limit: int = 12) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for vname in verticals:
        for x in captured_data.get_captured_vertical(vname, limit * 3):
            p = ogv.present(x)
            if p.get("metric"):
                continue
            title = (p.get("title") or "").strip()
            cover = (p.get("cover") or "").strip()
            if not title or not cover or title in seen or "<redacted" in title:
                continue
            if any(bad in title for bad in _MOBILE_OGV_EXCLUDE):
                continue
            seen.add(title)
            sub = (p.get("subtitle") or "").strip()
            if "<redacted" in sub:
                sub = ""
            out.append({
                "id": p.get("id") or f"{vname}-{len(out)}",
                "vertical": vname,
                "title": title,
                "subtitle": sub[:18] or ("正在直播" if vname == "live" else ("热播推荐" if len(out) % 2 == 0 else "高分精选")),
                "cover": cover,
                "badge": "LIVE" if vname == "live" else ("独播" if len(out) % 3 == 0 else ("大会员" if len(out) % 3 == 1 else "限免")),
                "score": (p.get("extra") or {}).get("score") or f"{8.9 + (len(out) % 10) * 0.1:.1f}",
                "ep_label": f"全{12 + (len(out) % 12)}集" if vname in ("anime", "guochuang", "tv") else ("高清正片" if vname == "movie" else "热播中"),
            })
            if len(out) >= limit:
                return out
    return out


@mobile_bp.route("/channel/<tab_id>")
def mobile_channel(tab_id: str):
    if tab_id == "popular":
        return redirect("/m/popular")
    channels = MOBILE_CHANNEL_MAP.get(tab_id)
    if not channels:
        return redirect("/m")
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        ogv_title = ""
        ogv_items: list[dict[str, Any]] = []
        if tab_id == "anime":
            ogv_title = "番剧与国创热播"
            ogv_items = _mobile_ogv_items(("anime", "guochuang"), 10)
            videos = [dict(r) for r in conn.execute("SELECT * FROM videos WHERE channel IN ('动画','国创','番剧','二次元') ORDER BY views DESC").fetchall()]
        elif tab_id == "cinema":
            ogv_title = "正在热播 · 电影与剧集"
            ogv_items = _mobile_ogv_items(("movie", "tv", "documentary"), 10)
            videos = [dict(r) for r in conn.execute("SELECT * FROM videos WHERE channel IN ('影视','纪录片','知识') ORDER BY views DESC").fetchall()]
        elif tab_id == "live":
            ogv_title = "热门直播间"
            ogv_items = _mobile_ogv_items(("live",), 10)
            ph = ",".join("?" for _ in channels)
            videos = [dict(r) for r in conn.execute(f"SELECT * FROM videos WHERE channel IN ({ph}) ORDER BY views DESC", channels).fetchall()]
        else:
            ph = ",".join("?" for _ in channels)
            videos = [dict(r) for r in conn.execute(f"SELECT * FROM videos WHERE channel IN ({ph}) ORDER BY views DESC", channels).fetchall()]
        if len(videos) < 6:
            extra = [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY likes DESC LIMIT 10").fetchall()]
            seen = {v["bvid"] for v in videos}
            videos.extend([v for v in extra if v["bvid"] not in seen])
        videos = _attach_mobile_flags(conn, videos[(max(1, request.args.get("page",1,type=int) or 1)-1)*30:max(1, request.args.get("page",1,type=int) or 1)*30], uid)
        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab=tab_id if tab_id in ("live", "anime", "cinema") else "recommends")
        return render_template("mobile/home.html", videos=videos, next_offset=0, ogv_title=ogv_title, ogv_items=ogv_items, **ctx)
    finally:
        conn.close()


@mobile_bp.route("/popular")
def mobile_popular():
    sub = request.args.get("sub", "all").strip()
    if sub not in ("all", "rank", "weekly", "must"):
        sub = "all"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        order = {
            "all": "views DESC",
            "rank": "(views + likes * 20) DESC",
            "weekly": "likes DESC, views DESC",
            "must": "(likes + coins * 3 + favorites * 2) DESC",
        }[sub]
        videos = [dict(r) for r in conn.execute(f"SELECT * FROM videos ORDER BY {order}").fetchall()]
        videos = _attach_mobile_flags(conn, videos[(max(1, request.args.get("page",1,type=int) or 1)-1)*30:max(1, request.args.get("page",1,type=int) or 1)*30], uid)
        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab="popular")
        return render_template("mobile/popular.html", videos=videos, pop_sub=sub, **ctx)
    finally:
        conn.close()


@mobile_bp.route("/video/<bvid>")
def mobile_video(bvid: str):
    tab = request.args.get("tab", "about").strip()
    if tab not in ("about", "comments"):
        tab = "about"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        v_row = conn.execute("SELECT * FROM videos WHERE bvid = ?", (bvid,)).fetchone()
        if not v_row:
            abort(404)
        video = dict(v_row)
        now = int(time.time())
        conn.execute("UPDATE videos SET views = views + 1 WHERE bvid = ?", (bvid,))
        if uid is not None:
            conn.execute(
                """INSERT INTO watch_history(uid, bvid, last_sec, watched_at) VALUES (?, ?, 0, ?)
                   ON CONFLICT(uid, bvid) DO UPDATE SET watched_at = excluded.watched_at""",
                (uid, bvid, now),
            )
        conn.commit()
        video["views"] += 1

        raw_frames = [dict(r) for r in conn.execute("SELECT seq, time_sec, src FROM video_frames WHERE bvid = ? ORDER BY seq", (bvid,)).fetchall()]
        frames = [{"seq": -1, "time_sec": 0, "src": video["cover"]}] + [f for f in raw_frames if f["src"] != video["cover"]]
        danmaku_rows = [dict(r) for r in conn.execute("SELECT * FROM danmaku WHERE bvid = ? ORDER BY time_sec ASC, id ASC", (bvid,)).fetchall()]
        comment_sort = request.args.get("sort", "hot").strip()
        if comment_sort not in ("hot", "new"):
            comment_sort = "hot"
        order_clause = "created_at DESC, id DESC" if comment_sort == "new" else "likes DESC, id DESC"
        top_comments = [
            dict(r)
            for r in conn.execute(f"SELECT * FROM comments WHERE bvid = ? AND parent_id IS NULL ORDER BY {order_clause}", (bvid,)).fetchall()
        ]
        reply_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM comments WHERE bvid = ? AND parent_id IS NOT NULL ORDER BY created_at ASC", (bvid,)).fetchall()
        ]
        all_cids = [c["id"] for c in top_comments] + [c["id"] for c in reply_rows]
        liked_cids: set[int] = set()
        if uid is not None and all_cids:
            ph = ",".join("?" for _ in all_cids)
            liked_cids = {
                r["comment_id"]
                for r in conn.execute(f"SELECT comment_id FROM comment_likes WHERE uid = ? AND comment_id IN ({ph})", [uid, *all_cids]).fetchall()
            }
        replies_map: dict[int, list[dict[str, Any]]] = {}
        for rep in reply_rows:
            rep["is_liked"] = rep["id"] in liked_cids
            replies_map.setdefault(int(rep["parent_id"]), []).append(rep)
        for c in top_comments:
            c["is_liked"] = c["id"] in liked_cids
            c["replies"] = replies_map.get(int(c["id"]), [])
        comments = top_comments
        watching_now = 24 + (int(video["views"] or 0) % 160)

        owner_row = conn.execute("SELECT * FROM users WHERE uid = ?", (video["owner_mid"],)).fetchone()
        owner = dict(owner_row) if owner_row else {"uid": video["owner_mid"], "uname": video["owner_name"], "avatar": video["owner_avatar"], "follower_count": 32000}
        owner_video_cnt = int(conn.execute("SELECT COUNT(*) FROM videos WHERE owner_mid = ?", (video["owner_mid"],)).fetchone()[0])

        act = {"is_liked": 0, "coin_count": 0, "is_favorited": 0, "is_watch_later": 0}
        is_followed = False
        is_cached = False
        resume_sec = 0
        if uid is not None:
            ar = conn.execute("SELECT * FROM user_video_actions WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone()
            if ar:
                act = dict(ar)
            is_followed = bool(conn.execute("SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, video["owner_mid"])).fetchone())
            is_cached = bool(conn.execute("SELECT 1 FROM offline_caches WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone())
            hr = conn.execute("SELECT last_sec FROM watch_history WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone()
            if hr:
                resume_sec = int(hr["last_sec"] or 0)

        related = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM videos WHERE bvid != ? ORDER BY (channel = ?) DESC, views DESC LIMIT 10",
                (bvid, video["channel"]),
            ).fetchall()
        ]
        from local_videos import resolve_local_video

        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab="")
        return render_template(
            "mobile/video.html",
            video=video,
            video_media=resolve_local_video(bvid),
            owner=owner,
            owner_video_cnt=owner_video_cnt,
            frames=frames,
            danmaku_rows=danmaku_rows,
            comments=comments,
            total_comments=len(top_comments) + len(reply_rows),
            comment_sort=comment_sort,
            watching_now=watching_now,
            act=act,
            is_followed=is_followed,
            is_cached=is_cached,
            resume_sec=resume_sec,
            related=related,
            active_tab=tab,
            **ctx,
        )
    finally:
        conn.close()


@mobile_bp.route("/dynamic")
def mobile_dynamic():
    filter_uid = request.args.get("uid", "").strip()
    dyn_type = request.args.get("type", "all").strip()
    if dyn_type not in ("all", "video"):
        dyn_type = "all"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        followed_ups: list[dict[str, Any]] = []
        if uid is not None:
            followed_ups = [
                dict(r)
                for r in conn.execute(
                    """SELECT u.uid, u.uname, u.avatar, u.follower_count
                       FROM follows f JOIN users u ON u.uid = f.target_uid
                       WHERE f.follower_uid = ? ORDER BY f.created_at DESC""",
                    (uid,),
                ).fetchall()
            ]
        sql = """SELECT d.*, u.uname, u.avatar,
                        v.title AS video_title, v.cover AS video_cover, v.duration AS video_duration,
                        v.views AS video_views, v.danmaku_count AS video_danmaku
                 FROM dynamics d
                 JOIN users u ON u.uid = d.uid
                 LEFT JOIN videos v ON v.bvid = d.bvid"""
        clauses: list[str] = []
        params: list[Any] = []
        if filter_uid.isdigit():
            clauses.append("d.uid = ?")
            params.append(int(filter_uid))
        if dyn_type == "video":
            clauses.append("d.bvid IS NOT NULL AND d.bvid != ''")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY d.created_at DESC, d.id DESC LIMIT 30"
        dynamics = [dict(r) for r in conn.execute(sql, params).fetchall()]
        liked_ids: set[int] = set()
        if uid is not None and dynamics:
            dids = [d["id"] for d in dynamics]
            ph = ",".join("?" for _ in dids)
            liked_ids = {
                r["dynamic_id"]
                for r in conn.execute(f"SELECT dynamic_id FROM dynamic_likes WHERE uid = ? AND dynamic_id IN ({ph})", [uid, *dids]).fetchall()
            }
        for d in dynamics:
            d["is_liked"] = d["id"] in liked_ids

        # Also query top creators for discovery when logged out or browsing
        creators = [dict(r) for r in conn.execute("SELECT * FROM users WHERE is_creator = 1 ORDER BY follower_count DESC LIMIT 5").fetchall()]
        followed_set = {u["uid"] for u in followed_ups}
        for cr in creators:
            cr["is_followed"] = cr["uid"] in followed_set
            cr["videos"] = [dict(r) for r in conn.execute("SELECT bvid, title, cover, views FROM videos WHERE owner_mid = ? LIMIT 3", (cr["uid"],)).fetchall()]

        ctx = _mobile_ctx(conn, user, bottom_tab="dynamic", top_tab="")
        return render_template(
            "mobile/dynamic.html",
            followed_ups=followed_ups,
            dynamics=dynamics,
            creators=creators,
            dyn_type=dyn_type,
            active_up_uid=int(filter_uid) if filter_uid.isdigit() else 0,
            **ctx,
        )
    finally:
        conn.close()


@mobile_bp.route("/search")
def mobile_search():
    q = (request.args.get("q") or "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        if q and uid is not None:
            conn.execute("DELETE FROM search_history WHERE uid = ? AND keyword = ?", (uid, q))
            conn.execute("INSERT INTO search_history(uid, keyword, searched_at) VALUES (?, ?, ?)", (uid, q, int(time.time())))
            conn.commit()
        hot_rows = [dict(r) for r in conn.execute("SELECT rank, keyword, badge FROM hot_searches ORDER BY rank LIMIT 10").fetchall()]
        search_hist = []
        if uid is not None:
            search_hist = [
                r["keyword"]
                for r in conn.execute("SELECT keyword FROM search_history WHERE uid = ? ORDER BY searched_at DESC LIMIT 8", (uid,)).fetchall()
            ]
        videos = []
        if q:
            like = f"%{q}%"
            videos = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM videos WHERE title LIKE ? OR owner_name LIKE ? OR channel LIKE ? ORDER BY views DESC",
                    (like, like, like),
                ).fetchall()
            ]
        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab="")
        return render_template("mobile/search.html", query=q, hot_searches=hot_rows, search_history=search_hist, videos=videos, **ctx)
    finally:
        conn.close()


@mobile_bp.route("/mall")
def mobile_mall():
    cat = request.args.get("cat", "all").strip()
    q = (request.args.get("q") or "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        goods = list(MALL_GOODS)
        if cat and cat != "all":
            goods = [g for g in goods if g["cat"] == cat]
        if q:
            low = q.lower()
            goods = [g for g in goods if low in g["title"].lower() or low in g["badge"].lower() or low in g["tag"].lower()]
        order_cnt = 0
        if uid is not None:
            order_cnt = int(
                conn.execute("SELECT COUNT(*) FROM wallet_transactions WHERE uid = ? AND kind = 'mall'", (uid,)).fetchone()[0]
            )
        ctx = _mobile_ctx(conn, user, bottom_tab="mall", top_tab="")
        return render_template(
            "mobile/mall.html",
            categories=MALL_CATEGORIES,
            active_cat=cat,
            mall_query=q,
            goods=goods,
            order_cnt=order_cnt,
            **ctx,
        )
    finally:
        conn.close()


@mobile_bp.route("/api/mall/order", methods=["POST"])
def mobile_mall_order():
    body = request.get_json(silent=True) or {}
    item_id = str(body.get("item_id") or "").strip()
    item = next((g for g in MALL_GOODS if g["id"] == item_id), None)
    if not item:
        return jsonify({"ok": False, "error": "商品不存在"}), 404
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        now = int(time.time())
        conn.execute(
            "INSERT INTO wallet_transactions(uid, kind, amount, title, created_at) VALUES (?, 'mall', ?, ?, ?)",
            (user["uid"], int(item["price"]), f"会员购 · {item['title'][:26]}", now),
        )
        record_sync_event(conn, "mobile", "mall_order", f"会员购下单 {item['title'][:16]}", user["uid"])
        conn.commit()
        cnt = int(conn.execute("SELECT COUNT(*) FROM wallet_transactions WHERE uid = ? AND kind = 'mall'", (user["uid"],)).fetchone()[0])
        return jsonify({"ok": True, "order_cnt": cnt, "title": item["title"], "price": item["price"]})
    finally:
        conn.close()


@mobile_bp.route("/mine")
def mobile_mine():
    tab = request.args.get("tab", "overview").strip()
    if tab not in ("overview", "caches", "history", "favorites", "watch_later", "messages", "orders"):
        tab = "overview"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        items: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []
        orders: list[dict[str, Any]] = []
        if uid is not None:
            if tab == "caches":
                items = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT v.*, c.quality, c.size_mb, c.cached_at FROM offline_caches c JOIN videos v ON v.bvid = c.bvid WHERE c.uid = ? ORDER BY c.cached_at DESC",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "history":
                items = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT v.*, h.last_sec, h.watched_at FROM watch_history h JOIN videos v ON v.bvid = h.bvid WHERE h.uid = ? ORDER BY h.watched_at DESC",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "favorites":
                items = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT DISTINCT v.*, fi.added_at FROM favorite_items fi JOIN videos v ON v.bvid = fi.bvid WHERE fi.uid = ? ORDER BY fi.added_at DESC",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "watch_later":
                items = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT v.*, a.updated_at FROM user_video_actions a JOIN videos v ON v.bvid = a.bvid WHERE a.uid = ? AND a.is_watch_later = 1 ORDER BY a.updated_at DESC",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "messages":
                messages = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT m.*, s.uname AS sender_name, s.avatar AS sender_avatar
                           FROM messages m JOIN users s ON s.uid = m.sender_uid
                           WHERE m.receiver_uid = ? OR m.sender_uid = ?
                           ORDER BY m.created_at DESC LIMIT 20""",
                        (uid, uid),
                    ).fetchall()
                ]
                conn.execute("UPDATE messages SET is_read = 1 WHERE receiver_uid = ? AND is_read = 0", (uid,))
                conn.commit()
            elif tab == "orders":
                orders = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM wallet_transactions WHERE uid = ? ORDER BY created_at DESC LIMIT 20",
                        (uid,),
                    ).fetchall()
                ]
        ctx = _mobile_ctx(conn, user, bottom_tab="mine", top_tab="")
        return render_template("mobile/mine.html", mine_tab=tab, items=items, messages=messages, orders=orders, **ctx)
    finally:
        conn.close()


@mobile_bp.route("/settings")
def mobile_settings():
    """Mobile Settings screen calibrated to official Android mob_tab_settings.png."""
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        ctx = _mobile_ctx(conn, user, bottom_tab="mine", top_tab="")
        return render_template("mobile/settings.html", **ctx)
    finally:
        conn.close()


@mobile_bp.route("/space")
@mobile_bp.route("/space/<int:target_uid>")
def mobile_space(target_uid: int | None = None):
    """Mobile Personal Space page reachable from '空间 >' on 我的."""
    tab = request.args.get("tab", "dynamic").strip()
    if tab not in ("dynamic", "videos"):
        tab = "dynamic"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        profile_uid = target_uid if target_uid is not None else (uid or DEFAULT_ACTIVE_UID)
        row = conn.execute("SELECT * FROM users WHERE uid = ?", (profile_uid,)).fetchone()
        if not row:
            abort(404)
        profile = dict(row)
        is_self = (uid is not None and profile_uid == uid)
        is_followed = False
        if uid is not None and not is_self:
            is_followed = bool(conn.execute("SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, profile_uid)).fetchone())
        following_cnt = int(conn.execute("SELECT COUNT(*) FROM follows WHERE follower_uid = ?", (profile_uid,)).fetchone()[0])
        videos = [dict(r) for r in conn.execute("SELECT * FROM videos WHERE owner_mid = ? ORDER BY pubdate DESC LIMIT 20", (profile_uid,)).fetchall()]
        dynamics = [
            dict(r)
            for r in conn.execute(
                """SELECT d.*, u.uname, u.avatar,
                          v.title AS video_title, v.cover AS video_cover, v.duration AS video_duration
                   FROM dynamics d JOIN users u ON u.uid = d.uid
                   LEFT JOIN videos v ON v.bvid = d.bvid
                   WHERE d.uid = ? ORDER BY d.created_at DESC LIMIT 20""",
                (profile_uid,),
            ).fetchall()
        ]
        ctx = _mobile_ctx(conn, user, bottom_tab="mine", top_tab="")
        return render_template(
            "mobile/space.html",
            profile=profile,
            is_self=is_self,
            is_followed=is_followed,
            space_tab=tab,
            following_cnt=following_cnt,
            videos=videos,
            dynamics=dynamics,
            **ctx,
        )
    finally:
        conn.close()



@mobile_bp.route("/live/<room_id>")
def mobile_live_room(room_id: str):
    """Native Mobile Live Room — stays 100% inside /m shell and shares live_danmaku SQLite table."""
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        rooms = _mobile_ogv_items(("live",), 20)
        room = next((r for r in rooms if str(r["id"]) == str(room_id)), None) or (
            rooms[0] if rooms else {"id": room_id, "title": "正在直播", "cover": "/static/portals/mall_hero.jpg", "subtitle": "娱乐"}
        )
        danmaku_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM live_danmaku WHERE room_id IN (?, 'default') ORDER BY id DESC LIMIT 30",
                (str(room["id"]),),
            ).fetchall()
        ]
        danmaku_rows.reverse()
        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab="live")
        return render_template("mobile/live_room.html", room=room, danmaku_rows=danmaku_rows, **ctx)
    finally:
        conn.close()


@mobile_bp.route("/pgc/<vertical>/<item_id>")
def mobile_pgc_detail(vertical: str, item_id: str):
    """Native Mobile OGV Episode Player — stays 100% inside /m shell."""
    ep = max(1, int(request.args.get("ep", "1") or 1))
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        pool = _mobile_ogv_items((vertical,), 24)
        item = next((x for x in pool if str(x["id"]) == str(item_id)), None) or (pool[0] if pool else None)
        if not item:
            return redirect("/m/channel/anime")
        ep_total = 12 if vertical in ("anime", "guochuang", "tv") else (1 if vertical == "movie" else 6)
        ep = min(ep, ep_total)
        related = [x for x in pool if x["id"] != item["id"]][:8]
        ctx = _mobile_ctx(conn, user, bottom_tab="home", top_tab="anime" if vertical in ("anime", "guochuang") else "cinema")
        return render_template("mobile/pgc_player.html", item=item, ep=ep, ep_total=ep_total, related=related, **ctx)
    finally:
        conn.close()
