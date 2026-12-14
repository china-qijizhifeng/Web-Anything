"""Mobile account pages. Extra tables are created on demand after a site reset."""
from contextlib import closing
import json
import re
from urllib.parse import urlencode

from flask import abort, redirect, render_template, request, url_for


def ensure_history(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_history(
        kind TEXT, item TEXT, title TEXT, image TEXT, city TEXT, UNIQUE(kind,item))""")


def install_account(app, connect, base_ctx, load_passengers, verify_code):
    def page(template, heading, home=False, **data):
        ctx = base_ctx(connect, 'home' if home else 'my', heading + ' - 携程旅行')
        return render_template(template, **ctx, page_heading=heading,
                               back_href='/m' if home else '/m/my', **data)

    def rows(sql, *args):
        with closing(connect()) as db:
            return db.execute(sql, args).fetchall()

    @app.get('/m/ai-planner')
    def mobile_ai_planner():
        guides = rows('SELECT * FROM travel_guides ORDER BY review_count DESC')
        city = request.args.get('city', '上海')
        guide = next((g for g in guides if g['city'] == city), guides[0])
        days = min(5, max(2, request.args.get('days', 3, type=int)))
        plans = json.loads(guide['itinerary_json'])
        # Split longer days at afternoon breaks for a slower pace.
        while len(plans) < days:
            i = max(range(len(plans)), key=lambda i: len(plans[i].get('afternoon', '')))
            day = plans[i]
            plans.insert(i+1, dict(title=day.pop('afternoon'), evening=day.pop('evening', '')))
        return page('mobile_ai_planner.html', 'AI行程规划', True, guide=guide,
                    cities=[g['city'] for g in guides], selected_city=guide['city'],
                    days=days, itinerary=plans[:days])

    @app.get('/m/wallet')
    def mobile_wallet():
        return page('mobile_wallet.html', '我的钱包', wallet=rows('SELECT * FROM user_wallet_state WHERE id=1')[0])

    @app.get('/m/service')
    def mobile_service():
        corporate = request.args.get('tab') == 'corporate'
        q = request.args.get('q', '').strip()
        faqs = rows("""SELECT * FROM help_faqs WHERE instr(title||keywords||summary, ?)>0
                       ORDER BY is_hot DESC, helpful_yes DESC LIMIT 12""", q)
        return page('mobile_service.html', '企业商旅' if corporate else '在线客服',
                    corporate=corporate, faqs=faqs, q=q)

    @app.get('/m/vip')
    def mobile_vip():
        return page('mobile_vip.html', '会员中心', tab=request.args.get('tab', 'benefits'),
                    upgrades=rows('SELECT * FROM hotels WHERE score>=4.8 ORDER BY score DESC LIMIT 4'))

    @app.get('/m/favorites')
    def mobile_favorites():
        items = [dict(r) for r in rows('SELECT * FROM favorites ORDER BY id DESC')]
        for item in items:
            if item['item_type'] == 'hotel':
                item['link'] = '/m/hotels/' + item['item_id']
            else:
                origin, _, dest = item['title'].partition('→')
                item['link'] = '/m/flights?' + urlencode(dict(origin=origin.strip(), destination=dest.strip()))
        return page('mobile_favorites.html', '我的收藏', favorites=items)

    @app.route('/m/history', methods=['GET', 'POST'])
    def mobile_history():
        with closing(connect()) as db, db:
            ensure_history(db)
            if request.method == 'POST':
                db.execute('DELETE FROM mobile_history')
                return redirect('/m/history')
            visits = db.execute('SELECT * FROM mobile_history ORDER BY rowid DESC').fetchall()
        return page('mobile_history.html', '浏览历史', visits=visits)

    @app.get('/m/points')
    def mobile_points():
        return page('mobile_points.html', '我的积分',
                    ledger=rows('SELECT * FROM user_points_ledger ORDER BY created_at DESC,id DESC'))

    @app.route('/m/coupons', methods=['GET', 'POST'])
    def mobile_coupons():
        error = ''
        if request.method == 'POST':
            code = request.form.get('code', '').strip().upper()
            with closing(connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                if code != 'CTRIP50':
                    error = '兑换码无效，请核对后重试'
                elif db.execute('SELECT 1 FROM user_coupons WHERE code=?', (code,)).fetchone():
                    error = '此券码已兑换，请在券包查看'
                else:
                    db.execute("""INSERT INTO user_coupons(code,title,amount,min_spend,scope,expires_at)
                                  VALUES(?, '会员酒店立减券',50,399,'酒店','2026-12-31')""", (code,))
                    db.execute('UPDATE user_profile SET coupons_count=coupons_count+1 WHERE id=1')
                    return redirect('/m/coupons')
        coupons = rows('SELECT * FROM user_coupons ORDER BY id DESC')
        return page('mobile_coupons.html', '优惠券', coupons=coupons, error=error,
                    status=request.args.get('status', 'unused'))

    @app.route('/m/passengers', methods=['GET', 'POST'])
    def mobile_passengers():
        error = ''
        with closing(connect()) as db, db:
            if request.method == 'POST':
                form = request.form
                if 'delete' in form:
                    ensure_family(db)
                    db.execute('DELETE FROM frequent_passengers WHERE id=?', (form['delete'],))
                    db.execute("""DELETE FROM mobile_family WHERE passenger=?""", (form['delete'],))
                    return redirect('/m/passengers')
                name, kind, number, phone = [form.get(k, '').strip() for k in ('name','id_type','id_number','phone')]
                if not (2 <= len(name) <= 40 and re.fullmatch(r'1[0-9]{10}', phone)):
                    error = '请填写姓名和 11 位手机号'
                elif kind not in ('身份证','护照') or not re.fullmatch(
                        r'[0-9]{17}[0-9Xx]' if kind == '身份证' else r'[A-Za-z0-9]{5,20}', number):
                    error = '请核对证件类型和号码'
                elif db.execute('SELECT 1 FROM frequent_passengers WHERE upper(id_number)=?', (number.upper(),)).fetchone():
                    error = '此证件已添加'
                else:
                    db.execute('INSERT INTO frequent_passengers(name,id_type,id_number,phone,is_default) VALUES(?,?,?,?,0)',
                               (name, kind, number.upper(), phone))
                    return redirect('/m/passengers')
            passengers = load_passengers(db)
        return page('mobile_passengers.html', '常用信息', passengers=passengers, error=error)

    @app.get('/m/vouchers')
    def mobile_vouchers():
        return page('mobile_vouchers.html', '报销凭证', invoices=rows('SELECT * FROM user_invoices'),
                    orders=rows("SELECT * FROM orders WHERE deleted=0 AND status='已完成'"))

    @app.get('/m/gift-cards')
    def mobile_gift_cards():
        return page('mobile_gift_cards.html', '携程礼品卡', cards=rows('SELECT * FROM gift_cards ORDER BY sales_rank'))

    @app.route('/m/checklist', methods=['GET','POST'])
    def mobile_checklist():
        with closing(connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS mobile_packing(label TEXT PRIMARY KEY, done INTEGER DEFAULT 0)')
            db.executemany('INSERT OR IGNORE INTO mobile_packing(label) VALUES(?)',
                           [(s,) for s in ('身份证或护照','车票与登机凭证','酒店确认单','充电器与充电宝','洗漱用品','常用药品')])
            if request.method == 'POST':
                label = request.form.get('add','').strip()[:40]
                if label:
                    db.execute('INSERT OR IGNORE INTO mobile_packing(label) VALUES(?)', (label,))
                else:
                    db.execute('UPDATE mobile_packing SET done=1-done WHERE label=?', (request.form.get('toggle'),))
                return redirect('/m/checklist')
            items = db.execute('SELECT * FROM mobile_packing ORDER BY rowid').fetchall()
        return page('mobile_checklist.html', '出行清单', items=items)

    @app.route('/m/cart', methods=['GET','POST'])
    def mobile_cart():
        with closing(connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS mobile_cart(hotel INTEGER PRIMARY KEY)')
            if request.method == 'POST':
                if 'add' in request.form:
                    db.execute('INSERT OR IGNORE INTO mobile_cart SELECT id FROM hotels WHERE id=?',(request.form['add'],))
                else:
                    db.execute('DELETE FROM mobile_cart WHERE hotel=?',(request.form.get('remove'),))
                return redirect('/m/cart')
            hotels = db.execute('SELECT * FROM hotels JOIN mobile_cart ON hotel=id').fetchall()
        return page('mobile_cart.html', '旅行购物车', hotels=hotels)

    @app.route('/m/settings', methods=['GET','POST'])
    def mobile_settings():
        with closing(connect()) as db, db:
            if request.method == 'POST':
                db.execute('UPDATE user_wallet_state SET safety_nopwd=1-safety_nopwd WHERE id=1')
                return redirect('/m/settings')
            enabled = db.execute('SELECT safety_nopwd FROM user_wallet_state WHERE id=1').fetchone()[0]
        return page('mobile_settings.html', '设置', enabled=enabled)

    @app.route('/m/profile', methods=['GET','POST'])
    def mobile_profile():
        if request.method == 'POST':
            name = request.form.get('nickname','').strip()
            if 1 <= len(name) <= 12:
                with closing(connect()) as db, db:
                    db.execute('UPDATE user_profile SET nickname=? WHERE id=1',(name,))
                return redirect('/m/profile')
        return page('mobile_profile.html', '个人主页')

    @app.route('/m/elder-card', methods=['GET','POST'])
    def mobile_elder_card():
        with closing(connect()) as db, db:
            ensure_family(db)
            if request.method == 'POST':
                db.execute('DELETE FROM mobile_family')
                db.execute('INSERT INTO mobile_family SELECT id FROM frequent_passengers WHERE id=?',(request.form.get('id'),))
                return redirect('/m/elder-card')
            selected = db.execute('SELECT passenger FROM mobile_family').fetchone()
            passengers = load_passengers(db)
        return page('mobile_elder_card.html', '老友亲情卡', passengers=passengers, selected=selected and selected[0])

    def ensure_family(db):
        db.execute('CREATE TABLE IF NOT EXISTS mobile_family(passenger INTEGER PRIMARY KEY)')

    @app.get('/m/scan')
    def mobile_scan():
        code = request.args.get('code','').strip().upper().replace(' ','')
        if code:
            for order in rows('SELECT id,meta_json FROM orders WHERE deleted=0'):
                verify = json.loads(order['meta_json'] or '{}').get('verify_code') or verify_code(order['id'])
                if code in (order['id'], verify.replace(' ','')):
                    return redirect(url_for('mobile_order_detail',ident=order['id']))
        return page('mobile_scan.html', '扫一扫', failed=bool(code))

    @app.get('/m/footprints')
    def mobile_footprints():
        return page('mobile_footprints.html', '旅行足迹', orders=rows(
            "SELECT * FROM orders WHERE deleted=0 AND status='已完成' ORDER BY travel_date DESC"))

    @app.get('/m/refunds')
    def mobile_refunds():
        return page('mobile_refunds.html', '退款与售后', orders=rows(
            "SELECT * FROM orders WHERE deleted=0 AND status IN ('已取消','待出行') ORDER BY status"))

    @app.get('/m/guides')
    def mobile_guides():
        guides = rows('SELECT * FROM travel_guides ORDER BY city')
        guide = next((g for g in guides if g['city'] == request.args.get('city','上海')), guides[0])
        return page('mobile_guides.html', '攻略与景点', True, guides=guides, guide=guide,
                    sights=json.loads(guide['sights_json']))

    @app.get('/m/map')
    def mobile_map():
        return page('mobile_map.html', '景点地址', True, cities=rows('SELECT DISTINCT city FROM scenic_tickets'),
                    places=rows('SELECT * FROM scenic_tickets WHERE city=? ORDER BY heat DESC',request.args.get('city','上海')))

    @app.get('/m/finance/bank-offers')
    def mobile_bank():
        return page('mobile_bank.html','银行优惠', offers=rows(
            "SELECT * FROM user_coupons WHERE status='unused' AND instr(title,'银行')>0"),
            faqs=rows("SELECT * FROM help_faqs WHERE category='支付帮助'"))

    @app.get('/m/finance/<product>')
    def mobile_finance(product):
        products = {'naquhua':('拿去花',100000,6),'business':('生意人贷',1000000,24),'credit':('信用贷',200000,12)}
        if product not in products:
            abort(404)
        title,limit,period = products[product]
        amount = min(limit, max(1, request.args.get('amount',limit,type=int)))
        months = min(36, max(1, request.args.get('months',period,type=int)))
        return page('mobile_finance.html',title,amount=amount,months=months,limit=limit)

    @app.get('/m/community/hot')
    def mobile_hot():
        return page('mobile_hot.html','旅行热点',True, guides=rows('SELECT * FROM travel_guides ORDER BY review_count DESC'))

    @app.route('/m/community/creator', methods=['GET','POST'])
    def mobile_creator():
        with closing(connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS mobile_drafts(id INTEGER PRIMARY KEY,body TEXT)')
            if request.method == 'POST':
                body = request.form.get('body','').strip()[:2000]
                if body:
                    db.execute('INSERT INTO mobile_drafts(body) VALUES(?)',(body,))
                return redirect('/m/community/creator')
            drafts = db.execute('SELECT * FROM mobile_drafts ORDER BY id DESC').fetchall()
        return page('mobile_creator.html','创作中心',drafts=drafts)

    @app.get('/m/community/topics')
    def mobile_topics():
        return page('mobile_topics.html','冬季反向游',guides=rows(
            "SELECT * FROM travel_guides WHERE instr(best_season,'冬') OR city IN ('三亚','厦门','广州')"))

    @app.get('/m/community/tasks')
    def mobile_tasks():
        return page('mobile_tasks.html','有奖任务',activity=rows(
            "SELECT * FROM user_points_ledger WHERE delta>0 ORDER BY created_at DESC LIMIT 3"))

    @app.get('/m/community/new')
    def mobile_new():
        return page('mobile_new.html','新手福利',claimed=bool(rows("SELECT 1 FROM user_coupons WHERE code='CTRIP50'")))
