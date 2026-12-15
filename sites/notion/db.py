"""Rebuild the immutable example workspace with python db.py."""

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from threading import RLock

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "instance_seed/seed.db"
LIVE = ROOT / "instance/app.db"
# Keep simultaneous, read-only screenshot runs independent from mutation probes.
if os.environ.get("NOTION_TEST_INSTANCE") == "visual":
    LIVE = ROOT / "instance_visual/app.db"
LOCK = RLock()
SCHEMA = """
CREATE TABLE spaces(id INTEGER PRIMARY KEY, name TEXT NOT NULL, icon TEXT);
CREATE TABLE preferences(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE pages(
 id INTEGER PRIMARY KEY AUTOINCREMENT, space INTEGER REFERENCES spaces,
 parent INTEGER REFERENCES pages, area TEXT, title TEXT NOT NULL, icon TEXT DEFAULT '',
 cover TEXT DEFAULT '', favorite INTEGER DEFAULT 0, trash INTEGER REFERENCES pages,
 published INTEGER DEFAULT 0, expanded INTEGER DEFAULT 0,
 updated TEXT DEFAULT '2026-12-14 16:30', rev INTEGER DEFAULT 0, writer TEXT DEFAULT '');
CREATE TABLE blocks(
 id INTEGER PRIMARY KEY, page INTEGER REFERENCES pages ON DELETE CASCADE,
 position INTEGER, kind TEXT, body TEXT, checked INTEGER, detail TEXT,
 view TEXT, UNIQUE(page,position));
CREATE TABLE items(
 id INTEGER PRIMARY KEY, block INTEGER REFERENCES blocks ON DELETE CASCADE,
 position INTEGER, title TEXT, status TEXT, tag TEXT, assignee TEXT, due TEXT, notes TEXT,
 UNIQUE(block,position));
CREATE TABLE comments(id INTEGER PRIMARY KEY,page INTEGER REFERENCES pages,
 author TEXT, body TEXT, created TEXT, resolved INTEGER DEFAULT 0);
CREATE TABLE permissions(page INTEGER REFERENCES pages, member TEXT, role TEXT, PRIMARY KEY(page,member));
CREATE TABLE versions(id INTEGER PRIMARY KEY,page INTEGER REFERENCES pages, created TEXT, snapshot TEXT);
CREATE TABLE notifications(id INTEGER PRIMARY KEY,page INTEGER REFERENCES pages,body TEXT,seen INTEGER DEFAULT 0);
CREATE INDEX versions_by_page ON versions(page,id);
"""


def connect(filename=None):
    c = sqlite3.connect(filename or LIVE)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def rows(c, sql, *args):
    return [dict(x) for x in c.execute(sql, args)]


def document(c, pid):
    doc = dict(
        c.execute("SELECT title,icon,cover FROM pages WHERE id=?", (pid,)).fetchone()
    )
    blocks = rows(
        c,
        "SELECT id,kind,body,checked,detail,view FROM blocks WHERE page=? ORDER BY position",
        pid,
    )
    for b in blocks:
        ident = b.pop("id")
        if b["kind"] == "database":
            b["items"] = rows(
                c,
                "SELECT title,status,tag,assignee,due,notes FROM items WHERE block=? ORDER BY position",
                ident,
            )
    doc["blocks"] = blocks
    return doc


def write_blocks(c, pid, blocks):
    c.execute("DELETE FROM blocks WHERE page=?", (pid,))
    for pos, b in enumerate(blocks):
        bid = c.execute(
            "INSERT INTO blocks VALUES(NULL,?,?,?,?,?,?,?)",
            (
                pid,
                pos,
                b["kind"],
                b.get("body", ""),
                int(bool(b.get("checked"))),
                b.get("detail", ""),
                b.get("view", "table"),
            ),
        ).lastrowid
        if b["kind"] == "database":
            c.executemany(
                "INSERT INTO items VALUES(NULL,?,?,?,?,?,?,?,?)",
                [
                    (
                        bid,
                        i,
                        *[
                            x.get(k, "")
                            for k in (
                                "title",
                                "status",
                                "tag",
                                "assignee",
                                "due",
                                "notes",
                            )
                        ],
                    )
                    for i, x in enumerate(b.get("items", []))
                ],
            )


