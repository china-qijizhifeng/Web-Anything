from __future__ import annotations

import datetime
import hashlib
import json
import re
from urllib.parse import urlencode

from flask import abort, jsonify, redirect, render_template, request
from mobile_account import ensure_history, install_account
from rail_catalog import entries as rail_entries

TODAY = datetime.date(2026, 11, 4)
NOW_STR = '2026-11-04 09:00'

SUPPORTED_HOTEL_CITIES = ('上海', '北京', '三亚', '杭州', '成都', '广州')
WEEKDAY_CN = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')

MOBILE_KIND_LABELS = {
    'hotel': '酒店',
    'flight': '机票',
    'train': '火车票',
    'vacation': '旅游度假',
    'gift': '礼品卡',
    'ticket': '门票·玩乐',
    'car': '用车·租车',
    'bus': '汽车票',
    'ferry': '船票·游船',
}

AIRPORT_MAP = {
    '上海': '上海虹桥T2',
    '北京': '北京首都T3',
    '广州': '广州白云T2',
    '深圳': '深圳宝安T3',
    '成都': '成都双流T2',
    '三亚': '三亚凤凰T1',
    '杭州': '杭州萧山T4',
    '南京': '南京禄口T2',
    '郑州': '郑州新郑T2',
    '大连': '大连周水子',
    '长春': '长春龙嘉T2',
    '贵阳': '贵阳龙洞堡T3',
    '西安': '西安咸阳T3',
    '厦门': '厦门高崎T3',
    '昆明': '昆明长水',
    '重庆': '重庆江北T3',
    '青岛': '青岛胶东',
    '武汉': '武汉天河T3',
}

TRAINS_CACHE = rail_entries()


def _safe_json(raw: str | None, fallback):
    try:
        return json.loads(raw) if raw else fallback
    except (TypeError, ValueError):
        return fallback


def _verify_code(order_id: str) -> str:
    digest = hashlib.sha256(order_id.encode('utf-8')).hexdigest().upper()
    digits = ''.join(ch for ch in digest if ch.isdigit())
    padded = (digits + '826419')[:8]
    return f'{padded[:4]} {padded[4:8]}'


def _ensure_mobile_state(conn) -> dict:
    row = conn.execute('SELECT id, daily_signed_in, checkin_orders_json FROM mobile_state WHERE id = 1').fetchone()
    if not row:
        conn.execute("INSERT OR IGNORE INTO mobile_state (id, daily_signed_in, checkin_orders_json) VALUES (1, 0, '{}')")
        conn.commit()
        return {'daily_signed_in': 0, 'checkin_orders': {}}
    return {
        'daily_signed_in': int(row['daily_signed_in'] or 0),
        'checkin_orders': _safe_json(row['checkin_orders_json'], {}),
    }


def _get_sync_snapshot(conn) -> dict:
    profile_row = conn.execute('SELECT * FROM user_profile WHERE id = 1').fetchone()
    profile = dict(profile_row) if profile_row else {
        'display_name': '尊敬的黄金贵宾',
        'nickname': '旅途星辰',
        'real_name': '林小雨',
        'phone': '13800138026',
        'member_level': '黄金贵宾',
        'points': 3680,
        'wallet_balance': 260.0,
        'coupons_count': 5,
        'avatar': '/assets/hotels/a7c43f81c4478e3125047b19.jpg',
    }
    orders_count = int(conn.execute('SELECT COUNT(*) FROM orders WHERE deleted = 0').fetchone()[0])
    upcoming_count = int(
        conn.execute("SELECT COUNT(*) FROM orders WHERE deleted = 0 AND status = '待出行'").fetchone()[0]
    )
    unread_count = int(
        conn.execute('SELECT COUNT(*) FROM notifications WHERE deleted = 0 AND is_read = 0').fetchone()[0]
    )
    favorites_count = int(conn.execute('SELECT COUNT(*) FROM favorites').fetchone()[0])
    mstate = _ensure_mobile_state(conn)
    latest_row = conn.execute(
        'SELECT id, kind, title, subtitle, total, status, travel_date, created_at '
        'FROM orders WHERE deleted = 0 ORDER BY created_at DESC, id DESC LIMIT 1'
    ).fetchone()
    latest_order = None
    if latest_row:
        latest_order = dict(latest_row)
        latest_order['kind_label'] = MOBILE_KIND_LABELS.get(latest_order['kind'], '旅行订单')
    return {
        'profile': profile,
        'orders_count': orders_count,
        'upcoming_count': upcoming_count,
        'unread_count': unread_count,
        'points': int(profile.get('points', 0)),
        'wallet_balance': float(profile.get('wallet_balance', 0)),
        'coupons_count': int(profile.get('coupons_count', 0)),
        'favorites_count': favorites_count,
        'daily_signed_in': bool(mstate['daily_signed_in']),
        'checkin_orders': mstate['checkin_orders'],
        'latest_order': latest_order,
    }


def _base_ctx(connect, active_tab: str, page_title: str) -> dict:
    conn = connect()
    try:
        snap = _get_sync_snapshot(conn)
    finally:
        conn.close()
    return {
        'active_tab': active_tab,
        'page_title': page_title,
        'sync': snap,
        'profile': snap['profile'],
        'unread_count': snap['unread_count'],
        'upcoming_count': snap['upcoming_count'],
        'daily_signed_in': snap['daily_signed_in'],
    }


def _load_passengers(conn) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            'SELECT id, name, id_type, id_number, phone, is_default '
            'FROM frequent_passengers ORDER BY is_default DESC, id ASC'
        ).fetchall()
    ]


def _parse_date_iso(raw: str | None, default_offset: int = 0) -> str:
    val = (raw or '').strip()
    try:
        d = datetime.date.fromisoformat(val)
        if d < TODAY:
            d = TODAY
        return d.isoformat()
    except ValueError:
        return (TODAY + datetime.timedelta(days=default_offset)).isoformat()


def _create_mobile_order(
    conn,
    *,
    kind: str,
    origin: str,
    destination: str,
    travel_date: str,
    passenger: str,
    total: float,
    title: str,
    subtitle: str,
    meta: dict,
    timeline: str,
    service: str,
    seat: str,
    phone: str,
    document: str = '',
    trip: str = 'oneway',
    return_date: str = '',
    notify_title: str,
    notify_content: str,
) -> str:
    conn.execute('BEGIN IMMEDIATE')
    count = int(conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0])
    seq = count + 1
    ident = f'CT26{seq:04d}'
    while conn.execute('SELECT 1 FROM orders WHERE id = ?', (ident,)).fetchone():
        seq += 1
        ident = f'CT26{seq:04d}'

    meta_full = dict(meta)
    meta_full.setdefault('source', 'mobile')
    meta_full.setdefault('phone', phone)
    if document:
        meta_full.setdefault('document', document)
    meta_full['verify_code'] = _verify_code(ident)

    conn.execute(
        'INSERT INTO orders (id, kind, origin, destination, travel_date, passenger, total, '
        'status, timeline, created_at, title, subtitle, meta_json, deleted) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)',
        (
            ident,
            kind,
            origin,
            destination,
            travel_date,
            passenger,
            float(total),
            '待出行',
            timeline,
            NOW_STR,
            title,
            subtitle,
            json.dumps(meta_full, ensure_ascii=False),
        ),
    )
    conn.execute(
        'INSERT INTO booking_details (order_id, service, seat, phone, document, trip, return_date) '
        'VALUES (?,?,?,?,?,?,?)',
        (ident, service, seat, phone, document, trip, return_date),
    )
    conn.execute(
        'INSERT INTO notifications (title, category, content, sent_at, is_read, order_id, deleted) '
        'VALUES (?,?,?,?,0,?,0)',
        (
            notify_title.replace('{id}', ident),
            '订单提醒',
            notify_content.replace('{id}', ident),
            NOW_STR,
            ident,
        ),
    )
    conn.commit()
    return ident


def _order_response(ident: str, total: float):
    target = f'/m/trips?highlight={ident}&created=1'
    if request.is_json or 'application/json' in (request.headers.get('Accept') or ''):
        return jsonify({'ok': True, 'order_id': ident, 'total': total, 'redirect': target})
    return redirect(target)


def _error_response(message: str, fallback_url: str, status: int = 400):
    if request.is_json or 'application/json' in (request.headers.get('Accept') or ''):
        return jsonify({'ok': False, 'error': message}), status
    sep = '&' if '?' in fallback_url else '?'
    return redirect(f'{fallback_url}{sep}{urlencode({"error": message})}')


def _query_flights(conn, origin: str, destination: str) -> list[dict]:
    rows = conn.execute(
        'SELECT * FROM flights WHERE origin = ? AND destination = ? ORDER BY departure ASC',
        (origin, destination),
    ).fetchall()
    if rows:
        return [dict(r, available=bool(r['available']), direct=bool(r['direct'])) for r in rows]

    templates = conn.execute('SELECT * FROM flights ORDER BY id ASC LIMIT 5').fetchall()
    oa = AIRPORT_MAP.get(origin, f'{origin}国际机场')
    da = AIRPORT_MAP.get(destination, f'{destination}国际机场')
    seed_hash = sum(ord(ch) for ch in (origin + destination)) % 180
    out = []
    for idx, tmpl in enumerate(templates):
        t = dict(tmpl)
        prefix = re.match(r'[A-Z0-9]{2}', t['service']).group(0)
        code_num = 5100 + ((seed_hash + idx * 137) % 880)
        out.append({
            'id': 9000 + idx,
            'service': f'{prefix}{code_num}',
            'carrier': t['carrier'],
            'origin': origin,
            'destination': destination,
            'origin_airport': oa,
            'destination_airport': da,
            'departure': t['departure'],
            'arrival': t['arrival'],
            'duration': int(t['duration']),
            'price': max(380, int(t['price']) - 30 + (seed_hash % 110)),
            'business_price': max(1280, int(t['business_price']) - 60 + (seed_hash % 180)),
            'available': True,
            'direct': True,
            'ontime_rate': t['ontime_rate'],
            'aircraft': t['aircraft'],
            'discount_tag': t['discount_tag'],
        })
    return out


