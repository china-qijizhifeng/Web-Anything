from __future__ import annotations

import datetime
import json
import re
import sqlite3
from pathlib import Path

from flask import abort, jsonify, render_template, request, session
from markupsafe import Markup, escape

from tools.seed_wave2_content import HELP_FAQ_ROWS

BASE = Path(__file__).resolve().parent
NOTICES = json.loads(Path(__file__).with_name('help-notices.json').read_text())

SEARCH_CATEGORIES = [
    ('0', '查看全部'),
    ('国内机票', '国内机票'),
    ('国际及港澳台机票', '国际及港澳台机票'),
    ('酒店相关', '酒店相关'),
    ('火车票', '火车票'),
    ('旅游度假', '旅游度假'),
    ('会员服务', '会员服务'),
    ('支付帮助', '支付帮助'),
    ('门票相关', '门票相关'),
    ('团购相关', '团购相关'),
]

SERVICE_CATEGORIES = [
    {'id': 'service-faq-member', 'cls': 'ico1', 'menu_id': '1', 'category': '会员服务', 'label': '会员服务'},
    {'id': 'service-faq-hotel', 'cls': 'ico2', 'menu_id': '4', 'category': '酒店相关', 'label': '酒店相关'},
    {'id': 'service-faq-flight', 'cls': 'ico3', 'menu_id': '2', 'category': '机票相关', 'label': '机票相关'},
    {'id': 'service-faq-vacation', 'cls': 'ico4', 'menu_id': '6', 'category': '旅游度假', 'label': '旅游度假'},
    {'id': 'service-faq-tickets', 'cls': 'ico5', 'menu_id': '166', 'category': '门票相关', 'label': '门票相关'},
    {'id': 'service-faq-group', 'cls': 'ico6', 'menu_id': '127', 'category': '团购相关', 'label': '团购相关'},
    {'id': 'service-faq-train', 'cls': 'ico7', 'menu_id': '8', 'category': '火车票相关', 'label': '火车票相关'},
    {'id': 'service-faq-payment-help', 'cls': 'ico8', 'menu_id': '148', 'category': '支付帮助', 'label': '支付帮助'},
]

