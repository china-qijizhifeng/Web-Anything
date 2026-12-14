"""Bilibili Mobile App Surface (/m) — Calibrated to real Android APK (tv.danmaku.bili) captures.

Shares the exact same SQLite database (`instance/app.db`) and session cookies with Web (/) and Desktop (/desktop).
"""

from __future__ import annotations

import json
import pathlib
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
    {"id": "all", "label": "推荐", "thumb": "/static/captured/mall/ui_ip_rec.jpg", "plus": False},
    {"id": "figure", "label": "手办", "thumb": "/static/captured/mall/ui_ip_figure.jpg", "plus": True},
    {"id": "miku", "label": "初音未来", "thumb": "/static/captured/mall/api_dc60d4212279.jpg", "plus": True},
    {"id": "ark", "label": "明日方舟", "thumb": "/static/captured/mall/apk_ark_apple.jpg", "plus": True},
    {"id": "eupho", "label": "吹响吧！上", "thumb": "/static/captured/mall/ui_ip_eupho.jpg", "plus": True},
    {"id": "bili", "label": "哔哩哔哩", "thumb": "/static/captured/mall/apk_bili_pillow.jpg", "plus": True},
]

_MALL_CATALOG_PATH = pathlib.Path(__file__).resolve().parent / "static" / "captured" / "mall" / "catalog.json"
_MALL_GOODS_CACHE: list[dict[str, Any]] | None = None