def _enrich_mobile_order(row, detail_row, checkins: dict) -> dict:
    item = dict(row)
    meta = _safe_json(item.get('meta_json'), {})
    if detail_row:
        d = dict(detail_row)
        for key in ('service', 'seat', 'phone', 'document', 'trip', 'return_date'):
            if d.get(key) and not meta.get(key):
                meta[key] = d[key]
    item['meta'] = meta
    item['kind_label'] = MOBILE_KIND_LABELS.get(item.get('kind', ''), '旅行订单')
    if not item.get('title'):
        if item.get('kind') == 'hotel':
            item['title'] = item['destination']
        else:
            svc = meta.get('service', '')
            item['title'] = f"{item['origin']} - {item['destination']}" + (f" {svc}" if svc else '')
    if not item.get('subtitle'):
        parts = [p for p in (meta.get('carrier'), meta.get('service'), meta.get('seat')) if p]
        item['subtitle'] = ' · '.join(parts) or f"{item['origin']} - {item['destination']}"
    item['verify_code'] = meta.get('verify_code') or _verify_code(item['id'])
    item['source_label'] = '手机端预订' if meta.get('source') == 'mobile' else '电脑端预订'
    item['checkin'] = checkins.get(item['id'])
    item['can_checkin'] = item['status'] == '待出行' and item['kind'] in ('flight', 'train')
    item['can_voucher'] = item['status'] == '待出行' and item['kind'] in ('hotel', 'ticket', 'car', 'bus', 'ferry', 'vacation', 'gift')
    item['timeline_list'] = [ev for ev in (item.get('timeline') or '').split('|') if ev.strip()]
    return item


def record_visit(conn, kind, row):
    ensure_history(conn)
    with conn:
        conn.execute("INSERT OR REPLACE INTO mobile_history(kind,item,title,image,city) VALUES(?,?,?,?,?)",
                     (kind, row['id'], row['name'], row['image'], row['city']))