ONLINE_CHANNELS = [
    {
        'key': 'hotel',
        'cls': 'icon-hotel',
        'name': '酒店服务',
        'menu_id': '4',
        'category': '酒店相关',
        'hotline': '95010 / 400-830-6666（7×24小时）',
        'desc': '到店无房保障、免费取消核验、担保预授权解冻及酒店电子发票开具。',
        'order_url': '/orders?type=hotel',
        'order_label': '查看我的酒店订单',
        'book_url': '/hotels',
        'book_label': '前往预订酒店',
    },
    {
        'key': 'flight-dom',
        'cls': 'icon-flight',
        'name': '国内机票',
        'menu_id': '2',
        'category': '机票相关',
        'hotline': '95010 转 1（7×24小时）',
        'desc': '在线退票费试算、航班延误非自愿退改、乘机人姓名微调及电子行程单开具。',
        'order_url': '/orders?type=flight',
        'order_label': '查看我的机票订单',
        'book_url': '/flights',
        'book_label': '查询国内机票',
    },
    {
        'key': 'flight-intl',
        'cls': 'icon-flight-inter',
        'name': '国际/中国港澳台机票',
        'menu_id': '2',
        'category': '机票相关',
        'hotline': '95010 / +86-21-3406-4888',
        'desc': '国际行李额核查、护照姓名拼写规范、联程中转过境签咨询与退改协助。',
        'order_url': '/orders?type=flight',
        'order_label': '查看国际机票订单',
        'book_url': '/flights',
        'book_label': '查询国际航班',
    },
    {
        'key': 'group-travel',
        'cls': 'icon-grouptravel',
        'name': '团队旅游',
        'menu_id': '6',
        'category': '旅游度假',
        'hotline': '95010 转 3（07:00-23:00）',
        'desc': '出团通知书查询、导游集合信息、单房差拼房协调及团队行程取消扣损说明。',
        'order_url': '/orders',
        'order_label': '查看旅游订单',
        'book_url': '/vacations/results?category=group',
        'book_label': '浏览跟团游',
    },
    {
        'key': 'free-travel',
        'cls': 'icon-travel-taocan',
        'name': '自由行套餐',
        'menu_id': '6',
        'category': '旅游度假',
        'hotline': '95010 转 3（7×24小时）',
        'desc': '机+酒打包套餐变更、接送机预约确认、签证办理进度及文旅消费券使用规则。',
        'order_url': '/orders',
        'order_label': '查看自由行订单',
        'book_url': '/vacations/results?category=free',
        'book_label': '浏览自由行',
    },
    {
        'key': 'scenic',
        'cls': 'icon-scenic-piao',
        'name': '景点门票',
        'menu_id': '166',
        'category': '门票相关',
        'hotline': '95010（08:00-22:00）',
        'desc': '实名分时预约核验、电子二维码重发、未核销极速随时退及优待票政策说明。',
        'order_url': '/orders',
        'order_label': '查看门票订单',
        'book_url': '/attractions',
        'book_label': '前往门票频道',
    },
    {
        'key': 'cruise',
        'cls': 'icon-cruise',
        'name': '邮轮服务',
        'menu_id': '6',
        'category': '旅游度假',
        'hotline': '95010 转 3（09:00-21:00）',
        'desc': '登船码头集合指南、岸上观光线路预约、舱房升级及出境护照有效期提醒。',
        'order_url': '/orders',
        'order_label': '查看邮轮订单',
        'book_url': '/vacations/results?category=cruise',
        'book_label': '查看邮轮航线',
    },
    {
        'key': 'trains',
        'cls': 'icon-trains',
        'name': '火车票客服',
        'menu_id': '8',
        'category': '火车票相关',
        'hotline': '95010 转 2（06:00-23:30）',
        'desc': '12306出票核验、阶梯退票费率、在线改签变更到站与铁路电子发票领取。',
        'order_url': '/orders?type=train',
        'order_label': '查看火车票订单',
        'book_url': '/trains',
        'book_label': '查询高铁动车',
    },
    {
        'key': 'bus',
        'cls': 'icon-bus',
        'name': '汽车票客服',
        'menu_id': '8',
        'category': '火车票相关',
        'hotline': '95010（07:00-22:00）',
        'desc': '城际大巴发车站地址核对、电子扫码乘车与发车前在线退票退款说明。',
        'order_url': '/orders',
        'order_label': '查看全部订单',
        'book_url': '/buses',
        'book_label': '查询汽车票',
    },
    {
        'key': 'card',
        'cls': 'icon-card',
        'name': '礼品卡客服',
        'menu_id': '1',
        'category': '会员服务',
        'hotline': '95010 / 400-830-6666',
        'desc': '任我行/任我游礼品卡绑定激活、余额有效期延期、组合支付及企业采购开票。',
        'order_url': '/my/home#wallet',
        'order_label': '查看我的钱包',
        'book_url': '/gifts',
        'book_label': '前往礼品卡商城',
    },
    {
        'key': 'member',
        'cls': 'icon-sevice',
        'name': '会员中心',
        'menu_id': '1',
        'category': '会员服务',
        'hotline': '95010（贵宾专线7×24小时）',
        'desc': '找回密码与手机号换绑、会员等级分加速、积分兑换贵宾厅及返现提现指导。',
        'order_url': '/my/home',
        'order_label': '进入会员主页',
        'book_url': '/my/profile',
        'book_label': '管理个人资料',
    },
    {
        'key': 'corporate',
        'cls': 'icon-slzzpt',
        'name': '企业商旅 合作',
        'menu_id': '148',
        'category': '支付帮助',
        'hotline': '400-820-6666（工作日08:30-20:00）',
        'desc': '企业月结授信开通、差标审批对接、统一对公专票及商旅协议价申请。',
        'order_url': '/corporate',
        'order_label': '进入携程商旅',
        'book_url': '/flights',
        'book_label': '预订差旅机票',
    },
    {
        'key': 'finance',
        'cls': 'icon-financial',
        'name': '金融',
        'menu_id': '148',
        'category': '支付帮助',
        'hotline': '95010 转 6（08:00-22:00）',
        'desc': '支付限额提升、退款原路返回时效查询、信用卡担保解冻与分期账单服务。',
        'order_url': '/finance',
        'order_label': '进入携程金融',
        'book_url': '/my/home#wallet',
        'book_label': '查看钱包明细',
    },
]

