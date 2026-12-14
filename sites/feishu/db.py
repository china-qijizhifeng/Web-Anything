"""Unified SQLite database layer with deterministic byte-identical reset for Feishu (飞书) Triple-Surface.

100% synthetic fictional organization ("星辰研究院 · StarLab") with full multi-user sessions,
IM Messenger (threads, cards, pins, mute), Cloud Docs & Bitable + Comments, Calendar + RSVP,
Tasks + Kanban, Approvals, Mail, Video Meetings, Contacts, and cross-surface real-time sync audit trail.
"""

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


ROOT = Path(__file__).resolve().parent
SEED_DIR = ROOT / "instance_seed"
RUNTIME_DIR = ROOT / "instance"
SEED_DB = SEED_DIR / "seed.db"
RUNTIME_DB = RUNTIME_DIR / "app.db"

DEFAULT_UID = 1001
ALT_UID = 1002
FIXED_BASE_TS = 1796726400  # 2026-12-08 18:40:00 +08:00 deterministic anchor

SCHEMA_SQL = """
PRAGMA foreign_keys = OFF;

CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    en_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    avatar_bg TEXT NOT NULL DEFAULT '#3370FF',
    avatar_text TEXT NOT NULL DEFAULT '林',
    avatar_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'online',
    status_text TEXT NOT NULL DEFAULT '在线',
    is_bot INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    uid INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'group',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    tag TEXT NOT NULL DEFAULT '',
    avatar_bg TEXT NOT NULL DEFAULT '#3370FF',
    avatar_text TEXT NOT NULL DEFAULT '群',
    avatar_url TEXT NOT NULL DEFAULT '',
    is_pinned INTEGER NOT NULL DEFAULT 0,
    is_muted INTEGER NOT NULL DEFAULT 0,
    member_count INTEGER NOT NULL DEFAULT 2,
    unread_count INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_members (
    conversation_id INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    PRIMARY KEY (conversation_id, uid)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    sender_uid INTEGER NOT NULL,
    msg_type TEXT NOT NULL DEFAULT 'text',
    content TEXT NOT NULL,
    card_json TEXT NOT NULL DEFAULT '',
    reactions_json TEXT NOT NULL DEFAULT '{}',
    is_pinned INTEGER NOT NULL DEFAULT 0,
    reply_to_id INTEGER DEFAULT NULL,
    surface TEXT NOT NULL DEFAULT 'web',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at ASC, id ASC);

CREATE TABLE IF NOT EXISTS docs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    doc_type TEXT NOT NULL DEFAULT 'doc',
    icon TEXT NOT NULL DEFAULT 'doc',
    folder TEXT NOT NULL DEFAULT '我的文档库',
    owner_uid INTEGER NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    is_pinned INTEGER NOT NULL DEFAULT 0,
    is_starred INTEGER NOT NULL DEFAULT 0,
    is_shared INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL,
    author_uid INTEGER NOT NULL,
    quote TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    is_resolved INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_doc_comments_doc ON doc_comments(doc_id, created_at DESC);

CREATE TABLE IF NOT EXISTS calendar_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    day_str TEXT NOT NULL,
    start_hour REAL NOT NULL,
    end_hour REAL NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    calendar_name TEXT NOT NULL DEFAULT '研发主日历',
    color TEXT NOT NULL DEFAULT '#3370FF',
    organizer_uid INTEGER NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    rsvp_status TEXT NOT NULL DEFAULT 'accepted',
    attendees_json TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cal_day ON calendar_events(day_str, start_hour);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    list_name TEXT NOT NULL DEFAULT 'Q4 重点专项',
    status TEXT NOT NULL DEFAULT 'todo',
    priority TEXT NOT NULL DEFAULT 'P1',
    assignee_uid INTEGER NOT NULL,
    creator_uid INTEGER NOT NULL,
    due_date TEXT NOT NULL DEFAULT '2026-12-12',
    description TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    applicant_uid INTEGER NOT NULL,
    approver_uid INTEGER NOT NULL,
    amount TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    decision_note TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS mails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder TEXT NOT NULL DEFAULT 'inbox',
    sender_name TEXT NOT NULL,
    sender_email TEXT NOT NULL,
    recipient_email TEXT NOT NULL DEFAULT 'linzhixia@starlab.ai',
    subject TEXT NOT NULL,
    preview TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    is_unread INTEGER NOT NULL DEFAULT 1,
    is_starred INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    host_uid INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled',
    start_label TEXT NOT NULL DEFAULT '',
    duration_min INTEGER NOT NULL DEFAULT 45,
    participants_json TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    surface TEXT NOT NULL DEFAULT 'web',
    module TEXT NOT NULL DEFAULT 'messenger',
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    entity_id TEXT DEFAULT NULL,
    uid INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
"""


def hash_password(raw: str) -> str:
    return hashlib.sha256(f"feishu-sandbox-salt-v1:{raw}".encode("utf-8")).hexdigest()


def verify_password(raw: str, stored_hash: str) -> bool:
    return bool(stored_hash) and secrets.compare_digest(hash_password(raw), stored_hash)


