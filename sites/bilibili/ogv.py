"""Presentation and browse facets for the six captured OGV catalogs."""
import re

LABELS = dict(movie="电影", tv="电视剧", documentary="纪录片", variety="综艺", anime="番剧", guochuang="国创")

# Editorial groupings for captures without genre or production-country fields.
GENRES = {
    "喜剧": "欢迎来龙餐馆|加菲猫|玩具总动员|让子弹飞|炊事班|家有儿女|老友记|猫和老鼠|伍六七|脱口秀|笑有新生|今晚不加班|不白吃",
    "动画": "海洋奇缘|玩具总动员|罗小黑|加菲猫|哪吒|企鹅公路|鬼灭|伍六七|灵笼|柯南|米奇|牧神记",
    "动作": "蜘蛛侠|老江湖|铁血战士|铠甲勇士|镇魂街|伍六七|鬼灭|咒术|怪兽8号|一人之下|摔跤",
    "科幻": "蜘蛛侠|挽救计划|深海异兽|永无止境|洛基|灵笼|时光代理人|怪兽8号|常见副作用",
    "悬疑": "痴迷|神探|推理|坚如磐石|谋杀|重案|非自然死亡|柯南|天网|案件聚焦|档案|侦探",
    "奇幻": "哪吒|魔法|女巫|罗小黑|^西游|权力的游戏|洛基|凡人|牧神记|镇魂街|咒术|史莱姆|独自升级|一人之下",
    "冒险": "海洋奇缘|勇敢传说|奥德赛|荒野|冰川|捕蟹|香格里拉|勇闯|JOJO|凡人修仙传",
    "历史": "四渡|诺曼底|三国演义|雍正|亮剑|王阳明|历史|战史|通史|那年那兔|国家宝藏|考古",
    "美食": "龙餐馆|美食|人生一串|吃饭|不白吃|厨神|你而来",
    "日常": "高木同学|猫和老鼠|米奇|肥志百科|雪王|家有儿女|风犬|孤独的美食家|你好生活|纪实72",
    "热血": "鬼灭|咒术|JOJO|独自升级|镇魂街|伍六七|一人之下|怪兽8号|铠甲勇士|功夫女足",
    "自然": "星球|红树林|大猫|荒野|海洋|冰川|捕食者|野境|进化",
    "人文": "文明|文物|文脉|考古|古城|纪实|通史|黄河|宝藏|苏东坡",
    "社会": "解放西|天网|救护|医生|案件|12315|白大褂",
    "音乐": "唱|我们的歌|打歌|音乐|舞台|声音|新世代",
    "真人秀": "极限挑战|奔跑|梦想改造家|你好生活|时差五小时|了不起的挑战|荒野求生|厨神",
    "访谈": "康熙来了|非正式会谈|脱口秀",
}
REGIONS = {
    "中国大陆": "龙餐馆|功夫女足|老江湖|哪吒|罗小黑|让子弹飞|四渡|坚如磐石|去你的岛|八仙|金昭玉醉|亮剑|炊事班|铠甲勇士|重案|三国演义|红楼梦|西游|水浒|雍正|解放西|通史|人生一串|天网|中国|王阳明|文物|极限挑战|奔跑|新世代|我们的歌|脱口秀|非正式会谈|国家宝藏|梦想改造家|王者？别闹",
    "美国": "海洋奇缘|玩具总动员|加菲猫|蜘蛛侠|挽救计划|勇敢传说|铁血战士|小飞象|闪电狗|洛基|老友记|风骚律师|权力的游戏|捕蟹|流言终结者|锻刀大赛|摔跤|米奇|猫和老鼠|常见副作用",
    "日本": "鬼灭|JOJO|柯南|咒术|高木同学|间谍过家家|怪兽8号|香格里拉|史莱姆|企鹅公路|勿言推理|鲁邦|航海王|SPEC|重启人生|非自然死亡|孤独的美食家|纪实72|福音战士|超级变变变|有点心机",
    "英国": "哈利·波特|神探夏洛克|蓝色星球|绿色星球|地平线系列|Top Gear",
    "中国台湾": "康熙来了",
}
# Prioritize each channel's featured collection, then retain catalog order.
FEATURES = {
    "movie": ("欢迎来龙餐馆", "盒中之海"),
    "tv": ("洛基 第一季", "权力的游戏 第一季"),
    "documentary": ("蓝色星球 第三季", "人生一串 第四季"),
    "variety": ("极限挑战 第1季", "说唱新世代"),
    "anime": ("香格里拉边境", "名侦探柯南"),
    "guochuang": ("牧神记", "灵笼:落子无悔"),
}


def present(item):
    title, sub = item["title"], item.get("subtitle", "")
    if re.match(r"尚未观看|看到第|<redacted>|https?://", sub):
        sub = ""
    metric = re.fullmatch(r"[\d.]+[万亿](次播放|追番)", title)
    if metric and sub and sub not in ("独家", "出品", "会员特价", "限时免费"):
        title, sub = sub, title
    return dict(item, title=title, subtitle=sub, metric=bool(metric))


