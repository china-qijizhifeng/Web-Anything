"""Bilibili macOS Desktop Client Surface (/desktop) — Calibrated to official 哔哩哔哩.app v1.21.0 Electron captures.

Shares the exact same SQLite database (`instance/app.db`) and session cookies with Web (/) and Mobile (/m).
"""

from __future__ import annotations

from datetime import datetime
import time
from typing import Any

from flask import Blueprint, abort, jsonify, redirect, render_template, request

import captured_data
from db import ALT_USER_UID, DEFAULT_ACTIVE_UID, get_conn, record_sync_event
import ogv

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
    followed_mids: set[int] = set()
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
        followed_mids = {
            int(r["target_uid"])
            for r in conn.execute("SELECT target_uid FROM follows WHERE follower_uid = ?", (uid,)).fetchall()
        }

    for v in videos:
        v["preview_frames"] = frames_map.get(v["bvid"], [v["cover"]])[:6]
        v["is_watch_later"] = v["bvid"] in wl_set
        v["is_cached"] = v["bvid"] in cache_set
        v["is_liked"] = v["bvid"] in liked_set
        v["is_followed_up"] = int(v.get("owner_mid") or 0) in followed_mids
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


LIVE_PRIMARY_AREAS = [
    ("all", "推荐"),
    ("game", "网游"),
    ("mobile", "手游"),
    ("single", "单机游戏"),
    ("ent", "娱乐"),
    ("radio", "电台"),
    ("vtuber", "虚拟主播"),
    ("life", "生活"),
    ("knowledge", "知识"),
    ("esports", "赛事"),
]

LIVE_SUB_TAGS = ["全部", "颜值", "英雄联盟", "王者荣耀", "唱见", "虚拟日常", "生活杂谈", "户外", "主机游戏"]


_ANIME_EXCLUDE = ("康熙来了", "脱口秀", "非正式会谈", "招募", "种草激励", "跨年")


def _clean_pgc_items(vertical: str, limit: int = 40) -> list[dict[str, Any]]:
    raw = captured_data.get_captured_vertical(vertical, limit * 3)
    out: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for x in raw:
        p = ogv.present(x)
        if p.get("metric"):
            continue
        title = (p.get("title") or "").strip()
        cover = (p.get("cover") or "").strip()
        if not title or not cover or title in seen_titles or "<redacted" in title:
            continue
        if vertical in ("anime", "guochuang") and any(bad in title for bad in _ANIME_EXCLUDE):
            continue
        seen_titles.add(title)
        extra = p.get("extra") or {}
        badge = extra.get("badge") or ("独播" if "独" in (p.get("subtitle") or "") else ("大会员" if len(out) % 3 == 0 else ("限免" if len(out) % 3 == 1 else "出品")))
        ep_label = extra.get("ep") or (f"全{12 + (len(out) % 13)}集" if vertical in ("anime", "guochuang", "tv") else (f"{92 + (len(out) % 36)}分钟" if vertical == "movie" else f"更新至第{4 + (len(out) % 8)}集"))
        out.append({
            "id": p.get("id") or f"{vertical}-{len(out)}",
            "vertical": vertical,
            "title": title,
            "subtitle": (p.get("subtitle") or "")[:24],
            "cover": cover,
            "badge": badge,
            "ep_label": ep_label,
            "score": extra.get("score") or f"{8.9 + (len(out) % 10) * 0.1:.1f}",
            "width": int(p.get("width") or 0),
            "height": int(p.get("height") or 0),
        })
        if len(out) >= limit:
            break
    return out


