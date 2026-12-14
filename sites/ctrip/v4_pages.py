"""Live SQLite-backed Ctrip Web community (/you/asks, /you/travels), personal center subpages,
and vertical pages (/vacations/grouptravel, /flights/actualtime/search, /hotels/jiudian, /gifts/enterprise).
"""

from __future__ import annotations

import csv
import datetime
import io
import sqlite3
from pathlib import Path
from urllib.parse import quote

from flask import Response, abort, jsonify, redirect, render_template, request

from account import get_session_state

BASE = Path(__file__).resolve().parent
TODAY_STR = "2026-11-04"

SEED_ASKS: list[tuple[str, str, str, str, str, int, int, str]] = [
    (
        "上海迪士尼早享卡到底值不值得买？7点半入园怎么规划项目最顺路？",
        "计划下周末带家人去上海迪士尼玩一天，想刷疯狂动物城、创极速光轮和飞跃地平线，早享卡一般提前多久买比较稳妥？",
        "上海",
        "迪士尼攻略",
        "旅途星辰",
        1842,
        64,
        "2026-11-02",
    ),
    (
        "西安兵马俑和华清宫安排在一天来得及吗？地铁还是大巴方便？",
        "第一次去西安玩4天，住在钟楼附近。听说兵马俑讲解很关键，上午去兵马俑下午去华清宫看《长恨歌》会不会太赶？",
        "西安",
        "人文历史",
        "长安行者",
        1520,
        49,
        "2026-11-01",
    ),
    (
        "厦门鼓浪屿船票需要提前几天买？从邮轮中心厦鼓码头上岛最省心吗？",
        "打算11月中旬去厦门3天2晚，想问下鼓浪屿船票在哪个码头坐最好，岛上推荐住一晚还是当天往返？",
        "厦门",
        "海岛度假",
        "南风吹海",
        1290,
        42,
        "2026-10-30",
    ),
    (
        "北京故宫珍宝馆和钟表馆怎么走最省脚力？午门进神武门出要几小时？",
        "带父母去北京游玩，老人走不了太远，求一份轻松不走回头路的故宫半日游路线，最好能顺便逛下景山公园看全景。",
        "北京",
        "亲子长辈",
        "京城漫步",
        1185,
        38,
        "2026-10-29",
    ),
    (
        "三亚亚龙湾、海棠湾、大东海三个湾区选酒店怎么避坑？",
        "冬季去三亚避寒5天，预算每晚1000左右，想看玻璃海又希望出门吃饭方便一点，哪个湾区性价比最高？",
        "三亚",
        "酒店避坑",
        "椰风海韵",
        1040,
        35,
        "2026-10-28",
    ),
    (
        "成都大熊猫繁育研究基地上午几点去能看到花花？南门进还是西门进？",
        "周五早上从春熙路出发，想尽量少排队看到大熊猫吃竹子和活动，求实测入园时间和观光车建议。",
        "成都",
        "美食打卡",
        "蓉城食客",
        960,
        29,
        "2026-10-27",
    ),
    (
        "杭州西湖秋冬季怎么安排一日游？灵隐寺和法喜寺要预约吗？",
        "准备周末从上海坐高铁去杭州玩两天，想打卡断桥残雪、雷峰塔和灵隐寺，顺便推荐两家不踩雷的杭帮菜馆。",
        "杭州",
        "周末短途",
        "西子湖畔",
        875,
        24,
        "2026-10-26",
    ),
    (
        "重庆解放碑到洪崖洞、李子坝轻轨穿楼怎么串起来不绕路？",
        "都说重庆导航容易迷路，住解放碑还是南滨路更方便？晚上拍洪崖洞夜景最佳机位在哪里？",
        "重庆",
        "山城攻略",
        "雾都旅人",
        790,
        21,
        "2026-10-25",
    ),
    (
        "上海外滩看夜景几点亮灯？陆家嘴三件套和浦江游船怎么选？",
        "晚上7点左右到外滩，想带朋友拍好看的陆家嘴天际线，坐2元轮渡和商业游船体验差别大吗？",
        "上海",
        "夜景摄影",
        "魔都光影",
        680,
        18,
        "2026-10-24",
    ),
    (
        "11月底去西安看银杏，古观音禅寺需要提前多久预约？",
        "听说终南山古观音禅寺的千年银杏特别壮观，想问下最近预约难不难，大雁塔周边有没有顺路的秋景推荐？",
        "西安",
        "赏秋攻略",
        "秦风秋韵",
        410,
        9,
        "2026-11-03",
    ),
]

SEED_ASK_ANSWERS: list[tuple[int, str, str, str]] = [
    (
        1,
        "迪士尼十年老粉",
        "非常值得买！建议提前7天在官方渠道抢早享卡，7:15到达安检口，7:30入园后先冲疯狂动物城热力追踪（基本5-10分钟排完），出来立刻去七个小矮人矿山车或创极速光轮，上午9点前就能刷完3个头部大项目，省下至少3小时排队时间。",
        "2026-11-02",
    ),
    (
        1,
        "亲子旅行规划师",
        "如果带小朋友，飞跃地平线身高要求102cm，早享卡进园先刷动物城再刷飞跃地平线最稳妥，中午去巴波萨烧烤吃猪肋排错峰休息。",
        "2026-11-03",
    ),
    (
        2,
        "陕西持证导游林哥",
        "完全来得及！地铁9号线坐到华清池站或秦陵西站，上午9点前进兵马俑（游览约3小时，按1号坑→3号坑→2号坑顺序走），下午2点逛华清宫，晚上19:30看第一场《长恨歌》，看完坐专线大巴45分钟回钟楼，节奏非常舒服。",
        "2026-11-01",
    ),
    (
        3,
        "厦门本地土著",
        "游客必须从【邮轮中心厦鼓码头】乘船去鼓浪屿三丘田码头（往返35元），建议至少提前3-5天购票。如果时间充裕，强烈推荐在岛上老洋房民宿住一晚，傍晚游客散去后整座小岛非常安静浪漫。",
        "2026-10-31",
    ),
    (
        4,
        "故宫深度讲解员",
        "带长辈走中轴线+东路珍宝馆最省力：午门入→太和殿→中和殿→保和殿→宁寿宫珍宝馆→御花园→神武门出，全程约3.5小时，出神武门过马路就能进景山公园，爬15分钟万春亭俯瞰整个故宫金顶。",
        "2026-10-29",
    ),
    (
        5,
        "三亚选房达人",
        "兼顾看海和吃饭便利首推亚龙湾（沙滩最细、海水最清、百花谷吃饭选择多）；想住新款奢华酒店+逛免税城选海棠湾（浪大不能下海）；预算紧凑选大东海或三亚湾。",
        "2026-10-28",
    ),
    (
        6,
        "熊猫基地常客",
        "一定要买上午票并7:30从南门入园！直奔6号别墅看花花（排队最友好），接着坐观光车上月亮产房和太阳产房，上午9:30前熊猫最活跃，中午以后基本都在睡觉。",
        "2026-10-27",
    ),
    (
        7,
        "江南慢旅行",
        "灵隐寺需提前买飞来峰门票（45元）再入寺购买香花券（30元），建议早上7:30到人最少。下午沿北山街骑行看西湖残荷，傍晚登雷峰塔看日落，晚餐可以去知味观或绿茶龙井总店。",
        "2026-10-26",
    ),
    (
        8,
        "山城老司机",
        "住解放碑最省心！路线按：李子坝轻轨穿楼→鹅岭二厂→长江索道→解放碑吃火锅→19:30千厮门大桥拍洪崖洞全景（不要去一楼挤，大桥和江北嘴大剧院机位最出片）。",
        "2026-10-25",
    ),
]