def build_seed_db(force: bool = False) -> Path:
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if SEED_DB.is_file() and not force:
        return SEED_DB

    tmp_db = SEED_DIR / ".seed.db.tmp"
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(tmp_db)
    conn.executescript(SCHEMA_SQL)
    now = FIXED_BASE_TS
    pw = hash_password("feishu2026")

    # 1. Fictional StarLab Users + External Collaborators + Official Feishu Bots
    users = [
        (1001, "linzhixia", pw, "林知夏", "Zhixia Lin", "评测与系统架构师", "基础模型与评测组", "linzhixia@starlab.ai", "#5B5CE6", "知夏", "/static/avatars/1001.svg", "online", "在线", 0),
        (1002, "chenyuhang", pw, "陈宇航", "Yuhang Chen", "多端 Agent 研究员", "多端智能体组", "chenyuhang@starlab.ai", "#2B73FF", "宇航", "/static/avatars/1002.svg", "online", "专注中", 0),
        (1003, "zhoumingyuan", pw, "周明远", "Mingyuan Zhou", "工程平台负责人", "基础设施平台部", "zhoumingyuan@starlab.ai", "#00A870", "明远", "/static/avatars/1003.svg", "busy", "会议中", 0),
        (1004, "suwanqing", pw, "苏婉清", "Wanqing Su", "设计系统负责人", "产品与体验设计组", "suwanqing@starlab.ai", "#F56A00", "婉清", "/static/avatars/1004.svg", "online", "在线", 0),
        (1005, "lujingxing", pw, "陆景行", "Jingxing Lu", "算力与集群 SRE", "基础设施平台部", "lujingxing@starlab.ai", "#0099CC", "景行", "/static/avatars/1005.svg", "online", "在线", 0),
        (1006, "shenmohan", pw, "沈墨涵", "Mohan Shen", "科研项目经理", "产品与体验设计组", "shenmohan@starlab.ai", "#E5487B", "墨涵", "/static/avatars/1006.svg", "online", "在线", 0),
        (1007, "linxi", pw, "林溪", "Xi Lin", "外部评测顾问", "外部合作伙伴", "linxi@openbench.org", "#7A5AF8", "林溪", "/static/avatars/1007.svg", "online", "外部", 0),
        (1008, "zhaomingxuan", pw, "赵明轩", "Mingxuan Zhao", "联合实验室成员", "外部合作伙伴", "zhaomx@ailab.edu", "#2E7D32", "明轩", "/static/avatars/1008.svg", "focus", "外部", 0),
        (1090, "star_assistant", pw, "星辰 AI 助手", "Star AI", "智能协同机器人", "系统应用", "bot@starlab.ai", "#4E6EF2", "AI", "/static/avatars/1090.svg", "online", "随时待命", 1),
        (1091, "approval_bot", pw, "审批助手", "Approval Bot", "流程审批通知", "系统应用", "approval@starlab.ai", "#F27B1D", "批", "/static/avatars/1091.svg", "online", "自动同步", 1),
        (1092, "calendar_bot", pw, "日历助手", "Calendar Bot", "日程提醒与邀请", "系统应用", "calendar@starlab.ai", "#F54A45", "历", "/static/avatars/1092.svg", "online", "自动同步", 1),
        (1093, "bitable_bot", pw, "多维表格助手", "Bitable Bot", "多维表格变更订阅", "系统应用", "bitable@starlab.ai", "#7A5AF8", "表", "/static/avatars/1093.svg", "online", "自动同步", 1),
    ]
    conn.executemany(
        """INSERT INTO users(
            uid, username, password_hash, name, en_name, title, department, email,
            avatar_bg, avatar_text, avatar_url, status, status_text, is_bot
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        users,
    )

    # 2. 12 Rich Conversations (Pinned Groups, DMs, External, Muted, Official Bots — 100% Authentic Enterprise R&D)
    convs = [
        (1, "group", "星云引擎核心研发群", "讨论星云智能引擎 v3.2 架构升级、推理加速与灰度发布进展", "部门", "#3370FF", "星", "", 1, 0, 6, 3, now - 180),
        (2, "group", "Q4 技术白皮书与发布会评审", "技术博客审稿、产品架构图定稿与客户案例核对", "项目", "#7A5AF8", "发", "", 1, 0, 5, 2, now - 900),
        (3, "dm", "陈宇航", "智能体算法研究员 · 多模态算法组", "", "#2B73FF", "宇航", "/static/avatars/1002.svg", 1, 0, 2, 1, now - 1500),
        (4, "dm", "苏婉清", "设计系统负责人 · 产品与体验设计组", "", "#F56A00", "婉清", "/static/avatars/1004.svg", 0, 0, 2, 0, now - 3600),
        (5, "bot", "审批助手", "审批流实时卡片推送，支持一键同意/驳回", "机器人", "#F27B1D", "批", "/static/avatars/1091.svg", 0, 0, 2, 2, now - 4200),
        (6, "bot", "星辰 AI 助手", "会议纪要总结、文档检索与日程冲突提醒", "官方", "#4E6EF2", "AI", "/static/avatars/1090.svg", 1, 0, 2, 0, now - 5100),
        (7, "group", "联合实验室学术协作群", "开放基准联合研究、实验复现协议对齐", "外部", "#00A870", "联", "", 0, 1, 8, 4, now - 6400),
        (8, "bot", "日历助手", "会议邀请 RSVP 与会议室预定通知", "机器人", "#F54A45", "历", "/static/avatars/1092.svg", 0, 0, 2, 1, now - 8200),
        (9, "bot", "多维表格助手", "Q4 OKR 总表状态变更自动推送", "机器人", "#7A5AF8", "表", "/static/avatars/1093.svg", 0, 0, 2, 1, now - 9800),
        (10, "group", "前端与设计系统组", "Universe Design Token 与暗黑模式规范讨论", "部门", "#0099CC", "设", "", 0, 1, 5, 0, now - 18000),
        (11, "dm", "周明远", "工程平台负责人 · 基础设施平台部", "", "#00A870", "明远", "/static/avatars/1003.svg", 0, 0, 2, 0, now - 26000),
        (12, "dm", "林溪", "外部技术顾问 · OpenBench", "外部", "#7A5AF8", "林溪", "/static/avatars/1007.svg", 0, 0, 2, 0, now - 54000),
    ]
    conn.executemany(
        """INSERT INTO conversations(
            id, kind, name, description, tag, avatar_bg, avatar_text, avatar_url,
            is_pinned, is_muted, member_count, unread_count, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        convs,
    )

    for cid in (1, 2, 10):
        for u in (1001, 1002, 1003, 1004, 1005, 1006):
            conn.execute("INSERT INTO conversation_members(conversation_id, uid, role) VALUES (?, ?, ?)", (cid, u, "owner" if u == 1001 else "member"))
    for u in (1001, 1002, 1003, 1007, 1008):
        conn.execute("INSERT INTO conversation_members(conversation_id, uid) VALUES (?, ?)", (7, u))
    for cid, other in ((3, 1002), (4, 1004), (5, 1091), (6, 1090), (8, 1092), (9, 1093), (11, 1003), (12, 1007)):
        conn.execute("INSERT INTO conversation_members(conversation_id, uid) VALUES (?, ?)", (cid, 1001))
        conn.execute("INSERT INTO conversation_members(conversation_id, uid) VALUES (?, ?)", (cid, other))

    # 3. Rich Seed Messages (Threaded Replies, Doc Cards, Approval Cards, Calendar Invite Cards)
    msgs = [
        # Conv 1: 星云引擎核心研发群 (with thread replies on msg 1!)
        (1, 1003, "text", "大家好，星云智能引擎 v3.2 预发集群已经完成全量压测，P99 推理首字延迟从 420ms 降到 185ms，可以准备下午的灰度评审了。", "", '{"👍": 3, "🚀": 2}', 0, None, "desktop", now - 3600),
        (1, 1002, "text", "太稳了！我刚把多轮工具调用的回归集跑了一遍，长上下文 128K 场景下吞吐提升了 38%。", "", '{"🔥": 2}', 0, 1, "web", now - 3100),
        (1, 1006, "text", "我把这组最新压测数据同步到 Q4 技术白皮书的对比表里了，下午评审可以直接过一遍。", "", '{"👍": 1}', 0, 1, "web", now - 2800),
        (1, 1004, "doc_card", "分享了云文档《星云智能引擎 v3.2 架构设计规范》", json.dumps({
            "doc_id": "doc_arch_v2",
            "title": "星云智能引擎 v3.2 架构设计规范",
            "summary": "定义推理网关路由策略、KV Cache 分级复用方案与多区域灾备切换指标。",
            "owner": "苏婉清",
            "tag": "云文档"
        }, ensure_ascii=False), '{"👍": 4, "👀": 2}', 1, None, "desktop", now - 1600),
        (1, 1005, "text", "@林知夏 下午 15:00 的 v3.2 灰度发布评审会我已经在日历订好了「启明星会议室 3F」，大家记得确认 RSVP。", "", '{"👌": 3}', 0, None, "mobile", now - 600),
        (1, 1001, "text", "收到！我刚把灰度放量清单和回滚预案补到共享文档里了，大家可以直接在文档右侧留批注。", "", '{"🎉": 1}', 0, None, "web", now - 180),

        # Conv 2: Q4 技术白皮书与发布会评审
        (2, 1006, "text", "各位老师，技术白皮书第 2 章架构图和实测对比表已经更新完毕，今天 18:00 前收口最后一轮批注。", "", '{"👍": 2}', 0, None, "web", now - 2800),
        (2, 1004, "doc_card", "分享了云文档《2026 Q4 技术白皮书发布稿（终审版）》", json.dumps({
            "doc_id": "doc_launch_blog",
            "title": "2026 Q4 技术白皮书发布稿（终审版）",
            "summary": "包含星云引擎架构演进图、吞吐延迟对比实测表及典型企业落地案例拆解。",
            "owner": "沈墨涵",
            "tag": "文档"
        }, ensure_ascii=False), '{"❤️": 2}', 0, None, "desktop", now - 900),

        # Conv 3: 陈宇航
        (3, 1002, "text", "知夏，下午演示里要不要加一段真实企业知识库 RAG 检索 + 多维表格自动回写的端到端案例？", "", '{"👍": 1}', 0, None, "mobile", now - 2000),
        (3, 1001, "text", "完全可以！这样客户一眼就能看到从需求沟通、文档协作到审批落地的完整闭环。", "", '{}', 0, None, "desktop", now - 1500),

        # Conv 4: 苏婉清
        (4, 1004, "text", "新版设计系统的浅色与深色配色规范已经全部定稿，组件库的图标和间距标准同步更新到知识库了。", "", '{"👍": 2}', 0, None, "desktop", now - 3600),

        # Conv 5: 审批助手
        (5, 1091, "approval_card", "待审批：训练集群算力节点扩容申请（AP-2026-081）", json.dumps({
            "approval_id": 1,
            "code": "AP-2026-081",
            "category": "算力配额",
            "title": "推理与训练集群节点扩容（8 卡 A100）",
            "applicant": "陆景行",
            "amount": "¥12,800 / 月",
            "status": "pending"
        }, ensure_ascii=False), '{}', 0, None, "system", now - 4200),

        # Conv 6: 星辰 AI 助手
        (6, 1090, "text", "早安！今天共有 3 场日程、3 条待你处理的审批和 4 项进行中的高优任务，点击左侧「日历」或「任务」即可快速处理。", "", '{"👍": 1}', 0, None, "system", now - 5100),

        # Conv 7: 联合实验室学术协作群 (外部)
        (7, 1007, "text", "我们这边复现了你们共享的推理加速内核，在长文本吞吐测试里成绩和报告数据完全一致！", "", '{"🚀": 2}', 0, None, "web", now - 7200),
        (7, 1008, "text", "下周我们可以把多模态检索评估模块也合并进来，先约一个飞书视频会议过接口定义。", "", '{"👍": 3}', 0, None, "mobile", now - 6400),

        # Conv 8: 日历助手
        (8, 1092, "event_card", "日程邀请：设计系统 Dark Mode 走查（今天 17:30 - 18:30）", json.dumps({
            "event_id": 4,
            "title": "设计系统 Dark Mode 走查",
            "time_str": "今天 17:30 – 18:30",
            "location": "飞书视频会议",
            "organizer": "苏婉清",
            "rsvp_status": "tentative"
        }, ensure_ascii=False), '{}', 0, None, "system", now - 8200),

        # Conv 9: 多维表格助手
        (9, 1093, "doc_card", "多维表格更新：《星辰研究院 2026 Q4 OKR 总表》有 2 条记录进度更新", json.dumps({
            "doc_id": "doc_okrs_q4",
            "title": "星辰研究院 2026 Q4 OKR 总表",
            "summary": "多维表格 · 周明远 更新了「星云引擎 v3.2 灰度发布」进度至 95%，点击在线编辑单元格。",
            "owner": "周明远",
            "tag": "多维表格"
        }, ensure_ascii=False), '{}', 0, None, "system", now - 9800),

        # Conv 10: 前端与设计系统组
        (10, 1004, "text", "最新一版组件图标和深色模式配色 Token 已经合入主干，欢迎大家切换浅色/深色主题体验。", "", '{"👍": 2}', 0, None, "desktop", now - 18000),

        # Conv 11: 周明远
        (11, 1003, "text", "明天上午十点的评审会我会准时到，8 卡节点审批通过后我让景行立即扩容上线。", "", '{"👌": 1}', 0, None, "desktop", now - 26000),

        # Conv 12: 林溪 (外部)
        (12, 1007, "text", "知夏你好，会议纪要我已经收到了，非常清晰！", "", '{}', 0, None, "web", now - 54000),
    ]
    conn.executemany(
        """INSERT INTO messages(
            conversation_id, sender_uid, msg_type, content, card_json,
            reactions_json, is_pinned, reply_to_id, surface, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        msgs,
    )

    # 4. Collaborative Cloud Docs + Real Structured Bitable (doc_okrs_q4)
    bitable_okr_payload = json.dumps({
        "kind": "bitable",
        "rows": [
            {"id": "okr-1", "objective": "O1 · 星云引擎 v3.2 性能与稳定性突破", "kr": "完成 v3.2 推理网关全量压测，P99 首字延迟稳定低于 200ms", "owner": "林知夏", "status": "已完成", "priority": "P0", "progress": 100, "due": "2026-12-08"},
            {"id": "okr-2", "objective": "O1 · 星云引擎 v3.2 性能与稳定性突破", "kr": "上线多区域自动容灾切换，核心服务可用率达 99.98%", "owner": "周明远", "status": "已完成", "priority": "P0", "progress": 100, "due": "2026-12-08"},
            {"id": "okr-3", "objective": "O1 · 星云引擎 v3.2 性能与稳定性突破", "kr": "实现 128K 长上下文 KV Cache 分级复用，显存占用降低 35%", "owner": "陈宇航", "status": "进行中", "priority": "P0", "progress": 90, "due": "2026-12-10"},
            {"id": "okr-4", "objective": "O2 · 企业知识协同与客户落地", "kr": "完成 12 家标杆企业客户试点上线并沉淀行业最佳实践白皮书", "owner": "沈墨涵", "status": "进行中", "priority": "P1", "progress": 72, "due": "2026-12-15"},
            {"id": "okr-5", "objective": "O2 · 企业知识协同与客户落地", "kr": "完成 8 卡 A100 推理集群扩容与高峰并发压测验收", "owner": "陆景行", "status": "风险中", "priority": "P0", "progress": 45, "due": "2026-12-12"},
            {"id": "okr-6", "objective": "O3 · 设计系统与体验一致性", "kr": "完成 Universe Design 2.0 浅色/深色双主题组件升级", "owner": "苏婉清", "status": "进行中", "priority": "P1", "progress": 88, "due": "2026-12-11"},
        ]
    }, ensure_ascii=False)

    docs = [
        (
            "doc_arch_v2",
            "星云智能引擎 v3.2 架构设计规范",
            "doc",
            "doc",
            "我的文档库",
            1004,
            "## 1. 设计目标\n\n面向企业级高并发推理与知识协作场景，打造低延迟、高吞吐且支持多区域弹性扩缩容的新一代推理服务架构。\n\n> 核心指标：128K 上下文 P99 首字延迟 < 200ms，单机吞吐提升 35% 以上，灰度发布支持分钟级无损回滚。\n\n## 2. 核心子系统分工\n\n- **智能路由网关**：基于前缀缓存命中率动态调度请求，显著降低重复提示词计算开销。\n- **分层 KV 缓存池**：结合 GPU 显存与高速 NVMe 本地缓存，支撑多轮长对话秒级热恢复。\n- **可观测与压测平台**：全链路追踪请求延迟分布与显存水位，自动触发弹性扩容告警。\n\n## 3. 上线前验收清单\n\n- [x] 完成连续 24 小时高峰流量稳定性压测\n- [ ] 完成 10% 生产灰度放量与业务指标复核",
            1, 1, 1, now - 86400 * 6, now - 1600,
        ),
        (
            "doc_okrs_q4",
            "星辰研究院 2026 Q4 OKR 总表",
            "sheet",
            "sheet",
            "知识库 · 团队管理",
            1003,
            bitable_okr_payload,
            1, 1, 1, now - 86400 * 10, now - 9800,
        ),
        (
            "doc_launch_blog",
            "2026 Q4 技术白皮书发布稿（终审版）",
            "doc",
            "doc",
            "知识库 · 论文发布",
            1006,
            "## 核心亮点\n\n通过「前缀感知路由 × 分层缓存复用」联合优化，星云引擎 v3.2 在企业知识库检索与长文档总结场景中实现近 2 倍性价比提升。\n\n## 实测对比指标\n\n- **首字响应**：128K 上下文平均首字延迟 185ms，较 v3.0 下降 56%。\n- **并发吞吐**：单节点 8 卡集群峰值吞吐达到 14,200 tokens/s。\n- **业务覆盖**：全面支撑智能客服、代码辅助、合同审阅与会议纪要自动生成。",
            1, 1, 1, now - 86400 * 4, now - 900,
        ),
        (
            "doc_weekly_1208",
            "星辰研究院研发周报 · 2026-W49",
            "doc",
            "doc",
            "我的文档库",
            1001,
            "## 本周进展\n\n- 完成星云引擎 v3.2 预发集群全量回归测试与延迟优化。\n- 完成 Q4 技术白皮书主体内容与 12 家试点客户数据复核。\n\n## 下周计划\n\n- [ ] 启动 10% 生产灰度放量并持续跟踪线上延迟曲线\n- [ ] 推进 8 卡 A100 节点扩容上线与监控大盘接入",
            0, 1, 1, now - 86400 * 2, now - 3400,
        ),
        (
            "doc_meeting_notes",
            "智能纪要：v3.2 灰度发布评审会（12月8日）",
            "minutes",
            "minutes",
            "智能纪要",
            1003,
            "## 会议要点\n\n- 确认本周四下午开启 10% 灰度放量，重点观测长上下文请求的首字延迟与错误率。\n- 确认多维表格与审批流状态变更后自动回推通知卡片到核心研发群。\n\n## 待办结论\n\n- [x] 林知夏：完成灰度回滚预案文档更新\n- [ ] 陆景行：准备 8 卡扩容节点上线窗口",
            0, 0, 1, now - 86400, now - 5400,
        ),
        (
            "doc_onboarding",
            "新同学入职与开发环境指南",
            "wiki",
            "wiki",
            "知识库 · 研发规范",
            1005,
            "## 1. 环境准备\n\n- 申请星辰研究院 GitLab 仓库权限与跳板机 SSH 密钥。\n- 安装 Python 3.12+、Node 22+ 与内部 CLI 工具链。\n\n## 2. 常用协作流程\n\n- 需求评审与架构设计统一沉淀在「飞书知识库」。\n- 算力配额、设备采购与差旅申请均通过「飞书审批」在线提交。",
            0, 0, 1, now - 86400 * 14, now - 40000,
        ),
        (
            "doc_vlm_eval_bench",
            "多模态评测基准与回归报告（12月版）",
            "doc",
            "doc",
            "我的文档库",
            1001,
            "## 评测概览\n\n汇总图文理解、长文档 OCR 与视频时序推理三大基准的 v3.2 回归指标，重点分析高分辨率切片带来的收益与显存开销。\n\n- **文档解析 F1**：较上一版本提升 3.8 个百分点。\n- **长视频定位准确率**：在 30 分钟样本上达到 86.4%。",
            0, 1, 1, now - 86400 * 5, now - 6200,
        ),
        (
            "doc_gpu_capacity_sheet",
            "2026 Q4 算力集群排期与配额台账",
            "sheet",
            "sheet",
            "知识库 · 团队管理",
            1005,
            "## 集群配额明细\n\n记录 A100/H800 训练与推理节点分配、预留弹性池及高峰时段扩容预案。",
            0, 0, 1, now - 86400 * 9, now - 11400,
        ),
        (
            "doc_sft_data_spec",
            "高质量指令与多轮对话数据构造规范",
            "doc",
            "doc",
            "我的文档库",
            1002,
            "## 数据清洗标准\n\n- 去重阈值采用 MinHash 0.85，过滤低信息密度模板回复。\n- 人工抽检合格率不低于 96% 方可入库。",
            0, 1, 1, now - 86400 * 8, now - 14800,
        ),
        (
            "doc_ui_tokens_v2",
            "Universe Design 2.0 浅色/深色组件规范",
            "doc",
            "doc",
            "知识库 · 研发规范",
            1004,
            "## 色彩与排版令牌\n\n统一 Web、桌面端与移动端的主色、圆角、阴影层级及无障碍对比度标准。",
            0, 0, 1, now - 86400 * 11, now - 19200,
        ),
        (
            "doc_sync_vlm_1205",
            "智能纪要：多模态推理加速周会（12月5日）",
            "minutes",
            "minutes",
            "智能纪要",
            1002,
            "## 会议要点\n\n- 确认 KV Cache 分级卸载到 NVMe 的延迟基线。\n- 下周完成 128K 长上下文压测脚本合并。",
            0, 0, 1, now - 86400 * 3, now - 23500,
        ),
        (
            "doc_rag_pilot_playbook",
            "标杆客户企业知识库落地实施手册",
            "wiki",
            "wiki",
            "知识库 · 论文发布",
            1006,
            "## 实施步骤\n\n涵盖权限同步、私有化部署拓扑、增量索引管道及客户验收清单。",
            0, 1, 1, now - 86400 * 12, now - 28900,
        ),
        (
            "doc_api_gateway_sla",
            "推理网关限流熔断与 SLA 告警手册",
            "doc",
            "doc",
            "我的文档库",
            1003,
            "## 告警分级\n\n- P0：5xx 错误率 > 0.5% 或首字 P99 > 500ms 持续 3 分钟。\n- P1：单可用区 GPU 利用率 > 92% 持续 10 分钟。",
            0, 0, 1, now - 86400 * 7, now - 34200,
        ),
        (
            "doc_security_audit_q4",
            "Q4 安全合规与权限审计检查表",
            "sheet",
            "sheet",
            "知识库 · 研发规范",
            1001,
            "## 审计范围\n\n覆盖接口鉴权、敏感字段脱敏、日志留存周期与外部共享链接有效期校验。",
            0, 0, 0, now - 86400 * 15, now - 46800,
        ),
    ]
    conn.executemany(
        """INSERT INTO docs(
            id, title, doc_type, icon, folder, owner_uid, content,
            is_pinned, is_starred, is_shared, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        docs,
    )

    doc_comments = [
        ("doc_arch_v2", 1002, "分层 KV 缓存池", "建议补充 NVMe 缓存淘汰策略的压测曲线，方便运维同学设定告警阈值。", 0, now - 1200),
        ("doc_arch_v2", 1003, "灰度发布支持分钟级无损回滚", "已在预发环境验证一键切流耗时 < 15s，满足上线 SLA 要求。", 0, now - 800),
        ("doc_launch_blog", 1001, "实测对比指标", "可以把 128K 场景下的延迟分位图放到正文第二页，对比会更直观。", 0, now - 500),
    ]
    conn.executemany(
        "INSERT INTO doc_comments(doc_id, author_uid, quote, content, is_resolved, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        doc_comments,
    )

    # 5. Calendar Events (Week of 2026-12-06 Sunday .. 2026-12-12 Saturday; Today = 2026-12-08 Tue)
    events = [
        ("每周基础模型例会", "2026-12-07", 10.0, 11.5, "云端会议室 A", "研发主日历", "#3370FF", 1003, "同步本周模型训练进度与推理性能指标。", "accepted", json.dumps([1001, 1002, 1003, 1005]), now - 86400),
        ("星云引擎 v3.2 架构复核会", "2026-12-08", 10.0, 11.5, "启明星会议室 3F", "研发主日历", "#3370FF", 1001, "核对网关路由策略与多区域容灾切换方案。", "accepted", json.dumps([1001, 1002, 1004]), now - 43200),
        ("v3.2 灰度发布评审与演练", "2026-12-08", 15.0, 16.5, "启明星会议室 3F", "研发主日历", "#00A870", 1005, "走查灰度放量清单、监控指标与应急回滚步骤。", "accepted", json.dumps([1001, 1002, 1003, 1004, 1005]), now - 21600),
        ("设计系统 Dark Mode 走查", "2026-12-08", 17.5, 18.5, "飞书视频会议", "设计评审", "#7A5AF8", 1004, "核对组件库深色模式对比度与矢量图标一致性。", "tentative", json.dumps([1001, 1004]), now - 10800),
        ("Q4 技术白皮书终审定稿会", "2026-12-09", 14.0, 15.5, "北极星会议室 5F", "项目日程", "#F56A00", 1006, "确定最终配图、性能数据表与对外发布时间。", "accepted", json.dumps([1001, 1004, 1006]), now - 7200),
        ("多模态检索评测集对齐会", "2026-12-10", 11.0, 12.0, "飞书视频会议", "研发主日历", "#3370FF", 1002, "与联合实验室对齐下一阶段评估指标与样本标准。", "pending", json.dumps([1001, 1002]), now - 5400),
        ("算力集群扩容方案复核", "2026-12-11", 16.0, 17.0, "启明星会议室 3F", "运维排期", "#0099CC", 1005, "确认 8 卡节点上线窗口与监控告警阈值。", "accepted", json.dumps([1001, 1003, 1005]), now - 3600),
    ]
    conn.executemany(
        """INSERT INTO calendar_events(
            title, day_str, start_hour, end_hour, location, calendar_name,
            color, organizer_uid, description, rsvp_status, attendees_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        events,
    )

    # 6. Tasks (Grouped List & Kanban)
    tasks = [
        ("完成星云引擎 v3.2 灰度放量清单与回滚预案", "Q4 重点专项", "doing", "P0", 1001, 1003, "2026-12-09", "确认 10% 灰度流量监控指标、限流阈值与一键回滚脚本。", now - 14400, now - 1200),
        ("核对设计系统深色模式与知识库组件走查", "Q4 重点专项", "todo", "P1", 1001, 1004, "2026-12-10", "重点验收云文档、多维表格与审批中心在深色模式下的对比度。", now - 10800, now - 10800),
        ("审批 8 卡 A100 推理集群扩容配额申请", "审批与运维", "todo", "P0", 1001, 1005, "2026-12-08", "关联审批单 AP-2026-081。", now - 7200, now - 7200),
        ("补充 Q4 试点客户 RAG 端到端演示脚本", "客户落地", "todo", "P1", 1001, 1006, "2026-12-11", "面向金融与制造行业客户准备标准演示数据包。", now - 6000, now - 6000),
        ("完成 128K 长上下文 KV Cache 复用压测报告", "Q4 重点专项", "doing", "P1", 1002, 1001, "2026-12-11", "输出显存节省比例与吞吐对比折线图。", now - 20000, now - 3600),
        ("整理 Q4 技术白皮书配图与实验数据表", "论文与发布", "todo", "P1", 1006, 1001, "2026-12-09", "导出高清架构演进图与性能基准表。", now - 18000, now - 9000),
        ("星云引擎 v3.2 预发集群 24h 稳定性压测", "Q4 重点专项", "done", "P0", 1001, 1003, "2026-12-08", "连续 24 小时零宕机，P99 延迟稳定在 185ms。", now - 86400, now - 3600),
        ("搭建多区域日志采集与实时告警大盘", "基础设施", "done", "P1", 1005, 1003, "2026-12-07", "支持秒级错误率聚合与飞书群机器人自动推送。", now - 86400 * 2, now - 43200),
    ]
    conn.executemany(
        """INSERT INTO tasks(
            title, list_name, status, priority, assignee_uid, creator_uid,
            due_date, description, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        tasks,
    )

    # 7. Approvals (Pending + Historical)
    approvals = [
        ("AP-2026-081", "算力配额", "推理与训练集群节点扩容（8 卡 A100）", 1005, 1001, "¥12,800 / 月", "用于 Q4 星云引擎 v3.2 灰度发布与高峰并发压测，预计使用周期 30 天。", "pending", "", now - 4200, now - 4200),
        ("AP-2026-082", "采购报销", "研发测试设备采购（移动终端与外设）", 1002, 1001, "¥9,498", "补充移动端客户端兼容性测试所需设备。", "pending", "", now - 2600, now - 2600),
        ("AP-2026-083", "外包协作", "Q4 发布会主视觉与宣传动效设计结算", 1004, 1001, "¥16,500", "包含主KV、产品介绍短片与线下展台物料全套源文件交付。", "pending", "", now - 1400, now - 1400),
        ("AP-2026-079", "差旅申请", "上海人工智能技术峰会差旅与住宿申请", 1001, 1003, "¥3,200", "12月15日-12月17日参加行业技术峰会并作主题分享。", "approved", "同意，祝汇报顺利！", now - 86400 * 2, now - 43200),
        ("AP-2026-076", "请假申请", "年假申请（12月18日，1天）", 1004, 1001, "1 天", "个人事务安排，工作已交接沈墨涵。", "approved", "已批准，注意休息。", now - 86400 * 3, now - 86400),
    ]
    conn.executemany(
        """INSERT INTO approvals(
            code, category, title, applicant_uid, approver_uid, amount,
            detail, status, decision_note, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        approvals,
    )

    # 8. Feishu Mail (收件箱 / 已发送)
    mails = [
        ("inbox", "周明远", "zhoumingyuan@starlab.ai", "linzhixia@starlab.ai", "【周会纪要】星云引擎 v3.2 灰度上线与算力排期", "各位同事，附件为本周架构评审纪要与 8 卡推理节点扩容进度...", "各位同事：\n\n本周我们完成了星云智能引擎 v3.2 预发集群的全量压测，128K 长上下文 P99 延迟稳定在 185ms。\n\n下周重点：\n1. 启动 10% 生产灰度放量并跟进客户反馈；\n2. 完成 8 卡 A100 节点扩容与多区域容灾演练。\n\n—— 周明远", 1, 1, now - 2400),
        ("inbox", "OpenBench 组委会", "chair@openbench.org", "linzhixia@starlab.ai", "Re: 2026 开放系统技术峰会主题演讲材料确认", "感谢提交！您的演讲大纲与实测数据补充材料已通过组委会初审...", "林老师您好：\n\n您提交的主题演讲大纲与系统架构补充材料已通过技术委员会初审。如需更新最新演示幻灯片，请于 12 月 12 日 23:59 前回复本邮件。\n\n祝好，\nOpenBench 组委会", 1, 0, now - 14400),
        ("inbox", "苏婉清", "suwanqing@starlab.ai", "linzhixia@starlab.ai", "Universe Design 2.0 矢量图标与深色模式验收清单", "整理了工作台、云文档与日历模块的最终视觉走查项...", "知夏：\n\n我把新版组件库视觉走查清单发到云文档了，确认了全站矢量图标规范、多维表格状态标签与日历视图对齐。\n\n—— 婉清", 0, 1, now - 43200),
        ("inbox", "HR 招聘团队", "hr@starlab.ai", "linzhixia@starlab.ai", "【面试提醒】明天 14:00 高级推理系统工程师终面", "候选人简历与前两轮面评记录已附在飞书招聘系统中...", "林知夏你好：\n\n提醒你明天 14:00 参加「高级推理系统工程师」岗位的终面评审（会议室：启明星 3F），候选人擅长 CUDA 算子优化与分布式推理。\n\n—— 星辰研究院 HR", 0, 0, now - 68000),
        ("sent", "林知夏", "linzhixia@starlab.ai", "all@starlab.ai", "关于召开星云引擎 v3.2 灰度发布评审会的通知", "请各组同学今天 15:00 准时参加启明星会议室 3F 评审会...", "各位同学：\n\n今天 15:00 在启明星会议室 3F 进行星云引擎 v3.2 灰度发布评审，请提前在飞书日历确认 RSVP 并审阅《星云智能引擎 v3.2 架构设计规范》。\n\n—— 林知夏", 0, 0, now - 86400),
    ]
    conn.executemany(
        """INSERT INTO mails(
            folder, sender_name, sender_email, recipient_email, subject,
            preview, body, is_unread, is_starred, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        mails,
    )

    # 9. Feishu Video Meetings (视频会议)
    meetings = [
        ("839-402-918", "星云引擎 v3.2 灰度发布评审会", 1005, "live", "今天 15:00 – 16:30", 90, json.dumps([1001, 1002, 1003, 1004, 1005]), now - 3600),
        ("512-774-205", "设计系统 Dark Mode 走查", 1004, "scheduled", "今天 17:30 – 18:30", 60, json.dumps([1001, 1004]), now - 7200),
        ("620-189-334", "多模态检索评测集对齐会", 1002, "scheduled", "周四 11:00 – 12:00", 60, json.dumps([1001, 1002, 1007]), now - 14400),
        ("409-318-771", "每周基础模型例会（已结束 · 含智能纪要）", 1003, "ended", "周一 10:00 – 11:30", 90, json.dumps([1001, 1002, 1003, 1005]), now - 86400),
    ]
    conn.executemany(
        """INSERT INTO meetings(
            code, title, host_uid, status, start_label, duration_min, participants_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        meetings,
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
    module: str,
    action: str,
    detail: str,
    entity_id: str | None = None,
    uid: int = 0,
) -> None:
    conn.execute(
        """INSERT INTO sync_events(surface, module, action, detail, entity_id, uid, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (surface or "web", module, action, detail[:120], str(entity_id) if entity_id is not None else None, int(uid), int(time.time())),
    )


if __name__ == "__main__":
    p = build_seed_db(force=True)
    print(f"Built deterministic seed DB: {p} ({p.stat().st_size} bytes, sha256={hashlib.sha256(p.read_bytes()).hexdigest()[:16]})")