def snapshot(c, pid):
    c.execute(
        "INSERT INTO versions(page,created,snapshot) SELECT id,updated,? FROM pages WHERE id=?",
        (json.dumps(document(c, pid), ensure_ascii=False), pid),
    )


def block(kind, body="", detail="", checked=False):
    return {"kind": kind, "body": body, "detail": detail, "checked": checked}


def database(title, view="table", tasks=()):
    return {
        "kind": "database",
        "body": title,
        "view": view,
        "items": [
            {
                "title": name,
                "status": status,
                "tag": tag,
                "assignee": owner,
                "due": f"2026-12-{day:02d}",
                "notes": notes,
            }
            for name, status, tag, owner, day, notes in tasks
        ],
    }


TASKS = [
    (
        "索引增量构建",
        "进行中",
        "检索",
        "林夏",
        15,
        "按小时滚动生成分片，校验文档数和删除标记。",
    ),
    (
        "服务容量压测",
        "未开始",
        "平台",
        "陈默",
        18,
        "在灰度集群复现早高峰的长尾请求分布。",
    ),
    (
        "多语言分词对照",
        "已完成",
        "质量",
        "韩琪",
        9,
        "固定语料和候选集，比较中英混排召回率。",
    ),
    ("检索结果高亮", "进行中", "设计", "顾言", 16, "为长标题设计两行截断与焦点状态。"),
    ("回滚演练", "未开始", "平台", "林夏", 22, "确认旧索引在切换后仍可读。"),
    ("标注分歧复核", "已完成", "质量", "韩琪", 12, "由第二位评审复核近义查询与别名。"),
    (
        "缓存命中率监控",
        "进行中",
        "平台",
        "陈默",
        17,
        "按租户和分片聚合，记录冷启动耗时。",
    ),
    ("发布说明", "未开始", "文档", "顾言", 24, "汇总升级步骤、配置变化与兼容性提示。"),
]

TEMPLATES = {
    "空白页": [block("paragraph")],
    "项目计划": [
        block("h2", "目标与范围"),
        block("callout", "一句话概括这次交付为谁解决什么问题。"),
        block("h2", "里程碑"),
        database("交付计划", "board"),
        block("h2", "风险与依赖"),
        block("bullet"),
    ],
    "会议记录": [
        block("quote", "参会人 · 记录人"),
        block("h2", "讨论议题"),
        block("number"),
        block("h2", "关键决定"),
        block("bullet"),
        block("h2", "后续行动"),
        block("todo"),
    ],
    "任务数据库": [database("任务", "table")],
    "阅读清单": [database("阅读清单", "gallery")],
    "每周复盘": [
        block("h2", "本周成果"),
        block("bullet"),
        block("h2", "遇到的困难"),
        block("toggle", "原因分析"),
        block("h2", "下周计划"),
        block("todo"),
    ],
    "工程设计文档": [
        block("h2", "背景"),
        block("paragraph"),
        block("h2", "接口设计"),
        block("code", "def search(query: str):"),
        block("h2", "替代方案"),
        block("number"),
        block("h2", "上线检查"),
        block("todo"),
    ],
}