# 4 complete illustrated beginner tutorials mapped across all supported leId values
TUTORIAL_GUIDES = {
    'hotel': {
        'slug': 'hotel',
        'le_id': '7',
        'category': '酒店预订教程',
        'title': '预订酒店完整指南（查找、筛选、下单与取消）',
        'subtitle': '4步轻松搞定国内及海外心仪酒店，支持免费取消与会员立减',
        'cta_url': '/hotels',
        'cta_label': '立即体验酒店预订',
        'steps': [
            {
                'num': '第 1 步',
                'title': '输入目的地、入住离店日期与人数',
                'desc': '进入携程「酒店」频道，选择目的地城市（如上海、北京、三亚、杭州、成都、广州），在双月日历中选定入住与离店日期，并确认房间数及成人/儿童数量后点击「搜索」。',
                'tip': '若想入住指定景区或地铁站周边，可在「关键词」栏直接输入「外滩」「西湖」「国贸」等商圈地标。',
                'image': '/assets/hotels/08624dbe1f5648b693bcc002.jpg',
            },
            {
                'num': '第 2 步',
                'title': '善用星级、价格、免费取消与含早筛选',
                'desc': '在酒店列表页顶部和左侧，支持一键筛选「五星/豪华」「四星/高档」「免费取消」「含早餐」「高评分4.5+」以及自定义价格区间，并可按「好评优先」或「低价优先」排序。',
                'tip': '行程未完全敲定时，优先勾选「免费取消」房型，入住当日指定时间前退订零手续费。',
                'image': '/assets/hotels/0df31a0ac88928fbae091032.jpg',
            },
            {
                'num': '第 3 步',
                'title': '查看实拍图、真实点评与房型政策',
                'desc': '点击进入酒店详情页，浏览外观/大堂/客房实拍图，阅读「住客点评」筛选有图真实评价，核对床型、面积、窗户情况及「在线付/到店付」取消条款后点击「预订」。',
                'tip': '黄金及以上会员可享部分酒店免费延迟退房或会员专享折扣，登录账号自动生效。',
                'image': '/assets/hotels/7ebdb53629de60a4e5538c99.jpg',
            },
            {
                'num': '第 4 步',
                'title': '填写入住人信息并完成订单确认',
                'desc': '核对入住日期与房费明细，填写入住人真实姓名、联系电话及预计到店时间，如有需要可备注「尽量无烟房」「尽量高层」并勾选可用消费券，支付后即时收到确认短信。',
                'tip': '下单后可随时前往「我的订单 → 酒店订单」查看酒店地址、申请电子发票或一键取消。',
                'image': '/assets/hotels/4a1eebc68138a71b0c1c63a0.jpg',
            },
        ],
    },
    'flight': {
        'slug': 'flight',
        'le_id': '9',
        'category': '机票预订教程',
        'title': '订机票完整指南（查航班、选舱位、值机与行程单）',
        'subtitle': '从比价选航班到电子客票值机、开具报销行程单，一站掌握',
        'cta_url': '/flights',
        'cta_label': '立即查询特价机票',
        'steps': [
            {
                'num': '第 1 步',
                'title': '选择单程/往返与出发到达城市',
                'desc': '进入携程「机票」频道，选择单程或往返行程，输入出发城市与到达城市（如上海→北京），选择出发日期；也可点击「特价机票」发现近月高性价比直飞航线。',
                'tip': '若城市拥有多个机场（如上海虹桥/浦东、北京首都/大兴），可在「机场攻略」提前了解地铁及交通耗时。',
                'image': '/assets/guides/cd1373ec159c294d3bcdd35f.jpg',
            },
            {
                'num': '第 2 步',
                'title': '对比直飞航班、航司时刻与退改签规则',
                'desc': '在航班结果页可按「只看直飞」「起飞时段」「航空公司」筛选，并按「低价优先」「起飞最早」「耗时最短」排序。展开航班即可对比经济舱/公务舱价格、免费托运行李额及退改费用。',
                'tip': '注意区分「含托运行李额」与「仅手提行李」特价舱，如携带大件行李建议直接选含20kg托运额的舱位更划算。',
                'image': '/assets/guides/0f92c96cfe407b96166fc6db.jpg',
            },
            {
                'num': '第 3 步',
                'title': '准确填写乘机人证件信息与联系方式',
                'desc': '在乘机人信息页勾选已保存的「常用旅客」或手动录入姓名与居民身份证号（国际航班录入护照号及英文姓/名），务必反复核对姓名无误后再提交支付。',
                'tip': '国内电子客票出票成功后无需取纸质机票，乘机当日提前90-120分钟凭购票证件原件至机场办理值机安检即可。',
                'image': '/assets/guides/21f0b3cefda946afba113e08.jpg',
            },
            {
                'num': '第 4 步',
                'title': '在线管理值机、退改签与电子行程单报销',
                'desc': '出票后前往「我的订单 → 机票订单」，可随时查看航班动态、办理在线退票或改签；行程结束后支持免费一键开具航空运输电子客票行程单用于企业财务报销。',
                'tip': '如遇航司原因导致航班取消或大幅延误，可在线提交「航变非自愿退票/改签」，享受免手续费保障。',
                'image': '/assets/guides/4327443f99634602449e23e6.jpg',
            },
        ],
    },
    'train': {
        'slug': 'train',
        'le_id': '17',
        'category': '火车票预订教程',
        'title': '买火车票完整指南（查余票、选席别、刷证进站）',
        'subtitle': '高铁动车极速查票与在线选座，电子客票刷身份证轻松出行',
        'cta_url': '/trains',
        'cta_label': '立即查询高铁火车票',
        'steps': [
            {
                'num': '第 1 步',
                'title': '选择单程/往返/中转与出发日期',
                'desc': '进入「火车票」频道，输入出发城市与到达城市，通过日历选择15天预售期内的出发日期，若希望优先乘坐高速列车，可勾选「只搜高铁动车」。',
                'tip': '支持「单程」「往返」「中转」三种模式，热门线路无直达余票时，系统还会智能推荐高成功率中转换乘方案。',
                'image': '/assets/guides/4c1775299fec024d74b6de60.jpg',
            },
            {
                'num': '第 2 步',
                'title': '筛选车型时段与坐席余票',
                'desc': '在车次列表页可按车次类型（G/D/C高铁动车、Z/T/K普速）、发车时段及出发/到达车站筛选，一目了然对比商务座、一等座、二等座与卧铺票价及余票数量。',
                'tip': '点击车次详情可查看沿途经停站与停靠时长，方便提前安排接站时间。',
                'image': '/assets/guides/999261a7be13c150eef13e53.jpg',
            },
            {
                'num': '第 3 步',
                'title': '添加乘车人并选择靠窗/过道座位偏好',
                'desc': '选择成人票或儿童/学生票，录入已通过12306实名核验的乘车人身份证信息；高铁动车在余票充足时支持勾选 A/F 靠窗或 C/D 过道座位偏好，支付后迅速出票。',
                'tip': '儿童年满6周岁且未满14周岁需购买儿童优惠票，未满6周岁且不单独占座可免费申明随行。',
                'image': '/assets/guides/c1669d20ff244016a0a47ae5.jpg',
            },
            {
                'num': '第 4 步',
                'title': '刷身份证直接进站与在线退改、领发票',
                'desc': '全国铁路全面推行电子客票，进出站及检票直接刷购票二代身份证原件即可，无需排队取纸质票。若行程有变，在发车前可在「我的订单」自助退票或免费改签1次。',
                'tip': '乘车后180天内可在线开具铁路全面数字化电子发票，报销高效环保。',
                'image': '/assets/guides/dd368fb7c160d4385c2d38e3.jpg',
            },
        ],
    },
    'order': {
        'slug': 'order',
        'le_id': '4',
        'category': '订单与售后教程',
        'title': '查订单与退改完整指南（订单跟踪、极速退改与发票）',
        'subtitle': '会员账号登录、全部订单分类管理、自助退改与7×24客服保障',
        'cta_url': '/orders',
        'cta_label': '前往我的订单中心',
        'steps': [
            {
                'num': '第 1 步',
                'title': '快速登录会员并进入「我的订单」',
                'desc': '点击页面顶部「登录」进入会员账号，随后点击顶部「我的订单」下拉菜单，可按「全部订单」「机票订单」「酒店订单」「火车票订单」「旅游订单」分类一键直达。',
                'tip': '支持按「全部」「待出行」「待支付」「已取消/退款」状态标签快速定位目标行程。',
                'image': '/assets/guides/87ed823e04f243a45fc5f60a.jpg',
            },
            {
                'num': '第 2 步',
                'title': '查看订单详情、出票凭证与实时状态',
                'desc': '点击任意订单即可查看完整行程单号、入住/出发时间、费用明细、确认码及退改政策。酒店确认单、景区入园二维码与高铁车厢座位号均可在此随时调取。',
                'tip': '如遇忘记密码无法登录，使用注册手机号动态验证码即可免密快速登录查单。',
                'image': '/assets/community/63dce311901b47378c7b85a8.jpg',
            },
            {
                'num': '第 3 步',
                'title': '在线自助申请退票、取消或改签',
                'desc': '在订单详情页点击「取消订单 / 申请退款 / 改签」，系统会自动校验当前是否处于免费取消期或试算对应手续费，确认提交后款项原路退回至原支付渠道。',
                'tip': '携程钱包与礼品卡退款实时到账；微信/支付宝通常1-3个工作日到账，信用卡3-10个工作日。',
                'image': '/assets/guides/57ff216cc6f4cdf6490c0fb4.jpg',
            },
            {
                'num': '第 4 步',
                'title': '一键开具报销凭证与联系24小时客服',
                'desc': '行程完成后可在订单详情页直接申领电子发票或航空/铁路电子行程单。如遇紧急航变、酒店到店问题或特殊协商，可随时在「客服中心」提交在线咨询或致电 95010 / 400-830-6666。',
                'tip': '提前在「我的主页 → 常用信息」保存常用旅客与开票抬头，后续预订与报销都能省去重复输入。',
                'image': '/assets/guides/77b725ca05a931623c2cae9e.jpg',
            },
        ],
    },
}

