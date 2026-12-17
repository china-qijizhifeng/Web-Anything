"""Multi-user SQLite database layer with deterministic byte-identical reset for Bilibili."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import time
from typing import Any

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
SEED_DIR = ROOT / "instance_seed"
RUNTIME_DIR = ROOT / "instance"
SEED_DB = SEED_DIR / "seed.db"
RUNTIME_DB = RUNTIME_DIR / "app.db"
MANIFEST_PATH = ROOT / "seed_manifest.json"

DEFAULT_ACTIVE_UID = 354672109
ALT_USER_UID = 354672110

SCHEMA_SQL = """
PRAGMA foreign_keys = OFF;

CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY,
    username TEXT UNIQUE,
    phone TEXT UNIQUE,
    password_hash TEXT NOT NULL DEFAULT '',
    uname TEXT NOT NULL,
    avatar TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 5,
    coins INTEGER NOT NULL DEFAULT 50,
    b_coins INTEGER NOT NULL DEFAULT 6,
    is_vip INTEGER NOT NULL DEFAULT 0,
    vip_label TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    follower_count INTEGER NOT NULL DEFAULT 0,
    is_creator INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    uid INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    bvid TEXT PRIMARY KEY,
    aid INTEGER NOT NULL DEFAULT 0,
    cid INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL,
    tname TEXT NOT NULL DEFAULT '',
    duration INTEGER NOT NULL DEFAULT 180,
    pubdate INTEGER NOT NULL,
    cover TEXT NOT NULL,
    owner_mid INTEGER NOT NULL,
    owner_name TEXT NOT NULL,
    owner_avatar TEXT NOT NULL,
    views INTEGER NOT NULL DEFAULT 0,
    danmaku_count INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    coins INTEGER NOT NULL DEFAULT 0,
    favorites INTEGER NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS video_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bvid TEXT NOT NULL,
    seq INTEGER NOT NULL,
    time_sec INTEGER NOT NULL,
    src TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_video_frames_bvid ON video_frames(bvid, seq);

CREATE TABLE IF NOT EXISTS danmaku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bvid TEXT NOT NULL,
    time_sec INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '#ffffff',
    mode TEXT NOT NULL DEFAULT 'scroll',
    author_uid INTEGER NOT NULL DEFAULT 0,
    author TEXT NOT NULL DEFAULT '用户',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_danmaku_bvid ON danmaku(bvid, time_sec);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bvid TEXT NOT NULL,
    parent_id INTEGER DEFAULT NULL,
    author_uid INTEGER NOT NULL DEFAULT 0,
    author TEXT NOT NULL,
    author_avatar TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    likes INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_bvid ON comments(bvid, created_at DESC);

CREATE TABLE IF NOT EXISTS comment_likes (
    uid INTEGER NOT NULL,
    comment_id INTEGER NOT NULL,
    PRIMARY KEY (uid, comment_id)
);

CREATE TABLE IF NOT EXISTS user_video_actions (
    uid INTEGER NOT NULL,
    bvid TEXT NOT NULL,
    is_liked INTEGER NOT NULL DEFAULT 0,
    coin_count INTEGER NOT NULL DEFAULT 0,
    is_favorited INTEGER NOT NULL DEFAULT 0,
    is_watch_later INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, bvid)
);

CREATE TABLE IF NOT EXISTS favorite_folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL,
    name TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS favorite_items (
    folder_id INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    bvid TEXT NOT NULL,
    added_at INTEGER NOT NULL,
    PRIMARY KEY (folder_id, bvid)
);

CREATE TABLE IF NOT EXISTS follows (
    follower_uid INTEGER NOT NULL,
    target_uid INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (follower_uid, target_uid)
);

CREATE TABLE IF NOT EXISTS watch_history (
    uid INTEGER NOT NULL,
    bvid TEXT NOT NULL,
    last_sec INTEGER NOT NULL DEFAULT 0,
    watched_at INTEGER NOT NULL,
    PRIMARY KEY (uid, bvid)
);

