"""Bilibili macOS Desktop Client Surface (/desktop) — Calibrated to official 哔哩哔哩.app v1.21.0 Electron captures.

Shares the exact same SQLite database (`instance/app.db`) and session cookies with Web (/) and Mobile (/m).
"""

from __future__ import annotations

from datetime import datetime
import time
from typing import Any

from flask import Blueprint, abort, jsonify, redirect, render_template, request

from db import ALT_USER_UID, DEFAULT_ACTIVE_UID, get_conn, record_sync_event

desktop_bp = Blueprint("desktop", __name__, url_prefix="/desktop")

DESKTOP_TOP_TABS = [
    {"id": "live", "label": "直播", "href": "/desktop/channel/live"},
    {"id": "recommends", "label": "推荐", "href": "/desktop"},
    {"id": "popular", "label": "热门", "href": "/desktop/popular"},
    {"id": "bangumi", "label": "追番", "href": "/desktop/channel/bangumi"},
    {"id": "cinema", "label": "影视", "href": "/desktop/channel/cinema"},
]

DESKTOP_TAB_CHANNEL_MAP = {
    "live": ("生活", "游戏", "音乐"),
    "bangumi": ("动画", "音乐"),
    "cinema": ("影视", "知识"),
}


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


def _attach_card_meta(conn: Any, videos: list[dict[str, Any]], uid: int | None) -> list[dict[str, Any]]:
    if not videos:
        return videos
    bvids = [v["bvid"] for v in videos]
    placeholders = ",".join("?" for _ in bvids)
    f_rows = conn.execute(
        f"SELECT bvid, src FROM video_frames WHERE bvid IN ({placeholders}) ORDER BY bvid, seq",
        bvids,
    ).fetchall()
    frames_map: dict[str, list[str]] = {}
    for r in f_rows:
        frames_map.setdefault(r["bvid"], []).append(r["src"])

    wl_set: set[str] = set()
    cache_set: set[str] = set()
    liked_set: set[str] = set()
    if uid is not None:
        for r in conn.execute(
            f"SELECT bvid, is_watch_later, is_liked FROM user_video_actions WHERE uid = ? AND bvid IN ({placeholders})",
            [uid, *bvids],
        ).fetchall():
            if r["is_watch_later"]:
                wl_set.add(r["bvid"])
            if r["is_liked"]:
                liked_set.add(r["bvid"])
        for r in conn.execute(
            f"SELECT bvid FROM offline_caches WHERE uid = ? AND bvid IN ({placeholders})",
            [uid, *bvids],
        ).fetchall():
            cache_set.add(r["bvid"])

    for v in videos:
        v["preview_frames"] = frames_map.get(v["bvid"], [v["cover"]])[:6]
        v["is_watch_later"] = v["bvid"] in wl_set
        v["is_cached"] = v["bvid"] in cache_set
        v["is_liked"] = v["bvid"] in liked_set
    return videos