def seed(path):
    c = connect(path)
    c.executescript(SCHEMA)
    c.executescript("""
    INSERT INTO spaces VALUES(1,'林夏的工作空间','📚'),(2,'设计工作室','🎨');
    INSERT INTO preferences VALUES('space','1'),('name','林夏'),('theme','浅色'),('collapsed','0'),('tab','主页'),('tabStyle','完整');
    """)

    def add(title, blocks, area="私人", parent=None, space=1, icon=""):
        pid = c.execute(
            "INSERT INTO pages(space,parent,area,title,icon) VALUES(?,?,?,?,?)",
            (space, parent, area, title, icon),
        ).lastrowid
        write_blocks(c, pid, blocks)
        snapshot(c, pid)
        return pid

    add(
        "Atlas Search（工程平台 · 2026 冬季版）多语言检索质量评估与发布计划同步文档",
        [
            block(
                "quote",
                "<b>项目名称</b>：<i>Atlas Search: Incremental Indexing and Hybrid Retrieval for Multilingual Technical Documentation</i>",
            ),
            block(
                "quote",
                "<b>质量指标</b>：<b>0.82 / 0.86 / 0.91</b>（Recall@10，目标均为 <b>0.90</b>）",
            ),
            block("quote", "<b>关键时间点</b>"),
            block(
                "bullet",
                "<b>索引冻结</b>：2026-12-15 18:00（<b>保留上一个稳定版本</b>）",
            ),
            block("bullet", "<b>灰度验证</b>：2026-12-18（10% 搜索流量）"),
            block(
                "bullet",
                "<b>全量发布（桌面端、移动端与开放接口）</b>：2026-12-24 10:00<br>（北京时间，值班负责人为林夏）",
            ),
            block("divider"),
            block("h2", "一、检索质量与工程进度梳理"),
            block("h3", "1.1 交付任务总览"),
            database("里程碑", "table", TASKS),
            block("h3", "1.2 评估范围"),
            block(
                "paragraph",
                "评估集来自公开的 Python、Rust 与 PostgreSQL 文档。按语言划分查询，分别记录首条命中、前十条召回与冷启动耗时。",
            ),
            block("h2", "二、发布检查清单"),
            block("todo", "核对索引版本与分词词典", checked=True),
            block("todo", "验证只读副本延迟低于 30 秒"),
            block(
                "toggle",
                "出现延迟抖动时如何处理？",
                "暂停流量切换，按租户核对慢查询，必要时切回上一个索引别名。",
            ),
            block(
                "callout", "如果 P95 延迟连续 5 分钟超过 180 ms，停止放量并通知平台组。"
            ),
            block("h2", "三、指标查询"),
            block(
                "code",
                "SELECT locale, AVG(recall_at_10) AS recall\nFROM evaluation GROUP BY locale;",
            ),
            block("h2", "四、复盘议程"),
            block("number", "对比每个语种的失败样本"),
            block("number", "确认下一次发布窗口"),
        ],
        "共享",
    )
    add(
        "从电脑桌面端开始吧！",
        [
            block("paragraph", "👋 欢迎来到 Notion！"),
            block("paragraph"),
            block("paragraph"),
            block("paragraph", "这些是帮助你熟悉 Notion 的基础步骤："),
            *[
                block("todo", s)
                for s in [
                    "点击任何地方来开始工作",
                    "输入 / 来查看你能创建的所有内容类型：标题、列表、数据库，等等...",
                    "选中任何文字，然后使用弹出菜单栏来 <b>变换</b> <i>你的写作</i> 格式",
                    "尝试将鼠标悬停在本行，看到待办事项方框左侧的 ⠿ 了吗？长按以移动本行内容",
                    "点击你侧边栏顶部的 <b>+ 新页面</b> 来添加页面",
                    "点击侧边栏中的 <b>日历</b> 来同步管理你的工作和时间。为项目设置日期，在日历视图中查看进度。",
                    "点击页面右上角的星标，将文档添加到收藏夹",
                    "点击你侧边栏的 <b>模板</b> 来探索模板页面吧",
                ]
            ],
            block(
                "toggle",
                "这是一个折叠区块。点击三角形来发现更多实用技巧吧！",
                "按 ⌘ K 快速搜索。输入 / 后选择区块类型，按 Enter 继续输入。",
            ),
        ],
    )
    add("Sprint Planner", [database("迭代任务", "board", TASKS)])
    add(
        "系统设计笔记",
        [
            block("h2", "分布式检索"),
            block(
                "paragraph",
                "倒排索引按文档 ID 分片。协调节点向每个分片请求候选结果，再按相关性合并。",
            ),
            block(
                "toggle",
                "分片为什么会倾斜？",
                "热门文档集中在少量分片，导致缓存和 CPU 使用率失衡。",
            ),
            block("h2", "本周阅读"),
            block("todo", "阅读 Lucene 的段合并策略"),
            block("todo", "记录 RocksDB 的写放大与读放大权衡"),
        ],
    )
    add(
        "工程团队 Wiki",
        [
            block(
                "callout",
                "欢迎加入 Atlas 工程团队。每周二上午同步项目进度，周四进行设计评审。",
            ),
            block("h2", "新人指南"),
            block("number", "阅读服务架构与上线流程"),
            block("number", "认领首个文档修订任务"),
            block("h2", "协作约定"),
            block(
                "paragraph",
                "所有跨团队变更先在设计文档中写清影响范围。上线前指定值班人，完成回滚演练。",
            ),
        ],
        "团队空间",
    )
    add(
        "API 设计评审",
        [
            block("h2", "查询接口"),
            block("code", "GET /v2/search?q=vector&limit=10"),
            block(
                "paragraph",
                "结果包含 title、snippet、score 和分页游标。无结果返回空数组。",
            ),
            block("todo", "为游标增加版本号"),
        ],
        "团队空间",
        5,
    )
    add("发布日历", [database("发布日期", "calendar", TASKS)], "团队空间", 5)
    add(
        "检索实验记录",
        [
            block("h2", "基线"),
            block(
                "paragraph",
                "BM25 在短关键词查询上表现稳定，混合检索更适合自然语言描述。",
            ),
            block("code", "score = 1 / (60 + sparse_rank) + 1 / (60 + dense_rank)"),
        ],
        "共享",
        1,
    )
    add(
        "视觉设计规范",
        [
            block("h2", "排版与栅格"),
            block("paragraph", "正文使用 16 px 字号，行高 24 px。页面采用 8 px 间距。"),
            block("callout", "重点信息同时使用图标与文字。"),
        ],
        "团队空间",
        space=2,
    )
    add("上期迭代备忘", [block("paragraph", "旧版搜索入口已完成迁移。")])
    c.executescript("""
    UPDATE pages SET trash=10 WHERE id=10;
    UPDATE pages SET expanded=1 WHERE id=5;
    INSERT INTO comments(page,author,body,created) VALUES(1,'陈默','容量压测会单独记录冷启动阶段，避免和稳定期混在一起。','12月12日 14:06'),(1,'韩琪','中英混排的样本已复核，可以冻结。','12月13日 09:30');
    INSERT INTO permissions VALUES(1,'陈默','可编辑'),(1,'韩琪','可评论');
    INSERT INTO notifications(page,body,seen) VALUES(1,'韩琪 在发布计划中提到了你',0),(3,'陈默 更新了服务容量压测的日期',0),(6,'顾言 邀请你参加 API 设计评审',1);
    """)
    from runpy import run_path
    for shard in sorted((ROOT / 'seeds').glob('[0-9]*.py')):
        run_path(str(shard))['apply_seed'](c)
    c.commit()
    c.close()


def atomic(path, build):
    path.parent.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        build(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def reset():
    with LOCK:
        atomic(LIVE, lambda tmp: tmp.write_bytes(SEED.read_bytes()))
        return hashlib.sha256(LIVE.read_bytes()).hexdigest()


def init():
    with LOCK:
        if not SEED.exists():
            atomic(SEED, seed)
        if not LIVE.exists():
            reset()


if __name__ == "__main__":
    atomic(SEED, seed)
    print(hashlib.sha256(SEED.read_bytes()).hexdigest())