LEID_TO_TUTORIAL_KEY = {
    '1': 'order',
    '2': 'order',
    '3': 'order',
    '4': 'order',
    '7': 'hotel',
    '8': 'hotel',
    '9': 'flight',
    '10': 'flight',
    '17': 'train',
    'hotel': 'hotel',
    'flight': 'flight',
    'train': 'train',
    'order': 'order',
}

TUTORIAL_IDS = set(LEID_TO_TUTORIAL_KEY.keys())

# In-memory fallback vote delta when SQLite table hasn't been seeded yet
_MEMORY_VOTES: dict[int, list[int]] = {}


def _get_connection(connect):
    if connect is not None:
        return connect()
    db_path = BASE / 'instance.db'
    if db_path.exists():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn
    return None


def _load_all_faqs(connect) -> list[dict]:
    conn = _get_connection(connect)
    if conn is not None:
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='help_faqs'"
            ).fetchone()
            if exists:
                rows = [dict(r) for r in conn.execute('SELECT * FROM help_faqs ORDER BY id ASC').fetchall()]
                if rows:
                    return rows
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    # Safe in-memory fallback with live vote adjustments
    out = []
    for row in HELP_FAQ_ROWS:
        item = dict(row)
        yes_delta, no_delta = _MEMORY_VOTES.get(item['id'], [0, 0])
        item['helpful_yes'] = item.get('helpful_yes', 100) + yes_delta
        item['helpful_no'] = item.get('helpful_no', 5) + no_delta
        out.append(item)
    return out