def _desktop_ctx(conn: Any, user: dict[str, Any] | None, *, rail: str = "home", top_tab: str = "recommends") -> dict[str, Any]:
    hot_rows = [dict(r) for r in conn.execute("SELECT rank, keyword, badge FROM hot_searches ORDER BY rank LIMIT 10").fetchall()]
    unread_msgs = 0
    cache_count = 0
    fav_count = 0
    hist_count = 0
    wl_count = 0
    following_count = 0
    dynamics_count = 0
    search_history: list[str] = []
    if user:
        uid = user["uid"]
        unread_msgs = int(conn.execute("SELECT COUNT(*) FROM messages WHERE receiver_uid = ? AND is_read = 0", (uid,)).fetchone()[0])
        cache_count = int(conn.execute("SELECT COUNT(*) FROM offline_caches WHERE uid = ?", (uid,)).fetchone()[0])
        fav_count = int(conn.execute("SELECT COUNT(DISTINCT bvid) FROM favorite_items WHERE uid = ?", (uid,)).fetchone()[0])
        hist_count = int(conn.execute("SELECT COUNT(*) FROM watch_history WHERE uid = ?", (uid,)).fetchone()[0])
        wl_count = int(conn.execute("SELECT COUNT(*) FROM user_video_actions WHERE uid = ? AND is_watch_later = 1", (uid,)).fetchone()[0])
        following_count = int(conn.execute("SELECT COUNT(*) FROM follows WHERE follower_uid = ?", (uid,)).fetchone()[0])
        dynamics_count = int(conn.execute("SELECT COUNT(*) FROM dynamics WHERE uid = ?", (uid,)).fetchone()[0])
        search_history = [
            r["keyword"]
            for r in conn.execute("SELECT keyword FROM search_history WHERE uid = ? ORDER BY searched_at DESC LIMIT 8", (uid,)).fetchall()
        ]
    alt_users = [
        dict(r)
        for r in conn.execute(
            "SELECT uid, username, uname, avatar, level, coins, is_vip, vip_label FROM users WHERE uid IN (?, ?) ORDER BY uid",
            (DEFAULT_ACTIVE_UID, ALT_USER_UID),
        ).fetchall()
    ]
    return {
        "surface": "desktop",
        "desktop_rail": rail,
        "desktop_top_tab": top_tab,
        "desktop_top_tabs": DESKTOP_TOP_TABS,
        "desktop_user": user,
        "desktop_hot_searches": hot_rows,
        "desktop_search_history": search_history,
        "desktop_alt_users": alt_users,
        "desktop_stats": {
            "unread_msgs": unread_msgs,
            "caches": cache_count,
            "favs": fav_count,
            "history": hist_count,
            "watch_later": wl_count,
            "following": following_count,
            "dynamics": dynamics_count,
        },
    }