def portal(vertical, raw, args):
    items = [present(x) for x in raw]
    works = [x for x in items if not x["metric"]]
    hero, preview = FEATURES[vertical]

    def pick(title):
        return next((x for x in works if x["title"] == title), None)

    lead, stage = pick(hero), pick(preview)
    if vertical == "anime":
        picks = [x for x in works if x["subtitle"]]
    elif vertical == "guochuang":
        picks = [x for x in works if re.match("凡人修仙传|肥志百科|雪王|那年那兔|伍六七|一人之下|罗小黑|镇魂街", x["title"])]
    else:
        picks = works[:8]
    picks = picks[:8]
    featured = [x for x in [lead, *works[8:15]] if x and x != stage]
    ranked = list({x["id"]: x for x in featured + picks + works + items}.values())
    if vertical == "anime":
        ranked = sorted(items, key=lambda x: x["metric"] or x["height"] <= x["width"])
    elif vertical == "guochuang":
        ranked = [x for x in items if x["metric"]] + works

    playlist = [x for x in [lead, *ranked] if x and not x["metric"] and x != stage]
    playlist = list({x["id"]: x for x in playlist}.values())[:6]
    groups = {}
    for name, rules in (("风格", GENRES), ("地区", REGIONS)):
        for label, pattern in rules.items():
            matches = [x for x in items if re.search(pattern, x["title"])]
            if vertical == "guochuang" and name == "地区":
                matches = works if label == "中国大陆" else []
            if matches and len(groups.get(name, {})) < 10:
                groups.setdefault(name, {})[label] = matches
    hot = {"热播榜": ranked[:100], "精选推荐": picks,
           "追番人数" if vertical in ("anime", "guochuang") else "播放数量": [x for x in items if x["metric"]]}
    scored = [x for x in items if x.get("extra", {}).get("score")]
    if scored:
        hot["最高评分"] = sorted(scored, key=lambda x: float(x["extra"]["score"]), reverse=True)
    else:
        hot["独家"] = [x for x in items if x["subtitle"] == "独家"]
    groups = {"热播": {k: v for k, v in hot.items() if v}, **groups}
    if vertical in ("anime", "guochuang"):
        groups.update(animation_filters(vertical, items))
    filters = {k: v for group in groups.values() for k, v in group.items()}
    active = args.get("filter", "")
    if active not in filters:
        active = ""
    results = filters.get(active, items)
    q = args.get("catalog_q", "").strip().casefold()
    if q:
        results = [x for x in results if q in (x["title"] + " " + x["subtitle"]).casefold()]
    # Keep inferred genres separate from captured subtitles.
    if vertical == "guochuang":
        for item in picks:
            tags = [k for k, v in groups.get("风格", {}).items() if item in v and k != "动画"]
            item["tags"] = " · ".join(tags[:2])
    browse_args = {k: args[k] for k in ("filter", "catalog_q", "page") if k in args}
    view = dict(
        channel=LABELS[vertical], channels=LABELS, playlist=playlist,
        preview=stage or lead, picks=picks, ranked=ranked[:7], groups=groups,
        active=active, results=results, browse_args=browse_args,
    )
    if vertical in ("anime", "guochuang"):
        view["collection"] = items
    return view


# Premiere years refer to the named season, not its latest episode.
def animation_filters(vertical, items):
    if vertical == "anime":
        years = {2025: "常见副作用|暗杀者面板", 2024: "怪兽8号|柱训练篇|我独自升级",
                 2023: "刀匠村篇|咒术回战 第二季|香格里拉", 2022: "间谍过家家",
                 2021: "游郭篇|无限列车篇|世界顶尖暗杀者|剧场版 咒术",
                 2020: "熊熊勇闯|^咒术回战$", 2019: "^鬼灭之刃$", 2018: "JOJO"}
        scores = {"名侦探柯南": 9.4}
    else:
        years = {2026: "镇魂街 第五季", 2024: "牧神记|伍六七之记忆碎片|那年那兔",
                 2023: "雪王来了|伍六七之暗影宿命", 2021: "伍六七之玄武国篇",
                 2020: "凡人修仙传|肥志百科", 2018: "^伍六七$", 2016: "^一人之下$", 2011: "罗小黑战记"}
        scores = {"牧神记": 9.6, "肥志百科": 9.7, "凡人修仙传": 9.7,
                  "我是不白吃": 9.3, "雪王来了！": 9.6}
    dated = {str(year): [x for x in items if re.search(pattern, x["title"])]
             for year, pattern in years.items()}
    rated = sorted((x for x in items if x["title"] in scores),
                   key=lambda x: scores[x["title"]], reverse=True)
    return {"首播时间": {k: v for k, v in dated.items() if v}, "评分": {"最高评分": rated}}