SEED_TRAVELS: list[tuple[str, str, str, str, str, str, str, str, str, str, str, int, int, str]] = [
    (
        "xiamen-summer-gulangyu",
        "这个夏天，感受最美好的厦门 · 鼓浪屿与环岛路4日深度慢游",
        "林小雨",
        "厦门",
        "mid",
        "4天3晚",
        "夏季",
        "朋友",
        "自由行",
        "2026-08-12",
        "/assets/vacations/cfd6e8226a278ea0e70cf27d.jpg",
        28400,
        926,
        "从邮轮中心厦鼓码头登船，20分钟便抵达没有机动车的鼓浪屿。清晨沿着日光岩脚下的红砖老洋房慢行，午后在沙坡尾艺术西区喝一杯冰滴咖啡，傍晚骑单车吹着海风走过黄厝海滩与演武大桥观景台。\n\n【Day 1】抵达厦门 → 八市海鲜市场打卡五香条、沙茶面 → 中山路骑楼夜景。\n【Day 2】鼓浪屿全天：最美转角 → 菽庄花园 → 日光岩俯瞰琴岛全景 → 龙头路美食。\n【Day 3】南普陀寺 → 厦门大学芙蓉隧道 → 沙坡尾 → 环岛路椰风寨日落。\n【Day 4】植物园热带雨林雾森 → 钟鼓索道 → 返程。",
    ),
    (
        "shanghai-disney-bund-3days",
        "上海3日精华实测 · 迪士尼早享卡+外滩陆家嘴+武康路Citywalk全攻略",
        "YoYo旅拍日记",
        "上海",
        "short",
        "3天2晚",
        "秋季",
        "亲子",
        "美食",
        "2026-10-18",
        "/assets/vacations/a93890ddd46416f85271621c.jpg",
        35120,
        1280,
        "住在迪士尼旁连住两晚，第一天靠早享卡7点半丝滑入园，疯狂动物城、创极速光轮、飞跃地平线全刷完；第二天回到市区漫步梧桐掩映的武康路与安福路，傍晚坐2元东金线轮渡看外滩万国建筑群瞬间亮灯。\n\n【避坑建议】外滩最佳夜景亮灯时间为18:00-22:00；南京东路老字号沈大成青团、国际饭店蝴蝶酥建议上午10点前买减少排队。",
    ),
    (
        "beijing-imperial-autumn-5days",
        "金秋北京5日人文漫游 · 故宫红墙、颐和园落日与长城全记录",
        "故宫摄影师阿杰",
        "北京",
        "mid",
        "5天4晚",
        "秋季",
        "情侣",
        "人文",
        "2026-10-22",
        "/assets/community/32366c0db9f16f62ab3339f9.jpg",
        24600,
        845,
        "十月下旬的北京是最美的季节：钓鱼台银杏大道满地金黄，故宫角楼倒映在护城河中，颐和园十七孔桥在夕阳下泛着温暖金光。\n\n【核心路线】Day 1 天安门广场+故宫+景山；Day 2 颐和园+圆明园；Day 3 慕田峪长城（人少景美缆车直达）；Day 4 天坛+前门大栅栏+什刹海胡同；Day 5 国家博物馆+国贸CBD夜景。",
    ),
    (
        "xian-chang-an-4days",
        "梦回长安4日深度游 · 兵马俑、大唐不夜城与碳水美食全清单",
        "长安行者",
        "西安",
        "mid",
        "4天3晚",
        "春季",
        "朋友",
        "人文",
        "2026-04-15",
        "/assets/community/440dc8859b0111288569fb55.jpg",
        19850,
        712,
        "穿过永宁门城墙，仿佛一步踏入盛唐画卷。在陕西历史博物馆细看何家村窖藏珍宝，骑单车绕明城墙一周看夕阳西下，夜晚在大唐不夜城看盛唐密盒与不倒翁演出。\n\n【地道美食】洒金桥肉丸胡辣汤、老米家羊肉泡馍、子午路张记肉夹馍、陕拾叁油泼辣子冰淇淋强烈推荐！",
    ),
    (
        "sanya-winter-island-5days",
        "冬季三亚5日暖阳度假 · 亚龙湾玻璃海与蜈支洲岛躺平攻略",
        "椰风海韵",
        "三亚",
        "mid",
        "5天4晚",
        "冬季",
        "情侣",
        "摄影",
        "2026-01-20",
        "/assets/vacations/128185c3e550ae98bf22ec7e.jpg",
        22300,
        689,
        "当北方寒风凛冽时，北纬18度的三亚依然保持26℃的温暖海风。住在亚龙湾一线海景度假酒店，每天上午出海浮潜、下午在太阳湾最美公路旅拍、傍晚去第一市场现挑现加工海鲜与糟粕醋火锅。",
    ),
    (
        "chengdu-panda-food-3days",
        "成都3日慢生活 · 熊猫基地看花花+宽窄巷子+地道火锅串串吃遍指南",
        "蓉城食客",
        "成都",
        "short",
        "3天2晚",
        "春季",
        "独自",
        "美食",
        "2026-03-28",
        "/assets/guides/50790037cf18b767002b75f4.jpg",
        18700,
        610,
        "在人民公园鹤鸣茶社喝一碗盖碗茶，去熊猫基地早起打卡顶流花花，晚上钻进建设路与玉林路老巷子吃一顿牛油老火锅和甜水面，这才是成都最舒服的打开方式。",
    ),
    (
        "hangzhou-westlake-weekend",
        "杭州西湖2日诗意周末 · 灵隐祈福、龙井问茶与九溪烟树徒步",
        "西子湖畔",
        "杭州",
        "short",
        "2天1晚",
        "秋季",
        "朋友",
        "摄影",
        "2026-10-12",
        "/assets/guides/7423a63a4da727a711001f11.jpg",
        16400,
        534,
        "桂花飘香的杭州怎能错过！清晨乘手摇船深入西湖秘境浴鹄湾与乌龟潭，午后从龙井村徒步穿越九溪十八涧，满眼红枫与清泉，拍照完全不用滤镜。",
    ),
    (
        "chongqing-cyber-8days",
        "川渝8日全景大环线 · 重庆8D魔幻山城+武隆天坑+川西雪山自驾",
        "雾都旅人",
        "重庆",
        "long",
        "8天7晚",
        "秋季",
        "朋友",
        "摄影",
        "2026-09-25",
        "/assets/guides/6f758da52be4a76a858dd781.jpg",
        14900,
        498,
        "8天串联重庆主城洪崖洞、武隆天生三桥与川西四姑娘山双桥沟，从赛博朋克立交夜景一路开进金秋彩林雪山，全程路况良好非常适合结伴自驾。",
    ),
]