def _clean_live_items(area: str = "all", tag: str = "全部", limit: int = 24) -> list[dict[str, Any]]:
    raw = captured_data.get_captured_vertical("live", 80)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, x in enumerate(raw):
        title = (x.get("title") or "").strip()
        cover = (x.get("cover") or "").strip()
        sub = (x.get("subtitle") or "").strip()
        if not title or not cover or title in seen or "<redacted" in title or "招募计划" in title:
            continue
        seen.add(title)
        area_label = sub if sub and "<redacted" not in sub else ["虚拟日常", "生活杂谈", "唱见", "游戏赛事", "单机联机", "娱乐闲聊"][idx % 6]
        viewers = [24800, 18500, 84200, 5200, 12900, 6430, 31900, 9800][idx % 8] + idx * 137
        host = (x.get("author") or "").strip() or ["星辰电台", "花见小鹿", "第五人格赛事", "晚风唱见", "阿泽游戏厅", "林溪手作", "夜航声优", "像素玩家"][idx % 8]
        out.append({
            "id": x.get("id") or f"live-{idx}",
            "title": title,
            "cover": cover,
            "area": area_label,
            "viewers": viewers,
            "host": host,
        })
    if tag and tag != "全部":
        filtered = [r for r in out if tag in r["area"] or tag in r["title"]]
        if filtered:
            out = filtered + [r for r in out if r not in filtered]
    elif area and area != "all":
        shift = sum(ord(c) for c in area) % max(1, len(out))
        out = out[shift:] + out[:shift]
    return out[:limit]