def _category_matches(faq: dict, cat_filter: str) -> bool:
    if not cat_filter or cat_filter in ('0', '全部', '查看全部'):
        return True
    cf = cat_filter.strip()
    faq_cat = faq['category']
    if cf == faq_cat:
        return True
    if cf in ('国内机票', '机票'):
        return faq_cat == '机票相关' and '国际' not in faq['sub_topic']
    if cf == '国际及港澳台机票':
        return faq_cat == '机票相关' and (
            '国际' in faq['title'] or '国际' in faq['sub_topic'] or '护照' in faq['answer'] or '港澳台' in faq['answer']
        )
    if cf in ('酒店', '国内酒店', '海外酒店', '神秘酒店', '酒店相关'):
        return faq_cat == '酒店相关'
    if cf in ('火车票', '高铁', '汽车票', '火车票相关'):
        return faq_cat == '火车票相关'
    if cf in ('旅游度假', '邮轮', '机+酒'):
        return faq_cat == '旅游度假'
    if cf in ('门票', '门票相关'):
        return faq_cat == '门票相关'
    if cf in ('团购', '团购特卖', '团购相关'):
        return faq_cat == '团购相关'
    if cf in ('会员服务', '积分兑换', '安全中心', '外币兑换', 'app常见问题'):
        return faq_cat == '会员服务'
    if cf in ('支付帮助', '企业商旅'):
        return faq_cat == '支付帮助'
    return cf in faq_cat or cf in faq['sub_topic']


def _search_faqs(faqs: list[dict], keyword: str = '', category: str = '0', menu_id: str = '', tab: str = '', topic: str = '') -> list[dict]:
    results = []
    kw = (keyword or '').strip()
    topic_s = (topic or '').strip()
    menu_s = (menu_id or '').strip()
    tab_s = (tab or '').strip()

    # Map left-nav menu_id aliases to our 8 core categories
    menu_map = {
        '1': '1', '10': '1', '9': '1', '164': '1', '206': '1', '208': '1',
        '4': '4', '5': '4', '128': '4',
        '2': '2', '3': '2',
        '6': '6', '7': '6', '167': '6', '11': '6', '168': '6', '169': '6',
        '8': '8', '158': '8',
        '166': '166',
        '127': '127',
        '148': '148', '115': '148',
    }
    norm_menu = menu_map.get(menu_s, menu_s)

    tab_map = {
        'li_1': 'hot',
        'li_2': 'hotel',
        'li_3': 'flight',
        'li_4': 'vacation',
        'li_5': 'train',
        'li_9': 'tickets',
    }
    norm_tab = tab_map.get(tab_s, tab_s)

    # Synonym expansion for natural Chinese help search
    synonym_groups = [
        ('退票', '退订', '退款', '取消'),
        ('改签', '更改', '改期', '签转'),
        ('报销', '发票', '行程单', '报销凭证'),
        ('忘记密码', '密码', '登录'),
        ('担保', '预授权', '信用卡'),
        ('消费券', '优惠券', '返现', '立减'),
        ('送票', '配送', '快递', '邮寄'),
        ('酒店取消', '免费取消', '取消订单'),
    ]

    for faq in faqs:
        if not _category_matches(faq, category):
            continue
        if norm_menu and faq['menu_id'] != norm_menu:
            continue
        if norm_tab:
            if norm_tab == 'hot':
                if not faq['is_hot']:
                    continue
            elif faq['tab_group'] != norm_tab:
                continue

        score = 0
        if topic_s:
            hay_topic = f"{faq['sub_topic']} {faq['title']} {faq['keywords']} {faq['summary']}"
            if topic_s in faq['sub_topic']:
                score += 30
            elif topic_s in hay_topic:
                score += 15
            else:
                # Still include category items with lower rank so clicking any subtopic never yields an empty list
                score += 1

        if kw:
            kw_l = kw.lower()
            title_l = faq['title'].lower()
            keywords_l = faq['keywords'].lower()
            summary_l = faq['summary'].lower()
            answer_l = faq['answer'].lower()
            cat_l = (faq['category'] + ' ' + faq['sub_topic']).lower()

            if kw_l in title_l:
                score += 100
            if kw_l in keywords_l:
                score += 70
            if kw_l in summary_l:
                score += 45
            if kw_l in answer_l:
                score += 30
            if kw_l in cat_l:
                score += 25

            if score == 0:
                tokens = [t for t in re.split(r'[\s,，、/]+', kw_l) if t]
                if len(tokens) > 1:
                    matched_tokens = sum(
                        1 for t in tokens
                        if t in title_l or t in keywords_l or t in summary_l or t in answer_l or t in cat_l
                    )
                    if matched_tokens:
                        score += matched_tokens * 20
                if score == 0:
                    # Check 2-char Chinese bigrams or synonym expansion for phrases like "酒店取消"
                    expanded = set()
                    for grp in synonym_groups:
                        if any(term in kw_l for term in grp):
                            expanded.update(grp)
                    if expanded:
                        for term in expanded:
                            if term in title_l or term in keywords_l:
                                score += 18
                            elif term in summary_l or term in answer_l:
                                score += 8
                    # Require all 2-char chunks if compound phrase like 酒店取消
                    if len(kw_l) >= 4 and not re.search(r'[a-z0-9<>]', kw_l):
                        left, right = kw_l[:2], kw_l[-2:]
                        full = f'{title_l} {keywords_l} {summary_l} {answer_l} {cat_l}'
                        if left in full and right in full:
                            score += 55
            if score == 0:
                continue
        else:
            score += (20 if faq['is_hot'] else 5)

        results.append((score, faq['id'], faq))

    results.sort(key=lambda x: (-x[0], x[1]))
    return [item[2] for item in results]