def seed_v4_tables(conn: sqlite3.Connection) -> None:
    """Create and seed deterministic SQLite tables for community, coupons, points, wallet, addresses, invoices."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS you_asks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            city TEXT NOT NULL,
            tag TEXT DEFAULT '',
            author TEXT NOT NULL,
            views INTEGER DEFAULT 120,
            likes INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS you_ask_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ask_id INTEGER NOT NULL,
            author TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS you_travels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            city TEXT NOT NULL,
            days_bucket TEXT NOT NULL,
            days_label TEXT NOT NULL,
            season TEXT NOT NULL,
            who TEXT NOT NULL,
            style TEXT NOT NULL,
            travel_date TEXT NOT NULL,
            cover TEXT NOT NULL,
            views INTEGER DEFAULT 1000,
            likes INTEGER DEFAULT 0,
            body TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS you_travel_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            travel_slug TEXT NOT NULL,
            author TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_coupons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            amount INTEGER NOT NULL,
            min_spend INTEGER NOT NULL,
            scope TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unused',
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_points_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            order_ref TEXT NOT NULL,
            summary TEXT NOT NULL,
            delta INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_addresses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient TEXT NOT NULL,
            phone TEXT NOT NULL,
            city TEXT NOT NULL,
            detail TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            tax_no TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS user_wallet_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            cashback_balance REAL NOT NULL DEFAULT 68.5,
            safety_nopwd INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    if conn.execute("SELECT COUNT(*) FROM you_asks").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO you_asks(title, content, city, tag, author, views, likes, created_at) VALUES(?,?,?,?,?,?,?,?)",
            SEED_ASKS,
        )
    if conn.execute("SELECT COUNT(*) FROM you_ask_answers").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO you_ask_answers(ask_id, author, content, created_at) VALUES(?,?,?,?)",
            SEED_ASK_ANSWERS,
        )
    if conn.execute("SELECT COUNT(*) FROM you_travels").fetchone()[0] == 0:
        conn.executemany(
            """INSERT INTO you_travels(slug, title, author, city, days_bucket, days_label, season, who, style, travel_date, cover, views, likes, body)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            SEED_TRAVELS,
        )
    if conn.execute("SELECT COUNT(*) FROM you_travel_comments").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO you_travel_comments(travel_slug, author, content, created_at) VALUES(?,?,?,?)",
            [
                ("xiamen-summer-gulangyu", "鼓浪屿常客", "路线安排很舒服！沙坡尾日落那段太出片了，收藏准备下月照着走。", "2026-10-20"),
                ("shanghai-disney-bund-3days", "魔都宝妈", "早享卡亲测管用，7点半冲动物城真的不用排队！", "2026-10-25"),
                ("beijing-imperial-autumn-5days", "秋日漫步", "慕田峪长城真的比八达岭人少太多，感谢避坑建议。", "2026-10-28"),
            ],
        )
    if conn.execute("SELECT COUNT(*) FROM user_coupons").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO user_coupons(code, title, amount, min_spend, scope, status, expires_at) VALUES(?,?,?,?,?,?,?)",
            [
                ("HOTEL30", "精选酒店满减券", 30, 300, "酒店", "unused", "2026-12-31"),
                ("FLIGHT25", "国内机票立减券", 25, 400, "机票", "unused", "2026-12-15"),
                ("VAC80", "跟团游/私家团专属立减", 80, 1200, "度假", "unused", "2026-12-31"),
                ("HOTEL50", "高星酒店周末礼遇券", 50, 600, "酒店", "unused", "2026-11-30"),
                ("TICKET15", "景区门票通用立减券", 15, 100, "度假", "unused", "2026-12-20"),
                ("USED20", "秋游酒店立减券", 20, 200, "酒店", "used", "2026-10-31"),
                ("EXP10", "暑期出游专享券", 10, 100, "机票", "expired", "2026-09-30"),
            ],
        )
    if conn.execute("SELECT COUNT(*) FROM user_points_ledger").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO user_points_ledger(created_at, order_ref, summary, delta) VALUES(?,?,?,?)",
            [
                ("2026-11-04", "SIGNIN-20261104", "每日签到积分奖励", 20),
                ("2026-11-02", "CT202611020188", "上海外滩精选酒店离店返积分（黄金1.5倍）", 680),
                ("2026-10-28", "CT202610280412", "京沪高铁二等座出票积分奖励", 240),
                ("2026-10-21", "CT202610210095", "北京国贸大酒店预订积分抵扣", -500),
                ("2026-10-15", "CT202610150721", "上海-北京直飞机票成行返积分", 860),
                ("2026-10-08", "CT202610080314", "苏州+乌镇+杭州3日跟团游返积分", 1380),
                ("2026-09-26", "CT202609260502", "黄金贵宾季度活跃里程加赠", 1000),
            ],
        )
    if conn.execute("SELECT COUNT(*) FROM user_addresses").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO user_addresses(recipient, phone, city, detail) VALUES(?,?,?,?)",
            [
                ("林小雨", "138****8026", "上海市 浦东新区", "陆家嘴环路1288号18楼"),
                ("张明远", "139****5108", "北京市 朝阳区", "建国门外大街甲6号中环世贸中心"),
            ],
        )
    if conn.execute("SELECT COUNT(*) FROM user_invoices").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO user_invoices(kind, title, tax_no) VALUES(?,?,?)",
            [
                ("企业", "上海星辰智行科技有限公司", "91310115MA1K48920X"),
                ("个人", "林小雨（个人报销）", ""),
            ],
        )
    if conn.execute("SELECT COUNT(*) FROM user_wallet_state").fetchone()[0] == 0:
        conn.execute("INSERT INTO user_wallet_state(id, cashback_balance, safety_nopwd) VALUES(1, 68.5, 1)")
    conn.commit()