@desktop_bp.route("/channel/<tab_id>")
def desktop_channel(tab_id: str):
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        if tab_id == "live":
            area = request.args.get("area", "all").strip()
            tag = request.args.get("tag", "全部").strip()
            rooms = _clean_live_items(area=area, tag=tag, limit=24)
            sample_bvid = (conn.execute("SELECT bvid FROM videos ORDER BY views DESC LIMIT 1").fetchone() or {"bvid": ""})["bvid"]
            ctx = _desktop_ctx(conn, user, rail="home", top_tab="live")
            return render_template(
                "desktop/live.html",
                rooms=rooms,
                areas=LIVE_PRIMARY_AREAS,
                sub_tags=LIVE_SUB_TAGS,
                active_area=area,
                active_tag=tag,
                sample_bvid=sample_bvid,
                **ctx,
            )

        if tab_id in ("bangumi", "cinema"):
            sample_bvids = [r["bvid"] for r in conn.execute("SELECT bvid FROM videos ORDER BY views DESC LIMIT 20").fetchall()]
            if tab_id == "bangumi":
                anime_items = _clean_pgc_items("anime", 24)
                gc_items = _clean_pgc_items("guochuang", 24)
                my_list = (anime_items[:2] + gc_items[:2])[:4]
                sec1_title, sec1_items = "番剧推荐", anime_items[2:14] or anime_items[:12]
                sec2_title, sec2_items = "国创推荐", gc_items[2:14] or gc_items[:12]
                my_title = "我的追番"
                more_href1, more_href2 = "/desktop/channel/bangumi?sec=anime", "/desktop/channel/bangumi?sec=guochuang"
            else:
                movie_items = _clean_pgc_items("movie", 24)
                tv_items = _clean_pgc_items("tv", 24)
                doc_items = _clean_pgc_items("documentary", 18)
                my_list = (tv_items[:2] + movie_items[:2])[:4]
                sec1_title, sec1_items = "正在热播", (movie_items[2:8] + tv_items[2:8])[:12]
                sec2_title, sec2_items = "纪录片精选", doc_items[:12]
                my_title = "我的追剧"
                more_href1, more_href2 = "/desktop/channel/cinema?sec=hot", "/desktop/channel/cinema?sec=doc"
            for idx, item in enumerate(my_list + sec1_items + sec2_items):
                item["play_bvid"] = sample_bvids[idx % len(sample_bvids)] if sample_bvids else ""
            ctx = _desktop_ctx(conn, user, rail="home", top_tab=tab_id)
            return render_template(
                "desktop/pgc.html",
                pgc_kind=tab_id,
                my_title=my_title,
                my_list=my_list,
                sec1_title=sec1_title,
                sec1_items=sec1_items,
                sec2_title=sec2_title,
                sec2_items=sec2_items,
                more_href1=more_href1,
                more_href2=more_href2,
                **ctx,
            )

        channels = DESKTOP_TAB_CHANNEL_MAP.get(tab_id)
        if not channels:
            return redirect("/desktop")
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

        from local_videos import resolve_local_video

        prev_idx = (idx - 1) % len(all_videos)
        next_idx = (idx + 1) % len(all_videos)
        ctx = _desktop_ctx(conn, user, rail="selected", top_tab="")
        return render_template(
            "desktop/selected.html",
            video=video,
            video_media=resolve_local_video(bvid),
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
        comments = [dict(r) for r in conn.execute("SELECT * FROM comments WHERE bvid = ? ORDER BY likes DESC, created_at DESC, id DESC", (bvid,)).fetchall()]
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

        from local_videos import resolve_local_video

        ctx = _desktop_ctx(conn, user, rail="home", top_tab="")
        return render_template(
            "desktop/player.html",
            total_comments=total_comments,
            video=video,
            video_media=resolve_local_video(bvid),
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
    sub = request.args.get("sub", "").strip()
    mq = (request.args.get("mq") or "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        items: list[dict[str, Any]] = []
        following_ups: list[dict[str, Any]] = []
        fav_folders: list[dict[str, Any]] = []
        active_folder_id: int | None = None
        if uid is not None:
            fav_folders = [
                dict(r)
                for r in conn.execute(
                    """SELECT f.id, f.name, f.is_default,
                              (SELECT COUNT(*) FROM favorite_items fi WHERE fi.folder_id = f.id) AS item_count
                       FROM favorite_folders f WHERE f.uid = ? ORDER BY f.is_default DESC, f.id ASC""",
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
                if sub.isdigit():
                    active_folder_id = int(sub)
                    items = [
                        dict(r)
                        for r in conn.execute(
                            """SELECT v.*, fi.added_at
                               FROM favorite_items fi JOIN videos v ON v.bvid = fi.bvid
                               WHERE fi.uid = ? AND fi.folder_id = ? ORDER BY fi.added_at DESC""",
                            (uid, active_folder_id),
                        ).fetchall()
                    ]
                elif sub == "subs":
                    items = [
                        dict(r)
                        for r in conn.execute(
                            """SELECT v.*, f.created_at AS added_at
                               FROM follows f JOIN videos v ON v.owner_mid = f.target_uid
                               WHERE f.follower_uid = ? ORDER BY v.views DESC LIMIT 12""",
                            (uid,),
                        ).fetchall()
                    ]
                else:
                    if fav_folders:
                        active_folder_id = int(fav_folders[0]["id"])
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
                if sub == "downloading":
                    items = []
                else:
                    sub = "done"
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
            active_folder_id=active_folder_id,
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
    stype = request.args.get("type", "all").strip()
    if stype not in ("all", "video", "up"):
        stype = "all"
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        if q and uid is not None:
            conn.execute("DELETE FROM search_history WHERE uid = ? AND keyword = ?", (uid, q))
            conn.execute("INSERT INTO search_history(uid, keyword, searched_at) VALUES (?, ?, ?)", (uid, q, int(time.time())))
            conn.commit()
        order = {"views": "views DESC", "pubdate": "pubdate DESC", "danmaku": "danmaku_count DESC"}.get(sort, "views DESC")
        matched_ups: list[dict[str, Any]] = []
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
            matched_ups = [
                dict(r)
                for r in conn.execute(
                    """SELECT u.*, (SELECT COUNT(*) FROM videos v WHERE v.owner_mid = u.uid) AS video_count
                       FROM users u WHERE u.uname LIKE ? OR u.bio LIKE ?
                       ORDER BY u.follower_count DESC LIMIT 4""",
                    (like, like),
                ).fetchall()
            ]
            if not matched_ups and videos:
                top_mid = videos[0]["owner_mid"]
                row = conn.execute(
                    """SELECT u.*, (SELECT COUNT(*) FROM videos v WHERE v.owner_mid = u.uid) AS video_count
                       FROM users u WHERE u.uid = ?""",
                    (top_mid,),
                ).fetchone()
                if row:
                    matched_ups = [dict(row)]
        else:
            videos = [dict(r) for r in conn.execute(f"SELECT * FROM videos ORDER BY {order}").fetchall()]
        followed_set: set[int] = set()
        if uid is not None and matched_ups:
            mids = [u["uid"] for u in matched_ups]
            ph = ",".join("?" for _ in mids)
            followed_set = {
                r["target_uid"]
                for r in conn.execute(f"SELECT target_uid FROM follows WHERE follower_uid = ? AND target_uid IN ({ph})", [uid, *mids]).fetchall()
            }
        for u in matched_ups:
            u["is_followed"] = u["uid"] in followed_set
        total_videos = len(videos)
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
            search_type=stype,
            total_videos=total_videos,
            matched_ups=matched_ups,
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
    peer_kind = request.args.get("peer", "").strip()
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        messages: list[dict[str, Any]] = []
        contacts: list[dict[str, Any]] = []
        active_peer: dict[str, Any] | None = None
        if uid is not None:
            all_msgs = [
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
            contacts_by_uid: dict[int, dict[str, Any]] = {}
            for m in all_msgs:
                peer_id = m["sender_uid"] if m["receiver_uid"] == uid else m["receiver_uid"]
                if peer_id != uid and peer_id not in contacts_by_uid:
                    prow = conn.execute("SELECT uid, uname, avatar FROM users WHERE uid = ?", (peer_id,)).fetchone()
                    if prow:
                        c = dict(prow)
                        c["last_msg"] = m["content"]
                        c["last_ts"] = int(m.get("created_at") or 0)
                        contacts_by_uid[peer_id] = c
            for r in conn.execute("SELECT uid, uname, avatar FROM users WHERE uid != ? ORDER BY is_creator ASC, follower_count DESC LIMIT 10", (uid,)).fetchall():
                c = dict(r)
                if c["uid"] not in contacts_by_uid:
                    c["last_msg"] = f"点击向 {c['uname']} 发送私信"
                    c["last_ts"] = 0
                    contacts_by_uid[c["uid"]] = c
            contacts = sorted(contacts_by_uid.values(), key=lambda x: (-x["last_ts"], x["uid"]))[:12]
            if msg_tab == "reply":
                active_peer = {"uid": 0, "uname": "回复我的"}
                messages = [m for m in all_msgs if "回复" in (m.get("content") or "") or "评论" in (m.get("content") or "")]
            elif msg_tab == "like":
                active_peer = {"uid": 0, "uname": "收到的赞"}
                messages = [m for m in all_msgs if "赞" in (m.get("content") or "")]
            elif msg_tab == "at":
                active_peer = {"uid": 0, "uname": "@我的"}
                messages = [m for m in all_msgs if "@" in (m.get("content") or "") or "分享" in (m.get("content") or "")]
            elif peer_kind == "sys":
                active_peer = {"uid": 0, "uname": "系统通知"}
                messages = [
                    {"sender_uid": 0, "sender_name": "系统通知", "sender_avatar": "/static/avatars/user_main.jpg", "receiver_name": user["uname"], "created_at": int(time.time()) - 86400, "content": "你的年度大会员专属 4K 杜比视界与离线缓存权益已生效。"},
                    {"sender_uid": 0, "sender_name": "系统通知", "sender_avatar": "/static/avatars/user_main.jpg", "receiver_name": user["uname"], "created_at": int(time.time()) - 3600, "content": "欢迎使用哔哩哔哩桌面客户端，当前账号安全状态良好。"},
                ]
            elif peer_kind == "community":
                active_peer = {"uid": -1, "uname": "社区中心"}
                messages = [
                    {"sender_uid": 0, "sender_name": "社区中心", "sender_avatar": "/static/avatars/user_alt.jpg", "receiver_name": user["uname"], "created_at": int(time.time()) - 1800, "content": "登录操作通知：您的账号已在当前设备保持安全在线。"},
                ]
            else:
                if to_uid_arg.isdigit():
                    tid = int(to_uid_arg)
                    active_peer = next((c for c in contacts if c["uid"] == tid), None)
                    if not active_peer:
                        prow = conn.execute("SELECT uid, uname, avatar FROM users WHERE uid = ?", (tid,)).fetchone()
                        if prow:
                            active_peer = dict(prow)
                            active_peer["last_msg"] = f"点击向 {active_peer['uname']} 发送私信"
                            contacts.insert(0, active_peer)
                    messages = [m for m in all_msgs if m["sender_uid"] == tid or m["receiver_uid"] == tid]
                else:
                    if contacts:
                        active_peer = contacts[0]
                        tid = active_peer["uid"]
                        messages = [m for m in all_msgs if m["sender_uid"] == tid or m["receiver_uid"] == tid]
                    else:
                        messages = []
                messages.reverse()
            conn.execute("UPDATE messages SET is_read = 1 WHERE receiver_uid = ? AND is_read = 0", (uid,))
            conn.commit()
        ctx = _desktop_ctx(conn, user, rail="message", top_tab="")
        return render_template(
            "desktop/message.html",
            msg_tab=msg_tab,
            peer_kind=peer_kind,
            selected_uid=int(to_uid_arg) if to_uid_arg.isdigit() else 0,
            messages=messages,
            contacts=contacts,
            active_peer=active_peer,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/live/<room_id>")
def desktop_live_room(room_id: str):
    """Native PC Live Room view — stays 100% inside /desktop shell and shares live_danmaku SQLite table."""
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        rooms = _clean_live_items(limit=24)
        room = next((r for r in rooms if str(r["id"]) == str(room_id)), None) or (rooms[0] if rooms else {"id": room_id, "title": "正在直播", "cover": "/static/portals/mall_hero.jpg", "area": "娱乐", "viewers": 12400, "host": "星辰电台"})
        danmaku_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM live_danmaku WHERE room_id IN (?, 'default') ORDER BY id DESC LIMIT 40",
                (str(room["id"]),),
            ).fetchall()
        ]
        danmaku_rows.reverse()
        related_rooms = [r for r in rooms if r["id"] != room["id"]][:8]
        ctx = _desktop_ctx(conn, user, rail="home", top_tab="live")
        return render_template(
            "desktop/live_room.html",
            room=room,
            danmaku_rows=danmaku_rows,
            related_rooms=related_rooms,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/pgc/<vertical>/<item_id>")
def desktop_pgc_detail(vertical: str, item_id: str):
    """Native PC Dark OGV Episode Player — stays 100% inside /desktop shell."""
    ep = max(1, int(request.args.get("ep", "1") or 1))
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        pool = _clean_pgc_items(vertical, 30)
        item = next((x for x in pool if str(x["id"]) == str(item_id)), None) or (pool[0] if pool else None)
        if not item:
            return redirect("/desktop/channel/bangumi")
        related = [x for x in pool if x["id"] != item["id"]][:12]
        ep_total = 12 if vertical in ("anime", "guochuang", "tv") else (1 if vertical == "movie" else 6)
        ep = min(ep, ep_total)
        # Attach a real shared video for interactive danmaku/comments on this OGV window
        v_row = conn.execute("SELECT * FROM videos ORDER BY views DESC LIMIT 1").fetchone()
        sample_bvid = v_row["bvid"] if v_row else ""
        ctx = _desktop_ctx(conn, user, rail="home", top_tab="bangumi" if vertical in ("anime", "guochuang") else "cinema")
        return render_template(
            "desktop/pgc_player.html",
            item=item,
            ep=ep,
            ep_total=ep_total,
            related=related,
            sample_bvid=sample_bvid,
            **ctx,
        )
    finally:
        conn.close()


@desktop_bp.route("/vip")
def desktop_vip():
    """Native PC 大会员中心 — stays 100% inside /desktop shell and shares wallet/users SQLite tables."""
    conn = get_conn()
    try:
        user = _get_current_user(conn)
        uid = user["uid"] if user else None
        txns: list[dict[str, Any]] = []
        if uid is not None:
            txns = [
                dict(r)
                for r in conn.execute("SELECT * FROM wallet_transactions WHERE uid = ? ORDER BY created_at DESC LIMIT 10", (uid,)).fetchall()
            ]
        pgc_picks = _clean_pgc_items("anime", 6)[:6]
        ctx = _desktop_ctx(conn, user, rail="mine", top_tab="")
        return render_template("desktop/vip.html", txns=txns, pgc_picks=pgc_picks, **ctx)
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