def _highlight_text(text: str, keyword: str) -> Markup:
    """Safely escape text and wrap matching keyword fragments with <mark class="help-hl">."""
    escaped = str(escape(text))
    kw = (keyword or '').strip()
    if not kw:
        return Markup(escaped)
    escaped_kw = str(escape(kw))
    pattern = re.compile(re.escape(escaped_kw), re.IGNORECASE)
    highlighted = pattern.sub(lambda m: f'<mark class="help-hl">{m.group(0)}</mark>', escaped)
    if highlighted == escaped and len(kw) >= 4 and not re.search(r'[<>&"\']', kw):
        # Highlight two halves for compound queries like "酒店取消"
        parts = [str(escape(kw[:2])), str(escape(kw[-2:]))]
        for part in parts:
            if part and part in highlighted:
                highlighted = re.sub(
                    re.escape(part),
                    lambda m: f'<mark class="help-hl">{m.group(0)}</mark>',
                    highlighted,
                    count=2,
                )
    return Markup(highlighted)


def _quick_actions_for_faq(faq: dict) -> list[dict]:
    cat = faq['category']
    if cat == '酒店相关':
        return [
            {'label': '查询国内/海外酒店', 'href': '/hotels'},
            {'label': '管理酒店订单', 'href': '/orders?type=hotel'},
            {'label': '查看酒店新手教程', 'href': '/help/tutorial?leId=7'},
        ]
    if cat == '机票相关':
        return [
            {'label': '查询特价机票', 'href': '/flights'},
            {'label': '机票退改与行程单', 'href': '/orders?type=flight'},
            {'label': '查看机场攻略', 'href': '/flights/airports'},
        ]
    if cat == '火车票相关':
        return [
            {'label': '预订高铁动车', 'href': '/trains'},
            {'label': '火车票退票与改签', 'href': '/orders?type=train'},
            {'label': '火车票新手教程', 'href': '/help/tutorial?leId=17'},
        ]
    if cat == '旅游度假':
        return [
            {'label': '浏览旅游度假线路', 'href': '/vacations'},
            {'label': '查看我的订单', 'href': '/orders'},
            {'label': 'AI行程规划助手', 'href': '/ai-planner'},
        ]
    if cat == '门票相关':
        return [
            {'label': '浏览景点门票', 'href': '/attractions'},
            {'label': '上海景点攻略', 'href': '/guides/shanghai'},
            {'label': '查看我的订单', 'href': '/orders'},
        ]
    if cat == '会员服务':
        return [
            {'label': '进入我的主页', 'href': '/my/home'},
            {'label': '管理个人资料', 'href': '/my/profile'},
            {'label': '前往会员登录', 'href': '/signin'},
        ]
    if cat == '支付帮助':
        return [
            {'label': '查看我的钱包', 'href': '/my/home#wallet'},
            {'label': '携程金融服务', 'href': '/finance'},
            {'label': '携程礼品卡', 'href': '/gifts'},
        ]
    return [
        {'label': '前往我的订单', 'href': '/orders'},
        {'label': '联系在线客服', 'href': '/customer-service'},
    ]