def install(app, connect):
    # Ensure runtime DB has the tables (seed.db is seeded identically via seed_v4_tables)
    conn0 = connect()
    try:
        seed_v4_tables(conn0)
    finally:
        conn0.close()

    # ------------------------------------------------------------------
    # 1. 携程旅游问答 (/you/asks & /you/asks/<id>)
    # ------------------------------------------------------------------
    @app.get("/you/asks")
    def you_asks_list():
        active_tab = (request.args.get("tab") or "hot").strip()
        if active_tab not in ("hot", "latest", "unanswered"):
            active_tab = "hot"
        active_city = (request.args.get("city") or "").strip()
        q = (request.args.get("q") or "").strip()
        page = max(1, int(request.args.get("page") or 1))
        per_page = 6

        conn = connect()
        try:
            seed_v4_tables(conn)
            total_all = conn.execute("SELECT COUNT(*) FROM you_asks").fetchone()[0]
            rows = [dict(r) for r in conn.execute("SELECT * FROM you_asks").fetchall()]
            ans_rows = [dict(r) for r in conn.execute("SELECT * FROM you_ask_answers ORDER BY id ASC").fetchall()]
            hot_guides = [dict(r) for r in conn.execute("SELECT slug, city, hero_image, suggested_days, score FROM travel_guides LIMIT 5").fetchall()]
        finally:
            conn.close()

        ans_by_ask: dict[int, list[dict]] = {}
        for a in ans_rows:
            ans_by_ask.setdefault(int(a["ask_id"]), []).append(a)

        enriched = []
        for r in rows:
            alist = ans_by_ask.get(int(r["id"]), [])
            r["answers_count"] = len(alist)
            r["top_answer"] = alist[0]["content"] if alist else ""
            r["top_answer_author"] = alist[0]["author"] if alist else ""
            enriched.append(r)

        filtered = []
        for r in enriched:
            if active_city and r["city"] != active_city:
                continue
            if active_tab == "unanswered" and r["answers_count"] > 0:
                continue
            if q and (q.lower() not in (r["title"] + " " + r["content"] + " " + r["city"] + " " + r["tag"]).lower()):
                continue
            filtered.append(r)

        if active_tab == "latest":
            filtered.sort(key=lambda x: (x["created_at"], x["id"]), reverse=True)
        elif active_tab == "unanswered":
            filtered.sort(key=lambda x: x["id"], reverse=True)
        else:
            filtered.sort(key=lambda x: (x["likes"], x["views"]), reverse=True)

        total_pages = max(1, (len(filtered) + per_page - 1) // per_page)
        page = min(page, total_pages)
        page_items = filtered[(page - 1) * per_page : page * per_page]

        return render_template(
            "you_asks.html",
            session_state=get_session_state(connect),
            asks=page_items,
            total_all=total_all,
            active_tab=active_tab,
            active_city=active_city,
            q=q,
            page=page,
            total_pages=total_pages,
            cities=["上海", "北京", "厦门", "西安", "三亚", "成都", "杭州", "重庆"],
            hot_guides=hot_guides,
            show_ask_form=(request.args.get("ask") == "1"),
            flash_msg=request.args.get("msg", ""),
        )

    @app.get("/asks/<path:dest_slug>")
    def legacy_asks_city_redirect(dest_slug: str):
        low = dest_slug.lower()
        city_map = {"shanghai": "上海", "beijing": "北京", "xiamen": "厦门", "xi'an": "西安", "xian": "西安", "sanya": "三亚", "chengdu": "成都", "hangzhou": "杭州", "chongqing": "重庆"}
        for k, v in city_map.items():
            if k in low:
                return redirect(f"/you/asks?city={quote(v)}")
        return redirect("/you/asks")

    @app.post("/you/asks/create")
    def you_asks_create():
        title = (request.form.get("title") or "").strip()
        content = (request.form.get("content") or "").strip()
        city = (request.form.get("city") or "上海").strip()
        tag = (request.form.get("tag") or "自由行").strip()
        if len(title) < 4:
            return redirect("/you/asks?ask=1&msg=" + quote("问题标题请至少输入4个字"))
        conn = connect()
        try:
            seed_v4_tables(conn)
            cur = conn.execute(
                "INSERT INTO you_asks(title, content, city, tag, author, views, likes, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (title, content or title, city, tag, "尊敬的黄金贵宾", 1, 1, TODAY_STR),
            )
            new_id = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
        return redirect(f"/you/asks/{new_id}?msg=" + quote("提问发布成功！"))

    @app.get("/you/asks/<int:ask_id>")
    def you_ask_detail(ask_id: int):
        conn = connect()
        try:
            seed_v4_tables(conn)
            row = conn.execute("SELECT * FROM you_asks WHERE id = ?", (ask_id,)).fetchone()
            if not row:
                abort(404)
            ask = dict(row)
            answers = [dict(r) for r in conn.execute("SELECT * FROM you_ask_answers WHERE ask_id = ? ORDER BY id ASC", (ask_id,)).fetchall()]
        finally:
            conn.close()
        return render_template(
            "you_ask_detail.html",
            session_state=get_session_state(connect),
            ask=ask,
            answers=answers,
            flash_msg=request.args.get("msg", ""),
        )

    @app.post("/you/asks/<int:ask_id>/like")
    def you_ask_like(ask_id: int):
        conn = connect()
        try:
            conn.execute("UPDATE you_asks SET likes = likes + 1 WHERE id = ?", (ask_id,))
            conn.commit()
        finally:
            conn.close()
        return redirect(f"/you/asks/{ask_id}?msg=" + quote("已赞同该问题"))

    @app.post("/you/asks/<int:ask_id>/answer")
    def you_ask_answer(ask_id: int):
        content = (request.form.get("content") or "").strip()
        if not content:
            return redirect(f"/you/asks/{ask_id}")
        conn = connect()
        try:
            conn.execute(
                "INSERT INTO you_ask_answers(ask_id, author, content, created_at) VALUES(?,?,?,?)",
                (ask_id, "尊敬的黄金贵宾", content, TODAY_STR),
            )
            conn.commit()
        finally:
            conn.close()
        return redirect(f"/you/asks/{ask_id}?msg=" + quote("回答提交成功！"))

    # ------------------------------------------------------------------
    # 2. 携程游记攻略 (/you/travels & /you/travels/<slug>)
    # ------------------------------------------------------------------
    @app.get("/you/travels")
    def you_travels_list():
        sort = (request.args.get("sort") or "hot").strip()
        days = (request.args.get("days") or "").strip()
        season = (request.args.get("season") or "").strip()
        who = (request.args.get("who") or "").strip()
        style = (request.args.get("style") or "").strip()
        q = (request.args.get("q") or "").strip()
        page = max(1, int(request.args.get("page") or 1))
        per_page = 4

        conn = connect()
        try:
            seed_v4_tables(conn)
            rows = [dict(r) for r in conn.execute("SELECT * FROM you_travels").fetchall()]
            cmts = conn.execute("SELECT travel_slug, COUNT(*) cnt FROM you_travel_comments GROUP BY travel_slug").fetchall()
        finally:
            conn.close()

        cmt_map = {r["travel_slug"]: int(r["cnt"]) for r in cmts}
        filtered = []
        for r in rows:
            r["comments_count"] = cmt_map.get(r["slug"], 0)
            r["summary"] = r["body"].split("\n", 1)[0][:130]
            if days and r["days_bucket"] != days:
                continue
            if season and r["season"] != season:
                continue
            if who and r["who"] != who:
                continue
            if style and r["style"] != style:
                continue
            if q and (q.lower() not in (r["title"] + " " + r["city"] + " " + r["body"] + " " + r["style"]).lower()):
                continue
            filtered.append(r)

        if sort == "latest":
            filtered.sort(key=lambda x: x["travel_date"], reverse=True)
        else:
            filtered.sort(key=lambda x: (x["likes"], x["views"]), reverse=True)

        total_pages = max(1, (len(filtered) + per_page - 1) // per_page)
        page = min(page, total_pages)
        page_items = filtered[(page - 1) * per_page : page * per_page]

        return render_template(
            "you_travels.html",
            session_state=get_session_state(connect),
            travels=page_items,
            total_count=len(filtered),
            sort=sort,
            days=days,
            season=season,
            who=who,
            style=style,
            q=q,
            page=page,
            total_pages=total_pages,
        )

    @app.get("/you/travels/<slug>")
    def you_travel_detail(slug: str):
        conn = connect()
        try:
            seed_v4_tables(conn)
            row = conn.execute("SELECT * FROM you_travels WHERE slug = ?", (slug,)).fetchone()
            if not row:
                abort(404)
            travel = dict(row)
            comments = [dict(r) for r in conn.execute("SELECT * FROM you_travel_comments WHERE travel_slug = ? ORDER BY id DESC", (slug,)).fetchall()]
        finally:
            conn.close()
        return render_template(
            "you_travel_detail.html",
            session_state=get_session_state(connect),
            travel=travel,
            comments=comments,
            flash_msg=request.args.get("msg", ""),
        )

    @app.post("/you/travels/<slug>/like")
    def you_travel_like(slug: str):
        conn = connect()
        try:
            conn.execute("UPDATE you_travels SET likes = likes + 1 WHERE slug = ?", (slug,))
            conn.commit()
        finally:
            conn.close()
        return redirect(f"/you/travels/{slug}?msg=" + quote("感谢点赞！"))

    @app.post("/you/travels/<slug>/comment")
    def you_travel_comment(slug: str):
        content = (request.form.get("content") or "").strip()
        if not content:
            return redirect(f"/you/travels/{slug}")
        conn = connect()
        try:
            conn.execute(
                "INSERT INTO you_travel_comments(travel_slug, author, content, created_at) VALUES(?,?,?,?)",
                (slug, "尊敬的黄金贵宾", content, TODAY_STR),
            )
            conn.commit()
        finally:
            conn.close()
        return redirect(f"/you/travels/{slug}?msg=" + quote("评论已发布！"))

    # ------------------------------------------------------------------
    # 3. 个人中心子页 (/my/coupons, /my/points, /my/wallet*, /my/address, /my/invoice)
    # ------------------------------------------------------------------
    @app.get("/my/coupons")
    def my_coupons():
        status = (request.args.get("status") or "unused").strip()
        scope = (request.args.get("scope") or "all").strip()
        conn = connect()
        try:
            seed_v4_tables(conn)
            rows = [dict(r) for r in conn.execute("SELECT * FROM user_coupons ORDER BY id DESC").fetchall()]
        finally:
            conn.close()
        filtered = [
            c
            for c in rows
            if (status == "all" or c["status"] == status) and (scope == "all" or c["scope"] == scope)
        ]
        return render_template(
            "account_coupons.html",
            session_state=get_session_state(connect),
            active_section="coupons",
            page_title="优惠券 - 我的携程",
            coupons=filtered,
            status=status,
            scope=scope,
            flash_msg=request.args.get("msg", ""),
        )

    @app.post("/my/coupons/redeem")
    def my_coupons_redeem():
        code = (request.form.get("code") or "").strip().upper() or "CTRIP50"
        conn = connect()
        try:
            seed_v4_tables(conn)
            conn.execute(
                "INSERT INTO user_coupons(code, title, amount, min_spend, scope, status, expires_at) VALUES(?,?,?,?,?,?,?)",
                (code, f"券码兑换立减券（{code}）", 50, 399, "酒店", "unused", "2026-12-31"),
            )
            conn.execute("UPDATE user_profile SET coupons_count = coupons_count + 1 WHERE id = 1")
            conn.commit()
        finally:
            conn.close()
        return redirect("/my/coupons?msg=" + quote(f"券码 {code} 兑换成功！已到账 ¥50 酒店立减券"))

    @app.get("/my/points")
    def my_points():
        kind = (request.args.get("kind") or "all").strip()
        conn = connect()
        try:
            seed_v4_tables(conn)
            prof = conn.execute("SELECT points FROM user_profile WHERE id = 1").fetchone()
            points_total = int(prof["points"]) if prof else 3680
            rows = [dict(r) for r in conn.execute("SELECT * FROM user_points_ledger ORDER BY id ASC").fetchall()]
        finally:
            conn.close()
        if kind == "earn":
            rows = [r for r in rows if r["delta"] >= 0]
        elif kind == "spend":
            rows = [r for r in rows if r["delta"] < 0]
        return render_template(
            "account_points.html",
            session_state=get_session_state(connect),
            active_section="points",
            page_title="我的积分 - 我的携程",
            points_total=points_total,
            ledger=rows,
            kind=kind,
            flash_msg=request.args.get("msg", ""),
        )

    @app.get("/my/points/export")
    def my_points_export():
        conn = connect()
        try:
            seed_v4_tables(conn)
            rows = [dict(r) for r in conn.execute("SELECT created_at, order_ref, summary, delta FROM user_points_ledger ORDER BY id ASC").fetchall()]
        finally:
            conn.close()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["日期", "订单号", "说明", "积分变动"])
        for r in rows:
            writer.writerow([r["created_at"], r["order_ref"], r["summary"], r["delta"]])
        return Response(
            buf.getvalue(),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=ctrip_points_ledger.csv"},
        )

    def wallet_context(section):
        conn = connect()
        try:
            seed_v4_tables(conn)
            prof = conn.execute("SELECT wallet_balance FROM user_profile WHERE id = 1").fetchone()
            ws = conn.execute("SELECT cashback_balance, safety_nopwd FROM user_wallet_state WHERE id = 1").fetchone()
        finally:
            conn.close()
        return dict(
            session_state=get_session_state(connect),
            active_section=section,
            page_title="我的钱包 - 我的携程",
            wallet_balance=float(prof["wallet_balance"]) if prof else 260.0,
            cashback_balance=float(ws["cashback_balance"]) if ws else 68.5,
            safety_nopwd=bool(ws["safety_nopwd"]) if ws else True,
            flash_msg=request.args.get("msg", ""),
        )

    @app.get("/my/wallet")
    def my_wallet():
        return render_template("account_wallet.html", **wallet_context("wallet"))

    @app.get("/my/wallet/cash")
    def my_wallet_cash():
        return render_template("account_wallet_cash.html", **wallet_context("wallet_cash"))

    @app.get("/my/wallet/safety")
    def my_wallet_safety():
        return render_template("account_wallet_safety.html", **wallet_context("wallet_safety"))

    @app.post("/my/wallet/topup")
    def my_wallet_topup():
        amount = max(10.0, min(10000.0, float(request.form.get("amount") or 500)))
        conn = connect()
        try:
            conn.execute("UPDATE user_profile SET wallet_balance = wallet_balance + ? WHERE id = 1", (amount,))
            conn.commit()
        finally:
            conn.close()
        return redirect("/my/wallet?msg=" + quote(f"已成功充值 ¥{amount:.2f} 到携程钱包"))

    @app.post("/my/wallet/cash/transfer")
    def my_wallet_cash_transfer():
        conn = connect()
        try:
            seed_v4_tables(conn)
            ws = conn.execute("SELECT cashback_balance FROM user_wallet_state WHERE id = 1").fetchone()
            amt = float(ws["cashback_balance"]) if ws else 0.0
            if amt > 0:
                conn.execute("UPDATE user_profile SET wallet_balance = wallet_balance + ? WHERE id = 1", (amt,))
                conn.execute("UPDATE user_wallet_state SET cashback_balance = 0 WHERE id = 1")
                conn.commit()
                msg = f"已将 ¥{amt:.2f} 返现转入钱包余额"
            else:
                msg = "当前暂无可转入返现余额"
        finally:
            conn.close()
        return redirect("/my/wallet/cash?msg=" + quote(msg))

    @app.post("/my/wallet/safety/toggle")
    def my_wallet_safety_toggle():
        conn = connect()
        try:
            seed_v4_tables(conn)
            conn.execute("UPDATE user_wallet_state SET safety_nopwd = CASE WHEN safety_nopwd = 1 THEN 0 ELSE 1 END WHERE id = 1")
            conn.commit()
        finally:
            conn.close()
        return redirect("/my/wallet/safety?msg=" + quote("已更新小额免密支付安全设置"))

    @app.route("/my/address", methods=["GET", "POST"])
    def my_address():
        conn = connect()
        try:
            seed_v4_tables(conn)
            if request.method == "POST":
                conn.execute(
                    "INSERT INTO user_addresses(recipient, phone, city, detail) VALUES(?,?,?,?)",
                    (
                        (request.form.get("recipient") or "").strip(),
                        (request.form.get("phone") or "").strip(),
                        (request.form.get("city") or "").strip(),
                        (request.form.get("detail") or "").strip(),
                    ),
                )
                conn.commit()
                return redirect("/my/address?msg=" + quote("已保存新收货地址"))
            rows = [dict(r) for r in conn.execute("SELECT * FROM user_addresses ORDER BY id DESC").fetchall()]
        finally:
            conn.close()
        return render_template(
            "account_address.html",
            session_state=get_session_state(connect),
            active_section="address",
            page_title="常用地址 - 我的携程",
            addresses=rows,
            flash_msg=request.args.get("msg", ""),
        )

    @app.post("/my/address/<int:addr_id>/delete")
    def my_address_delete(addr_id: int):
        conn = connect()
        try:
            conn.execute("DELETE FROM user_addresses WHERE id = ?", (addr_id,))
            conn.commit()
        finally:
            conn.close()
        return redirect("/my/address?msg=" + quote("已删除常用地址"))

    @app.route("/my/invoice", methods=["GET", "POST"])
    def my_invoice():
        conn = connect()
        try:
            seed_v4_tables(conn)
            if request.method == "POST":
                conn.execute(
                    "INSERT INTO user_invoices(kind, title, tax_no) VALUES(?,?,?)",
                    (
                        (request.form.get("kind") or "企业").strip(),
                        (request.form.get("title") or "").strip(),
                        (request.form.get("tax_no") or "").strip(),
                    ),
                )
                conn.commit()
                return redirect("/my/invoice?msg=" + quote("已保存发票抬头"))
            rows = [dict(r) for r in conn.execute("SELECT * FROM user_invoices ORDER BY id DESC").fetchall()]
        finally:
            conn.close()
        return render_template(
            "account_invoice.html",
            session_state=get_session_state(connect),
            active_section="invoice",
            page_title="发票抬头与报销凭证 - 我的携程",
            invoices=rows,
            flash_msg=request.args.get("msg", ""),
        )

    @app.post("/my/invoice/<int:inv_id>/delete")
    def my_invoice_delete(inv_id: int):
        conn = connect()
        try:
            conn.execute("DELETE FROM user_invoices WHERE id = ?", (inv_id,))
            conn.commit()
        finally:
            conn.close()
        return redirect("/my/invoice?msg=" + quote("已删除发票抬头"))

    # ------------------------------------------------------------------
    # 4. 垂直业务页 (/vacations/grouptravel, /flights/actualtime/search, /hotels/jiudian, /gifts/enterprise, /passport/fast-order, /you/members, /you/dianping)
    # ------------------------------------------------------------------
    def vacation_context(category):
        city = request.args.get("city", "").strip()
        q = request.args.get("q", "").strip()
        conn = connect()
        try:
            catalog = [dict(row) for row in conn.execute(
                "SELECT * FROM vacation_packages WHERE category = ? ORDER BY is_featured DESC, sales DESC",
                (category,),
            )]
        finally:
            conn.close()
        packages = [
            row for row in catalog
            if (not city or row["destination"] == city)
            and q.casefold() in " ".join(str(row[k]) for k in ("title", "destination", "destinations_search")).casefold()
        ]
        return dict(
            session_state=get_session_state(connect), category=category, catalog=catalog,
            packages=packages, cities=sorted({row["destination"] for row in catalog}), city=city, q=q,
        )

    @app.get("/vacations/grouptravel")
    def v4_vacations_grouptravel():
        return render_template("vacations_grouptravel.html", page_title="携程跟团游 - 品质小团",
                               **vacation_context("跟团游"))

    @app.get("/vacations/freetravel")
    def v4_vacations_freetravel():
        return render_template("vacations_freetravel.html", page_title="携程自由行 - 机酒自由搭配",
                               **vacation_context("自由行"))

    @app.get("/vacations/privategroup")
    def v4_vacations_privategroup():
        return render_template("vacations_privategroup.html", page_title="携程私家团 - 一单一团专属导游",
                               **vacation_context("私家团"))

    @app.get("/vacations/travel/detail/<pkg_ref>")
    def v4_vacations_travel_detail(pkg_ref: str):
        return redirect("/vacations/detail/p3541461")

    @app.get("/flights/actualtime/search")
    def v4_flight_status():
        q = (request.args.get("q") or "").strip()
        conn = connect()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM flights ORDER BY id ASC").fetchall()]
        finally:
            conn.close()
        by_city = request.args.get("mode") == "city"
        fields = ("origin", "destination", "origin_airport", "destination_airport") if by_city else ("service", "carrier")
        if "mode" not in request.args:
            fields += ("origin", "destination", "origin_airport", "destination_airport")
        if q:
            rows = [r for r in rows if any(q.casefold() in str(r[k]).casefold() for k in fields)]
        try:
            travel_date = datetime.date.fromisoformat(request.args.get("date", TODAY_STR)).isoformat()
        except ValueError:
            travel_date = TODAY_STR
        return render_template(
            "flight_status.html",
            by_city=by_city,
            travel_date=travel_date,
            page_title="航班动态实时查询 - 携程机票",
            session_state=get_session_state(connect),
            flights=rows[:15],
            q=q,
        )

    @app.get("/hotels/jiudian")
    def v4_hotels_dir():
        city = (request.args.get("city") or "").strip()
        conn = connect()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM hotels ORDER BY score DESC, id ASC").fetchall()]
        finally:
            conn.close()
        cities = sorted({r["city"] for r in rows})
        if city:
            rows = [r for r in rows if r["city"] == city]
        return render_template(
            "hotels_dir.html",
            page_title="携程国内城市酒店推荐",
            session_state=get_session_state(connect),
            hotels=rows[:12],
            cities=cities,
            city=city,
        )

    @app.get("/hotels/detail/<hotel_id>")
    def v4_hotel_detail_alias(hotel_id: str):
        return redirect(f"/hotels/{hotel_id}")

    @app.route("/gifts/enterprise", methods=["GET", "POST"])
    def v4_gifts_enterprise():
        if request.method == "POST":
            company = (request.form.get("company") or "").strip()
            contact = (request.form.get("contact") or "").strip()
            phone = (request.form.get("phone") or "").strip()
            budget = (request.form.get("budget") or "50000").strip()
            conn = connect()
            try:
                conn.execute(
                    """INSERT INTO notifications(category, title, content, sent_at, is_read, deleted)
                       VALUES('account', ?, ?, ?, 0, 0)""",
                    (
                        f"企业礼品卡采购意向已受理：{company}",
                        f"联系人 {contact}（{phone}），预计采购金额 ¥{budget}，专属客户经理将在30分钟内联系您。",
                        f"{TODAY_STR} 09:30",
                    ),
                )
                conn.commit()
            finally:
                conn.close()
            return redirect("/gifts/enterprise?msg=" + quote(f"已提交 {company} 的企业采购需求，顾问将尽快联系您！"))
        return render_template(
            "gifts_enterprise.html",
            page_title="携程礼品卡 - 企业采购",
            session_state=get_session_state(connect),
            flash_msg=request.args.get("msg", ""),
        )

    @app.get("/passport/fast-order")
    def v4_passport_fast_order():
        q = (request.args.get("q") or "").strip()
        conn = connect()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM orders WHERE deleted = 0 ORDER BY id DESC").fetchall()]
        finally:
            conn.close()
        if q:
            rows = [o for o in rows if q.lower() in f"{o.get('id','')} {o.get('title','')} {o.get('passenger','')} {o.get('origin','')} {o.get('destination','')}".lower()]
        return render_template(
            "passport_fast_order.html",
            page_title="手机快速查单 - 携程旅行网",
            session_state=get_session_state(connect),
            orders=rows,
            q=q,
        )

    @app.get("/you/members")
    def v4_you_members():
        conn = connect()
        try:
            seed_v4_tables(conn)
            ask_count = conn.execute("SELECT COUNT(*) FROM you_asks").fetchone()[0]
            travel_count = conn.execute("SELECT COUNT(*) FROM you_travels").fetchone()[0]
            points = conn.execute("SELECT points FROM user_profile WHERE id = 1").fetchone()[0]
        finally:
            conn.close()
        return render_template(
            "you_members.html", page_title="携程攻略社区个人主页", session_state=get_session_state(connect),
            ask_count=ask_count, travel_count=travel_count, points=points,
        )

    @app.get("/you/dianping")
    def v4_you_dianping():
        city = request.args.get("city", "").strip()
        conn = connect()
        try:
            seed_v4_tables(conn)
            travels = [dict(r) for r in conn.execute("SELECT * FROM you_travels ORDER BY likes DESC")]
        finally:
            conn.close()
        return render_template(
            "you_dianping.html", page_title="携程旅行真实点评精选", session_state=get_session_state(connect),
            cities=sorted({r["city"] for r in travels}),
            travels=[r for r in travels if not city or r["city"] == city],
        )

    @app.get("/cruise")
    def v4_cruise_home():
        city = (request.args.get("city") or "上海").strip()
        q = (request.args.get("q") or "").strip()
        conn = connect()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM vacation_packages ORDER BY CASE WHEN title LIKE '%邮轮%' THEN 0 ELSE 1 END, is_featured DESC, sales DESC").fetchall()]
        finally:
            conn.close()
        if q:
            filtered = [r for r in rows if q.lower() in f"{r.get('title','')} {r.get('destination','')} {r.get('category','')}".lower()]
            if filtered:
                rows = filtered
        return render_template(
            "l5_channels.html",
            l5_mode="cruise",
            page_title="携程邮轮旅行 - 豪华邮轮航线预订",
            session_state=get_session_state(connect),
            packages=rows[:8],
            city=city,
            q=q,
        )

    @app.route("/vacations/visa", methods=["GET", "POST"])
    def v4_vacations_visa():
        if request.method == "POST":
            vt = (request.form.get("visa_title") or "旅游签证").strip()
            vp = (request.form.get("visa_price") or "888").strip()
            conn = connect()
            try:
                conn.execute(
                    """INSERT INTO notifications(category, title, content, sent_at, is_read, deleted)
                       VALUES('order', ?, ?, ?, 0, 0)""",
                    (
                        f"签证预约已受理：{vt[:32]}",
                        f"参考费用 ¥{vp}，1对1签证顾问将在15分钟内联系您预审材料。",
                        f"{TODAY_STR} 10:00",
                    ),
                )
                conn.commit()
            finally:
                conn.close()
            return redirect("/vacations/visa?msg=" + quote(f"已提交「{vt[:24]}」办签预约，签证顾问将尽快联系您！"))
        q = (request.args.get("q") or "").strip()
        visas = [
            {"title": "意大利个人旅游签证官方特加急 · 上海送签+特急快速通道+拒签保障", "price": 988, "note": "VIP优先录指纹", "flag": "it"},
            {"title": "意大利个人旅游签证官方特加急 · 含行程单与酒店预订单", "price": 888, "note": "1对1预审材料", "flag": "it"},
            {"title": "美国个人旅游签证加急办理上海送签 · 专家1v1出签指导", "price": 3699, "note": "资深美签顾问", "flag": "us"},
            {"title": "加拿大个人旅游签证常规签证上海送签 · 采集指纹免预约免排队", "price": 1299, "note": "VIP加急通道", "flag": "ca"},
            {"title": "日本个人旅游签证单次/三年多次 · 上海领区极简材料免资产", "price": 299, "note": "5-8个工作日出签", "flag": "jp"},
            {"title": "法国申根旅游签证官方陪签 · 含行程单与酒店预订单", "price": 888, "note": "1对1预审材料", "flag": "fr"},
            {"title": "新加坡电子旅游签证 · 全国受理极速出签免寄护照", "price": 268, "note": "3-5个工作日", "flag": "sg"},
            {"title": "澳大利亚一年多次电子签 · 线上提交免面试", "price": 1280, "note": "家庭同行立减", "flag": "au"},
        ]
        if q:
            filtered = [v for v in visas if q.lower() in v["title"].lower()]
            if filtered:
                visas = filtered
        return render_template(
            "l5_channels.html",
            l5_mode="visa",
            page_title="携程签证 - 全球各国旅游商务签证办理",
            session_state=get_session_state(connect),
            visas=visas,
            q=q,
            flash_msg=request.args.get("msg", ""),
        )

    @app.route("/global-shop", methods=["GET", "POST"])
    def v4_global_shop():
        if request.method == "POST":
            shop_name = (request.form.get("shop_name") or "全球名店购优惠券").strip()
            offer = (request.form.get("offer") or "最高立减15%").strip()
            conn = connect()
            try:
                conn.execute(
                    """INSERT INTO notifications(category, title, content, sent_at, is_read, deleted)
                       VALUES('promotion', ?, ?, ?, 0, 0)""",
                    (
                        f"全球购优惠券已领取：{shop_name[:28]}",
                        f"专属权益：{offer}。结账时出示携程全球购返现码即可自动享返现与免税优惠。",
                        f"{TODAY_STR} 11:00",
                    ),
                )
                conn.commit()
            finally:
                conn.close()
            return redirect("/global-shop?msg=" + quote(f"已领取「{shop_name[:20]}」专属返现优惠券！"))
        city = (request.args.get("city") or "").strip()
        shops = [
            {"name": "东京银座三越百货 · 携程专享返现", "city": "东京", "offer": "最高返现 10% + 免税 10%", "tag": "日本热门", "image": "/assets/vacations/46aa8c2790aa5801781d7fd5.jpg"},
            {"name": "巴黎老佛爷奥斯曼旗舰店 VIP 礼遇", "city": "巴黎", "offer": "满 €300 赠礼 + 12% 退税", "tag": "欧洲名店", "image": "/assets/vacations/c9a018caf59ab360f81b6a70.jpg"},
            {"name": "首尔新罗免税店 · 金卡立享折扣", "city": "首尔", "offer": "最高 85 折 + 返现 8%", "tag": "韩国免税", "image": "/assets/guides/6f758da52be4a76a858dd781.jpg"},
            {"name": "香港海港城 · 名品美妆满减券", "city": "香港", "offer": "满 HK$3000 减 HK$300", "tag": "港澳精选", "image": "/assets/vacations/6172c8e8c76e839f8c231992.jpg"},
            {"name": "新加坡樟宜机场免税店预购自提", "city": "新加坡", "offer": "线上预订立减 12%", "tag": "机场必逛", "image": "/assets/vacations/cfd6e8226a278ea0e70cf27d.jpg"},
            {"name": "三亚国际免税城 · 离岛免税专享", "city": "三亚", "offer": "多件多折 + 积分双倍", "tag": "离岛免税", "image": "/assets/vacations/128185c3e550ae98bf22ec7e.jpg"},
        ]
        if city:
            filtered = [s for s in shops if city in s["city"]]
            if filtered:
                shops = filtered
        return render_template(
            "l5_channels.html",
            l5_mode="global_shop",
            page_title="携程全球购 · 名店购免税返现",
            session_state=get_session_state(connect),
            shops=shops,
            city=city,
            flash_msg=request.args.get("msg", ""),
        )

    @app.get("/forex")
    def v4_forex_home():
        return render_template(
            "l5_channels.html",
            l5_mode="forex",
            page_title="携程外币兑换 - 45种外币在线预约机场取钞",
            session_state=get_session_state(connect),
        )

    @app.get("/cruise/search")
    def v4_cruise_search():
        city = (request.args.get("city") or "上海").strip()
        q = (request.args.get("q") or "").strip()
        conn = connect()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM vacation_packages ORDER BY CASE WHEN title LIKE '%邮轮%' THEN 0 ELSE 1 END, is_featured DESC, sales DESC").fetchall()]
        finally:
            conn.close()
        if q:
            filtered = [r for r in rows if q.lower() in f"{r.get('title','')} {r.get('destination','')} {r.get('category','')}".lower()]
            if filtered:
                rows = filtered
        return render_template("cruise_search.html", packages=rows[:10], city=city, q=q)

    @app.get("/hotels/international/country/<country_id>")
    @app.get("/hotels/international/landmarks")
    def v4_hotels_intl_country(country_id: str = "4"):
        is_jp = country_id == "42"
        is_lm = request.path.endswith("/landmarks")
        if is_lm:
            country_name = "全球热门地标"
            country_desc = "覆盖东京银座、巴黎埃菲尔铁塔、新加坡滨海湾、迪拜哈利法塔、曼谷大皇宫、巴厘岛乌布等全球热门地标周边精选酒店，支持免费取消与中文客服保障。"
            hero_img = "/assets/vacations/6172c8e8c76e839f8c231992.jpg"
            cities = [
                {"name": "新加坡", "slug": "singapore73", "count": 1420, "img": "/assets/vacations/cfd6e8226a278ea0e70cf27d.jpg"},
                {"name": "巴黎", "slug": "paris192", "count": 4890, "img": "/assets/vacations/c9a018caf59ab360f81b6a70.jpg"},
                {"name": "迪拜", "slug": "dubai220", "count": 2150, "img": "/assets/vacations/6172c8e8c76e839f8c231992.jpg"},
                {"name": "首尔", "slug": "seoul274", "count": 3620, "img": "/assets/guides/6f758da52be4a76a858dd781.jpg"},
                {"name": "巴厘岛", "slug": "bali723", "count": 13209, "img": "/assets/vacations/128185c3e550ae98bf22ec7e.jpg"},
            ]
        elif is_jp:
            country_name = "日本"
            country_desc = "日本汇集东京都市潮流、京都千年古韵、大阪美食购物与北海道温泉雪景，携程海外酒店提供即时确认、中文入住指引与会员专属优惠。"
            hero_img = "/assets/vacations/46aa8c2790aa5801781d7fd5.jpg"
            cities = [
                {"name": "东京", "slug": "tokyo228", "count": 7820, "img": "/assets/vacations/46aa8c2790aa5801781d7fd5.jpg"},
                {"name": "大阪", "slug": "osaka219", "count": 5640, "img": "/assets/vacations/6172c8e8c76e839f8c231992.jpg"},
                {"name": "京都", "slug": "kyoto734", "count": 3180, "img": "/assets/guides/7423a63a4da727a711001f11.jpg"},
                {"name": "札幌", "slug": "sapporo641", "count": 1820, "img": "/assets/vacations/a93890ddd46416f85271621c.jpg"},
                {"name": "冲绳", "slug": "okinawa207", "count": 2190, "img": "/assets/vacations/128185c3e550ae98bf22ec7e.jpg"},
                {"name": "福冈", "slug": "fukuoka248", "count": 1460, "img": "/assets/vacations/cfd6e8226a278ea0e70cf27d.jpg"},
                {"name": "名古屋", "slug": "nagoya360", "count": 1240, "img": "/assets/vacations/c9a018caf59ab360f81b6a70.jpg"},
                {"name": "横滨", "slug": "yokohama252", "count": 980, "img": "/assets/guides/6f758da52be4a76a858dd781.jpg"},
                {"name": "神户", "slug": "kobe658", "count": 760, "img": "/assets/vacations/6172c8e8c76e839f8c231992.jpg"},
            ]
        else:
            country_name = "泰国"
            country_desc = "泰国拥有曼谷大皇宫、普吉岛碧海蓝天、清迈宁曼路文艺慢生活与苏梅岛奢华度假村，携程海外酒店直连全球优质房源，享安心入住保障。"
            hero_img = "/assets/vacations/c9a018caf59ab360f81b6a70.jpg"
            cities = [
                {"name": "普吉岛", "slug": "phuket725", "count": 9863, "img": "/assets/vacations/128185c3e550ae98bf22ec7e.jpg"},
                {"name": "曼谷", "slug": "bangkok359", "count": 6032, "img": "/assets/vacations/6172c8e8c76e839f8c231992.jpg"},
                {"name": "芭堤雅", "slug": "pattaya622", "count": 5120, "img": "/assets/vacations/cfd6e8226a278ea0e70cf27d.jpg"},
                {"name": "清迈", "slug": "chiangmai623", "count": 3129, "img": "/assets/vacations/46aa8c2790aa5801781d7fd5.jpg"},
                {"name": "苏梅岛", "slug": "kohsamui1210", "count": 2686, "img": "/assets/vacations/a93890ddd46416f85271621c.jpg"},
                {"name": "华欣", "slug": "huahin1185", "count": 1848, "img": "/assets/vacations/128185c3e550ae98bf22ec7e.jpg"},
                {"name": "甲米镇", "slug": "krabi1204", "count": 1214, "img": "/assets/vacations/cfd6e8226a278ea0e70cf27d.jpg"},
                {"name": "帕岸岛", "slug": "phangan1205", "count": 898, "img": "/assets/vacations/6172c8e8c76e839f8c231992.jpg"},
                {"name": "巴冲", "slug": "pakchong1206", "count": 890, "img": "/assets/guides/7423a63a4da727a711001f11.jpg"},
            ]
        return render_template(
            "hotels_intl_country.html",
            page_title=f"{country_name}酒店预订 - 携程海外酒店",
            session_state=get_session_state(connect),
            country_name=country_name,
            country_desc=country_desc,
            hero_img=hero_img,
            cities=cities,
        )

    @app.get("/hotels/international/<city_slug>")
    def v4_hotels_intl_city(city_slug: str):
        city_catalog = {
            "bali723": ("巴厘岛", "伍拉·赖国际机场", 13209, ["库塔海滩", "水明漾", "乌布中心", "努沙杜瓦"]),
            "dubai220": ("迪拜", "迪拜国际机场", 4180, ["哈利法塔商圈", "朱美拉棕榈岛", "迪拜码头"]),
            "lasvegas26282": ("拉斯维加斯", "哈里·里德国际机场", 1640, ["拉斯维加斯大道", "市中心老城"]),
            "phuket725": ("普吉岛", "普吉国际机场", 9863, ["芭东海滩", "卡伦海滩", "卡塔海滩", "普吉镇"]),
            "singapore73": ("新加坡", "樟宜国际机场", 1420, ["滨海湾", "乌节路", "圣淘沙岛", "克拉码头"]),
            "paris192": ("巴黎", "戴高乐国际机场", 4890, ["埃菲尔铁塔", "香榭丽舍大街", "卢浮宫", "歌剧院"]),
            "kualalumpur315": ("吉隆坡", "吉隆坡国际机场", 5210, ["双子塔商圈", "武吉免登", "茨厂街"]),
            "seoul274": ("首尔", "仁川国际机场", 3620, ["明洞商圈", "弘大", "江南区", "东大门"]),
            "chiangmai623": ("清迈", "清迈国际机场", 3129, ["宁曼路", "塔佩门古城", "长康路夜市"]),
            "boracay1391": ("长滩岛", "卡蒂克兰机场", 890, ["白沙滩S1", "白沙滩S2", "D'Mall商圈"]),
        }
        cname, airport, total, landmarks = city_catalog.get(
            city_slug.lower(), ("海外热门城市", "国际机场", 3200, ["市中心商圈", "热门海滩", "地标景区"])
        )
        conn = connect()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM hotels ORDER BY score DESC, id ASC LIMIT 8").fetchall()]
        finally:
            conn.close()
        intl_hotels = []
        en_prefixes = [
            f"Grand {city_slug.rstrip('0123456789').upper()} Resort & Spa",
            f"The Ritz-Carlton {city_slug.rstrip('0123456789').title()} Bay",
            f"InterContinental {city_slug.rstrip('0123456789').title()} Center",
            f"Pullman {city_slug.rstrip('0123456789').title()} Beach Hotel",
            f"Hyatt Regency {city_slug.rstrip('0123456789').title()} Downtown",
            f"Shangri-La {city_slug.rstrip('0123456789').title()} Suites",
        ]
        for idx, r in enumerate(rows[:6]):
            intl_hotels.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "intl_name": f"{en_prefixes[idx % len(en_prefixes)]} ({cname}精选度假酒店)",
                    "area": landmarks[idx % len(landmarks)],
                    "image": r["image"],
                    "score": r.get("score") or "4.7",
                    "reviews": 136 + idx * 84,
                    "price": max(420, int(r.get("price") or 680)),
                }
            )
        return render_template(
            "hotels_intl_city.html",
            city_slug=city_slug,
            city_name=cname,
            airport_name=airport,
            hotel_total=total,
            landmarks=landmarks,
            hotels=intl_hotels,
            q=(request.args.get("q") or "").strip(),
            kw=(request.args.get("kw") or "").strip(),
            star=(request.args.get("star") or "").strip(),
            price=(request.args.get("price") or "").strip(),
            sort=(request.args.get("sort") or "pop").strip(),
        )

    @app.get("/gifts/notice/<notice_id>")
    def v4_gifts_notice(notice_id: str):
        notices = {
            "281": {
                "title": "福袋产品政策调整",
                "date": "2026-04-09",
                "date_cn": "2026年4月9日",
                "lead": "基于新的福袋产品政策，我们将对福袋产品后返标准进行优化调整。自2026年4月10日起，新购福袋将执行以下后返规则：",
                "rules": [
                    "1、单季福袋任我行，每份5000元返30元，双季福袋任我行，每份5000元返50元；",
                    "2、单季福袋任我游，每份5000元返80元，双季福袋任我游，每份5000元返120元。",
                ],
                "tip": "2026年4月10日前购买的福袋，仍按原有后返标准执行，不受本次调整影响。",
            },
            "232": {
                "title": "携程礼品卡使用规则与安全提示公告",
                "date": "2026-03-18",
                "date_cn": "2026年3月18日",
                "lead": "为保障您的携程礼品卡账户资金安全与顺畅预订体验，现就礼品卡领用及消费抵扣规则说明如下：",
                "rules": [
                    "1、任我行礼品卡适用于酒店、机票、旅游度假、火车票及门票等携程全品类预付产品抵扣；",
                    "2、请勿通过非官方渠道购买或转卖卡密，绑卡后资金实时归属您的携程账户余额。",
                ],
                "tip": "如需大额企业采购与正规预付卡增值税发票，请前往「礼品卡 → 企业采购」联系专属顾问。",
            },
        }
        notice = notices.get(notice_id, notices["281"])
        return render_template(
            "gift_subchannel.html",
            sub_mode="notice",
            page_title=f"{notice['title']} - 携程礼品卡公告",
            session_state=get_session_state(connect),
            notice=notice,
            cards=[],
            fudai_cards=[],
        )

    @app.get("/servicechat")
    def v4_servicechat():
        conn = connect()
        try:
            orders = [dict(r) for r in conn.execute("SELECT * FROM orders WHERE deleted = 0 ORDER BY created_at DESC, id DESC LIMIT 6").fetchall()]
        finally:
            conn.close()
        return render_template("servicechat.html", orders=orders)

    @app.post("/api/v4/quick-action")
    def api_v4_quick_action():
        payload = request.get_json(silent=True) or {}
        return jsonify({"status": "ok", "message": f"已保存：{str(payload.get('label') or '操作')[:40]}"})
