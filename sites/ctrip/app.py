import shutil
import sqlite3
import sys
from collections import deque
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
try:
    from flask import Flask, jsonify, redirect, render_template, request, send_from_directory, session
except ImportError:
    sys.path.insert(0, str(BASE / 'vendor'))
    from flask import Flask, jsonify, redirect, render_template, request, send_from_directory, session
import search_history
from rail_catalog import entries as rail_entries

SEED = BASE / 'seed.db'
DB = BASE / 'instance.db'
UNMATCHED_SEARCH_FIXTURE = 'NO_MATCH_987654321'
app = Flask(__name__)
app.secret_key = 'ctrip-local-session-secret'
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
RUNTIME_AUDITS = deque(maxlen=256)


def connect():
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    return connection


def initialize():
    if not SEED.exists():
        from tools.build_all_seeds import build
        build()
    if not DB.exists():
        shutil.copyfile(SEED, DB)


initialize()
search_history.initialize()


@app.after_request
def isolation(response):
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; img-src 'self' data:; font-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
        "form-action 'self'; frame-src 'self'; object-src 'none'; base-uri 'self'"
    )
    response.headers['X-Content-Type-Options'] = 'nosniff'
    is_static_media = request.path.startswith('/assets/') and not request.path.endswith(('.js', '.css'))
    response.headers['Cache-Control'] = 'public, max-age=3600' if is_static_media else 'no-store'
    return response


@app.get('/')
def home():
    return render_template('capture-home.html')


@app.get('/guides/shanghai')
def shanghai_guide():
    return _render_attraction_guide('capture-shanghai-guide.html')


@app.get('/guides/shanghai/disneyland')
def shanghai_disneyland():
    return render_template('capture-shanghai-disneyland.html')


@app.get('/guides/shanghai/oriental-pearl')
def shanghai_oriental_pearl():
    return render_template('capture-shanghai-oriental-pearl.html')


def _render_attraction_guide(template):
    html = render_template(template)
    if template == 'capture-shanghai-guide.html':
        html = html.replace(
            'data-source-href="https://you.ctrip.com/sight/shanghai2/762.html?poiType=3">',
            'data-source-href="https://you.ctrip.com/sight/shanghai2/762.html?poiType=3" href="/attractions/shanghai/oriental-pearl">',
        )
    html = html.replace('/guides/shanghai/disneyland', '/attractions/shanghai/disneyland')
    return html.replace('/guides/shanghai', '/attractions/shanghai')


@app.get('/attractions/shanghai')
def attraction_shanghai():
    return _render_attraction_guide('capture-shanghai-guide.html')


@app.get('/attractions/shanghai/disneyland')
def attraction_shanghai_disneyland():
    return _render_attraction_guide('capture-shanghai-disneyland.html')


@app.get('/attractions/shanghai/oriental-pearl')
def attraction_shanghai_oriental_pearl():
    return render_template('capture-shanghai-oriental-pearl.html')


@app.get('/attractions/shanghai/wildlife-park')
def attraction_shanghai_wildlife_park():
    return render_template('capture-shanghai-wildlife-park.html')


@app.get('/guides/shanghai/zoo')
def shanghai_zoo_guide():
    return render_template('capture-shanghai-zoo.html')


@app.get('/attractions/shanghai/zoo')
def attraction_shanghai_zoo():
    return render_template('capture-shanghai-zoo.html')


@app.get('/api/account/order-menu')
def account_order_menu():
    return render_template('account-order-menu.html')


@app.get('/api/global-search/suggestions')
def global_search_suggestions():
    keyword = request.args.get('keyword', '').strip()
    history = search_history.entries()
    return render_global_search_suggestions(keyword, history, connect=connect)


@app.route('/api/global-search/history', methods=['GET', 'POST', 'DELETE'])
def global_search_history():
    if request.method == 'DELETE':
        search_history.clear()
    elif request.method == 'POST':
        payload = request.get_json(silent=True) or {}
        keyword = str(payload.get('keyword', '')).strip() if isinstance(payload, dict) else ''
        district = str(payload.get('district', '')).strip() if isinstance(payload, dict) else ''
        if not keyword:
            return jsonify({'status': 'invalid_keyword'}), 400
        search_history.remember(keyword, district)
    return jsonify({'entries': search_history.entries()})


@app.get('/favicon.ico')
def favicon():
    return redirect('/assets/official/f0a4f00a25edf29fe7176214.ico')


@app.get('/trains')
def trains():
    scope = request.args.get('scope') or request.args.get('region')
    tab = request.args.get('tab')
    if tab == 'timetable':
        service = request.args.get('service', '').strip().upper()
        rows = [r for r in rail_entries() if service in r['service'].upper()]
        return render_template('capture-train-home.html', rail_tab=tab, timetable=rows, service=service)
    rail_tab = scope if scope in ('intl', 'domestic') else 'booking'
    return render_template('capture-train-home.html', rail_tab=rail_tab)


@app.get('/trainbooking/shanghai-beijing')
def trainbooking_shanghai_beijing():
    return redirect('/trains/results?origin=%E4%B8%8A%E6%B5%B7&destination=%E5%8C%97%E4%BA%AC&date=2026-11-04&trip=oneway')


@app.route('/_reset', methods=['GET', 'POST'])
@app.post('/api/reset')
def reset():
    shutil.copyfile(SEED, DB)
    search_history.reset()
    session.clear()
    if request.path == '/api/reset':
        return jsonify({'status': 'reset', 'seed': 'identical'})
    return redirect('/orders')


@app.get('/_health')
def health():
    return jsonify({
        'status': 'ok',
        'site': 'ctrip',
        'site_id': 'ctrip',
        'clock': '2026-11-04T09:00:00+08:00',
    })


@app.route('/api/runtime-audit', methods=['GET', 'POST'])
def runtime_audit():
    if request.method == 'POST':
        payload = request.get_json()
        if not isinstance(payload, dict):
            return jsonify({'status': 'invalid'}), 400
        RUNTIME_AUDITS.append(payload)
        return jsonify({'status': 'recorded'})
    return jsonify(list(RUNTIME_AUDITS))


@app.get('/assets/<path:name>')
def asset(name):
    return send_from_directory(BASE / 'assets', name)


from account import install as install_account
install_account(app, connect)
from workflows import install
install(app, connect)
from hotels import install as install_hotels
install_hotels(app, connect)
from vacations import install as install_vacations
install_vacations(app, connect)
from ai_planner import install as install_ai_planner
install_ai_planner(app, connect)
from gifts import install as install_gifts
install_gifts(app, connect)
from support import install as install_support
install_support(app, connect)
from airport_guides import install as install_airport_guides
install_airport_guides(app)
from guides_extra import install as install_guides_extra, render_global_search_suggestions
install_guides_extra(app, connect)
from pc_verticals import install as install_pc_verticals
install_pc_verticals(app, connect)
from corporate import install as install_corporate
install_corporate(app, connect)
from mobile import install as install_mobile
install_mobile(app, connect)
from v4_pages import install as install_v4_pages
install_v4_pages(app, connect)

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=False)