def install(app, connect):
    @app.get('/m')
    @app.get('/m/')
    def mobile_home():
        ctx = _base_ctx(connect, 'home', '携程旅行 - 酒店、机票、火车票、旅游门票预订')
        conn = connect()
        try:
            hotels = [dict(r) for r in conn.execute('SELECT * FROM hotels ORDER BY CASE WHEN id = 601001 THEN 1 ELSE 0 END, score DESC, price ASC LIMIT 6').fetchall()]
            tickets = [dict(r) for r in conn.execute('SELECT * FROM scenic_tickets ORDER BY heat DESC LIMIT 4').fetchall()]
            vacations = [dict(r) for r in conn.execute('SELECT * FROM vacation_packages ORDER BY sales DESC LIMIT 4').fetchall()]
            sh_lux = conn.execute(
                "SELECT * FROM hotels WHERE city = '上海' AND star >= 5 ORDER BY score DESC LIMIT 1"
            ).fetchone()
            disney = conn.execute("SELECT * FROM scenic_tickets WHERE id = 'tk_sh_disney'").fetchone()
            live_deal = conn.execute(
                "SELECT * FROM hotels WHERE city = '上海' ORDER BY price ASC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()

        feed = []
        max_len = max(len(hotels), len(tickets), len(vacations))
        for i in range(max_len):
            if i < len(vacations):
                v = vacations[i]
                feed.append({
                    'kind': 'vacation',
                    'tag': v['category'],
                    'title': v['title'],
                    'meta': f"{v['days']}日{v['nights']}晚 · {v['score']}分",
                    'price': int(v['adult_price']),
                    'unit': '起',
                    'image': v['image'],
                    'url': f"/m/vacations?category={v['category']}",
                })
            if i < len(tickets):
                t = tickets[i]
                feed.append({
                    'kind': 'ticket',
                    'tag': t['rank_badge'],
                    'title': t['name'],
                    'meta': f"{t['score']}分 · {t['level']}",
                    'price': int(t['price']),
                    'unit': '起',
                    'image': t['image'],
                    'url': f"/m/tickets/{t['id']}",
                })
            if i < len(hotels):
                h = hotels[i]
                feed.append({
                    'kind': 'hotel',
                    'tag': h.get('badge') or f"{h['city']}优选酒店",
                    'title': h['name'],
                    'meta': f"{h['score']}分 · {h['district']}",
                    'price': int(h['price']),
                    'unit': '起',
                    'image': h['image'],
                    'url': f"/m/hotels/{h['id']}",
                })

        ctx.update({
            'live_deal': dict(live_deal) if live_deal else (hotels[0] if hotels else None),
            'rank_hotel': dict(sh_lux) if sh_lux else (hotels[0] if hotels else None),
            'rank_ticket': dict(disney) if disney else (tickets[0] if tickets else None),
            'feed': feed[:12],
        })
        return render_template('mobile_home.html', **ctx)

    @app.get('/m/search')
    def mobile_search():
        q = (request.args.get('q') or '').strip()
        if not q:
            return redirect('/m/hotels?view=list')
        ql = q.lower()
        if any(k in q for k in ('迪士尼', '东方明珠', '动物园', '环球', '故宫', '长城', '亚特兰蒂斯', '蜈支洲', '西湖', '熊猫', '门票', '乐园', '游船', '景区')):
            return redirect('/m/tickets?' + urlencode({'q': q}))
        if any(k in q for k in ('航班', '机票', '飞往', '飞机')) or re.match(r'^(mu|ca|cz|ho|fm|hu|zh)\d', ql):
            return redirect('/m/flights?' + urlencode({'q': q}))
        if any(k in q for k in ('高铁', '火车', '动车', '车次')) or re.match(r'^[gdzkt]\d', ql):
            return redirect('/m/trains?' + urlencode({'q': q}))
        if any(k in q for k in ('租车', '接机', '送机', '包车', '专车', '用车')):
            tab = 'transfer' if ('接机' in q or '送机' in q) else ('charter' if '包车' in q else 'rental')
            return redirect('/m/cars?' + urlencode({'tab': tab, 'q': q}))
        if any(k in q for k in ('汽车', '大巴', '船票', '渡轮', '鼓浪屿', '普陀山', '乌镇', '周庄', '涠洲')):
            tab = 'ferry' if any(k in q for k in ('船', '鼓浪屿', '普陀山', '涠洲', '渡轮')) else 'bus'
            return redirect('/m/bus-ferry?' + urlencode({'tab': tab, 'destination': q}))
        if any(k in q for k in ('跟团', '自由行', '私家团', '一日游', '周边游', '邮轮', '度假', '旅游')):
            return redirect('/m/vacations?' + urlencode({'q': q}))
        for city in SUPPORTED_HOTEL_CITIES:
            if q == city or q == f'{city}酒店':
                return redirect('/m/hotels?' + urlencode({'city': city}))
        return redirect('/m/hotels?' + urlencode({'city': '全部', 'q': q}))

    # ------------------------------------------------------------------
    # 1. 门票·玩乐 (/m/tickets)
    # ------------------------------------------------------------------
    @app.get('/m/tickets')
    def mobile_tickets():
        ctx = _base_ctx(connect, 'home', '门票·玩乐 - 携程旅行')
        city = (request.args.get('city') or '全部').strip()
        category = (request.args.get('category') or '精选').strip()
        tag = (request.args.get('tag') or '').strip()
        q = (request.args.get('q') or '').strip()

        conn = connect()
        try:
            all_tickets = [
                dict(r) for r in conn.execute('SELECT * FROM scenic_tickets ORDER BY heat DESC, score DESC').fetchall()
            ]
        finally:
            conn.close()

        for t in all_tickets:
            t['tag_list'] = [x.strip() for x in (t.get('tags') or '').split(',') if x.strip()]
            t['skus'] = _safe_json(t.get('skus_json'), [])

        top_pool = [t for t in all_tickets if city == '全部' or t['city'] == city]
        top_ranks = (top_pool if len(top_pool) >= 3 else all_tickets)[:3]

        filtered = []
        for t in all_tickets:
            if city and city != '全部' and t['city'] != city:
                continue
            if category and category != '精选' and t['category'] != category:
                continue
            if tag and tag not in t['tags']:
                continue
            if q:
                hay = f"{t['name']} {t['city']} {t['category']} {t['tags']} {t['summary']} {t['address']}".lower()
                if q.lower() not in hay:
                    continue
            filtered.append(t)

        ctx.update({
            'tickets': filtered,
            'top_ranks': top_ranks,
            'hero_ticket': top_ranks[0] if top_ranks else (all_tickets[0] if all_tickets else None),
            'cities': ('全部', '上海', '北京', '三亚', '杭州', '成都'),
            'categories': ('精选', '景点门票', '浦江游览', '玩乐体验', '一日游', '人工讲解'),
            'filter_tags': ('可订今日', '随时退', '携程优选'),
            'selected_city': city,
            'selected_category': category,
            'selected_tag': tag,
            'q': q,
        })
        return render_template('mobile_tickets.html', **ctx)

    @app.get('/m/tickets/<ticket_id>')
    def mobile_ticket_detail(ticket_id):
        ctx = _base_ctx(connect, 'home', '门票详情 - 携程旅行')
        conn = connect()
        try:
            row = conn.execute('SELECT * FROM scenic_tickets WHERE id = ?', (ticket_id,)).fetchone()
            if not row:
                abort(404)
            record_visit(conn, 'ticket', row)
            ticket = dict(row)
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        ticket['tag_list'] = [x.strip() for x in (ticket.get('tags') or '').split(',') if x.strip()]
        skus = _safe_json(ticket.get('skus_json'), [])
        groups = []
        for s in skus:
            g = s.get('group') or '门票'
            if g not in groups:
                groups.append(g)

        quick_dates = [
            {'iso': '2026-11-04', 'label': '订今日', 'short': '11-04'},
            {'iso': '2026-11-05', 'label': '订明日', 'short': '11-05'},
            {'iso': '2026-11-06', 'label': '订周五', 'short': '11-06'},
        ]
        ctx.update({
            'page_title': f"{ticket['name']}门票预订 - 携程旅行",
            'ticket': ticket,
            'skus': skus,
            'sku_groups': groups,
            'quick_dates': quick_dates,
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
        })
        return render_template('mobile_ticket_detail.html', **ctx)

    @app.post('/m/tickets/create-order')
    def mobile_tickets_create_order():
        data = request.get_json(silent=True) or request.form
        ticket_id = (data.get('ticket_id') or '').strip()
        sku_id = (data.get('sku_id') or '').strip()
        travel_date = _parse_date_iso(data.get('travel_date'), 0)
        passenger = (data.get('passenger') or '').strip()
        phone = (data.get('phone') or '').strip()
        try:
            qty = max(1, min(10, int(data.get('qty') or 1)))
        except (TypeError, ValueError):
            qty = 1

        if len(passenger) < 2 or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的出行人姓名（至少2字）和11位手机号', f'/m/tickets/{ticket_id or "tk_sh_disney"}')

        conn = connect()
        try:
            row = conn.execute('SELECT * FROM scenic_tickets WHERE id = ?', (ticket_id,)).fetchone()
            if not row:
                return _error_response('所选景点门票不存在', '/m/tickets', 404)
            ticket = dict(row)
            skus = _safe_json(ticket.get('skus_json'), [])
            sku = next((s for s in skus if s.get('sku_id') == sku_id), skus[0] if skus else None)
            if not sku:
                return _error_response('所选票种暂不可订', f'/m/tickets/{ticket_id}', 400)

            unit_price = int(sku['price'])
            total = unit_price * qty
            title = ticket['name']
            subtitle = f"{sku['name']} · {qty}张 · {travel_date}入园"
            timeline = (
                f"{NOW_STR} 手机端创建门票订单（{sku['name']} × {qty}张）"
                f"|{NOW_STR} 在线支付成功 ¥{total}，入园电子凭证已生成"
            )
            ident = _create_mobile_order(
                conn,
                kind='ticket',
                origin=ticket['city'],
                destination=ticket['name'],
                travel_date=travel_date,
                passenger=passenger,
                total=total,
                title=title,
                subtitle=subtitle,
                meta={
                    'ticket_id': ticket_id,
                    'sku_id': sku['sku_id'],
                    'sku_name': sku['name'],
                    'qty': qty,
                    'unit_price': unit_price,
                    'address': ticket['address'],
                    'open_hours': ticket['open_hours'],
                    'policy': sku.get('policy', '随时退'),
                },
                timeline=timeline,
                service=sku['name'],
                seat=f'{qty}张',
                phone=phone,
                trip='ticket',
                notify_title=f"门票出票成功：{ticket['name']}（{travel_date}入园）",
                notify_content=(
                    f"您的订单 {{id}}（{ticket['name']} - {sku['name']} × {qty}张，实付 ¥{total}）已出票，"
                    f"入园日期 {travel_date}，请凭电子二维码或身份证快速核验入园。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 2. 用车·租车/接送机/包车 (/m/cars)
    # ------------------------------------------------------------------
    @app.get('/m/cars')
    def mobile_cars():
        ctx = _base_ctx(connect, 'home', '用车·租车/接送机/包车 - 携程旅行')
        tab = (request.args.get('tab') or 'rental').strip()
        if tab not in ('rental', 'overseas', 'transfer', 'charter'):
            tab = 'rental'
        city = (request.args.get('city') or '').strip()
        category = (request.args.get('category') or '全部').strip()
        q = (request.args.get('q') or '').strip()
        transfer_type = (request.args.get('transfer_type') or 'pickup').strip()
        airport = (request.args.get('airport') or '').strip()
        dropoff = (request.args.get('dropoff') or '').strip()
        searched = (
            (request.args.get('searched') or '').strip().lower() in ('1', 'true', 'yes')
            or bool(q)
            or (category and category != '全部')
            or bool(city and city != '全部')
            or bool(airport)
            or bool(dropoff)
        )
        try:
            days = max(1, min(14, int(request.args.get('days') or 2)))
        except (TypeError, ValueError):
            days = 2

        conn = connect()
        try:
            all_cars = [dict(r) for r in conn.execute('SELECT * FROM car_services ORDER BY price ASC').fetchall()]
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        for c in all_cars:
            c['tag_list'] = [x.strip() for x in (c.get('tags') or '').split(',') if x.strip()]

        if tab == 'rental':
            pool = [c for c in all_cars if c['mode'] == 'rental' and c['region'] == 'domestic']
        elif tab == 'overseas':
            pool = [c for c in all_cars if c['mode'] == 'rental' and c['region'] == 'overseas']
        elif tab == 'transfer':
            pool = [c for c in all_cars if c['mode'] == 'transfer']
        else:
            pool = [c for c in all_cars if c['mode'] == 'charter']

        cities = ['全部'] + sorted({c['city'] for c in pool})
        categories = ['全部', '经济轿车', '舒适轿车', 'SUV', '商务车', '新能源', '豪华轿车']

        filtered = []
        for c in pool:
            if city and city != '全部' and c['city'] != city:
                continue
            if category and category != '全部' and c['category'] != category:
                continue
            if q:
                hay = f"{c['name']} {c['city']} {c['pickup']} {c['category']} {c['spec']} {c['tags']}".lower()
                if q.lower() not in hay:
                    continue
            filtered.append(c)

        ctx.update({
            'tab': tab,
            'cars': filtered,
            'cities': cities,
            'categories': categories,
            'selected_city': city or '全部',
            'selected_category': category,
            'q': q,
            'days': days,
            'searched': searched,
            'transfer_type': transfer_type,
            'airport': airport,
            'dropoff': dropoff,
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
        })
        return render_template('mobile_cars.html', **ctx)

    @app.post('/m/cars/create-order')
    def mobile_cars_create_order():
        data = request.get_json(silent=True) or request.form
        car_id = (data.get('car_id') or '').strip()
        travel_date = _parse_date_iso(data.get('travel_date'), 1)
        passenger = (data.get('passenger') or '').strip()
        phone = (data.get('phone') or '').strip()
        pickup_addr = (data.get('pickup') or '').strip()
        dropoff_addr = (data.get('dropoff') or '').strip()
        transfer_type = (data.get('transfer_type') or 'pickup').strip()
        diff_return = str(data.get('diff_return') or '').lower() in ('1', 'true', 'yes', 'on')
        try:
            days = max(1, min(14, int(data.get('days') or 1)))
        except (TypeError, ValueError):
            days = 1

        if len(passenger) < 2 or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的用车人姓名和11位手机号', '/m/cars')

        conn = connect()
        try:
            row = conn.execute('SELECT * FROM car_services WHERE id = ?', (car_id,)).fetchone()
            if not row:
                return _error_response('所选车型不存在', '/m/cars', 404)
            car = dict(row)
            mode = car['mode']
            if mode == 'rental':
                total = int(car['price']) * days + (60 if diff_return else 0)
                mode_cn = '境外租车' if car['region'] == 'overseas' else '国内租车'
                title = f"{car['city']} · {car['name']}"
                ret_note = '异地还车' if diff_return else '同店还车'
                subtitle = f"{mode_cn} · {days}天 · {pickup_addr or car['pickup']} ({ret_note})"
                seat_label = f"{days}天 · {car['category']}"
            elif mode == 'transfer':
                total = int(car['price'])
                dir_cn = '送机专车' if transfer_type == 'dropoff' else '接机专车'
                p_loc = pickup_addr or car['pickup']
                d_loc = dropoff_addr or f"{car['city']}市区"
                title = f"{dir_cn} · {car['name']}"
                subtitle = f"{p_loc} 至 {d_loc} · {car['spec']}"
                seat_label = dir_cn
            else:
                total = int(car['price']) * days
                title = f"{car['city']}包车 · {car['name']}"
                subtitle = f"{days}天专车司导 · {pickup_addr or car['pickup']}"
                seat_label = f"{days}天包车"

            timeline = (
                f"{NOW_STR} 手机端提交用车订单（{title}）"
                f"|{NOW_STR} 支付成功 ¥{total}，已锁定车辆并分配专属服务管家"
            )
            ident = _create_mobile_order(
                conn,
                kind='car',
                origin=car['city'],
                destination=dropoff_addr or car['pickup'],
                travel_date=travel_date,
                passenger=passenger,
                total=total,
                title=title,
                subtitle=subtitle,
                meta={
                    'car_id': car_id,
                    'mode': mode,
                    'category': car['category'],
                    'spec': car['spec'],
                    'pickup': pickup_addr or car['pickup'],
                    'dropoff': dropoff_addr,
                    'days': days,
                    'diff_return': diff_return,
                    'transfer_type': transfer_type,
                },
                timeline=timeline,
                service=car['name'],
                seat=seat_label,
                phone=phone,
                trip=mode,
                notify_title=f"用车预订确认：{title}（{travel_date}）",
                notify_content=(
                    f"您的用车订单 {{id}}（{title}，{subtitle}）已确认，实付 ¥{total}。"
                    f"取车/乘车日期 {travel_date}，出示电子凭证即可快速办理。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 3. 汽车/船票 (/m/bus-ferry)
    # ------------------------------------------------------------------
    @app.get('/m/bus-ferry')
    def mobile_bus_ferry():
        ctx = _base_ctx(connect, 'home', '汽车票·船票·游船 - 携程旅行')
        tab = (request.args.get('tab') or 'bus').strip()
        if tab not in ('bus', 'ferry', 'shuttle', 'airport_bus'):
            tab = 'bus'
        origin = (request.args.get('origin') or '').strip()
        destination = (request.args.get('destination') or '').strip()
        travel_date = _parse_date_iso(request.args.get('date'), 0)

        conn = connect()
        try:
            all_routes = [
                dict(r) for r in conn.execute('SELECT * FROM bus_ferry_routes ORDER BY depart_time ASC').fetchall()
            ]
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        tab_routes = [r for r in all_routes if r['service_type'] == tab]
        filtered = []
        for r in tab_routes:
            if origin and origin not in r['origin'] and origin not in r['station']:
                continue
            if destination and destination not in r['destination'] and destination not in r['arrive_station']:
                continue
            filtered.append(r)

        fallback_notice = ''
        if not filtered and (origin or destination):
            fallback_notice = f'暂未查询到“{origin or "任意"} - {destination or "任意"}”直达班次，以下为您推荐热门可售班次'
            filtered = tab_routes

        default_pair = {
            'bus': ('上海', '乌镇'),
            'ferry': ('厦门', '鼓浪屿'),
            'shuttle': ('上海', '上海迪士尼'),
            'airport_bus': ('上海浦东机场', '苏州'),
        }[tab]

        ctx.update({
            'tab': tab,
            'routes': filtered,
            'origin': origin,
            'destination': destination,
            'placeholder_origin': default_pair[0],
            'placeholder_destination': default_pair[1],
            'travel_date': travel_date,
            'fallback_notice': fallback_notice,
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
        })
        return render_template('mobile_bus_ferry.html', **ctx)

    @app.post('/m/bus-ferry/create-order')
    def mobile_bus_ferry_create_order():
        data = request.get_json(silent=True) or request.form
        route_id = (data.get('route_id') or '').strip()
        travel_date = _parse_date_iso(data.get('travel_date'), 0)
        passenger = (data.get('passenger') or '').strip()
        phone = (data.get('phone') or '').strip()
        document = (data.get('document') or '').strip().upper()
        try:
            qty = max(1, min(6, int(data.get('qty') or 1)))
        except (TypeError, ValueError):
            qty = 1

        if len(passenger) < 2 or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的乘车/乘船人姓名和11位手机号', '/m/bus-ferry')

        conn = connect()
        try:
            row = conn.execute('SELECT * FROM bus_ferry_routes WHERE id = ?', (route_id,)).fetchone()
            if not row:
                return _error_response('所选班次暂不可售', '/m/bus-ferry', 404)
            rt = dict(row)
            order_kind = 'ferry' if rt['service_type'] == 'ferry' else 'bus'
            kind_cn = '船票' if order_kind == 'ferry' else '汽车票'
            total = int(rt['price']) * qty
            title = f"{rt['origin']} - {rt['destination']} · {rt['vehicle']}"
            subtitle = f"{rt['depart_time']} {rt['station']} 出发 · 约{rt['duration']} · {qty}张"
            timeline = (
                f"{NOW_STR} 手机端预订{kind_cn}（{rt['origin']} - {rt['destination']} × {qty}张）"
                f"|{NOW_STR} 在线支付成功 ¥{total}，已出票"
            )
            ident = _create_mobile_order(
                conn,
                kind=order_kind,
                origin=rt['origin'],
                destination=rt['destination'],
                travel_date=travel_date,
                passenger=passenger,
                total=total,
                title=title,
                subtitle=subtitle,
                meta={
                    'route_id': route_id,
                    'service_type': rt['service_type'],
                    'station': rt['station'],
                    'arrive_station': rt['arrive_station'],
                    'depart_time': rt['depart_time'],
                    'arrive_time': rt['arrive_time'],
                    'duration': rt['duration'],
                    'vehicle': rt['vehicle'],
                    'qty': qty,
                },
                timeline=timeline,
                service=rt['vehicle'],
                seat=f'电子客票 {qty}张',
                phone=phone,
                document=document,
                trip=order_kind,
                notify_title=f"{kind_cn}出票成功：{rt['origin']}-{rt['destination']}（{travel_date} {rt['depart_time']}）",
                notify_content=(
                    f"您的{kind_cn}订单 {{id}} 已出票：{travel_date} {rt['depart_time']} 从{rt['station']}发班，"
                    f"到达{rt['arrive_station']}，{qty}张共 ¥{total}，请提前20分钟凭电子二维码检票。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 4. 手机酒店 (/m/hotels)
    # ------------------------------------------------------------------
    @app.get('/m/hotels')
    def mobile_hotels():
        ctx = _base_ctx(connect, 'home', '酒店预订 - 携程旅行')
        city = (request.args.get('city') or '上海').strip()
        q = (request.args.get('q') or '').strip()
        district = (request.args.get('district') or '').strip()
        star_raw = (request.args.get('star') or '').strip()
        stars = {int(s) for s in star_raw.split(',') if s.strip() in ('2', '3', '4', '5')}
        min_price = (request.args.get('min_price') or '').strip()
        max_price = (request.args.get('max_price') or '').strip()
        breakfast = (request.args.get('breakfast') or '').strip()
        free_cancel = (request.args.get('free_cancel') or '').strip()
        sort_key = (request.args.get('sort') or 'pop').strip()
        hotel_tab = (request.args.get('tab') or 'domestic').strip()
        show_list = bool(
            (request.args.get('view') or '').strip() == 'list'
            or any(
                (request.args.get(k) or '').strip()
                for k in ('city', 'q', 'district', 'star', 'min_price', 'max_price', 'sort', 'breakfast', 'free_cancel', 'checkin', 'checkout')
            )
        )
        checkin = _parse_date_iso(request.args.get('checkin'), 0)
        ci_date = datetime.date.fromisoformat(checkin)
        checkout_raw = (request.args.get('checkout') or '').strip()
        try:
            co_date = datetime.date.fromisoformat(checkout_raw)
            if co_date <= ci_date or (co_date - ci_date).days > 14:
                co_date = ci_date + datetime.timedelta(days=1)
        except ValueError:
            co_date = ci_date + datetime.timedelta(days=1)
        checkout = co_date.isoformat()
        nights = (co_date - ci_date).days

        conn = connect()
        try:
            all_hotels = [dict(r) for r in conn.execute('SELECT * FROM hotels ORDER BY id ASC').fetchall()]
            room_counts = {
                r['hotel_id']: r['cnt']
                for r in conn.execute('SELECT hotel_id, COUNT(*) cnt FROM hotel_rooms GROUP BY hotel_id').fetchall()
            }
        finally:
            conn.close()

        city_districts = sorted({h['district'] for h in all_hotels if city == '全部' or h['city'] == city})

        filtered = []
        for h in all_hotels:
            if city and city != '全部' and h['city'] != city:
                continue
            if district and district != '全部' and h['district'] != district:
                continue
            if stars and max(2, int(h['star'])) not in stars:
                continue
            if min_price.isdigit() and int(h['price']) < int(min_price):
                continue
            if max_price.isdigit() and int(h['price']) > int(max_price):
                continue
            if breakfast in ('1', 'true') and not h['breakfast']:
                continue
            if free_cancel in ('1', 'true') and not h['free_cancel']:
                continue
            if q:
                hay = f"{h['name']} {h['city']} {h['district']} {h['address']} {h['brand']} {h['tags']} {h['description']}".lower()
                if q.lower() not in hay:
                    continue
            h['tag_list'] = [x.strip() for x in (h.get('tags') or '').split(',') if x.strip()][:3]
            h['orig_price'] = int(round(int(h['price']) * 1.15))
            h['room_count'] = room_counts.get(h['id'], 3)
            filtered.append(h)

        if sort_key == 'price_asc':
            filtered.sort(key=lambda x: (int(x['price']), -float(x['score'])))
        elif sort_key == 'price_desc':
            filtered.sort(key=lambda x: (-int(x['price']), -float(x['score'])))
        elif sort_key == 'score':
            filtered.sort(key=lambda x: (-float(x['score']), -int(x['review_count'])))
        elif sort_key == 'star':
            filtered.sort(key=lambda x: (-int(x['star']), -float(x['score'])))
        else:
            filtered.sort(key=lambda x: (0 if x['detail_captured'] else 1, -float(x['score']), int(x['price'])))

        ctx.update({
            'hotels': filtered,
            'cities': ('全部',) + SUPPORTED_HOTEL_CITIES,
            'districts': ['全部'] + city_districts[:10],
            'selected_city': city,
            'selected_district': district or '全部',
            'selected_star': star_raw,
            'min_price': min_price,
            'max_price': max_price,
            'breakfast': breakfast,
            'free_cancel': free_cancel,
            'sort_key': sort_key,
            'q': q,
            'checkin': checkin,
            'checkout': checkout,
            'nights': nights,
            'checkin_short': checkin[5:],
            'checkout_short': checkout[5:],
            'checkin_cn': f'{ci_date.month}月{ci_date.day}日',
            'checkout_cn': f'{co_date.month}月{co_date.day}日',
            'hotel_tab': hotel_tab,
            'show_list': show_list,
        })
        return render_template('mobile_hotels.html', **ctx)

    @app.get('/m/hotels/<int:hotel_id>')
    def mobile_hotel_detail(hotel_id):
        ctx = _base_ctx(connect, 'home', '酒店详情 - 携程旅行')
        checkin = _parse_date_iso(request.args.get('checkin'), 0)
        ci_date = datetime.date.fromisoformat(checkin)
        checkout_raw = (request.args.get('checkout') or '').strip()
        try:
            co_date = datetime.date.fromisoformat(checkout_raw)
            if co_date <= ci_date or (co_date - ci_date).days > 14:
                co_date = ci_date + datetime.timedelta(days=1)
        except ValueError:
            co_date = ci_date + datetime.timedelta(days=1)
        checkout = co_date.isoformat()
        nights = (co_date - ci_date).days

        conn = connect()
        try:
            row = conn.execute('SELECT * FROM hotels WHERE id = ?', (hotel_id,)).fetchone()
            if not row:
                abort(404)
            record_visit(conn, 'hotel', row)
            hotel = dict(row)
            rooms = [
                dict(r)
                for r in conn.execute(
                    'SELECT * FROM hotel_rooms WHERE hotel_id = ? ORDER BY price ASC', (hotel_id,)
                ).fetchall()
            ]
            fav = conn.execute(
                "SELECT 1 FROM favorites WHERE item_type = 'hotel' AND item_id = ?", (str(hotel_id),)
            ).fetchone()
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        hotel['gallery'] = _safe_json(hotel.get('gallery_json'), [hotel['image']])
        hotel['tag_list'] = [x.strip() for x in (hotel.get('tags') or '').split(',') if x.strip()]
        hotel['facility_list'] = [x.strip() for x in (hotel.get('facilities') or '').split(',') if x.strip()]

        ctx.update({
            'page_title': f"{hotel['name']} - 携程酒店",
            'hotel': hotel,
            'rooms': rooms,
            'is_favorited': bool(fav),
            'checkin': checkin,
            'checkout': checkout,
            'nights': nights,
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
        })
        return render_template('mobile_hotel_detail.html', **ctx)

    @app.post('/m/hotels/create-order')
    def mobile_hotels_create_order():
        data = request.get_json(silent=True) or request.form
        hotel_id_raw = str(data.get('hotel_id') or '').strip()
        if not hotel_id_raw.isdigit():
            return _error_response('请选择有效酒店', '/m/hotels')
        hotel_id = int(hotel_id_raw)
        room_id_raw = str(data.get('room_id') or '').strip()
        checkin = _parse_date_iso(data.get('checkin'), 0)
        ci_date = datetime.date.fromisoformat(checkin)
        try:
            co_date = datetime.date.fromisoformat(str(data.get('checkout') or '').strip())
            if co_date <= ci_date or (co_date - ci_date).days > 14:
                co_date = ci_date + datetime.timedelta(days=1)
        except ValueError:
            co_date = ci_date + datetime.timedelta(days=1)
        checkout = co_date.isoformat()
        nights = (co_date - ci_date).days
        try:
            rooms_qty = max(1, min(5, int(data.get('rooms') or 1)))
        except (TypeError, ValueError):
            rooms_qty = 1

        passenger = (data.get('passenger') or data.get('guest_name') or '').strip()
        phone = (data.get('phone') or '').strip()
        arrival_time = (data.get('arrival_time') or '14:00 - 18:00').strip()
        if len(passenger) < 2 or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的住客姓名（至少2字）和11位手机号', f'/m/hotels/{hotel_id}')

        conn = connect()
        try:
            hrow = conn.execute('SELECT * FROM hotels WHERE id = ?', (hotel_id,)).fetchone()
            if not hrow:
                return _error_response('酒店不存在', '/m/hotels', 404)
            hotel = dict(hrow)
            rrow = None
            if room_id_raw.isdigit():
                rrow = conn.execute(
                    'SELECT * FROM hotel_rooms WHERE id = ? AND hotel_id = ?', (int(room_id_raw), hotel_id)
                ).fetchone()
            if not rrow:
                rrow = conn.execute(
                    'SELECT * FROM hotel_rooms WHERE hotel_id = ? ORDER BY price ASC LIMIT 1', (hotel_id,)
                ).fetchone()
            unit_price = int(rrow['price']) if rrow else int(hotel['price'])
            room_name = rrow['name'] if rrow else '精选舒适大床房'
            breakfast_str = rrow['breakfast'] if rrow else ('含双早' if hotel['breakfast'] else '不含早')
            subtotal = unit_price * rooms_qty * nights
            coupon = 30 if subtotal >= 300 else (15 if subtotal >= 150 else 0)
            total = max(1, subtotal - coupon)

            subtitle = f"{room_name} · {rooms_qty}间{nights}晚 ({checkin} 至 {checkout})"
            timeline = (
                f"{NOW_STR} 手机端创建酒店订单（{room_name}，{rooms_qty}间{nights}晚）"
                f"|{NOW_STR} 在线支付成功 ¥{total}，酒店已确认留房"
            )
            ident = _create_mobile_order(
                conn,
                kind='hotel',
                origin=hotel['city'],
                destination=hotel['name'],
                travel_date=checkin,
                passenger=passenger,
                total=total,
                title=hotel['name'],
                subtitle=subtitle,
                meta={
                    'hotel_id': hotel_id,
                    'room_id': rrow['id'] if rrow else 0,
                    'room_name': room_name,
                    'checkin': checkin,
                    'checkout': checkout,
                    'nights': nights,
                    'rooms': rooms_qty,
                    'breakfast': breakfast_str,
                    'arrival_time': arrival_time,
                    'unit_price': unit_price,
                    'coupon': coupon,
                },
                timeline=timeline,
                service=room_name,
                seat=f'{rooms_qty}间{nights}晚',
                phone=phone,
                trip='hotel',
                return_date=checkout,
                notify_title=f"酒店预订成功：{hotel['name']}（{checkin}入住）",
                notify_content=(
                    f"您的酒店订单 {{id}} 已确认：{hotel['name']} {subtitle}，住客 {passenger}，"
                    f"实付 ¥{total}（已减优惠券 ¥{coupon}）。入住当天18:00前免费取消。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 5. 手机机票 (/m/flights)
    # ------------------------------------------------------------------
    @app.get('/m/flights')
    def mobile_flights():
        ctx = _base_ctx(connect, 'home', '机票查询预订 - 携程旅行')
        origin = (request.args.get('origin') or '北京').strip()
        destination = (request.args.get('destination') or '上海').strip()
        if origin == destination:
            destination = '上海' if origin != '上海' else '北京'
        travel_date = _parse_date_iso(request.args.get('date'), 1)
        cabin = (request.args.get('cabin') or 'economy').strip()
        if cabin not in ('economy', 'business'):
            cabin = 'economy'
        carrier = (request.args.get('carrier') or '').strip()
        direct_only = (request.args.get('direct') or '0').strip() in ('1', 'true')
        morning_only = (request.args.get('morning') or '0').strip() in ('1', 'true')
        widebody_only = (request.args.get('widebody') or '0').strip() in ('1', 'true')
        sort_key = (request.args.get('sort') or 'pop').strip()
        trip_type = (request.args.get('trip') or 'oneway').strip()
        show_list = bool(
            (request.args.get('view') or '').strip() == 'list'
            or any(
                (request.args.get(k) or '').strip()
                for k in ('origin', 'destination', 'date', 'cabin', 'carrier', 'direct', 'morning', 'widebody', 'sort', 'q')
            )
        )
        td_date = datetime.date.fromisoformat(travel_date)
        td_delta = (td_date - TODAY).days
        travel_date_wd = '今天' if td_delta == 0 else ('明天' if td_delta == 1 else ('后天' if td_delta == 2 else WEEKDAY_CN[td_date.weekday()]))

        conn = connect()
        try:
            flights = _query_flights(conn, origin, destination)
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        carriers = sorted({f['carrier'] for f in flights})
        min_base = min((int(f['price']) for f in flights), default=520)

        cal_days = []
        base_seed = sum(ord(c) for c in (origin + destination)) % 7
        price_deltas = (0, -40, 30, -20, 60, 80, -10)
        for offset in range(7):
            d = TODAY + datetime.timedelta(days=offset)
            iso = d.isoformat()
            low_p = max(299, min_base + price_deltas[(offset + base_seed) % 7])
            cal_days.append({
                'iso': iso,
                'md': f'{d.month:02d}-{d.day:02d}',
                'wd': '今天' if offset == 0 else ('明天' if offset == 1 else ('后天' if offset == 2 else WEEKDAY_CN[d.weekday()])),
                'low_price': low_p,
                'active': iso == travel_date,
            })

        filtered = []
        for f in flights:
            if direct_only and not f['direct']:
                continue
            if morning_only and (f.get('departure') or '12:00') >= '12:00':
                continue
            if widebody_only and '宽体' not in (f.get('aircraft') or ''):
                continue
            if carrier and f['carrier'] != carrier:
                continue
            disp_price = int(f['business_price']) if cabin == 'business' else int(f['price'])
            dur_h, dur_m = divmod(int(f['duration']), 60)
            f_copy = dict(f)
            f_copy['display_price'] = disp_price
            f_copy['saved_amount'] = max(25, int(round(disp_price * 0.08)))
            f_copy['dur_str'] = f'{dur_h}小时{dur_m}分' if dur_m else f'{dur_h}小时'
            filtered.append(f_copy)

        if sort_key == 'time':
            filtered.sort(key=lambda x: x['departure'])
        elif sort_key == 'duration':
            filtered.sort(key=lambda x: int(x['duration']))
        else:
            filtered.sort(key=lambda x: (int(x['display_price']), x['departure']))

        ctx.update({
            'origin': origin,
            'destination': destination,
            'travel_date': travel_date,
            'cabin': cabin,
            'carrier': carrier,
            'direct_only': direct_only,
            'morning_only': morning_only,
            'widebody_only': widebody_only,
            'sort_key': sort_key,
            'carriers': carriers,
            'cal_days': cal_days,
            'flights': filtered,
            'hot_cities': ('上海', '北京', '三亚', '广州', '成都', '深圳', '杭州', '西安'),
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
            'travel_date_cn': f'{td_date.month}月{td_date.day}日',
            'travel_date_wd': travel_date_wd,
            'trip_type': trip_type,
            'show_list': show_list,
        })
        return render_template('mobile_flights.html', **ctx)

    @app.post('/m/flights/create-order')
    def mobile_flights_create_order():
        data = request.get_json(silent=True) or request.form
        origin = (data.get('origin') or '上海').strip()
        destination = (data.get('destination') or '北京').strip()
        service = (data.get('service') or '').strip()
        travel_date = _parse_date_iso(data.get('travel_date'), 0)
        cabin = (data.get('cabin') or 'economy').strip()
        seat_label = '公务舱' if cabin == 'business' else '经济舱'
        passenger = (data.get('passenger') or '').strip()
        document = (data.get('document') or '').strip().upper()
        phone = (data.get('phone') or '').strip()

        back_url = '/m/flights?' + urlencode({'origin': origin, 'destination': destination, 'date': travel_date})
        if len(passenger) < 2 or not re.fullmatch(r'\d{17}[\dXx]', document) or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的乘机人姓名、18位身份证号及11位联系手机号', back_url)

        conn = connect()
        try:
            candidates = _query_flights(conn, origin, destination)
            flight = next((f for f in candidates if f['service'] == service), candidates[0] if candidates else None)
            if not flight:
                return _error_response('所选航班已售罄', back_url, 404)
            total = int(flight['business_price']) if cabin == 'business' else int(flight['price'])
            title = f"{origin} - {destination} {flight['service']}"
            subtitle = f"{flight['carrier']} · {flight['departure']} - {flight['arrival']} · {seat_label}"
            timeline = (
                f"{NOW_STR} 手机端预订机票（{flight['service']} {seat_label}）"
                f"|{NOW_STR} 在线支付成功 ¥{total}，已成功出票"
            )
            ident = _create_mobile_order(
                conn,
                kind='flight',
                origin=origin,
                destination=destination,
                travel_date=travel_date,
                passenger=passenger,
                total=total,
                title=title,
                subtitle=subtitle,
                meta={
                    'service': flight['service'],
                    'carrier': flight['carrier'],
                    'seat': seat_label,
                    'origin_airport': flight['origin_airport'],
                    'destination_airport': flight['destination_airport'],
                    'departure': flight['departure'],
                    'arrival': flight['arrival'],
                    'aircraft': flight['aircraft'],
                    'trip': 'oneway',
                },
                timeline=timeline,
                service=flight['service'],
                seat=seat_label,
                phone=phone,
                document=document,
                trip='oneway',
                notify_title=f"机票出票成功：{title}（{travel_date}）",
                notify_content=(
                    f"您预订的 {travel_date} {title}（{subtitle}，乘机人 {passenger}，实付 ¥{total}）已出票，"
                    f"起飞前可在“行程”页一键在线值机选座。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 6. 手机火车票 (/m/trains)
    # ------------------------------------------------------------------
    @app.get('/m/trains')
    def mobile_trains():
        ctx = _base_ctx(connect, 'home', '火车票查询预订 - 携程旅行')
        origin = (request.args.get('origin') or '上海').strip()
        destination = (request.args.get('destination') or '北京').strip()
        if origin == destination:
            destination = '北京' if origin != '北京' else '上海'
        travel_date = _parse_date_iso(request.args.get('date'), 0)
        train_type = (request.args.get('type') or 'all').strip()
        only_avail = (request.args.get('avail') or '0').strip() in ('1', 'true')
        sort_key = (request.args.get('sort') or 'time').strip()

        conn = connect()
        try:
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        items = []
        for tr in TRAINS_CACHE:
            svc = tr['service']
            prefix = svc[:1].upper()
            if train_type == 'G' and prefix != 'G':
                continue
            if train_type == 'D' and prefix != 'D':
                continue
            if train_type == 'ZTK' and prefix in ('G', 'D'):
                continue
            if only_avail and not tr['available']:
                continue
            dur_h, dur_m = divmod(int(tr['duration']), 60)
            o_sta = tr['origin_station'] if origin == '上海' else f'{origin}站'
            d_sta = tr['destination_station'] if destination == '北京' else f'{destination}站'
            base_p = int(round(float(tr['price'])))
            items.append({
                'service': svc,
                'departure': tr['departure'],
                'arrival': tr['arrival'],
                'duration': int(tr['duration']),
                'dur_str': f'{dur_h}时{dur_m}分',
                'price': base_p,
                'first_price': base_p + 220,
                'biz_price': base_p + 600,
                'available': bool(tr['available']),
                'origin_station': o_sta,
                'destination_station': d_sta,
                'train_badge': '复兴号' if prefix == 'G' else ('动车' if prefix == 'D' else '普速'),
            })

        if sort_key == 'price':
            items.sort(key=lambda x: (x['price'], x['departure']))
        elif sort_key == 'duration':
            items.sort(key=lambda x: (x['duration'], x['departure']))
        else:
            items.sort(key=lambda x: x['departure'])

        ctx.update({
            'origin': origin,
            'destination': destination,
            'travel_date': travel_date,
            'train_type': train_type,
            'only_avail': only_avail,
            'sort_key': sort_key,
            'trains': items,
            'hot_cities': ('上海', '北京', '杭州', '南京', '苏州', '广州', '成都', '西安'),
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
        })
        return render_template('mobile_trains.html', **ctx)

    @app.post('/m/trains/create-order')
    def mobile_trains_create_order():
        data = request.get_json(silent=True) or request.form
        origin = (data.get('origin') or '上海').strip()
        destination = (data.get('destination') or '北京').strip()
        service = (data.get('service') or '').strip()
        seat = (data.get('seat') or '二等座').strip()
        if seat not in ('二等座', '一等座', '商务座'):
            seat = '二等座'
        travel_date = _parse_date_iso(data.get('travel_date'), 0)
        passenger = (data.get('passenger') or '').strip()
        document = (data.get('document') or '').strip().upper()
        phone = (data.get('phone') or '').strip()

        back_url = '/m/trains?' + urlencode({'origin': origin, 'destination': destination, 'date': travel_date})
        if len(passenger) < 2 or not re.fullmatch(r'\d{17}[\dXx]', document) or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的乘车人姓名、18位身份证号及11位联系手机号', back_url)

        train = next((t for t in TRAINS_CACHE if t['service'] == service and t['available']), None)
        if not train:
            train = next((t for t in TRAINS_CACHE if t['available']), None)
        if not train:
            return _error_response('所选车次暂不可售', back_url, 404)

        seat_delta = {'二等座': 0, '一等座': 220, '商务座': 600}[seat]
        total = int(round(float(train['price']))) + seat_delta
        o_sta = train['origin_station'] if origin == '上海' else f'{origin}站'
        d_sta = train['destination_station'] if destination == '北京' else f'{destination}站'
        title = f"{origin} - {destination} {train['service']}次"
        subtitle = f"{o_sta} {train['departure']} - {d_sta} {train['arrival']} · {seat}"
        timeline = (
            f"{NOW_STR} 手机端预订火车票（{train['service']}次 {seat}）"
            f"|{NOW_STR} 在线支付成功 ¥{total}，已出电子客票"
        )

        conn = connect()
        try:
            ident = _create_mobile_order(
                conn,
                kind='train',
                origin=origin,
                destination=destination,
                travel_date=travel_date,
                passenger=passenger,
                total=total,
                title=title,
                subtitle=subtitle,
                meta={
                    'service': train['service'],
                    'seat': seat,
                    'origin_station': o_sta,
                    'destination_station': d_sta,
                    'departure': train['departure'],
                    'arrival': train['arrival'],
                    'trip': 'oneway',
                },
                timeline=timeline,
                service=train['service'],
                seat=seat,
                phone=phone,
                document=document,
                trip='oneway',
                notify_title=f"火车票出票成功：{title}（{travel_date}）",
                notify_content=(
                    f"您预订的 {travel_date} {title}（{subtitle}，乘客 {passenger}，实付 ¥{total}）已出票，"
                    f"请在“行程”页办理在线选座或查看电子客票二维码。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 7. 手机旅游度假 (/m/vacations)
    # ------------------------------------------------------------------
    @app.get('/m/vacations')
    def mobile_vacations():
        ctx = _base_ctx(connect, 'home', '旅游度假 - 携程旅行')
        category = (request.args.get('category') or '全部').strip()
        destination = (request.args.get('destination') or '全部').strip()
        q = (request.args.get('q') or '').strip()
        sort_key = (request.args.get('sort') or 'sales').strip()

        conn = connect()
        try:
            all_pkgs = [dict(r) for r in conn.execute('SELECT * FROM vacation_packages ORDER BY sales DESC').fetchall()]
            passengers = _load_passengers(conn)
        finally:
            conn.close()

        for p in all_pkgs:
            p['tags'] = _safe_json(p.get('tags_json'), [])[:4]

        filtered = []
        for p in all_pkgs:
            if category and category != '全部' and p['category'] != category:
                continue
            if destination and destination != '全部' and destination not in (p['destination'] + ' ' + p['destinations_search']):
                continue
            if q:
                hay = f"{p['title']} {p['subtitle']} {p['destination']} {p['destinations_search']} {p['category']}".lower()
                if q.lower() not in hay:
                    continue
            filtered.append(p)

        if sort_key == 'price_asc':
            filtered.sort(key=lambda x: int(x['adult_price']))
        elif sort_key == 'score':
            filtered.sort(key=lambda x: (-float(x['score']), -int(x['sales'])))
        else:
            filtered.sort(key=lambda x: -int(x['sales']))

        ctx.update({
            'packages': filtered,
            'categories': ('全部', '跟团游', '自由行', '私家团', '周边游', '一日游', '定制旅游', '邮轮'),
            'destinations': ('全部', '杭州', '三亚', '北京', '成都', '桂林', '云南', '上海'),
            'selected_category': category,
            'selected_destination': destination,
            'q': q,
            'sort_key': sort_key,
            'passengers': passengers,
            'error_msg': request.args.get('error', ''),
        })
        return render_template('mobile_vacations.html', **ctx)

    @app.post('/m/vacations/create-order')
    def mobile_vacations_create_order():
        data = request.get_json(silent=True) or request.form
        pkg_id = (data.get('pkg_id') or '').strip()
        travel_date = _parse_date_iso(data.get('travel_date'), 2)
        passenger = (data.get('passenger') or '').strip()
        phone = (data.get('phone') or '').strip()
        try:
            adults = max(1, min(8, int(data.get('adults') or 1)))
        except (TypeError, ValueError):
            adults = 1
        try:
            children = max(0, min(6, int(data.get('children') or 0)))
        except (TypeError, ValueError):
            children = 0

        if len(passenger) < 2 or not re.fullmatch(r'1\d{10}', phone):
            return _error_response('请填写有效的出行联系人姓名和11位手机号', '/m/vacations')

        conn = connect()
        try:
            row = conn.execute('SELECT * FROM vacation_packages WHERE id = ?', (pkg_id,)).fetchone()
            if not row:
                return _error_response('所选旅游产品不存在', '/m/vacations', 404)
            pkg = dict(row)
            total = int(pkg['adult_price']) * adults + int(pkg['child_price']) * children
            pax_str = f'{adults}成人' + (f' {children}儿童' if children else '')
            subtitle = f"{pkg['category']} · {pkg['days']}日{pkg['nights']}晚 · {pax_str} · {travel_date}出发"
            timeline = (
                f"{NOW_STR} 手机端预订旅游度假产品（{pkg['title']}）"
                f"|{NOW_STR} 在线支付成功 ¥{total}，旅行管家已接单确认"
            )
            ident = _create_mobile_order(
                conn,
                kind='vacation',
                origin=pkg['departure'],
                destination=pkg['destination'],
                travel_date=travel_date,
                passenger=passenger,
                total=total,
                title=pkg['title'],
                subtitle=subtitle,
                meta={
                    'pkg_id': pkg_id,
                    'category': pkg['category'],
                    'days': pkg['days'],
                    'nights': pkg['nights'],
                    'adults': adults,
                    'children': children,
                    'supplier': pkg['supplier'],
                },
                timeline=timeline,
                service=pkg['category'],
                seat=pax_str,
                phone=phone,
                trip='vacation',
                notify_title=f"度假订单确认：{pkg['title']}（{travel_date}出发）",
                notify_content=(
                    f"您的度假订单 {{id}} 已确认：{pkg['title']}（{pax_str}，{travel_date}出发，实付 ¥{total}）。"
                    f"出行前1天将推送出团通知书与电子凭证。"
                ),
            )
        finally:
            conn.close()
        return _order_response(ident, total)

    # ------------------------------------------------------------------
    # 8. 底部核心 Tab：社区 / 攻略详情 / 点赞评论关注 / 消息 / 行程 / 我的
    # ------------------------------------------------------------------
    from community_store import (
        COMMUNITY_POST_META,
        enrich_guide_post as _enrich_guide_post,
        ensure_community_tables as _ensure_community_tables,
    )

    @app.get('/m/community')
    def mobile_community():
        ctx = _base_ctx(connect, 'community', '旅拍社区·目的地攻略 - 携程旅行')
        city = (request.args.get('city') or '全部').strip()
        tab = (request.args.get('tab') or 'plaza').strip()
        q = (request.args.get('q') or '').strip()
        conn = connect()
        try:
            _ensure_community_tables(conn)
            raw_guides = [dict(r) for r in conn.execute('SELECT * FROM travel_guides ORDER BY review_count DESC').fetchall()]
            liked_set = {r['slug'] for r in conn.execute('SELECT slug FROM community_likes WHERE liked = 1').fetchall()}
            followed_set = {r['author'] for r in conn.execute('SELECT author FROM community_follows WHERE followed = 1').fetchall()}
            cmt_counts = {
                r['slug']: int(r['cnt'])
                for r in conn.execute('SELECT slug, COUNT(*) AS cnt FROM community_comments GROUP BY slug').fetchall()
            }
            asks = [dict(r) for r in conn.execute('SELECT * FROM community_trip_asks ORDER BY id DESC LIMIT 10').fetchall()]
        finally:
            conn.close()

        ordered = [g for g in raw_guides if g['city'] == '上海'] + [g for g in raw_guides if g['city'] != '上海']
        guides = [_enrich_guide_post(g, idx, liked_set, followed_set, cmt_counts) for idx, g in enumerate(ordered)]

        filtered_guides = []
        for g in guides:
            if city != '全部' and g['city'] != city:
                continue
            if tab == 'follow' and not g['followed']:
                continue
            if q:
                ql = q.lower()
                hay = f"{g['city']} {g['post_title']} {g['post_prose']} {g['post_author']} {g['tagline']}".lower()
                if ql not in hay:
                    continue
            filtered_guides.append(g)

        ctx.update({
            'guides': filtered_guides,
            'all_cities': ['全部'] + [g['city'] for g in guides],
            'selected_city': city,
            'active_comm_tab': tab,
            'search_q': q,
            'trip_asks': asks,
        })
        return render_template('mobile_community.html', **ctx)

    @app.get('/m/community/<slug>')
    def mobile_community_detail(slug: str):
        conn = connect()
        try:
            _ensure_community_tables(conn)
            raw_guides = [dict(r) for r in conn.execute('SELECT * FROM travel_guides ORDER BY review_count DESC').fetchall()]
            liked_set = {r['slug'] for r in conn.execute('SELECT slug FROM community_likes WHERE liked = 1').fetchall()}
            followed_set = {r['author'] for r in conn.execute('SELECT author FROM community_follows WHERE followed = 1').fetchall()}
            cmt_counts = {
                r['slug']: int(r['cnt'])
                for r in conn.execute('SELECT slug, COUNT(*) AS cnt FROM community_comments GROUP BY slug').fetchall()
            }
            comments = [
                dict(r)
                for r in conn.execute(
                    'SELECT id, slug, author, avatar, content, created_at FROM community_comments WHERE slug = ? ORDER BY id DESC',
                    (slug,),
                ).fetchall()
            ]
        finally:
            conn.close()

        ordered = [g for g in raw_guides if g['city'] == '上海'] + [g for g in raw_guides if g['city'] != '上海']
        post = None
        for idx, g in enumerate(ordered):
            if g['slug'] == slug:
                post = _enrich_guide_post(g, idx, liked_set, followed_set, cmt_counts)
                break
        if not post:
            abort(404)

        ctx = _base_ctx(connect, 'community', f"{post['post_title']} - 携程社区")
        ctx.update({
            'post': post,
            'comments': comments,
        })
        return render_template('mobile_community_detail.html', **ctx)

    @app.post('/api/mobile/community/<slug>/like')
    def api_mobile_community_like(slug: str):
        conn = connect()
        try:
            _ensure_community_tables(conn)
            g_row = conn.execute('SELECT slug FROM travel_guides WHERE slug = ?', (slug,)).fetchone()
            if not g_row:
                return jsonify({'ok': False, 'error': '未找到该攻略'}), 404
            row = conn.execute('SELECT liked FROM community_likes WHERE slug = ?', (slug,)).fetchone()
            new_liked = 0 if (row and int(row['liked']) == 1) else 1
            now_ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
            conn.execute(
                'INSERT INTO community_likes (slug, liked, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(slug) DO UPDATE SET liked = excluded.liked, updated_at = excluded.updated_at',
                (slug, new_liked, now_ts),
            )
            conn.commit()
            meta = COMMUNITY_POST_META.get(slug)
            base_likes = meta['base_likes'] if meta else 380
            return jsonify({'ok': True, 'slug': slug, 'liked': bool(new_liked), 'likes_count': base_likes + new_liked})
        finally:
            conn.close()

    @app.post('/api/mobile/community/<slug>/comment')
    def api_mobile_community_comment(slug: str):
        payload = request.get_json(silent=True) or request.form or {}
        content = str(payload.get('content') or '').strip()
        if not content:
            return jsonify({'ok': False, 'error': '评论内容不能为空'}), 400
        conn = connect()
        try:
            _ensure_community_tables(conn)
            g_row = conn.execute('SELECT slug FROM travel_guides WHERE slug = ?', (slug,)).fetchone()
            if not g_row:
                return jsonify({'ok': False, 'error': '未找到该攻略'}), 404
            prof = conn.execute('SELECT nickname, real_name, avatar FROM user_profile WHERE id = 1').fetchone()
            author = str((prof['nickname'] or prof['real_name']) if prof else '旅途星辰')
            avatar = str(prof['avatar'] if prof and prof['avatar'] else '/assets/hotels/a7c43f81c4478e3125047b19.jpg')
            now_ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
            cur = conn.execute(
                'INSERT INTO community_comments (slug, author, avatar, content, created_at) VALUES (?, ?, ?, ?, ?)',
                (slug, author, avatar, content[:300], now_ts),
            )
            cid = cur.lastrowid
            conn.commit()
            comments = [
                dict(r)
                for r in conn.execute(
                    'SELECT id, slug, author, avatar, content, created_at FROM community_comments WHERE slug = ? ORDER BY id DESC',
                    (slug,),
                ).fetchall()
            ]
            created = next((c for c in comments if c['id'] == cid), comments[0] if comments else None)
            return jsonify({'ok': True, 'slug': slug, 'comment': created, 'comments': comments, 'comment_count': len(comments)})
        finally:
            conn.close()

    @app.post('/api/mobile/community/follow')
    def api_mobile_community_follow():
        payload = request.get_json(silent=True) or request.form or {}
        author = str(payload.get('author') or '').strip()
        if not author:
            return jsonify({'ok': False, 'error': '缺少作者名称'}), 400
        conn = connect()
        try:
            _ensure_community_tables(conn)
            row = conn.execute('SELECT followed FROM community_follows WHERE author = ?', (author,)).fetchone()
            new_followed = 0 if (row and int(row['followed']) == 1) else 1
            now_ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
            conn.execute(
                'INSERT INTO community_follows (author, followed, updated_at) VALUES (?, ?, ?) '
                'ON CONFLICT(author) DO UPDATE SET followed = excluded.followed, updated_at = excluded.updated_at',
                (author, new_followed, now_ts),
            )
            conn.commit()
            return jsonify({'ok': True, 'author': author, 'followed': bool(new_followed)})
        finally:
            conn.close()

    @app.post('/api/mobile/community/trip-ask')
    def api_mobile_community_trip_ask():
        payload = request.get_json(silent=True) or request.form or {}
        question = str(payload.get('question') or '').strip()
        if len(question) < 2:
            return jsonify({'ok': False, 'error': '请输入至少 2 个字的求助问题'}), 400
        conn = connect()
        try:
            _ensure_community_tables(conn)
            prof = conn.execute('SELECT nickname, real_name FROM user_profile WHERE id = 1').fetchone()
            author = str((prof['nickname'] or prof['real_name']) if prof else '旅途星辰')
            now_ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
            auto_ans = '同路人解答：建议提前在携程锁定支持免费取消的酒店和早享时段门票，地铁沿线串联行程最省心！'
            cur = conn.execute(
                'INSERT INTO community_trip_asks (author, question, answer, created_at) VALUES (?, ?, ?, ?)',
                (author, question[:200], auto_ans, now_ts),
            )
            conn.commit()
            asks = [dict(r) for r in conn.execute('SELECT * FROM community_trip_asks ORDER BY id DESC LIMIT 10').fetchall()]
            return jsonify({'ok': True, 'id': cur.lastrowid, 'asks': asks})
        finally:
            conn.close()

    @app.get('/m/messages')
    def mobile_messages():
        ctx = _base_ctx(connect, 'messages', '消息中心 - 携程旅行')
        cat = (request.args.get('cat') or 'all').strip()
        conn = connect()
        try:
            notes = [
                dict(r)
                for r in conn.execute(
                    'SELECT * FROM notifications WHERE deleted = 0 ORDER BY sent_at DESC, id DESC'
                ).fetchall()
            ]
        finally:
            conn.close()

        cat_rules = {
            'trip': ('订单提醒', '出行贴士'),
            'social': ('互动消息', '社区互动'),
            'account': ('系统通知', '账户通知'),
            'vip': ('会员消息', '优惠活动'),
        }
        cat_unread = {
            k: sum(1 for n in notes if not n['is_read'] and n['category'] in cats)
            for k, cats in cat_rules.items()
        }

        if cat in cat_rules:
            filtered = [n for n in notes if n['category'] in cat_rules[cat]]
        else:
            filtered = notes

        ctx.update({
            'messages': filtered,
            'selected_cat': cat,
            'cat_unread': cat_unread,
            'total_messages': len(notes),
        })
        return render_template('mobile_messages.html', **ctx)

    @app.get('/m/trips')
    def mobile_trips():
        ctx = _base_ctx(connect, 'trips', '我的行程与订单 - 携程旅行')
        tab = (request.args.get('tab') or 'all').strip()
        status_filter = (request.args.get('status') or '').strip()
        kind_filter = (request.args.get('kind') or 'all').strip()
        q = (request.args.get('q') or '').strip()
        highlight = (request.args.get('highlight') or '').strip()
        created = (request.args.get('created') or '').strip() == '1'

        conn = connect()
        try:
            raw_rows = conn.execute(
                'SELECT * FROM orders WHERE deleted = 0 ORDER BY created_at DESC, id DESC'
            ).fetchall()
            detail_map = {r['order_id']: r for r in conn.execute('SELECT * FROM booking_details').fetchall()}
            mstate = _ensure_mobile_state(conn)
        finally:
            conn.close()

        checkins = mstate['checkin_orders']
        all_orders = [_enrich_mobile_order(r, detail_map.get(r['id']), checkins) for r in raw_rows]

        counts = {
            'all': len(all_orders),
            'unpaid': sum(1 for o in all_orders if o['status'] == '待支付'),
            'upcoming': sum(1 for o in all_orders if o['status'] == '待出行'),
            'review': sum(1 for o in all_orders if o['status'] == '已完成'),
        }

        effective_status = status_filter
        if not effective_status:
            if tab == 'unpaid':
                effective_status = '待支付'
            elif tab == 'upcoming':
                effective_status = '待出行'
            elif tab == 'review':
                effective_status = '已完成'

        filtered = []
        for o in all_orders:
            if effective_status and o['status'] != effective_status:
                continue
            if kind_filter and kind_filter != 'all' and o['kind'] != kind_filter:
                continue
            if q:
                hay = f"{o['id']} {o['title']} {o['subtitle']} {o['origin']} {o['destination']} {o['passenger']} {o['kind_label']}".lower()
                if q.lower() not in hay:
                    continue
            filtered.append(o)

        ctx.update({
            'orders': filtered,
            'counts': counts,
            'tab': tab,
            'status_filter': status_filter,
            'kind_filter': kind_filter,
            'q': q,
            'highlight': highlight,
            'created': created,
            'kind_options': [
                ('all', '全部品类'),
                ('hotel', '酒店'),
                ('flight', '机票'),
                ('train', '火车票'),
                ('ticket', '门票·玩乐'),
                ('car', '用车·租车'),
                ('bus', '汽车票'),
                ('ferry', '船票·游船'),
                ('vacation', '旅游度假'),
                ('gift', '礼品卡'),
            ],
        })
        return render_template('mobile_trips.html', **ctx)

    @app.get('/m/my')
    def mobile_my():
        ctx = _base_ctx(connect, 'my', '我的携程 - 携程旅行')
        conn = connect()
        try:
            all_orders = [dict(r) for r in conn.execute('SELECT id, status FROM orders WHERE deleted = 0').fetchall()]
            ensure_history(conn)
            history_count = conn.execute('SELECT COUNT(*) FROM mobile_history').fetchone()[0]
            pax_count = int(conn.execute('SELECT COUNT(*) FROM frequent_passengers').fetchone()[0])
        finally:
            conn.close()

        order_counts = {
            'all': len(all_orders),
            'unpaid': sum(1 for o in all_orders if o['status'] == '待支付'),
            'upcoming': sum(1 for o in all_orders if o['status'] == '待出行'),
            'review': sum(1 for o in all_orders if o['status'] == '已完成'),
        }
        ctx.update({
            'order_counts': order_counts,
            'history_count': history_count,
            'pax_count': pax_count,
        })
        return render_template('mobile_my.html', **ctx)

    # ------------------------------------------------------------------
    # 9. 移动端跨端同步 API (/api/mobile/*)
    # ------------------------------------------------------------------
    @app.post('/api/mobile/daily-signin')
    def api_mobile_daily_signin():
        conn = connect()
        try:
            conn.execute('BEGIN IMMEDIATE')
            mstate = _ensure_mobile_state(conn)
            already = bool(mstate['daily_signed_in'])
            if not already:
                conn.execute('UPDATE mobile_state SET daily_signed_in = 1 WHERE id = 1')
                conn.execute('UPDATE user_profile SET points = points + 20 WHERE id = 1')
                conn.execute("INSERT INTO user_points_ledger(created_at,order_ref,summary,delta) VALUES(?,?,?,20)",
                             (NOW_STR, 'MOBILE-SIGN', '手机签到奖励'))
                conn.execute(
                    'INSERT INTO notifications (title, category, content, sent_at, is_read, order_id, deleted) '
                    'VALUES (?,?,?,?,0,?,0)',
                    (
                        '每日签到奖励到账：+20 携程积分',
                        '会员消息',
                        '恭喜您完成今日签到，20 携程积分已发放至您的会员账户，可抵扣酒店、机票及门票订单。',
                        NOW_STR,
                        '',
                    ),
                )
                conn.commit()
            snap = _get_sync_snapshot(conn)
        finally:
            conn.close()

        return jsonify({
            'ok': True,
            'already_signed_in': already,
            'added_points': 0 if already else 20,
            'points': snap['points'],
            'unread_count': snap['unread_count'],
            'daily_signed_in': True,
        })

    @app.post('/api/mobile/checkin')
    def api_mobile_checkin():
        payload = request.get_json(silent=True) or request.form
        order_id = (payload.get('order_id') or '').strip()
        seat_pref = (payload.get('seat_pref') or 'window').strip()
        if not order_id:
            return jsonify({'ok': False, 'error': '缺少订单号'}), 400

        conn = connect()
        try:
            row = conn.execute('SELECT * FROM orders WHERE id = ? AND deleted = 0', (order_id,)).fetchone()
            if not row:
                return jsonify({'ok': False, 'error': '订单不存在'}), 404
            order = dict(row)
            if order['kind'] not in ('flight', 'train'):
                return jsonify({'ok': False, 'error': '仅机票和火车票支持在线值机/选座'}), 400
            if order['status'] != '待出行':
                return jsonify({'ok': False, 'error': '当前订单状态不可办理值机'}), 409

            mstate = _ensure_mobile_state(conn)
            checkins = dict(mstate['checkin_orders'])
            if order_id not in checkins:
                seed_num = sum(ord(c) for c in order_id)
                if order['kind'] == 'flight':
                    seat_col = 'A' if seat_pref == 'window' else ('C' if seat_pref == 'aisle' else 'F')
                    seat_no = f'{10 + (seed_num % 18)}{seat_col}'
                    gate = f'B{12 + (seed_num % 16)}'
                    boarding = '起飞前40分钟开始登机'
                    label = '电子登机牌'
                else:
                    coach = 3 + (seed_num % 6)
                    seat_col = 'A' if seat_pref == 'window' else ('D' if seat_pref == 'aisle' else 'F')
                    seat_no = f'{coach:02d}车{8 + (seed_num % 10):02d}{seat_col}'
                    gate = f'检票口 {2 + (seed_num % 12)}A'
                    boarding = '发车前15分钟开始检票'
                    label = '电子客票凭证'

                meta = _safe_json(order.get('meta_json'), {})
                checkins[order_id] = {
                    'order_id': order_id,
                    'kind': order['kind'],
                    'label': label,
                    'seat_no': seat_no,
                    'gate': gate,
                    'boarding': boarding,
                    'verify_code': meta.get('verify_code') or _verify_code(order_id),
                    'checked_at': NOW_STR,
                    'passenger': order['passenger'],
                    'title': order['title'],
                    'travel_date': order['travel_date'],
                }
                conn.execute(
                    'UPDATE mobile_state SET checkin_orders_json = ? WHERE id = 1',
                    (json.dumps(checkins, ensure_ascii=False),),
                )
                conn.execute(
                    'UPDATE orders SET timeline = timeline || ? WHERE id = ?',
                    (f'|{NOW_STR} 手机端在线值机选座成功（{seat_no}，{gate}）', order_id),
                )
                conn.execute(
                    'INSERT INTO notifications (title, category, content, sent_at, is_read, order_id, deleted) '
                    'VALUES (?,?,?,?,0,?,0)',
                    (
                        f"在线值机成功：{order['title']}（座位 {seat_no}）",
                        '出行贴士',
                        f"您的订单 {order_id} 已完成在线选座/值机，座位号 {seat_no}，{gate}，{boarding}。",
                        NOW_STR,
                        order_id,
                    ),
                )
                conn.commit()
            snap = _get_sync_snapshot(conn)
            bp = checkins[order_id]
        finally:
            conn.close()

        return jsonify({
            'ok': True,
            'boarding_pass': bp,
            'unread_count': snap['unread_count'],
        })

    @app.post('/api/mobile/orders/<ident>/cancel')
    def api_mobile_cancel_order(ident):
        conn = connect()
        try:
            row = conn.execute('SELECT * FROM orders WHERE id = ? AND deleted = 0', (ident,)).fetchone()
            if not row:
                return jsonify({'ok': False, 'error': '订单不存在'}), 404
            order = dict(row)
            if order['status'] != '待出行':
                return jsonify({'ok': False, 'error': '仅待出行订单支持取消'}), 409
            fee = 0 if order['kind'] in ('hotel', 'ticket', 'car') else 20
            fee_note = '免费取消' if fee == 0 else f'手续费 ¥{fee}'
            refund_amt = max(0, float(order['total']) - fee)
            conn.execute(
                'UPDATE orders SET status = ?, timeline = timeline || ? WHERE id = ? AND status = ?',
                ('已取消', f'|{NOW_STR} 手机端申请取消订单（{fee_note}，预计原路退回 ¥{refund_amt:g}）', ident, '待出行'),
            )
            conn.execute(
                'INSERT INTO notifications (title, category, content, sent_at, is_read, order_id, deleted) '
                'VALUES (?,?,?,?,0,?,0)',
                (
                    f"订单取消确认：{order['title']}（{ident}）",
                    '订单提醒',
                    f"您的订单 {ident} 已取消（{fee_note}），预计退款 ¥{refund_amt:g} 将原路退回您的支付账户。",
                    NOW_STR,
                    ident,
                ),
            )
            conn.commit()
            snap = _get_sync_snapshot(conn)
        finally:
            conn.close()

        return jsonify({
            'ok': True,
            'id': ident,
            'status': '已取消',
            'refund_amount': refund_amt,
            'upcoming_count': snap['upcoming_count'],
            'unread_count': snap['unread_count'],
        })

    @app.post('/api/mobile/orders/<ident>/pay')
    def api_mobile_pay_order(ident):
        conn = connect()
        try:
            row = conn.execute('SELECT * FROM orders WHERE id = ? AND deleted = 0', (ident,)).fetchone()
            if not row:
                return jsonify({'ok': False, 'error': '订单不存在'}), 404
            order = dict(row)
            if order['status'] != '待支付':
                return jsonify({'ok': False, 'error': '订单已支付或状态已变更'}), 409
            conn.execute(
                'UPDATE orders SET status = ?, timeline = timeline || ? WHERE id = ? AND status = ?',
                ('待出行', f'|{NOW_STR} 手机端在线支付成功 ¥{order["total"]:g}', ident, '待支付'),
            )
            conn.commit()
            snap = _get_sync_snapshot(conn)
        finally:
            conn.close()
        return jsonify({
            'ok': True,
            'id': ident,
            'status': '待出行',
            'upcoming_count': snap['upcoming_count'],
            'unread_count': snap['unread_count'],
        })

    @app.get('/api/mobile/sync-status')
    def api_mobile_sync_status():
        conn = connect()
        try:
            snap = _get_sync_snapshot(conn)
        finally:
            conn.close()
        return jsonify({
            'orders_count': snap['orders_count'],
            'upcoming_count': snap['upcoming_count'],
            'unread_count': snap['unread_count'],
            'points': snap['points'],
            'favorites_count': snap['favorites_count'],
            'daily_signed_in': snap['daily_signed_in'],
            'latest_order': snap['latest_order'],
        })

    # ------------------------------------------------------------------
    # 9b. 移动端内聚子页（杜绝从 /m 逃逸到无返回键的 PC 路由）
    # ------------------------------------------------------------------
    @app.get('/m/orders/<ident>')
    def mobile_order_detail(ident):
        conn = connect()
        try:
            row = conn.execute('SELECT * FROM orders WHERE id = ? AND deleted = 0', (ident,)).fetchone()
            snap = _get_sync_snapshot(conn)
        finally:
            conn.close()
        order = None
        timeline = []
        if row:
            order = dict(row)
            kind_map = {'hotel': '酒店', 'flight': '机票', 'train': '火车票', 'ticket': '门票', 'car': '用车', 'vacation': '度假', 'bus': '汽车票', 'ferry': '船票'}
            order['kind_label'] = kind_map.get(order.get('kind', ''), '行程')
            timeline = [s.strip() for s in str(order.get('timeline') or '').split('|') if s.strip()]
        return render_template(
            'mobile_order_detail.html',
            page_title='订单详情 - 携程旅行',
            page_heading='订单详情',
            back_href='/m/my',
            active_tab='trips',
            unread_count=snap['unread_count'],
            sync=snap,
            order=order,
            timeline=timeline,
        )

    install_account(app, connect, _base_ctx, _load_passengers, _verify_code)

    # ------------------------------------------------------------------
    # 10. 双端联动同屏工作台 (/dual)
    # ------------------------------------------------------------------
    @app.get('/dual')
    def dual_studio():
        conn = connect()
        try:
            snap = _get_sync_snapshot(conn)
        finally:
            conn.close()
        return render_template('dual_studio.html', sync=snap)