def load_mall_goods() -> list[dict[str, Any]]:
    global _MALL_GOODS_CACHE
    if _MALL_GOODS_CACHE is not None:
        return _MALL_GOODS_CACHE
    if _MALL_CATALOG_PATH.exists():
        try:
            data = json.loads(_MALL_CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                _MALL_GOODS_CACHE = data
                return _MALL_GOODS_CACHE
        except Exception:
            pass
    _MALL_GOODS_CACHE = [
        {
            "id": "mg-gpw5",
            "title": "一发入魂 6款罗技GPW5雪豹",
            "cat": "blindbox",
            "ip": "",
            "badge": "盲盒",
            "badge_style": "blindbox",
            "price_prefix": "到手价",
            "price": 2,
            "price_unit": "/抽",
            "promo": "2折",
            "interest": "1.6万+人感兴趣",
            "img": "/static/captured/mall/30be84b62bbee4.jpg",
            "tag": "魔力赏 · 2折抽赏",
        },
    ]
    return _MALL_GOODS_CACHE


MALL_GOODS = load_mall_goods()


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


MALL_SHOPS: dict[str, dict[str, Any]] = {
    "shop_self": {
        "id": "shop_self",
        "cat": "figure",
        "short": "自营",
        "name": "哔哩哔哩会员购自营店",
        "badge": "5 好物推荐官",
        "fans": 42800,
        "sales": "50万+",
        "rate": "99.84%",
        "views": "37万人浏览",
        "repeat": "3000+回头客",
        "favs": "6.9万人收藏",
        "coupon_val": 5,
        "coupon_min": "58.0",
    },
    "shop_magic": {
        "id": "shop_magic",
        "cat": "blindbox",
        "short": "魔力赏",
        "name": "bilibili魔力赏潮玩社",
        "badge": "5 官方潮玩店",
        "fans": 26400,
        "sales": "20万+",
        "rate": "99.62%",
        "views": "28万人浏览",
        "repeat": "1800+回头客",
        "favs": "4.2万人收藏",
        "coupon_val": 3,
        "coupon_min": "29.0",
    },
    "shop_ticket": {
        "id": "shop_ticket",
        "cat": "ticket",
        "short": "票务",
        "name": "哔哩哔哩会员购票务",
        "badge": "5 独家票务官",
        "fans": 89100,
        "sales": "100万+",
        "rate": "99.91%",
        "views": "64万人浏览",
        "repeat": "9200+回头客",
        "favs": "11万人收藏",
        "coupon_val": 10,
        "coupon_min": "99.0",
    },
    "shop_goods": {
        "id": "shop_goods",
        "cat": "goods",
        "short": "周边",
        "name": "bilibiliGoods官方旗舰店",
        "badge": "5 好物推荐官",
        "fans": 31500,
        "sales": "12万+",
        "rate": "99.84%",
        "views": "37万人浏览",
        "repeat": "3000+回头客",
        "favs": "6.9万人收藏",
        "coupon_val": 3,
        "coupon_min": "58.0",
    },
}


def _shop_for_cat(cat: str) -> dict[str, Any]:
    if cat == "figure":
        return MALL_SHOPS["shop_self"]
    if cat == "blindbox":
        return MALL_SHOPS["shop_magic"]
    if cat == "ticket":
        return MALL_SHOPS["shop_ticket"]
    return MALL_SHOPS["shop_goods"]


def _ensure_mall_tables(conn: Any) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS mall_cart (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid INTEGER NOT NULL,
            item_id TEXT NOT NULL,
            sku_label TEXT NOT NULL DEFAULT '',
            unit_price REAL NOT NULL DEFAULT 0,
            qty INTEGER NOT NULL DEFAULT 1,
            shop_id TEXT NOT NULL DEFAULT 'shop_goods',
            checked INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL,
            UNIQUE(uid, item_id, sku_label)
        );
        CREATE TABLE IF NOT EXISTS mall_shop_follows (
            uid INTEGER NOT NULL,
            shop_id TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (uid, shop_id)
        );
        CREATE TABLE IF NOT EXISTS mall_wishlist (
            uid INTEGER NOT NULL,
            item_id TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            PRIMARY KEY (uid, item_id)
        );
        """
    )


def _cart_count(conn: Any, uid: int | None) -> int:
    if uid is None:
        return 0
    _ensure_mall_tables(conn)
    row = conn.execute("SELECT COALESCE(SUM(qty), 0) AS c FROM mall_cart WHERE uid = ?", (uid,)).fetchone()
    return int(row["c"] or 0) if row else 0


@mobile_bp.route("/mall")
def mobile_mall():
    cat = request.args.get("cat", "all").strip()
    q = (request.args.get("q") or "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        goods = list(load_mall_goods())
        if cat and cat != "all":
            if cat in ("miku", "ark", "eupho", "bili"):
                goods = [g for g in goods if g.get("ip") == cat]
            else:
                goods = [g for g in goods if g.get("cat") == cat]
        if q:
            low = q.lower()
            goods = [g for g in goods if low in g["title"].lower() or low in g.get("badge", "").lower() or low in g.get("tag", "").lower()]
        order_cnt = 0
        if uid is not None:
            order_cnt = int(
                conn.execute("SELECT COUNT(*) FROM wallet_transactions WHERE uid = ? AND kind = 'mall'", (uid,)).fetchone()[0]
            )
        cart_cnt = _cart_count(conn, uid)
        ctx = _mobile_ctx(conn, user, bottom_tab="mall", top_tab="")
        return render_template(
            "mobile/mall.html",
            categories=MALL_CATEGORIES,
            active_cat=cat,
            mall_query=q,
            goods=goods,
            order_cnt=order_cnt,
            cart_cnt=cart_cnt,
            **ctx,
        )
    finally:
        conn.close()


def _build_mall_item_detail(item: dict[str, Any], pool: list[dict[str, Any]]) -> dict[str, Any]:
    """Generate authentic 会员购 detail metadata (SKUs, store, shipping, reviews) matching real APK captures."""
    cat = item.get("cat") or "goods"
    base_price = float(item.get("price") or 49)
    fmt_p = lambda v: int(v) if float(v).is_integer() else round(float(v), 2)
    orig_price = fmt_p(max(base_price + 7, round(base_price * 1.18, 1)))
    coupon_save = 5 if base_price >= 30 else (2 if base_price >= 10 else 0)
    pay_price = fmt_p(max(1, round(base_price - coupon_save, 2)))

    if cat == "figure":
        skus = [
            {"id": "std", "label": f"{item['title'][:14]} 标准正版", "price": fmt_p(base_price), "img": item["img"]},
            {"id": "bonus", "label": "官方特典版（含限定亚克力挂件）", "price": fmt_p(base_price + 30), "img": item["img"]},
            {"id": "box", "label": "豪华防尘展示盒套装", "price": fmt_p(base_price + 88), "img": item["img"]},
        ]
        ship_line = "包邮 · 预售批次按付款顺序发出" if "预售" in item["title"] else "包邮 · 48小时内发货"
        guarantee_line = "支持7天无理由(拆封后不支持) · 正版防伪溯源"
        spec_summary = "正版PVC/ABS · 约20CM"
        store = dict(_shop_for_cat("figure"))
        reviews = [
            {"user": "橘猫三色", "avatar": "/static/avatars/125526.jpg", "text": "涂装和脸模都很还原，包装八角尖尖，自营发货很稳！", "time": "2天前"},
            {"user": "秋叶原观测员", "avatar": "/static/avatars/16015678.jpg", "text": "实物比官图还精致，摆在桌搭里太好看了。", "time": "5天前"},
        ]
    elif cat == "blindbox":
        skus = [
            {"id": "single", "label": "单抽体验（随机款式）", "price": fmt_p(base_price), "img": item["img"]},
            {"id": "six", "label": "欧气6连抽（隐藏概率UP）", "price": fmt_p(base_price * 6), "img": item["img"]},
            {"id": "ten", "label": "十连赏必出高阶款", "price": fmt_p(base_price * 10), "img": item["img"]},
        ]
        ship_line = "满3件包邮 · 魔力赏实时开箱"
        guarantee_line = "官方概率公示 · 支持盒柜一键发货"
        spec_summary = "魔力赏盲盒 · 官方正品"
        store = dict(_shop_for_cat("blindbox"))
        reviews = [
            {"user": "欧皇附体中", "avatar": "/static/avatars/1683678.jpg", "text": "随手两抽直接出了心愿款，顺丰隔天就到！", "time": "1天前"},
            {"user": "次元开箱君", "avatar": "/static/avatars/210752.jpg", "text": "包装严实没有压盒，价格比线下划算。", "time": "4天前"},
        ]
    elif cat == "ticket":
        skus = [
            {"id": "normal", "label": "单日普通电子票（实名制）", "price": fmt_p(base_price), "img": item["img"]},
            {"id": "vip", "label": "单日 VIP 优享票（含限定特典）", "price": fmt_p(base_price + 60), "img": item["img"]},
            {"id": "twoday", "label": "双日通票 + 官方场贩徽章", "price": fmt_p(base_price * 2 - 10), "img": item["img"]},
        ]
        ship_line = "电子票 · 凭二维码扫码核验入场"
        guarantee_line = "官方独家票务 · 演出开始前48小时可退"
        spec_summary = "实名电子票 · 一人一证"
        store = dict(_shop_for_cat("ticket"))
        reviews = [
            {"user": "漫展打卡人", "avatar": "/static/avatars/30502823.jpg", "text": "扫码入场超丝滑，场贩周边也很丰富，体验拉满！", "time": "3天前"},
        ]
    else:
        skus = [
            {"id": "std", "label": f"{item['title'][:14]} 标准款", "price": fmt_p(base_price), "img": item["img"]},
            {"id": "gift", "label": "官方礼盒装（含限定明信片）", "price": fmt_p(base_price + 25), "img": item["img"]},
            {"id": "set", "label": "全套收藏组合装", "price": fmt_p(base_price * 2), "img": item["img"]},
        ]
        ship_line = "包邮 · 5天内发货"
        guarantee_line = "支持7天无理由(拆封后不支持)"
        spec_summary = "官方正版授权 · 精工工艺"
        store = dict(_shop_for_cat("goods"))
        reviews = [
            {"user": "橘猫三色", "avatar": "/static/avatars/125526.jpg", "text": "还行，还不错，手感很舒服做工挺扎实！", "time": "2天前"},
            {"user": "谷子收藏夹", "avatar": "/static/avatars/16015678.jpg", "text": "正版印刷很清晰，发货比预期还快。", "time": "6天前"},
        ]

    # Build a 5-photo carousel using this item + related items in same category/IP
    related = [g for g in pool if g["id"] != item["id"] and (g.get("cat") == cat or (item.get("ip") and g.get("ip") == item.get("ip")))]
    if len(related) < 6:
        related += [g for g in pool if g["id"] != item["id"] and g not in related]
    related = related[:8]
    gallery = [item["img"]] + [g["img"] for g in related[:4]]

    return {
        "orig_price": orig_price,
        "coupon_save": coupon_save,
        "pay_price": pay_price,
        "sold_count": 4 + (abs(hash(item["id"])) % 380),
        "wish_count": 180 + (abs(hash(item["id"])) % 920),
        "view_label": f"{12 + (abs(hash(item['id'])) % 120)}.{abs(hash(item['id'])) % 9}万+人看过",
        "skus": skus,
        "ship_line": ship_line,
        "guarantee_line": guarantee_line,
        "spec_summary": spec_summary,
        "store": store,
        "reviews": reviews,
        "gallery": gallery,
        "related": related[:6],
    }


@mobile_bp.route("/mall/item/<item_id>")
def mobile_mall_item(item_id: str):
    """Native Android 会员购 商品详情页 + 确认订单/规格弹窗 (calibrated to 12/13/14_item_detail.png)."""
    pool = load_mall_goods()
    item = next((g for g in pool if g["id"] == item_id), None)
    if not item:
        abort(404)
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        order_cnt = 0
        if uid is not None:
            order_cnt = int(
                conn.execute("SELECT COUNT(*) FROM wallet_transactions WHERE uid = ? AND kind = 'mall'", (uid,)).fetchone()[0]
            )
        cart_cnt = _cart_count(conn, uid)
        detail = _build_mall_item_detail(item, pool)
        is_wished = False
        if uid is not None:
            _ensure_mall_tables(conn)
            is_wished = bool(
                conn.execute("SELECT 1 FROM mall_wishlist WHERE uid = ? AND item_id = ?", (uid, item_id)).fetchone()
            )
            if is_wished:
                detail["wish_count"] = int(detail["wish_count"]) + 1
        ctx = _mobile_ctx(conn, user, bottom_tab="mall", top_tab="")
        return render_template(
            "mobile/mall_detail.html",
            item=item,
            detail=detail,
            order_cnt=order_cnt,
            cart_cnt=cart_cnt,
            is_wished=is_wished,
            **ctx,
        )
    finally:
        conn.close()


@mobile_bp.route("/api/mall/wish", methods=["POST"])
def mobile_mall_wish():
    body = request.get_json(silent=True) or {}
    item_id = str(body.get("item_id") or "").strip()
    pool = load_mall_goods()
    item = next((g for g in pool if g["id"] == item_id), None)
    if not item:
        return jsonify({"ok": False, "error": "商品不存在"}), 404
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        exists = conn.execute(
            "SELECT 1 FROM mall_wishlist WHERE uid = ? AND item_id = ?", (user["uid"], item_id)
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM mall_wishlist WHERE uid = ? AND item_id = ?", (user["uid"], item_id))
            wished = False
        else:
            conn.execute(
                "INSERT INTO mall_wishlist(uid, item_id, created_at) VALUES (?, ?, ?)",
                (user["uid"], item_id, int(time.time())),
            )
            wished = True
        conn.commit()
        base_wish = 180 + (abs(hash(item["id"])) % 920)
        return jsonify({"ok": True, "wished": wished, "wish_count": base_wish + (1 if wished else 0)})
    finally:
        conn.close()


@mobile_bp.route("/mall/shop/<shop_id>")
def mobile_mall_shop(shop_id: str):
    """Dedicated 会员购 店铺主页 (1:1 calibrated to 23_shop_page.png)."""
    shop = MALL_SHOPS.get(shop_id) or MALL_SHOPS["shop_self"]
    q = (request.args.get("q") or "").strip()
    sort = request.args.get("sort", "default").strip()
    if sort not in ("default", "sales", "price_asc", "price_desc", "new"):
        sort = "default"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        _ensure_mall_tables(conn)
        is_followed = False
        if uid is not None:
            is_followed = bool(
                conn.execute("SELECT 1 FROM mall_shop_follows WHERE uid = ? AND shop_id = ?", (uid, shop["id"])).fetchone()
            )
        pool = load_mall_goods()
        shop_goods = [g for g in pool if _shop_for_cat(g.get("cat") or "goods")["id"] == shop["id"]]
        if q:
            low = q.lower()
            shop_goods = [g for g in shop_goods if low in g["title"].lower() or low in g.get("tag", "").lower()]
        if sort == "price_asc":
            shop_goods.sort(key=lambda x: float(x.get("price") or 0))
        elif sort == "price_desc":
            shop_goods.sort(key=lambda x: -float(x.get("price") or 0))
        elif sort == "new":
            shop_goods = list(reversed(shop_goods))
        elif sort == "sales":
            shop_goods.sort(key=lambda x: -abs(hash(x["id"])) % 500)
        cart_cnt = _cart_count(conn, uid)
        fans_display = shop["fans"] + (1 if is_followed else 0)
        ctx = _mobile_ctx(conn, user, bottom_tab="mall", top_tab="")
        return render_template(
            "mobile/mall_shop.html",
            shop=shop,
            fans_display=fans_display,
            is_followed=is_followed,
            goods=shop_goods,
            shop_query=q,
            sort=sort,
            cart_cnt=cart_cnt,
            **ctx,
        )
    finally:
        conn.close()


@mobile_bp.route("/api/mall/shop/<shop_id>/follow", methods=["POST"])
def mobile_mall_shop_follow(shop_id: str):
    shop = MALL_SHOPS.get(shop_id)
    if not shop:
        return jsonify({"ok": False, "error": "店铺不存在"}), 404
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        exists = conn.execute(
            "SELECT 1 FROM mall_shop_follows WHERE uid = ? AND shop_id = ?", (user["uid"], shop_id)
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM mall_shop_follows WHERE uid = ? AND shop_id = ?", (user["uid"], shop_id))
            followed = False
        else:
            conn.execute(
                "INSERT INTO mall_shop_follows(uid, shop_id, created_at) VALUES (?, ?, ?)",
                (user["uid"], shop_id, int(time.time())),
            )
            followed = True
        conn.commit()
        return jsonify({"ok": True, "followed": followed, "fans": shop["fans"] + (1 if followed else 0)})
    finally:
        conn.close()


@mobile_bp.route("/mall/cart")
def mobile_mall_cart():
    """Dedicated 会员购 购物车页面 (1:1 calibrated to 22_cart_page.png), backed by SQLite mall_cart."""
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        _ensure_mall_tables(conn)
        pool = load_mall_goods()
        by_id = {g["id"]: g for g in pool}
        groups: dict[str, dict[str, Any]] = {}
        total_qty = 0
        checked_total = 0.0
        checked_count = 0
        all_checked = True

        if uid is not None:
            rows = conn.execute(
                "SELECT * FROM mall_cart WHERE uid = ? ORDER BY created_at DESC, id DESC", (uid,)
            ).fetchall()
            for r in rows:
                item = by_id.get(r["item_id"])
                if not item:
                    continue
                sid = r["shop_id"] if r["shop_id"] in MALL_SHOPS else _shop_for_cat(item.get("cat") or "goods")["id"]
                shop = MALL_SHOPS[sid]
                grp = groups.setdefault(sid, {"shop": shop, "items": [], "all_checked": True})
                unit_p = float(r["unit_price"] or item["price"])
                orig_p = round(max(unit_p + 5, unit_p * 1.15), 1)
                qty = int(r["qty"] or 1)
                is_chk = bool(r["checked"])
                total_qty += qty
                if is_chk:
                    checked_total += unit_p * qty
                    checked_count += qty
                else:
                    grp["all_checked"] = False
                    all_checked = False
                grp["items"].append({
                    "cart_id": r["id"],
                    "item_id": item["id"],
                    "title": item["title"],
                    "img": item["img"],
                    "sku_label": r["sku_label"] or f"{item['title'][:12]} 标准款",
                    "unit_price": int(unit_p) if unit_p.is_integer() else round(unit_p, 2),
                    "orig_price": int(orig_p) if float(orig_p).is_integer() else round(orig_p, 1),
                    "qty": qty,
                    "checked": is_chk,
                    "promo": item.get("promo") or "满58减3元",
                })
        if total_qty == 0:
            all_checked = False
        checked_total_fmt = int(checked_total) if float(checked_total).is_integer() else round(checked_total, 2)
        in_cart_ids = {it["item_id"] for g in groups.values() for it in g["items"]}
        recs = [g for g in pool if g["id"] not in in_cart_ids][:8]
        ctx = _mobile_ctx(conn, user, bottom_tab="mall", top_tab="")
        return render_template(
            "mobile/mall_cart.html",
            cart_groups=list(groups.values()),
            total_qty=total_qty,
            checked_count=checked_count,
            checked_total=checked_total_fmt,
            all_checked=all_checked,
            recs=recs,
            **ctx,
        )
    finally:
        conn.close()


@mobile_bp.route("/api/mall/cart/add", methods=["POST"])
def mobile_mall_cart_add():
    body = request.get_json(silent=True) or {}
    item_id = str(body.get("item_id") or "").strip()
    pool = load_mall_goods()
    item = next((g for g in pool if g["id"] == item_id), None)
    if not item:
        return jsonify({"ok": False, "error": "商品不存在"}), 404
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        sku_label = str(body.get("sku") or "").strip()[:32] or f"{item['title'][:14]} 标准款"
        qty = max(1, min(99, int(body.get("qty") or 1)))
        try:
            unit_price = float(body.get("unit_price") if body.get("unit_price") is not None else item["price"])
        except Exception:
            unit_price = float(item["price"])
        shop_id = _shop_for_cat(item.get("cat") or "goods")["id"]
        now = int(time.time())
        conn.execute(
            """INSERT INTO mall_cart(uid, item_id, sku_label, unit_price, qty, shop_id, checked, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 1, ?)
               ON CONFLICT(uid, item_id, sku_label)
               DO UPDATE SET qty = MIN(99, mall_cart.qty + excluded.qty), checked = 1, created_at = excluded.created_at""",
            (user["uid"], item_id, sku_label, unit_price, qty, shop_id, now),
        )
        record_sync_event(conn, "mobile", "mall_cart", f"加入购物车 {item['title'][:16]}", uid=user["uid"])
        conn.commit()
        return jsonify({"ok": True, "cart_cnt": _cart_count(conn, user["uid"]), "title": item["title"]})
    finally:
        conn.close()


@mobile_bp.route("/api/mall/cart/qty", methods=["POST"])
def mobile_mall_cart_qty():
    body = request.get_json(silent=True) or {}
    cart_id = int(body.get("cart_id") or 0)
    delta = int(body.get("delta") or 0)
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        row = conn.execute("SELECT qty FROM mall_cart WHERE id = ? AND uid = ?", (cart_id, user["uid"])).fetchone()
        if not row:
            return jsonify({"ok": False, "error": "记录不存在"}), 404
        new_qty = int(row["qty"]) + delta
        if new_qty <= 0:
            conn.execute("DELETE FROM mall_cart WHERE id = ? AND uid = ?", (cart_id, user["uid"]))
        else:
            conn.execute("UPDATE mall_cart SET qty = ? WHERE id = ? AND uid = ?", (min(99, new_qty), cart_id, user["uid"]))
        conn.commit()
        return jsonify({"ok": True, "qty": max(0, min(99, new_qty)), "cart_cnt": _cart_count(conn, user["uid"])})
    finally:
        conn.close()


@mobile_bp.route("/api/mall/cart/toggle", methods=["POST"])
def mobile_mall_cart_toggle():
    body = request.get_json(silent=True) or {}
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        if body.get("all") is not None:
            val = 1 if body.get("all") else 0
            conn.execute("UPDATE mall_cart SET checked = ? WHERE uid = ?", (val, user["uid"]))
        elif body.get("shop_id"):
            val = 1 if body.get("checked") else 0
            conn.execute("UPDATE mall_cart SET checked = ? WHERE uid = ? AND shop_id = ?", (val, user["uid"], str(body["shop_id"])))
        elif body.get("cart_id"):
            cid = int(body["cart_id"])
            row = conn.execute("SELECT checked FROM mall_cart WHERE id = ? AND uid = ?", (cid, user["uid"])).fetchone()
            if row:
                conn.execute("UPDATE mall_cart SET checked = ? WHERE id = ? AND uid = ?", (0 if row["checked"] else 1, cid, user["uid"]))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@mobile_bp.route("/api/mall/cart/remove", methods=["POST"])
def mobile_mall_cart_remove():
    body = request.get_json(silent=True) or {}
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        if body.get("cart_id"):
            conn.execute("DELETE FROM mall_cart WHERE id = ? AND uid = ?", (int(body["cart_id"]), user["uid"]))
        else:
            conn.execute("DELETE FROM mall_cart WHERE uid = ? AND checked = 1", (user["uid"],))
        conn.commit()
        return jsonify({"ok": True, "cart_cnt": _cart_count(conn, user["uid"])})
    finally:
        conn.close()


@mobile_bp.route("/api/mall/cart/checkout", methods=["POST"])
def mobile_mall_cart_checkout():
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        _ensure_mall_tables(conn)
        rows = conn.execute("SELECT * FROM mall_cart WHERE uid = ? AND checked = 1", (user["uid"],)).fetchall()
        if not rows:
            return jsonify({"ok": False, "error": "请先勾选要结算的商品"}), 400
        by_id = {g["id"]: g for g in load_mall_goods()}
        now = int(time.time())
        total_paid = 0.0
        count = 0
        for r in rows:
            item = by_id.get(r["item_id"])
            if not item:
                continue
            qty = int(r["qty"] or 1)
            amt_f = float(r["unit_price"] or item["price"]) * qty
            amt = max(1, int(round(amt_f)))
            total_paid += amt_f
            count += qty
            conn.execute(
                "INSERT INTO wallet_transactions(uid, kind, amount, title, created_at) VALUES (?, 'mall', ?, ?, ?)",
                (user["uid"], amt, f"会员购 · {item['title'][:20]} ×{qty}", now),
            )
        conn.execute("DELETE FROM mall_cart WHERE uid = ? AND checked = 1", (user["uid"],))
        record_sync_event(conn, "mobile", "mall_order", f"购物车结算 {count} 件商品", uid=user["uid"])
        conn.commit()
        return jsonify({
            "ok": True,
            "count": count,
            "total": int(total_paid) if float(total_paid).is_integer() else round(total_paid, 2),
            "cart_cnt": _cart_count(conn, user["uid"]),
        })
    finally:
        conn.close()


@mobile_bp.route("/api/mall/order", methods=["POST"])
def mobile_mall_order():
    body = request.get_json(silent=True) or {}
    item_id = str(body.get("item_id") or "").strip()
    sku_label = str(body.get("sku") or "").strip()[:24]
    qty = max(1, min(99, int(body.get("qty") or 1)))
    goods_pool = load_mall_goods()
    item = next((g for g in goods_pool if g["id"] == item_id), None)
    if not item:
        return jsonify({"ok": False, "error": "商品不存在"}), 404
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        if not user:
            return jsonify({"ok": False, "error": "请先登录"}), 401
        now = int(time.time())
        raw_total = body.get("pay_amount")
        try:
            paid = float(raw_total) if raw_total is not None else float(item["price"]) * qty
        except Exception:
            paid = float(item["price"]) * qty
        amt = max(1, int(round(paid)))
        suffix = f" ({sku_label}×{qty})" if sku_label else (f" ×{qty}" if qty > 1 else "")
        order_title = f"会员购 · {item['title'][:22]}{suffix}"
        conn.execute(
            "INSERT INTO wallet_transactions(uid, kind, amount, title, created_at) VALUES (?, 'mall', ?, ?, ?)",
            (user["uid"], amt, order_title, now),
        )
        record_sync_event(conn, "mobile", "mall_order", f"会员购下单 {item['title'][:16]}", uid=user["uid"])
        conn.commit()
        cnt = int(conn.execute("SELECT COUNT(*) FROM wallet_transactions WHERE uid = ? AND kind = 'mall'", (user["uid"],)).fetchone()[0])
        return jsonify({"ok": True, "order_cnt": cnt, "title": item["title"], "price": round(paid, 2) if not float(paid).is_integer() else int(paid), "qty": qty, "sku": sku_label})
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
