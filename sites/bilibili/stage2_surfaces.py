"""Dedicated community workflows, backed by the same deterministic SQLite store."""
from __future__ import annotations
import time
from contextlib import contextmanager
from pathlib import Path
from flask import abort, jsonify, render_template, request
from db import get_conn
from ogv import LABELS, present
from urllib.parse import urlencode
from captured_data import load_captured_catalog

ROOT = Path(__file__).resolve().parent
PROJECTS = [
    dict(id='poetry', title='大山的孩子会写诗', organization='是光四季', description='为三至八年级乡村教师提供诗歌课程包与培训，让孩子拥有情感表达的渠道。'),
    dict(id='treasure', title='流动儿童的宝藏小屋', organization='上海联劝公益基金会', description='为流动儿童提供安全、有趣的空间，以陪伴支持快乐成长。'),
    dict(id='egg', title='给孩子送一个鸡蛋', organization='上海联劝公益基金会', description='在学期内每个上学日为中西部乡村学龄前儿童提供一个鸡蛋，改善儿童营养。'),
]

@contextmanager
def database():
    conn=get_conn()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def register_stage2(app, current_user, manga_catalog):
    def user_or_abort(conn):
        user = current_user(conn)
        if not user: abort(401)
        return user

    @app.get('/app')
    def app_download():
        platforms = {'macOS': ('桌面端', '/desktop', '键盘快捷键、离线缓存与独立窗口'), 'Windows': ('桌面端', '/desktop', '大屏观看、清晰度切换与播放历史'), 'iOS': ('移动端', '/m', '竖屏推荐、动态消息与随手收藏'), 'Android': ('移动端', '/m', '移动播放、稍后再看与跨端同步'), 'TV': ('三端联动', '/triple', '大屏浏览与共享观看进度')}
        platform = request.args.get('platform','macOS')
        if platform not in platforms: platform='macOS'
        return render_template('app_download.html', platforms=platforms, platform=platform, selected=platforms[platform])

    @app.get('/love')
    def love_charity():
        with database() as conn:
            counts = dict(conn.execute('SELECT project_id,count(*) FROM charity_donations GROUP BY project_id'))
            user = current_user(conn)
            history = [dict(r) for r in conn.execute('SELECT * FROM charity_donations WHERE uid=? ORDER BY id DESC', (user['uid'] if user else 0,))]
        return render_template('love_charity.html', projects=PROJECTS, counts=counts, donation_history=history)

    @app.post('/api/love/donate')
    def donate():
        project = str((request.get_json(silent=True) or request.form).get('project_id','poetry'))
        if project not in {p['id'] for p in PROJECTS}: abort(400)
        with database() as conn:
            user = user_or_abort(conn)
            if conn.execute('UPDATE users SET coins=coins-1 WHERE uid=? AND coins>=1',(user['uid'],)).rowcount != 1:
                return jsonify(ok=False,error='硬币余额不足'),400
            conn.execute('INSERT INTO charity_donations(uid,project_id,created_at) VALUES (?,?,?)',(user['uid'],project,int(time.time())))
            count=conn.execute('SELECT count(*) FROM charity_donations WHERE project_id=?',(project,)).fetchone()[0]
            return jsonify(ok=True,count=count)

    @app.get('/h')
    def album_gallery():
        catalog=load_captured_catalog()['verticals']
        kind=request.args.get('kind','all')
        items=[]; seen=set()
        for vertical in ['opus','anime','documentary','manga']:
            genre='photography' if vertical=='documentary' else 'artwork'
            for item in catalog.get(vertical,[]):
                if item['cover'] not in seen and (kind=='all' or kind==genre):
                    seen.add(item['cover']); items.append(dict(item,genre=genre))
        page=max(1,request.args.get('page',1,type=int) or 1); pages=max(1,(len(items)+23)//24); page=min(page,pages)
        return render_template('album_gallery.html', artworks=items[(page-1)*24:page*24],kind=kind,page=page,pages=pages,total=len(items))

    @app.get('/bubble')
    @app.get('/bubble/home/<bubble_id>')
    @app.get('/festival')
    def bubble_station(bubble_id=None):
        channel = request.args.get('channel') or ('舞蹈' if request.path=='/festival' else '音乐')
        with database() as conn:
            channels=[r[0] for r in conn.execute('SELECT DISTINCT channel FROM videos ORDER BY channel')]
            if bubble_id in channels: channel=bubble_id
            videos=[dict(r) for r in conn.execute('SELECT * FROM videos WHERE channel=? ORDER BY views DESC LIMIT 18',(channel,))]
            posts=[dict(r) for r in conn.execute('SELECT d.*,u.uname FROM dynamics d JOIN users u ON u.uid=d.uid JOIN videos v ON v.bvid=d.bvid WHERE v.channel=? ORDER BY d.id DESC LIMIT 8',(channel,))]
        return render_template('bubble_station.html',station_channel=channel,station_channels=channels,station_videos=videos,station_posts=posts,is_festival=request.path=='/festival')

    @app.get('/link')
    @app.get('/link/p/center/index')
    def live_link_center():
        with database() as conn:
            user=current_user(conn)
            room=conn.execute('SELECT * FROM live_host_rooms WHERE uid=?',(user['uid'] if user else 0,)).fetchone()
            count=conn.execute('SELECT count(*) FROM live_danmaku WHERE room_id=?',(room['room_id'] if room else '',)).fetchone()[0]
        return render_template('live_link_center.html',host_room=dict(room) if room else None,danmaku_total=count)

    @app.post('/api/link/room')
    def update_room():
        data=request.get_json(silent=True) or request.form
        title=str(data.get('title','')).strip()
        if not 1<=len(title)<=80: return jsonify(ok=False,error='房间标题应为 1–80 字'),400
        with database() as conn:
            user=user_or_abort(conn)
            conn.execute('INSERT INTO live_host_rooms(uid,room_id,title,area) VALUES (?,?,?,?) ON CONFLICT(uid) DO UPDATE SET title=excluded.title,area=excluded.area',(user['uid'],'local'+str(user['uid']),title,str(data.get('area','娱乐'))[:20]))
        return jsonify(ok=True)

    @app.get('/html/aboutUs.html')
    @app.get('/html/<path:html_page>')
    def about_us(html_page='aboutUs.html'):
        return render_template('about_us.html',guidelines='about' not in html_page.lower())

    @app.get('/catalog/<vertical>/<item_id>')
    def captured_detail(vertical,item_id):
        item=next((x for x in load_captured_catalog()['verticals'].get(vertical,[]) if x['id']==item_id),None)
        if not item: abort(404)
        with database() as conn:
            # Related results are visibly separate, never pretend the capture plays an unrelated video.
            videos=[dict(r) for r in conn.execute('SELECT * FROM videos WHERE title LIKE ? LIMIT 6',('%'+item['title'][:6]+'%',))]
        back = "/" + vertical
        if vertical in LABELS:
            item = present(item)
            origin = request.args.get("from")
            if origin in {"focus", "featured", "ranking"}:
                back += "#" + origin
            else:
                params = {k: request.args[k] for k in ("filter", "catalog_q", "page") if k in request.args}
                back += ("?" + urlencode(params) if params else "") + "#catalog"
        return render_template('captured_detail.html', item=item, vertical=vertical,
                               related_videos=videos, back=back)

    @app.post('/api/opus/<opus_id>/like')
    def opus_like(opus_id):
        with database() as conn:
            user=user_or_abort(conn)
            if not conn.execute('SELECT 1 FROM opus_posts WHERE id=?',(opus_id,)).fetchone(): abort(404)
            exists=conn.execute('SELECT 1 FROM opus_likes WHERE opus_id=? AND uid=?',(opus_id,user['uid'])).fetchone()
            if exists: conn.execute('DELETE FROM opus_likes WHERE opus_id=? AND uid=?',(opus_id,user['uid']))
            else: conn.execute('INSERT INTO opus_likes VALUES (?,?)',(opus_id,user['uid']))
            count=conn.execute('SELECT count(*) FROM opus_likes WHERE opus_id=?',(opus_id,)).fetchone()[0]
        return jsonify(ok=True,liked=not bool(exists),likes=count)

    @app.post('/api/opus/<opus_id>/comment')
    def opus_comment(opus_id):
        content=str((request.get_json(silent=True) or request.form).get('content','')).strip()
        if not content or len(content)>2000: return jsonify(ok=False,error='请输入 1–2000 字评论'),400
        with database() as conn:
            user=user_or_abort(conn)
            if not conn.execute('SELECT 1 FROM opus_posts WHERE id=?',(opus_id,)).fetchone(): abort(404)
            cur=conn.execute('INSERT INTO opus_comments(opus_id,uid,content,created_at) VALUES (?,?,?,?)',(opus_id,user['uid'],content,int(time.time())))
        return jsonify(ok=True,id=cur.lastrowid)

    @app.post('/api/creator/delete/<bvid>')
    def creator_delete(bvid):
        with database() as conn:
            user=user_or_abort(conn)
            row=conn.execute('SELECT owner_mid FROM videos WHERE bvid=?',(bvid,)).fetchone()
            if not row: abort(404)
            if row['owner_mid']!=user['uid']: abort(403)
            conn.execute('DELETE FROM comment_likes WHERE comment_id IN (SELECT id FROM comments WHERE bvid=?)',(bvid,))
            for table in ['videos','video_frames','danmaku','comments','user_video_actions','favorite_items','watch_history','offline_caches']:
                conn.execute(f'DELETE FROM {table} WHERE bvid=?',(bvid,))
            conn.execute('UPDATE dynamics SET bvid=NULL WHERE bvid=?',(bvid,))
        return jsonify(ok=True)

    @app.post('/api/manga/shelf/<mc_id>')
    def manga_shelf(mc_id):
        if mc_id not in {x['mc_id'] for x in manga_catalog()}: abort(404)
        data=request.get_json(silent=True) or request.form
        try: chapter=max(1,min(999,int(data.get('chapter',1))))
        except (TypeError,ValueError): abort(400)
        with database() as conn:
            user=user_or_abort(conn)
            conn.execute('INSERT INTO manga_shelf VALUES (?,?,?,?) ON CONFLICT(uid,mc_id) DO UPDATE SET chapter=excluded.chapter,updated_at=excluded.updated_at',(user['uid'],mc_id,chapter,int(time.time())))
        return jsonify(ok=True)

    def manga_data():
        return manga_catalog()

    @app.get('/manga/classify')
    def manga_classify():
        genre=request.args.get('genre','全部')
        state=request.args.get('state','全部')
        sort=request.args.get('sort','default')
        items=manga_data()
        filtered=[x for x in items if (genre=='全部' or x['genre']==genre) and (state=='全部' or ((('共 ' in x['status'] or '完结' in x['status']) if state=='完结' else '更新至' in x['status'])))]
        if sort=='rank': filtered.sort(key=lambda x:x.get('captured_rank') or 10000)
        return render_template('manga_classify.html',manga_list=filtered,genre=genre,state=state,sort=sort,genres=sorted({x['genre'] for x in items}))

    @app.get('/manga/ranking')
    def manga_ranking():
        items=sorted([x for x in manga_data() if x.get('captured_rank')],key=lambda x:x['captured_rank'])
        return render_template('manga_ranking.html',manga_list=items)

    @app.get('/manga/updates')
    def manga_updates():
        return render_template('manga_updates.html',manga_list=manga_data(),weekdays=['周一','周二','周三','周四','周五','周六','周日'])

    @app.get('/manga/account-center')
    def manga_account():
        with database() as conn:
            user=current_user(conn)
            shelf={r['mc_id']:dict(r) for r in conn.execute('SELECT * FROM manga_shelf WHERE uid=? ORDER BY updated_at DESC',(user['uid'] if user else 0,))}
        items=[dict(x,chapter=shelf[x['mc_id']]['chapter']) for x in manga_data() if x['mc_id'] in shelf]
        return render_template('manga_account.html',manga_list=items,recommendations=manga_data()[:8])

    @app.get('/manga/app-download')
    def manga_download():
        return render_template('manga_download.html')

    @app.get('/account/realname')
    def account_realname():
        return render_template('account_realname.html')

    @app.get('/account/answer')
    def account_answer():
        with database() as conn:
            user=current_user(conn)
            result=conn.execute('SELECT * FROM account_quiz WHERE uid=?',(user['uid'] if user else 0,)).fetchone()
        return render_template('account_answer.html',quiz_result=result)

    @app.post('/api/account/answer')
    def account_answer_submit():
        data=request.get_json(silent=True) or request.form
        score=sum(data.get(k)==v for k,v in {'respect':'yes','source':'yes','privacy':'no'}.items())
        with database() as conn:
            user=user_or_abort(conn)
            conn.execute('INSERT INTO account_quiz VALUES (?,?,?) ON CONFLICT(uid) DO UPDATE SET score=excluded.score,completed_at=excluded.completed_at',(user['uid'],score,int(time.time())))
        return jsonify(ok=True,score=score)

    @app.get('/passport')
    @app.get('/passport/account/security')
    def passport_security():
        with database() as conn:
            user=current_user(conn)
            sessions=conn.execute('SELECT count(*) FROM sessions WHERE uid=?',(user['uid'] if user else 0,)).fetchone()[0]
        return render_template('passport_security.html',session_count=sessions)

    @app.get('/game/jiazhang')
    def game_guardian():
        return render_template('game_guardian.html')

    @app.get('/game/kf')
    def game_support():
        return render_template('game_support.html')

    @app.get('/blackroom/notice')
    @app.get('/blackroom/notice/<subkind>')
    def blackroom_notice(subkind=None):
        notices = {
            'rules': ('新版社区公约', '共同维护友善弹幕环境。尊重原创、理性讨论、保护隐私；发现问题时使用举报渠道。'),
            'week4': ('十一月第四周风纪委员周报', '本期关注评论区刷屏与恶意引流。请围绕作品讨论，避免发布无关推广与重复内容。'),
            'week3': ('十一月第三周风纪委员周报', '本期关注弹幕交流。请避免人身攻击与刻意剧透，为其他观众保留完整观影体验。'),
            'comments': ('评论区治理公告', '对批量广告、引战与骚扰进行治理。可通过社区众裁了解争议内容的判断过程。'),
            'penalties': ('处罚条例说明', '按违规内容、影响与重复程度采取清理内容、限制互动与封禁等处理；公示页面展示处理原因。'),
        }
        if subkind is not None and subkind not in notices: abort(404)
        return render_template('blackroom_notice.html',notices=notices,selected=notices.get(subkind))

    @app.get('/customer-service/<topic>')
    def support_topic(topic):
        topics={
            'recover':('账号找回申诉','可通过绑定手机号、邮箱或安全中心进行账号核验与登录状态管理，如需协助可前往安全中心查看当前会话。','/passport','前往账号安全中心'),
            'phone':('绑定手机说明','修改真实绑定手机需通过官方账号安全中心完成验证。本地站点不收集手机号验证码或办理官方换绑。','/passport/account/security','查看安全中心'),
            'community':('社区违规反馈','请保留问题内容的位置与描述，避免二次传播隐私或攻击内容；可先阅读公约了解处理标准。','/html/community.html','阅读社区公约'),
            'appeal':('封禁处理说明','公示展示违规原因与处罚类型。真实账号的封禁申诉需通过官方客服提交，本地站点可浏览公示和众裁。','/blackroom/ban','浏览处理公示'),
        }
        if topic not in topics: abort(404)
        return render_template('support_topic.html',topic=topics[topic])