@desktop_bp.route("/")
@desktop_bp.route("")
def desktop_home():
    offset = max(0, int(request.args.get("offset", "0") or 0))
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        all_videos = [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY views DESC, pubdate DESC").fetchall()]
        n = len(all_videos)
        if n > 0:
            shift = offset % n
            rotated = all_videos[shift:] + all_videos[:shift]
        else:
            rotated = []
        videos = _attach_card_meta(conn, rotated[:30], uid)
        next_offset = (offset + 30) % max(1, n)
        ctx = _desktop_ctx(conn, user, rail="home", top_tab="recommends")
        return render_template(
            "desktop/home.html",
            videos=videos,
            next_offset=next_offset,
            page_mode="recommends",
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/popular")
def desktop_popular():
    sub = request.args.get("sub", "all").strip()
    if sub not in ("all", "weekly", "must", "rank"):
        sub = "all"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        order = {
            "all": "views DESC",
            "weekly": "likes DESC, views DESC",
            "must": "(likes + coins * 3 + favorites * 2) DESC",
            "rank": "(views + likes * 20 + danmaku_count * 40) DESC",
        }[sub]
        videos = [dict(r) for r in conn.execute(f"SELECT * FROM videos ORDER BY {order}").fetchall()]
        videos = _attach_card_meta(conn, videos[(max(1, request.args.get("page",1,type=int) or 1)-1)*30:max(1, request.args.get("page",1,type=int) or 1)*30], uid)
        ctx = _desktop_ctx(conn, user, rail="home", top_tab="popular")
        return render_template(
            "desktop/home.html",
            videos=videos,
            next_offset=0,
            page_mode="popular",
            popular_sub=sub,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/channel/<tab_id>")
def desktop_channel(tab_id: str):
    channels = DESKTOP_TAB_CHANNEL_MAP.get(tab_id)
    if not channels:
        return redirect("/desktop")
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        placeholders = ",".join("?" for _ in channels)
        videos = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM videos WHERE channel IN ({placeholders}) ORDER BY views DESC",
                channels,
            ).fetchall()
        ]
        if len(videos) < 8:
            extra = [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY likes DESC LIMIT 12").fetchall()]
            seen = {v["bvid"] for v in videos}
            videos.extend([v for v in extra if v["bvid"] not in seen])
        videos = _attach_card_meta(conn, videos[(max(1, request.args.get("page",1,type=int) or 1)-1)*30:max(1, request.args.get("page",1,type=int) or 1)*30], uid)
        ctx = _desktop_ctx(conn, user, rail="home", top_tab=tab_id)
        return render_template(
            "desktop/home.html",
            videos=videos,
            next_offset=0,
            page_mode="channel",
            channel_label=next((t["label"] for t in DESKTOP_TOP_TABS if t["id"] == tab_id), tab_id),
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/selected")
def desktop_selected():
    """Immersive full-stage theater feed matching real Bilibili macOS Desktop '精选' tab."""
    idx = max(0, int(request.args.get("i", "0") or 0))
    bvid_arg = (request.args.get("bvid") or "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        all_videos = [dict(r) for r in conn.execute("SELECT * FROM videos ORDER BY likes DESC, views DESC").fetchall()]
        if not all_videos:
            abort(404)
        if bvid_arg:
            for pos, v in enumerate(all_videos):
                if v["bvid"] == bvid_arg:
                    idx = pos
                    break
        idx = idx % len(all_videos)
        video = all_videos[idx]
        bvid = video["bvid"]
        raw_frames = [dict(r) for r in conn.execute("SELECT seq, time_sec, src FROM video_frames WHERE bvid = ? ORDER BY seq", (bvid,)).fetchall()]
        # Start with crisp cover frame at t=0 so videos with dark fade-in intros always open richly
        frames = [{"seq": -1, "time_sec": 0, "src": video["cover"]}] + [f for f in raw_frames if f["src"] != video["cover"]]
        danmaku_rows = [dict(r) for r in conn.execute("SELECT * FROM danmaku WHERE bvid = ? ORDER BY time_sec ASC, id ASC", (bvid,)).fetchall()]
        comments = [dict(r) for r in conn.execute("SELECT * FROM comments WHERE bvid = ? ORDER BY likes DESC, created_at DESC LIMIT 30", (bvid,)).fetchall()]
        owner = conn.execute("SELECT * FROM users WHERE uid = ?", (video["owner_mid"],)).fetchone()
        owner_dict = dict(owner) if owner else {"uid": video["owner_mid"], "uname": video["owner_name"], "avatar": video["owner_avatar"], "follower_count": 56000}

        act = {"is_liked": 0, "coin_count": 0, "is_favorited": 0, "is_watch_later": 0}
        is_followed = False
        is_cached = False
        if uid is not None:
            ar = conn.execute("SELECT * FROM user_video_actions WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone()
            if ar:
                act = dict(ar)
            is_followed = bool(conn.execute("SELECT 1 FROM follows WHERE follower_uid = ? AND target_uid = ?", (uid, video["owner_mid"])).fetchone())
            is_cached = bool(conn.execute("SELECT 1 FROM offline_caches WHERE uid = ? AND bvid = ?", (uid, bvid)).fetchone())

        prev_idx = (idx - 1) % len(all_videos)
        next_idx = (idx + 1) % len(all_videos)
        ctx = _desktop_ctx(conn, user, rail="selected", top_tab="")
        return render_template(
            "desktop/selected.html",
            video=video,
            owner=owner_dict,
            frames=frames,
            danmaku_rows=danmaku_rows,
            comments=comments,
            act=act,
            is_followed=is_followed,
            is_cached=is_cached,
            current_idx=idx,
            total_videos=len(all_videos),
            prev_idx=prev_idx,
            next_idx=next_idx,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/video/<bvid>")
def desktop_video(bvid: str):
    """Dedicated dark Desktop Player window calibrated to official bilipc player.html capture."""
    tab = request.args.get("tab", "intro").strip()
    if tab not in ("intro", "comments", "danmaku"):
        tab = "intro"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        v_row = conn.execute("SELECT * FROM videos WHERE bvid = ?", (bvid,)).fetchone()
        if not v_row:
            abort(404)
        video = dict(v_row)

        # Record watch history & view increment (shared SQLite state!)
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
        # Start with crisp cover frame at t=0 so videos with dark fade-in intros always open richly
        frames = [{"seq": -1, "time_sec": 0, "src": video["cover"]}] + [f for f in raw_frames if f["src"] != video["cover"]]
        danmaku_rows = [dict(r) for r in conn.execute("SELECT * FROM danmaku WHERE bvid = ? ORDER BY time_sec ASC, id ASC", (bvid,)).fetchall()]
        comments = [dict(r) for r in conn.execute("SELECT * FROM comments WHERE bvid = ? ORDER BY created_at DESC, id DESC", (bvid,)).fetchall()]
        liked_comment_ids: set[int] = set()
        if uid is not None and comments:
            cids = [c["id"] for c in comments]
            ph = ",".join("?" for _ in cids)
            liked_comment_ids = {
                r["comment_id"]
                for r in conn.execute(f"SELECT comment_id FROM comment_likes WHERE uid = ? AND comment_id IN ({ph})", [uid, *cids]).fetchall()
            }
        for c in comments:
            c["is_liked"] = c["id"] in liked_comment_ids
        total_comments = len(comments)
        replies_by_parent = {}
        for c in reversed(comments):
            if c["parent_id"] is not None:
                replies_by_parent.setdefault(c["parent_id"], []).append(c)
        comments = [c for c in comments if c["parent_id"] is None]
        for c in comments:
            c["replies"] = replies_by_parent.get(c["id"], [])

        owner_row = conn.execute("SELECT * FROM users WHERE uid = ?", (video["owner_mid"],)).fetchone()
        owner = dict(owner_row) if owner_row else {"uid": video["owner_mid"], "uname": video["owner_name"], "avatar": video["owner_avatar"], "follower_count": 32000}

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
                "SELECT * FROM videos WHERE bvid != ? ORDER BY (channel = ?) DESC, views DESC LIMIT 12",
                (bvid, video["channel"]),
            ).fetchall()
        ]
        prev_bvid = related[-1]["bvid"] if related else bvid
        next_bvid = related[0]["bvid"] if related else bvid

        ctx = _desktop_ctx(conn, user, rail="home", top_tab="")
        return render_template(
            "desktop/player.html",
            total_comments=total_comments,
            video=video,
            owner=owner,
            frames=frames,
            danmaku_rows=danmaku_rows,
            comments=comments,
            act=act,
            is_followed=is_followed,
            is_cached=is_cached,
            resume_sec=resume_sec,
            related=related,
            active_tab=tab,
            prev_bvid=prev_bvid,
            next_bvid=next_bvid,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/dynamic")
def desktop_dynamic():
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
        sql += " ORDER BY d.created_at DESC, d.id DESC LIMIT 40"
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

        ctx = _desktop_ctx(conn, user, rail="dynamic", top_tab="")
        return render_template(
            "desktop/dynamic.html",
            followed_ups=followed_ups,
            dynamics=dynamics,
            dyn_type=dyn_type,
            active_up_uid=int(filter_uid) if filter_uid.isdigit() else 0,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/mine")
def desktop_mine():
    tab = request.args.get("tab", "history").strip()
    if tab not in ("history", "favorites", "watch_later", "caches", "following"):
        tab = "history"
    sub = request.args.get("sub", "default").strip()
    mq = (request.args.get("mq") or "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        items: list[dict[str, Any]] = []
        following_ups: list[dict[str, Any]] = []
        fav_folders: list[dict[str, Any]] = []
        if uid is not None:
            fav_folders = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name FROM favorite_folders WHERE uid = ? ORDER BY id ASC",
                    (uid,),
                ).fetchall()
            ]
            if tab == "history":
                items = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT v.*, h.last_sec, h.watched_at
                           FROM watch_history h JOIN videos v ON v.bvid = h.bvid
                           WHERE h.uid = ? ORDER BY h.watched_at DESC""",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "favorites":
                items = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT DISTINCT v.*, fi.added_at
                           FROM favorite_items fi JOIN videos v ON v.bvid = fi.bvid
                           WHERE fi.uid = ? ORDER BY fi.added_at DESC""",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "watch_later":
                items = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT v.*, a.updated_at
                           FROM user_video_actions a JOIN videos v ON v.bvid = a.bvid
                           WHERE a.uid = ? AND a.is_watch_later = 1 ORDER BY a.updated_at DESC""",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "caches":
                items = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT v.*, c.quality, c.size_mb, c.surface AS cache_surface, c.cached_at
                           FROM offline_caches c JOIN videos v ON v.bvid = c.bvid
                           WHERE c.uid = ? ORDER BY c.cached_at DESC""",
                        (uid,),
                    ).fetchall()
                ]
            elif tab == "following":
                following_ups = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT u.*, f.created_at AS followed_at,
                                  (SELECT COUNT(*) FROM videos v WHERE v.owner_mid = u.uid) AS video_count
                           FROM follows f JOIN users u ON u.uid = f.target_uid
                           WHERE f.follower_uid = ? ORDER BY f.created_at DESC""",
                        (uid,),
                    ).fetchall()
                ]
        if mq and items:
            low = mq.lower()
            items = [v for v in items if low in (v.get("title") or "").lower() or low in (v.get("owner_name") or "").lower()]
        items = _attach_card_meta(conn, items, uid)
        ctx = _desktop_ctx(conn, user, rail="mine", top_tab="")
        return render_template(
            "desktop/mine.html",
            mine_tab=tab,
            mine_sub=sub,
            mine_query=mq,
            fav_folders=fav_folders,
            items=items,
            following_ups=following_ups,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/space")
@desktop_bp.route("/space/<int:target_uid>")
def desktop_space(target_uid: int | None = None):
    """Desktop Personal Space page calibrated to official pc_space_profile.jpg capture."""
    tab = request.args.get("tab", "dynamic").strip()
    if tab not in ("dynamic", "videos", "collections"):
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
        videos = [
            dict(r)
            for r in conn.execute("SELECT * FROM videos WHERE owner_mid = ? ORDER BY pubdate DESC LIMIT 24", (profile_uid,)).fetchall()
        ]
        total_likes = sum(int(v.get("likes") or 0) for v in videos) or 14
        dynamics = [
            dict(r)
            for r in conn.execute(
                """SELECT d.*, u.uname, u.avatar,
                          v.title AS video_title, v.cover AS video_cover, v.duration AS video_duration,
                          v.views AS video_views, v.danmaku_count AS video_danmaku
                   FROM dynamics d JOIN users u ON u.uid = d.uid
                   LEFT JOIN videos v ON v.bvid = d.bvid
                   WHERE d.uid = ? ORDER BY d.created_at DESC, d.id DESC LIMIT 20""",
                (profile_uid,),
            ).fetchall()
        ]
        ctx = _desktop_ctx(conn, user, rail="mine", top_tab="")
        return render_template(
            "desktop/space.html",
            profile=profile,
            is_self=is_self,
            is_followed=is_followed,
            space_tab=tab,
            following_cnt=following_cnt,
            total_likes=total_likes,
            videos=_attach_card_meta(conn, videos, uid),
            dynamics=dynamics,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/search")
def desktop_search():
    q = (request.args.get("q") or "").strip()
    sort = request.args.get("sort", "default").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        if q and uid is not None:
            conn.execute("DELETE FROM search_history WHERE uid = ? AND keyword = ?", (uid, q))
            conn.execute("INSERT INTO search_history(uid, keyword, searched_at) VALUES (?, ?, ?)", (uid, q, int(time.time())))
            conn.commit()
        order = {"views": "views DESC", "pubdate": "pubdate DESC", "danmaku": "danmaku_count DESC"}.get(sort, "views DESC")
        if q:
            like = f"%{q}%"
            videos = [
                dict(r)
                for r in conn.execute(
                    f"""SELECT * FROM videos
                        WHERE title LIKE ? OR owner_name LIKE ? OR channel LIKE ? OR description LIKE ?
                        ORDER BY {order}""",
                    (like, like, like, like),
                ).fetchall()
            ]
        else:
            videos = [dict(r) for r in conn.execute(f"SELECT * FROM videos ORDER BY {order}").fetchall()]
        videos = _attach_card_meta(conn, videos[(max(1, request.args.get("page",1,type=int) or 1)-1)*30:max(1, request.args.get("page",1,type=int) or 1)*30], uid)
        search_hist = []
        if uid is not None:
            search_hist = [
                r["keyword"]
                for r in conn.execute("SELECT keyword FROM search_history WHERE uid = ? ORDER BY searched_at DESC LIMIT 8", (uid,)).fetchall()
            ]
        ctx = _desktop_ctx(conn, user, rail="home", top_tab="")
        return render_template(
            "desktop/search.html",
            query=q,
            sort=sort,
            videos=videos,
            search_history=search_hist,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/message")
def desktop_message():
    msg_tab = request.args.get("tab", "chat").strip()
    if msg_tab not in ("chat", "reply", "at", "like"):
        msg_tab = "chat"
    to_uid_arg = request.args.get("to", "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        messages: list[dict[str, Any]] = []
        contacts: list[dict[str, Any]] = []
        active_peer: dict[str, Any] | None = None
        if uid is not None:
            messages = [
                dict(r)
                for r in conn.execute(
                    """SELECT m.*, s.uname AS sender_name, s.avatar AS sender_avatar,
                              r.uname AS receiver_name
                       FROM messages m
                       JOIN users s ON s.uid = m.sender_uid
                       JOIN users r ON r.uid = m.receiver_uid
                       WHERE m.receiver_uid = ? OR m.sender_uid = ?
                       ORDER BY m.created_at DESC LIMIT 40""",
                    (uid, uid),
                ).fetchall()
            ]
            contacts = [
                dict(r)
                for r in conn.execute("SELECT uid, uname, avatar FROM users WHERE uid != ? ORDER BY is_creator ASC, follower_count DESC LIMIT 10", (uid,)).fetchall()
            ]
            if to_uid_arg.isdigit():
                tid = int(to_uid_arg)
                active_peer = next((c for c in contacts if c["uid"] == tid), None)
            if active_peer is None and contacts:
                active_peer = contacts[0]
            conn.execute("UPDATE messages SET is_read = 1 WHERE receiver_uid = ? AND is_read = 0", (uid,))
            conn.commit()
        ctx = _desktop_ctx(conn, user, rail="message", top_tab="")
        return render_template(
            "desktop/message.html",
            msg_tab=msg_tab,
            messages=messages,
            contacts=contacts,
            active_peer=active_peer,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/creator")
def desktop_creator():
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        covers = [dict(r) for r in conn.execute("SELECT bvid, title, cover FROM videos ORDER BY views DESC LIMIT 8").fetchall()]
        ctx = _desktop_ctx(conn, user, rail="creator", top_tab="")
        return render_template("desktop/creator.html", sample_covers=covers, **ctx)
    finally:
        conn.close()


@desktop_bp.route("/settings")
def desktop_settings():
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        ctx = _desktop_ctx(conn, user, rail="settings", top_tab="")
        return render_template("desktop/settings.html", **ctx)
    finally:
        conn.close()