def install(app, connect=None):
    @app.get('/customer-service')
    def customer_service():
        faqs = _load_all_faqs(connect)
        hot_faqs = [f for f in faqs if f['id'] <= 8]
        if len(hot_faqs) < 8:
            hot_faqs = faqs[:8]
        faqs_by_menu: dict[str, list[dict]] = {}
        for cat in SERVICE_CATEGORIES:
            faqs_by_menu[cat['menu_id']] = [f for f in faqs if f['menu_id'] == cat['menu_id']][:6]
        tickets = session.get('cs_tickets', [])
        return render_template(
            'capture-service-home.html',
            hot_faqs_left=hot_faqs[:4],
            hot_faqs_right=hot_faqs[4:8],
            online_channels=ONLINE_CHANNELS,
            service_categories=SERVICE_CATEGORIES,
            faqs_by_menu=faqs_by_menu,
            recent_tickets=tickets[:5],
        )

    @app.get('/help')
    def help_home():
        faqs = _load_all_faqs(connect)
        tab_faqs = {
            'li_1': [f for f in faqs if f['is_hot']][:8],
            'li_2': [f for f in faqs if f['tab_group'] == 'hotel'][:8],
            'li_3': [f for f in faqs if f['tab_group'] == 'flight'][:8],
            'li_4': [f for f in faqs if f['tab_group'] == 'vacation'][:8],
            'li_5': [f for f in faqs if f['tab_group'] == 'train'][:8],
            'li_9': [f for f in faqs if f['tab_group'] == 'tickets'][:8],
        }
        return render_template(
            'help-home.html',
            hot_faqs=tab_faqs['li_1'],
            tab_faqs=tab_faqs,
        )

    @app.get('/help/new-user')
    def help_new_user():
        return render_template('help-new-user.html', help_state='help-new-user')

    @app.get('/newUser')
    def help_new_user_source_path():
        return render_template('help-new-user.html', help_state='help-new-user')

    @app.get('/help/tutorial')
    def help_tutorial():
        raw_id = (request.args.get('leId') or '').strip()
        if raw_id and raw_id not in TUTORIAL_IDS:
            abort(404)
        key = LEID_TO_TUTORIAL_KEY.get(raw_id or '7', 'hotel')
        tutorial = TUTORIAL_GUIDES[key]
        all_tutorials = [
            TUTORIAL_GUIDES['hotel'],
            TUTORIAL_GUIDES['flight'],
            TUTORIAL_GUIDES['train'],
            TUTORIAL_GUIDES['order'],
        ]
        return render_template(
            'help-tutorial.html',
            help_state='help-tutorial',
            tutorial=tutorial,
            all_tutorials=all_tutorials,
            page_title=f"{tutorial['title']} - 携程帮助中心",
        )

    @app.get('/help/notices')
    def help_notices():
        return render_template('help-notices.html', help_state='help-notices', notices=NOTICES)

    @app.get('/notice')
    def help_notices_source_path():
        return render_template('help-notices.html', help_state='help-notices', notices=NOTICES)

    @app.get('/help/notices/<notice_id>')
    def help_notice(notice_id):
        notice = next((item for item in NOTICES if item['id'] == notice_id), None)
        if notice is None:
            abort(404)
        return render_template('help-notice.html', help_state='help-notice', notice=notice)

    @app.get('/notice/<notice_id>')
    def help_notice_source_path(notice_id):
        notice = next((item for item in NOTICES if item['id'] == notice_id), None)
        if notice is None:
            abort(404)
        return render_template('help-notice.html', help_state='help-notice', notice=notice)

    @app.get('/help/search')
    def help_search():
        keyword = (request.args.get('key') or request.args.get('keyword') or '').strip()[:200]
        category = (request.args.get('category') or request.args.get('dir') or '0').strip()[:60]
        faqs = _load_all_faqs(connect)
        matched = _search_faqs(faqs, keyword=keyword, category=category)
        items = [
            {
                'id': item['id'],
                'category': item['category'],
                'sub_topic': item['sub_topic'],
                'title_html': _highlight_text(item['title'], keyword),
                'summary_html': _highlight_text(item['summary'], keyword),
                'answer_preview_html': _highlight_text(item['answer'].replace('\n', ' ')[:150], keyword),
                'helpful_yes': item['helpful_yes'],
                'updated_at': item.get('updated_at', '2026-10-20'),
            }
            for item in matched
        ]
        return render_template(
            'capture-help-search.html',
            keyword=keyword,
            selected_category=category,
            categories=SEARCH_CATEGORIES,
            results=items,
            result_count=len(items),
        )

    @app.get('/help/question/<int:faq_id>')
    @app.get('/help/faq/<int:faq_id>')
    def help_question_detail(faq_id: int):
        faqs = _load_all_faqs(connect)
        faq = next((item for item in faqs if item['id'] == faq_id), None)
        if faq is None:
            abort(404)
        related = [item for item in faqs if item['category'] == faq['category'] and item['id'] != faq_id][:6]
        if len(related) < 5:
            extras = [item for item in faqs if item['id'] != faq_id and item not in related and item['is_hot']]
            related.extend(extras[: 6 - len(related)])
        paragraphs = [line.strip() for line in faq['answer'].split('\n') if line.strip()]
        voted = session.get('faq_votes', {}).get(str(faq_id))
        return render_template(
            'help_question_detail.html',
            help_state='help-question-detail',
            faq=faq,
            paragraphs=paragraphs,
            related_faqs=related,
            quick_actions=_quick_actions_for_faq(faq),
            voted=voted,
            page_title=f"{faq['title']} - 携程帮助中心",
        )

    @app.get('/help/guide')
    def help_guide():
        faqs = _load_all_faqs(connect)
        return render_template('capture-help-guide.html', hot_faqs=faqs[:8])

    @app.get('/api/help/faqs')
    def api_help_faqs():
        keyword = (request.args.get('key') or request.args.get('keyword') or '').strip()[:200]
        category = (request.args.get('category') or request.args.get('dir') or '0').strip()[:60]
        menu_id = (request.args.get('menu_id') or request.args.get('menuId') or '').strip()[:16]
        tab = (request.args.get('tab') or '').strip()[:24]
        topic = (request.args.get('topic') or '').strip()[:60]
        limit_raw = request.args.get('limit', '20')
        limit = int(limit_raw) if limit_raw.isdigit() else 20
        limit = max(1, min(60, limit))
        faqs = _load_all_faqs(connect)
        matched = _search_faqs(faqs, keyword=keyword, category=category, menu_id=menu_id, tab=tab, topic=topic)[:limit]
        return jsonify({
            'count': len(matched),
            'keyword': keyword,
            'category': category,
            'faqs': [
                {
                    'id': f['id'],
                    'category': f['category'],
                    'menu_id': f['menu_id'],
                    'sub_topic': f['sub_topic'],
                    'title': f['title'],
                    'summary': f['summary'],
                    'helpful_yes': f['helpful_yes'],
                    'url': f"/help/question/{f['id']}",
                }
                for f in matched
            ],
        })

    @app.post('/api/help/feedback')
    def api_help_feedback():
        payload = request.get_json(silent=True) or {}
        faq_id = payload.get('faq_id')
        helpful = bool(payload.get('helpful', True))
        try:
            faq_id_int = int(faq_id)
        except (TypeError, ValueError):
            return jsonify({'status': 'invalid_faq_id'}), 400

        faqs = _load_all_faqs(connect)
        target = next((item for item in faqs if item['id'] == faq_id_int), None)
        if target is None:
            return jsonify({'status': 'not_found'}), 404

        votes = dict(session.get('faq_votes') or {})
        prev = votes.get(str(faq_id_int))
        if prev is not None:
            return jsonify({
                'status': 'already_voted',
                'helpful_yes': target['helpful_yes'],
                'helpful_no': target['helpful_no'],
            })

        col = 'helpful_yes' if helpful else 'helpful_no'
        updated = False
        conn = _get_connection(connect)
        if conn is not None:
            try:
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='help_faqs'"
                ).fetchone()
                if exists:
                    conn.execute(f'UPDATE help_faqs SET {col} = {col} + 1 WHERE id = ?', (faq_id_int,))
                    conn.commit()
                    row = conn.execute('SELECT helpful_yes, helpful_no FROM help_faqs WHERE id = ?', (faq_id_int,)).fetchone()
                    if row:
                        target['helpful_yes'] = row['helpful_yes']
                        target['helpful_no'] = row['helpful_no']
                        updated = True
            except sqlite3.Error:
                pass
            finally:
                conn.close()

        if not updated:
            delta = _MEMORY_VOTES.setdefault(faq_id_int, [0, 0])
            delta[0 if helpful else 1] += 1
            target['helpful_yes'] += (1 if helpful else 0)
            target['helpful_no'] += (0 if helpful else 1)

        votes[str(faq_id_int)] = 'yes' if helpful else 'no'
        session['faq_votes'] = votes
        return jsonify({
            'status': 'ok',
            'helpful': helpful,
            'helpful_yes': target['helpful_yes'],
            'helpful_no': target['helpful_no'],
        })

    @app.route('/api/customer-service/consult', methods=['GET', 'POST'])
    def api_customer_service_consult():
        tickets = list(session.get('cs_tickets') or [])
        if request.method == 'GET':
            return jsonify({'tickets': tickets})
        payload = request.get_json(silent=True) or {}
        channel = str(payload.get('channel') or '综合客服').strip()[:40]
        order_no = str(payload.get('order_no') or '').strip()[:40]
        contact = str(payload.get('contact') or '').strip()[:40]
        content = str(payload.get('content') or payload.get('question') or payload.get('detail') or '').strip()[:500]
        if not content:
            return jsonify({'status': 'error', 'message': '请填写您要咨询的具体问题'}), 400
        ticket_id = f"CS20261104{len(tickets) + 1:03d}"
        ticket = {
            'id': ticket_id,
            'channel': channel,
            'order_no': order_no or '未填写订单号',
            'contact': contact or '站内消息回复',
            'content': content,
            'status': '已受理 · 专席客服跟进中',
            'created_at': datetime.datetime(2026, 11, 4, 9, 15 + len(tickets) % 40).strftime('%Y-%m-%d %H:%M'),
        }
        tickets.insert(0, ticket)
        session['cs_tickets'] = tickets[:10]
        return jsonify({'status': 'ok', 'ticket': ticket})

    @app.get('/api/customer-service/menu')
    def customer_service_menu():
        return render_template('customer-service-menu.html')