CREATE TABLE IF NOT EXISTS dynamics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL,
    content TEXT NOT NULL,
    bvid TEXT DEFAULT NULL,
    likes INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS dynamic_likes (
    uid INTEGER NOT NULL,
    dynamic_id INTEGER NOT NULL,
    PRIMARY KEY (uid, dynamic_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_uid INTEGER NOT NULL,
    receiver_uid INTEGER NOT NULL,
    category TEXT NOT NULL DEFAULT 'chat',
    content TEXT NOT NULL,
    related_bvid TEXT DEFAULT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS hot_searches (
    rank INTEGER PRIMARY KEY,
    keyword TEXT NOT NULL,
    badge TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS search_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL,
    keyword TEXT NOT NULL,
    searched_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS offline_caches (
    uid INTEGER NOT NULL,
    bvid TEXT NOT NULL,
    quality TEXT NOT NULL DEFAULT '1080P 高清',
    size_mb INTEGER NOT NULL DEFAULT 64,
    surface TEXT NOT NULL DEFAULT 'desktop',
    cached_at INTEGER NOT NULL,
    PRIMARY KEY (uid, bvid)
);

CREATE TABLE IF NOT EXISTS sync_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    surface TEXT NOT NULL DEFAULT 'web',
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    bvid TEXT DEFAULT NULL,
    uid INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS wallet_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'recharge',
    amount INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS live_danmaku (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT NOT NULL,
    uid INTEGER NOT NULL DEFAULT 0,
    author TEXT NOT NULL,
    content TEXT NOT NULL,
    gift_name TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_live_danmaku_room ON live_danmaku(room_id, id DESC);

CREATE TABLE IF NOT EXISTS judgement_votes (
    case_id TEXT NOT NULL,
    uid INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (case_id, uid)
);
CREATE TABLE IF NOT EXISTS charity_donations (
 id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, project_id TEXT NOT NULL, coins INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS live_host_rooms (
 uid INTEGER PRIMARY KEY, room_id TEXT UNIQUE NOT NULL, title TEXT NOT NULL, area TEXT NOT NULL DEFAULT '娱乐'
);
CREATE TABLE IF NOT EXISTS opus_posts (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL, avatar TEXT NOT NULL,
 date TEXT NOT NULL, cover TEXT NOT NULL, bvid TEXT NOT NULL, paragraphs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opus_likes (
 opus_id TEXT NOT NULL REFERENCES opus_posts(id), uid INTEGER NOT NULL, PRIMARY KEY(opus_id,uid)
);
CREATE TABLE IF NOT EXISTS opus_comments (
 id INTEGER PRIMARY KEY, opus_id TEXT NOT NULL REFERENCES opus_posts(id), uid INTEGER NOT NULL,
 content TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS manga_shelf (
 uid INTEGER NOT NULL, mc_id TEXT NOT NULL, chapter INTEGER NOT NULL DEFAULT 1,
 updated_at INTEGER NOT NULL, PRIMARY KEY(uid,mc_id)
);
CREATE TABLE IF NOT EXISTS account_quiz (
 uid INTEGER PRIMARY KEY, score INTEGER NOT NULL, completed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS course_enrollments (
 uid INTEGER NOT NULL, course_id TEXT NOT NULL, title TEXT NOT NULL, created_at INTEGER NOT NULL,
 PRIMARY KEY(uid, course_id)
);
CREATE TABLE IF NOT EXISTS game_reservations (
 uid INTEGER NOT NULL, game_id TEXT NOT NULL, title TEXT NOT NULL, created_at INTEGER NOT NULL,
 PRIMARY KEY(uid, game_id)
);
CREATE TABLE IF NOT EXISTS user_dressup (
 uid INTEGER PRIMARY KEY, skin_id TEXT NOT NULL, skin_name TEXT NOT NULL, accent_hex TEXT NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS activity_signups (
 uid INTEGER NOT NULL, activity_id TEXT NOT NULL, title TEXT NOT NULL, created_at INTEGER NOT NULL,
 PRIMARY KEY(uid, activity_id)
);
CREATE TABLE IF NOT EXISTS promo_orders (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 uid INTEGER NOT NULL, bvid TEXT NOT NULL, title TEXT NOT NULL,
 goal TEXT NOT NULL DEFAULT '播放量', coupon_label TEXT NOT NULL DEFAULT '7折',
 pay_amount INTEGER NOT NULL, orig_amount INTEGER NOT NULL,
 est_range TEXT NOT NULL DEFAULT '625-1750',
 status TEXT NOT NULL DEFAULT '加热中', created_at INTEGER NOT NULL
);

"""


def hash_password(raw: str) -> str:
    return hashlib.sha256(f"bili-local-salt-v1:{raw}".encode("utf-8")).hexdigest()


def verify_password(raw: str, stored_hash: str) -> bool:
    return bool(stored_hash) and secrets.compare_digest(hash_password(raw), stored_hash)


def _ensure_user_avatars() -> None:
    avatars_dir = ROOT / "static" / "avatars"
    avatars_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("user_default.jpg", (0, 174, 236), (255, 255, 255)),
        ("user_alt.jpg", (251, 114, 153), (255, 255, 255)),
    ]
    for fname, bg, fg in specs:
        p = avatars_dir / fname
        if p.is_file():
            continue
        im = Image.new("RGB", (128, 128), bg)
        draw = ImageDraw.Draw(im)
        # Clean stylized Bilibili TV silhouette avatar
        draw.rounded_rectangle([24, 38, 104, 96], radius=14, outline=fg, width=5)
        draw.line([44, 24, 56, 38], fill=fg, width=5)
        draw.line([84, 24, 72, 38], fill=fg, width=5)
        draw.ellipse([44, 58, 54, 68], fill=fg)
        draw.ellipse([74, 58, 84, 68], fill=fg)
        draw.arc([52, 68, 76, 84], start=15, end=165, fill=fg, width=4)
        im.save(p, "JPEG", quality=90)


# Engagement pools + real captured B站 comments/danmaku (lazy-loaded only when building seed.db).
_ENGAGEMENT_LOADED = False
CHANNEL_DISCUSSIONS: dict[str, Any] = {}
MOOD_DISCUSSIONS: dict[str, Any] = {}
_REAL_ENGAGEMENT_PATH = ROOT / "real_engagement.json"
REAL_ENGAGEMENT: dict[str, Any] = {}
VIEWER_NAMES: tuple[str, ...] = (
    '路过的团子', '橘子汽水', '今天也想摸鱼', '小熊不熬夜', '云边的猫', '认真看完再说',
    '一只咸鱼', '半糖乌龙', '星河慢慢走', '周末观察员', '青柠气泡', '山间有风',
    '晚饭吃什么', '纸飞机同学', '豆沙包', '空想收藏家',
)


def _ensure_engagement_pools() -> None:
    global _ENGAGEMENT_LOADED, CHANNEL_DISCUSSIONS, MOOD_DISCUSSIONS, REAL_ENGAGEMENT, VIEWER_NAMES
    if _ENGAGEMENT_LOADED:
        return
    pools_doc = json.loads((ROOT / "engagement_pools.json").read_text(encoding="utf-8"))
    CHANNEL_DISCUSSIONS = pools_doc["channels"]
    MOOD_DISCUSSIONS = pools_doc.get("mood_overrides", {})
    REAL_ENGAGEMENT = (
        json.loads(_REAL_ENGAGEMENT_PATH.read_text(encoding="utf-8")).get("videos", {})
        if _REAL_ENGAGEMENT_PATH.is_file()
        else {}
    )
    if pools_doc.get("real_usernames"):
        VIEWER_NAMES = tuple(pools_doc["real_usernames"])
    _ENGAGEMENT_LOADED = True


def _pick_discussion(video: dict) -> dict:
    _ensure_engagement_pools()
    title = str(video.get("title") or "")
    owner = str(video.get("owner_name") or "")
    hay = f"{title} {owner}"
    if MOOD_DISCUSSIONS:
        if any(k in hay for k in ("差点原地去世", "逆天吐槽", "恐怖烂片", "刘老师")):
            return MOOD_DISCUSSIONS.get("horror_movie_roast", CHANNEL_DISCUSSIONS["影视"])
        if any(k in title for k in ("离世", "逝世", "悼念", "缅怀", "追思", "一路走好", "永别", "告别了这个世界", "去世")):
            return MOOD_DISCUSSIONS.get("memorial_tribute", CHANNEL_DISCUSSIONS["生活" if "生活" in CHANNEL_DISCUSSIONS else "知识"])
        if any(k in hay for k in ("遇害", "猥亵", "诈骗", "案情", "失踪案", "殴打", "受害", "罗翔", "刑法", "霸凌", "重度抑郁", "拘留", "判决", "犯罪")):
            return MOOD_DISCUSSIONS.get("serious_law_crime", CHANNEL_DISCUSSIONS["资讯"])
        if any(k in title for k in ("战争", "珍珠港", "乌克兰", "俄乌", "美军", "海自", "袭击", "冲突", "导弹", "地缘", "抗战", "二战")) and not any(
            ex in title for ex in ("小曲", "时间战争", "全面战争")
        ):
            return MOOD_DISCUSSIONS.get("war_geopolitics_news", CHANNEL_DISCUSSIONS["资讯"])
        if any(k in title for k in ("恐怖", "惊悚", "悬疑", "细思极恐", "影评", "深度解说")):
            return MOOD_DISCUSSIONS.get("horror_movie_roast", CHANNEL_DISCUSSIONS["影视"])
        if any(k in title for k in ("我的世界", "Minecraft", "minecraft", "红石", "苦力怕")):
            return MOOD_DISCUSSIONS.get("minecraft_sandbox", CHANNEL_DISCUSSIONS["游戏"])
        if any(k in title for k in ("哈基米", "哈气", "猫咪", "小猫", "小狗", "柴犬", "柯基", "萌宠", "野生动物")):
            return MOOD_DISCUSSIONS.get("cat_dog_pets", CHANNEL_DISCUSSIONS["娱乐"])
        if any(k in title for k in ("手搓", "开源", "硬件", "拆解", "锂电池", "焊接", "3D打印", "折叠屏", "AI创造", "大模型", "代码")):
            return MOOD_DISCUSSIONS.get("diy_hardware_coding", CHANNEL_DISCUSSIONS["科技数码"])
        if any(k in hay for k in ("影视飓风", "拍到了", "卫星", "风暴", "纪录片", "航拍", "摄影", "相机", "镜头", "8K", "4K", "水下", "世界尽头")):
            return {
                "threads": [
                    ["这画面质感真的像电影大片，开着高码率看太享受了", "制作团队太狠了，每帧都能当壁纸"],
                    ["从前期策划到现场实拍，背后的工作量不敢想", "每次点进来都能刷新对画质上限的认知"],
                    ["这种实拍震撼感是特效完全替代不了的", "大自然和镜头语言结合得太绝了"],
                    ["大屏看直接起鸡皮疙瘩，细节拉满", "果断切最高画质二刷一遍"],
                    ["能把这么硬核的拍摄过程讲得这么生动，佩服", "幕后花絮永远比正片还让人上头"],
                    ["太顶了，这期含金量直接拉满，三连奉上", "年度最佳预定了！"],
                    ["这构图和剪辑节奏太舒服了，完全舍不得快进", "一口气看完意犹未尽"],
                    ["原本只是随便点进来看看，结果彻底看入迷了", "这就是 B 站高质量长视频的魅力"],
                    ["现场环境看着好极端，摄制组真的拼", "平安拍完太不容易了，点赞致敬"],
                    ["配乐和画面节奏卡得太好了，沉浸感拉满", "戴上耳机看体验直接翻倍"],
                    ["每次看这种实拍特辑都觉得科技和镜头太浪漫了", "希望多出这种高规格纪实系列"],
                    ["前排围观！这种大制作值得上全站热门", "已经顺手转发给朋友一起看了"],
                ],
                "danmaku": [
                    "这画质太顶了", "帧帧壁纸", "实拍太震撼了", "年度大片", "直接三连",
                    "高码率拉满", "鸡皮疙瘩起来了", "太牛了", "这镜头绝了", "质感拉满",
                    "看入迷了", "辛苦制作团队", "大屏观影体验极佳", "太美了", "经费在燃烧", "神仙画面",
                    "构图绝了", "戴耳机听好爽", "幕后太硬核了", "震撼我一整年", "太浪漫了", "致敬摄制组",
                    "前排打卡", "不愧是高规格制作",
                ],
            }
        if any(k in title for k in ("做空", "创业", "财富自由", "职场", "金融风暴", "A8", "月薪", "负债")):
            return MOOD_DISCUSSIONS.get("finance_career_growth", CHANNEL_DISCUSSIONS["知识"])
        if any(k in title for k in ("烤冷面", "火锅", "烧烤", "摆摊", "探店", "做饭", "炒菜", "小吃", "大虾", "干饭", "美食")):
            return MOOD_DISCUSSIONS.get("food_cooking_street", CHANNEL_DISCUSSIONS["美食"])
        if any(k in title for k in ("WOTA", "女团舞", "宅舞", "翻跳", "编舞", "coser", "Lolita", "新宝岛", "猛男舞团", "Kpop", "舞蹈")):
            return MOOD_DISCUSSIONS.get("wota_dance_cosplay", CHANNEL_DISCUSSIONS["舞蹈"])
    return CHANNEL_DISCUSSIONS.get(video['channel'], CHANNEL_DISCUSSIONS['娱乐'])


def _seed_number(bvid: str, label: str) -> int:
    return int.from_bytes(hashlib.sha256(f'{bvid}:{label}'.encode()).digest()[:8], 'big')


def _seed_engagement(conn, video, avatars, now):
    _ensure_engagement_pools()
    bvid = video['bvid']
    number = lambda label: _seed_number(bvid, label)
    real_rec = REAL_ENGAGEMENT.get(bvid) if isinstance(REAL_ENGAGEMENT, dict) else None
    real_rec = real_rec if isinstance(real_rec, dict) and real_rec.get("ok") else {}
    discussion = _pick_discussion(video)
    # Hash-sort sampling without replacement avoids repeated phrases in a video.
    threads = sorted(discussion['threads'], key=lambda pair: number('thread:' + pair[0]))
    dm_pool = sorted(discussion['danmaku'], key=lambda text: number('danmaku:' + text))
    dm_count = 16 + number('danmaku-count') % 9
    real_comments = [c for c in (real_rec.get('comments') or []) if (c.get('content') or '').strip()]
    top_count = max(6, min(10, len(real_comments))) if len(real_comments) >= 6 else (6 + number('comment-count') % 5)
    reply_count = 2 + number('reply-count') % 3
    end = max(2, int(video.get('duration', 180)) - 3)
    views = max(1, int(video.get('views') or 0))
    rstat = real_rec.get('stat') or {}
    conn.execute('''UPDATE videos SET likes=?, coins=?, favorites=? WHERE bvid=?''', (
        max(int(rstat.get('likes') or 0), int(video.get('likes') or 0), 12 + views // (18 + number('like-ratio') % 22)),
        max(int(rstat.get('coins') or 0), int(video.get('coins') or 0), 3 + views // (90 + number('coin-ratio') % 120)),
        max(int(rstat.get('favorites') or 0), int(video.get('favorites') or 0), 5 + views // (45 + number('fav-ratio') % 100)), bvid))

    frames = sorted(video.get('frames', []), key=lambda fr: fr['seq'])
    while len(frames) < 4:
        i = len(frames)
        frames.append(dict(seq=max((f['seq'] for f in frames), default=-1) + 1,
                           time_sec=max(0, int(video.get('duration', 180)) - 1) * i // 4,
                           src=video['cover']))
    conn.executemany('INSERT INTO video_frames(bvid, seq, time_sec, src) VALUES (?, ?, ?, ?)',
                     [(bvid, fr['seq'], fr['time_sec'], fr['src']) for fr in frames])

    real_dm = [d for d in (real_rec.get('danmaku') or []) if (d.get('text') or '').strip()]
    captured_dm = real_dm or video.get('danmaku_rows', [])
    colors = ('#ffffff', '#00aeec', '#fb7299', '#ffe135', '#66ff99')
    used_dm_texts: set[str] = set()
    dm_fallback_idx = 0
    for i in range(dm_count):
        span = max(1, (end - 2) // max(1, dm_count))
        if i < len(captured_dm):
            raw_t = captured_dm[i].get('time_sec')
            at = int(max(2, min(end, round(float(raw_t))))) if raw_t is not None else min(end, 2 + (end - 2) * i // dm_count + number(f'dm-time-{i}') % span)
            text = captured_dm[i]['text']
            used_dm_texts.add(text)
        else:
            at = min(end, 2 + (end - 2) * i // dm_count + number(f'dm-time-{i}') % span)
            while dm_fallback_idx < len(dm_pool) and dm_pool[dm_fallback_idx] in used_dm_texts:
                dm_fallback_idx += 1
            text = dm_pool[dm_fallback_idx % len(dm_pool)]
            dm_fallback_idx += 1
            used_dm_texts.add(text)
        dm_author = VIEWER_NAMES[number(f'dm-author-{i}') % len(VIEWER_NAMES)]
        conn.execute('''INSERT INTO danmaku(bvid,time_sec,text,color,mode,author_uid,author,created_at)
                        VALUES (?,?,?,?,?,0,?,?)''',
                     (bvid, at, text, colors[(i + number('color')) % len(colors)],
                      ('top' if i % 9 == 0 else 'bottom' if i % 9 == 5 else 'scroll'),
                      dm_author, now - 180 - number(f'dm-created-{i}') % 86400))

    captured_comments = real_comments or video.get('comment_rows', [])
    parent_ids = []
    parent_real_subs: list[tuple[int, dict]] = []
    comment_times = {}
    first_comment_at = min(now - 120, int(video.get('pubdate') or now - 172800))
    available = max(1, now - first_comment_at - 120)
    author_offset = number('comment-author')
    used_authors: set[str] = set()

    def _pick_unique_author(slot: int, preferred: str | None = None) -> str:
        if preferred and preferred.strip():
            used_authors.add(preferred.strip())
            return preferred.strip()
        for step in range(32):
            cand = VIEWER_NAMES[(number(f'viewer-{slot}-{step}')) % len(VIEWER_NAMES)]
            if cand not in used_authors:
                used_authors.add(cand)
                return cand
        return VIEWER_NAMES[(author_offset + slot) % len(VIEWER_NAMES)]

    def insert_comment(i, content, likes, parent=None, captured=None):
        cm = captured or {}
        if parent is None:
            raw_ct = cm.get('ctime') or cm.get('created_at')
            created = int(raw_ct) if raw_ct and int(raw_ct) < now - 60 else (first_comment_at + number(f'comment-time-{i}') % available)
        else:
            raw_ct = cm.get('ctime') or cm.get('created_at')
            p_time = comment_times[parent]
            if raw_ct and int(raw_ct) > p_time and int(raw_ct) < now - 10:
                created = int(raw_ct)
            else:
                created = min(now - 30, p_time + 61 + number(f'reply-delay-{i}') % 7000)
        author_name = _pick_unique_author(i, cm.get('author'))
        row_id = conn.execute('''INSERT INTO comments(bvid,parent_id,author_uid,author,author_avatar,content,likes,created_at)
                               VALUES (?,?,?,?,?,?,?,?)''',
                            (bvid, parent, int(cm.get('author_uid', 0)),
                             author_name,
                             avatars[(author_offset + i) % len(avatars)], content, likes,
                             created)).lastrowid
        comment_times[row_id] = created
        return row_id

    neutral_pad = (
        '画质和质感太顶了，大屏看真的爽',
        '这期内容质量好高，直接投币收藏',
        '开头就被吸引住了，一口气拉满进度条',
        '制作太用心了，幕后肯定花了不少功夫',
        '看完意犹未尽，催更下一期！',
        '果然点进来就没让我失望，三连支持',
    )
    for i in range(top_count):
        cm = captured_comments[i] if i < len(captured_comments) else {}
        if (cm.get('content') or '').strip():
            content = cm['content'].strip()
        elif captured_comments:
            content = neutral_pad[(number('pad-offset') + i) % len(neutral_pad)]
        else:
            content = threads[i % len(threads)][0]
        if cm.get('content'):
            likes = max(1, int(cm.get('likes') or 0))
        else:
            likes = (top_count - i) ** 2 * (2 + number('hot-scale') % 9) + number(f'likes-{i}') % 8
        pid = insert_comment(i, content, likes, captured=cm)
        parent_ids.append(pid)
        for sub in (cm.get('replies') or [])[:2]:
            if (sub.get('content') or '').strip():
                parent_real_subs.append((pid, sub))

    # Insert real captured nested sub-replies first (up to 4), then top up to 2..4 to satisfy engagement invariant
    inserted_replies = 0
    for r_idx, (pid, sub) in enumerate(parent_real_subs[:4]):
        insert_comment(
            top_count + inserted_replies,
            sub['content'].strip(),
            max(1, int(sub.get('likes') or 0)),
            parent=pid,
            captured=sub,
        )
        inserted_replies += 1

    target_replies = min(4, max(2, inserted_replies if inserted_replies >= 2 else reply_count))
    neutral_replies = ('确实是这样', '说到心坎里了', '同意，很有共鸣', '同感，看完特意来翻评论区')
    for i in range(inserted_replies, target_replies):
        p_idx = i % len(parent_ids)
        parent = parent_ids[p_idx]
        if p_idx < len(captured_comments):
            content = neutral_replies[number(f'captured-reply-{i}') % len(neutral_replies)]
        else:
            content = threads[p_idx % len(threads)][1]
        if number(f'reply-mention-{i}') % 3 == 0:
            p_author = conn.execute('SELECT author FROM comments WHERE id=?', (parent,)).fetchone()[0]
            content = f'回复 @{p_author}：{content}'
        insert_comment(top_count + i, content, 1 + number(f'reply-likes-{i}') % 65, parent)


def build_seed_db(force: bool = False) -> Path:
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if SEED_DB.is_file() and not force:
        return SEED_DB

    _ensure_user_avatars()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    videos = manifest.get("videos", [])
    captured_avatars = manifest.get("captured_up_avatars", [])
    for v in videos:
        uid_ava_rel = f"/static/avatars/{int(v['owner_mid'])}.jpg"
        if (ROOT / uid_ava_rel.lstrip("/")).is_file():
            v["owner_avatar"] = uid_ava_rel
            continue
        cur_ava = (v.get("owner_avatar") or "").strip()
        is_real_existing = (
            cur_ava.startswith("/static/avatars/")
            and not cur_ava.endswith(("user_default.jpg", "user_alt.jpg"))
            and (ROOT / cur_ava.lstrip("/")).is_file()
        )
        if captured_avatars and not is_real_existing:
            v["owner_avatar"] = captured_avatars[int(v["owner_mid"]) % len(captured_avatars)]
    hot_searches = manifest.get("hot_searches", [])
    now = int(manifest.get("catalog_captured_at") or manifest.get("captured_at") or 1796860800)
    engagement_avatars = ["/static/avatars/" + p.name for p in sorted((ROOT / "static/avatars").glob("up_*.jpg"))]
    if not engagement_avatars:
        raise ValueError("Seed engagement requires captured static/avatars/up_*.jpg assets")

    tmp_db = SEED_DIR / ".seed.db.tmp"
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(tmp_db)
    conn.executescript(SCHEMA_SQL)

    # 1. Seed two realistic local logged-in accounts (primary default + alternate for multi-user/auth testing)
    seed_users = [
        (
            DEFAULT_ACTIVE_UID,
            "qingkong",
            "13800138001",
            hash_password("bili2026"),
            "青空旅人",
            "/static/avatars/user_default.jpg",
            5,
            50,
            6,
            1,
            "年度大会员",
            "记录日常与喜欢的好视频，欢迎交流～",
            128,
            0,
        ),
        (
            ALT_USER_UID,
            "xinghai",
            "13800138002",
            hash_password("bili2026"),
            "星海观测者",
            "/static/avatars/user_alt.jpg",
            4,
            32,
            0,
            0,
            "",
            "科技、游戏与动画爱好者",
            45,
            0,
        ),
    ]
    conn.executemany(
        """INSERT INTO users(
            uid, username, phone, password_hash, uname, avatar, level, coins, b_coins,
            is_vip, vip_label, bio, follower_count, is_creator
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        seed_users,
    )

    conn.execute("INSERT INTO live_host_rooms VALUES (?, ?, ?, ?)", (DEFAULT_ACTIVE_UID, "local354672109", "青空旅人的直播间", "娱乐"))
    for idx, v in enumerate(videos[:5]):
        raw_desc = (v.get("desc") or v["title"]).strip()
        if raw_desc and raw_desc[-1] not in "。！？…!?.)）】\"'”":
            raw_desc = raw_desc + "……"
        conn.execute("INSERT INTO opus_posts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (str(1131342502318571528 + idx), v["title"], v["owner_name"], v["owner_avatar"], "2026-12-09",
             v["cover"], v["bvid"], json.dumps([raw_desc], ensure_ascii=False)))

    # 2. Seed all video UP主 accounts into users table so /space/<uid> works for every creator
    seen_creators: set[int] = {DEFAULT_ACTIVE_UID, ALT_USER_UID}
    for v in videos:
        mid = int(v["owner_mid"])
        if mid in seen_creators:
            continue
        seen_creators.add(mid)
        conn.execute(
            """INSERT INTO users(
                uid, username, phone, password_hash, uname, avatar, level, coins, b_coins,
                is_vip, vip_label, bio, follower_count, is_creator
            ) VALUES (?, NULL, NULL, '', ?, ?, 6, 999, 0, 1, '知名UP主', ?, ?, 1)""",
            (
                mid,
                v["owner_name"],
                v["owner_avatar"],
                f"{v['channel']}区创作者 · 感谢每一位三连支持的小伙伴！",
                max(12000, int(v.get("views", 100000) // 4)),
            ),
        )

    # 3. Seed videos, 5-10s keyframes, danmaku, and comments
    for v in videos:
        conn.execute(
            """INSERT INTO videos(
                bvid, aid, cid, title, description, channel, tname, duration, pubdate,
                cover, owner_mid, owner_name, owner_avatar, views, danmaku_count,
                likes, coins, favorites, shares
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                v["bvid"],
                int(v.get("aid", 0)),
                int(v.get("cid", 0)),
                v["title"],
                v.get("desc", ""),
                v["channel"],
                v.get("tname", v["channel"]),
                int(v.get("duration", 180)),
                int(v.get("pubdate", now - 86400)),
                v["cover"],
                int(v["owner_mid"]),
                v["owner_name"],
                v["owner_avatar"],
                int(v.get("views", 100000)),
                int(v.get("danmaku", 500)),
                int(v.get("likes", 5000)),
                int(v.get("coins", 1000)),
                int(v.get("favorites", 1500)),
                int(v.get("shares", 300)),
            ),
        )
        _seed_engagement(conn, v, engagement_avatars, now)

    # 4. Seed default favorite folders for both accounts
    cur = conn.execute(
        "INSERT INTO favorite_folders(uid, name, is_default, created_at) VALUES (?, '默认收藏夹', 1, ?)",
        (DEFAULT_ACTIVE_UID, now - 86400 * 30),
    )
    default_folder_id = cur.lastrowid
    conn.execute(
        "INSERT INTO favorite_folders(uid, name, is_default, created_at) VALUES (?, '精选学习', 0, ?)",
        (DEFAULT_ACTIVE_UID, now - 86400 * 15),
    )
    conn.execute(
        "INSERT INTO favorite_folders(uid, name, is_default, created_at) VALUES (?, '默认收藏夹', 1, ?)",
        (ALT_USER_UID, now - 86400 * 20),
    )

    # 5. Seed realistic initial activity for default logged-in user (follows, favorites, watch history, dynamics, messages)
    if len(videos) >= 6:
        # Follow first 4 creators
        followed_mids: list[int] = []
        for v in videos[:6]:
            mid = int(v["owner_mid"])
            if mid not in followed_mids and len(followed_mids) < 4:
                followed_mids.append(mid)
                conn.execute(
                    "INSERT OR IGNORE INTO follows(follower_uid, target_uid, created_at) VALUES (?, ?, ?)",
                    (DEFAULT_ACTIVE_UID, mid, now - 86400 * 5),
                )
        # Seed 2 initial favorites + 1 watch later + 3 watch history items
        for i, v in enumerate(videos[:2]):
            conn.execute(
                "INSERT OR IGNORE INTO favorite_items(folder_id, uid, bvid, added_at) VALUES (?, ?, ?, ?)",
                (default_folder_id, DEFAULT_ACTIVE_UID, v["bvid"], now - 3600 * (i + 2)),
            )
            conn.execute(
                """INSERT INTO user_video_actions(uid, bvid, is_liked, coin_count, is_favorited, is_watch_later, updated_at)
                   VALUES (?, ?, 1, 0, 1, 0, ?)""",
                (DEFAULT_ACTIVE_UID, v["bvid"], now - 3600 * (i + 2)),
            )
        conn.execute(
            """INSERT INTO user_video_actions(uid, bvid, is_liked, coin_count, is_favorited, is_watch_later, updated_at)
               VALUES (?, ?, 0, 0, 0, 1, ?)""",
            (DEFAULT_ACTIVE_UID, videos[2]["bvid"], now - 5400),
        )
        for i, v in enumerate(videos[:3]):
            conn.execute(
                "INSERT OR IGNORE INTO watch_history(uid, bvid, last_sec, watched_at) VALUES (?, ?, ?, ?)",
                (DEFAULT_ACTIVE_UID, v["bvid"], min(45, max(10, int(v["duration"]) // 4)), now - 1800 * (i + 1)),
            )
        # Seed UP主 & user dynamics
        for i, v in enumerate(videos[:5]):
            conn.execute(
                "INSERT INTO dynamics(uid, content, bvid, likes, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    int(v["owner_mid"]),
                    f"新视频上线啦！{v['title']}，欢迎大家在评论区聊聊看法～",
                    v["bvid"],
                    max(42, int(v.get("likes", 500)) // 12),
                    now - 3600 * (i + 1),
                ),
            )
        conn.execute(
            "INSERT INTO dynamics(uid, content, bvid, likes, created_at) VALUES (?, ?, NULL, 12, ?)",
            (DEFAULT_ACTIVE_UID, "今天刷到了好几个宝藏视频，收藏夹又要满啦！", now - 7200),
        )
        # Seed realistic notifications & private chat messages
        seed_msgs = [
            (
                int(videos[0]["owner_mid"]),
                DEFAULT_ACTIVE_UID,
                "reply",
                f"回复了你的评论：「感谢支持！下期已经在剪辑中啦～」",
                videos[0]["bvid"],
                0,
                now - 1200,
            ),
            (
                ALT_USER_UID,
                DEFAULT_ACTIVE_UID,
                "like",
                "赞了你在视频下的评论",
                videos[1]["bvid"],
                0,
                now - 3400,
            ),
            (
                ALT_USER_UID,
                DEFAULT_ACTIVE_UID,
                "chat",
                "嗨！你昨天分享的那个视频太有意思了，后面还有推荐吗？",
                videos[0]["bvid"],
                0,
                now - 5200,
            ),
            (
                int(videos[1]["owner_mid"]),
                DEFAULT_ACTIVE_UID,
                "system",
                "你关注的 UP 主发布了新投稿，快去看看吧！",
                videos[1]["bvid"],
                1,
                now - 18000,
            ),
        ]
        conn.executemany(
            """INSERT INTO messages(sender_uid, receiver_uid, category, content, related_bvid, is_read, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            seed_msgs,
        )

    # 6. Seed hot searches & initial search history
    badges = ["热", "新", "热", "", "新", "", "", "", "", ""]
    for idx, kw in enumerate(hot_searches[:10], 1):
        conn.execute(
            "INSERT INTO hot_searches(rank, keyword, badge) VALUES (?, ?, ?)",
            (idx, kw, badges[idx - 1] if idx - 1 < len(badges) else ""),
        )
    for idx, kw in enumerate(hot_searches[:3]):
        conn.execute(
            "INSERT INTO search_history(uid, keyword, searched_at) VALUES (?, ?, ?)",
            (DEFAULT_ACTIVE_UID, kw, now - 3600 * (idx + 1)),
        )

    # 7. Seed 2 initial offline cached videos for Desktop/Mobile cache shelves
    if len(videos) >= 4:
        for idx, v in enumerate(videos[:2]):
            size_mb = max(28, min(420, int(v.get("duration", 180)) // 3))
            conn.execute(
                """INSERT OR IGNORE INTO offline_caches(uid, bvid, quality, size_mb, surface, cached_at)
                   VALUES (?, ?, '1080P 高清', ?, 'desktop', ?)""",
                (DEFAULT_ACTIVE_UID, v["bvid"], size_mb, now - 7200 * (idx + 1)),
            )

    # Seed wallet transactions & sample live danmaku deterministically
    for idx, (kind, amount, title) in enumerate([
        ("recharge", 6, "大会员月度赠送 B币券"),
        ("recharge", 15, "B币余额充值（支付宝）"),
        ("spend", -15, "开通年度大会员优惠抵扣"),
    ]):
        conn.execute(
            "INSERT INTO wallet_transactions(uid, kind, amount, title, created_at) VALUES (?, ?, ?, ?, ?)",
            (DEFAULT_ACTIVE_UID, kind, amount, title, now - 86400 * (idx + 1)),
        )

    for idx, (author, text, gift) in enumerate([
        ("星辰观众", "主播晚上好，今天这把稳了！", ""),
        ("深夜弹幕君", "666666 画质超清晰", ""),
        ("可乐加冰", "投喂了一个 小电视飞船 ×1", "小电视飞船"),
    ]):
        conn.execute(
            "INSERT INTO live_danmaku(room_id, uid, author, content, gift_name, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("default", ALT_USER_UID, author, text, gift, now - 180 * (idx + 1)),
        )

    conn.commit()
    conn.close()
    os.replace(tmp_db, SEED_DB)
    shutil.copy2(SEED_DB, RUNTIME_DB)
    return SEED_DB


def ensure_runtime_db() -> Path:
    if not SEED_DB.is_file():
        build_seed_db(force=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if not RUNTIME_DB.is_file():
        shutil.copy2(SEED_DB, RUNTIME_DB)
    return RUNTIME_DB


def reset_runtime_db() -> str:
    ensure_runtime_db()
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm"):
        extra = Path(str(RUNTIME_DB) + suffix)
        if extra.exists():
            extra.unlink()
    tmp = RUNTIME_DIR / f".app.db.reset.{os.getpid()}"
    shutil.copy2(SEED_DB, tmp)
    os.replace(tmp, RUNTIME_DB)
    return hashlib.sha256(RUNTIME_DB.read_bytes()).hexdigest()


def get_conn() -> sqlite3.Connection:
    ensure_runtime_db()
    conn = sqlite3.connect(RUNTIME_DB, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def record_sync_event(
    conn: sqlite3.Connection,
    surface: str,
    action: str,
    detail: str,
    *,
    bvid: str | None = None,
    uid: int = 0,
) -> int:
    """Append a cross-surface sync audit event inside an active SQLite transaction."""
    surf = (surface or "web").strip().lower()
    if surf not in ("web", "desktop", "mobile", "system"):
        surf = "web"
    cur = conn.execute(
        """INSERT INTO sync_events(surface, action, detail, bvid, uid, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (surf, action, detail[:160], bvid, int(uid or 0), int(time.time())),
    )
    return int(cur.lastrowid or 0)


if __name__ == "__main__":
    p = build_seed_db(force=True)
    print("Built seed DB:", p, "sha256:", hashlib.sha256(p.read_bytes()).hexdigest()[:16])
