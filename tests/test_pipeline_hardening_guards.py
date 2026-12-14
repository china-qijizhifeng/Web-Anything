"""Regression tests for systemic Web-Anything / Kakashi anti-fabrication,
risk-control triage, synthetic-template-echo detection, and multi-viewport gates.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PIPELINE = ROOT / "tools" / "coupled-pipeline"
for p in (str(SRC), str(PIPELINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from webanything.capture_quality import classify_source_snapshot_quality  # noqa: E402
import anti_laziness_gate as alg  # noqa: E402


def _load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_capture_quality_detects_risk_blocked_pages():
    # 1) Chinese CAPTCHA / slider risk page with substantial DOM text (must NOT be misclassified as ok!)
    res1 = classify_source_snapshot_quality(
        {
            "title": "安全验证 - 哔哩哔哩",
            "visible_text": "请完成安全验证，拖动滑块完成拼图以继续访问页面内容。您的当前环境存在异常访问风险。",
            "counts": {"headings": 1, "forms": 1, "visible_imgs": 4, "visible_links": 5, "buttons": 3},
        },
        url="https://www.bilibili.com/video/BV1xx",
        captured_headed=True,
    )
    assert res1["quality"] == "risk_blocked"
    assert res1["is_risk_blocked"] is True

    # 2) HTTP 412 / 429 rate-limit response
    res2 = classify_source_snapshot_quality(
        {"title": "412 Precondition Failed", "visible_text": "由于触发风控策略，请求被拦截", "http_status": 412},
        url="https://api.bilibili.com/x/v2/reply/main",
    )
    assert res2["quality"] == "risk_blocked"
    assert res2["is_risk_blocked"] is True

    # 3) Cloudflare / English human verification
    res3 = classify_source_snapshot_quality(
        {"title": "Just a moment...", "visible_text": "Verify you are human by completing the action below."},
        url="https://example.com/deals",
    )
    assert res3["quality"] == "risk_blocked"
    assert res3["is_risk_blocked"] is True

    # 4) Normal rich content page stays ok
    res4 = classify_source_snapshot_quality(
        {
            "title": "我们拍到了水下风暴 - bilibili",
            "visible_text": "影视飓风 1078.6万播放 南非沙丁鱼风暴实拍 精彩推荐 " * 10,
            "counts": {"headings": 5, "forms": 2, "visible_imgs": 20, "visible_links": 40, "buttons": 12},
        },
        url="https://www.bilibili.com/video/BV1c7GA6kEqN",
    )
    assert res4["quality"] == "ok"
    assert res4["is_risk_blocked"] is False


def test_fidelity_ledger_blocks_risk_pages_and_flags_fabrication(tmp_path: Path):
    fl = _load_mod("fl_risk_test", "tools/coupled-pipeline/fidelity_ledger.py")

    cand = tmp_path / "cand"
    cand.mkdir()
    (cand / "app.py").write_text(
        "from flask import Flask\n"
        "app = Flask(__name__)\n"
        "@app.route('/')\ndef home(): return 'ok'\n"
        "@app.route('/checkout')\ndef checkout(): return 'fabricated'\n",
        encoding="utf-8",
    )

    ev = tmp_path / "ev"
    routes_dir = ev / "authorized-browser-export" / "routes"
    graph_dir = ev / "web_graph"
    routes_dir.mkdir(parents=True)
    graph_dir.mkdir(parents=True)
    (graph_dir / "graph.json").write_text(json.dumps({"templates": [], "edges": []}), encoding="utf-8")
    (graph_dir / "coverage_report.json").write_text(json.dumps({}), encoding="utf-8")

    # Good home route
    (routes_dir / "home.json").write_text(
        json.dumps({"source_url": "https://shop.test/", "canonical_local_route": "/", "title": "Home", "visible_text": "Welcome " * 30}),
        encoding="utf-8",
    )
    (routes_dir / "home.source-visible.png").write_bytes(b"png")

    # Risk-blocked checkout route that an agent fabricated locally
    (routes_dir / "checkout.json").write_text(
        json.dumps({
            "source_url": "https://shop.test/checkout",
            "canonical_local_route": "/checkout",
            "title": "请完成人机验证",
            "visible_text": "请拖动滑块完成安全验证，检测到异常访问",
        }),
        encoding="utf-8",
    )
    (routes_dir / "checkout.source-visible.png").write_bytes(b"png")

    res = fl.build_fidelity_ledger(candidate_root=cand, evidence_dir=ev)
    led = res["ledger"]
    assert led["counts"]["risk_blocked"] == 1
    assert led["is_fully_1to1"] is False
    assert "/checkout" in led["do_not_fabricate_routes"]
    assert "/checkout" in led["fabricated_over_blocked_routes"]
    assert any(r["kind"] == "risk_blocked_human_recapture" for r in res["recapture_bundle"]["requests"])


def test_synthetic_template_echo_gate_detects_cloned_comments_and_passes_real(tmp_path: Path):
    # 1) Polluted DB with repeated DIY template comments across 12 videos -> MUST FAIL
    bad_db = tmp_path / "bad.db"
    with sqlite3.connect(bad_db) as conn:
        conn.execute("CREATE TABLE videos (bvid TEXT PRIMARY KEY, views INT)")
        conn.execute("CREATE TABLE comments (id INTEGER PRIMARY KEY, bvid TEXT, content TEXT)")
        for i in range(12):
            bv = f"BV1test0000{i:02d}"
            conn.execute("INSERT INTO videos VALUES (?, ?)", (bv, 10000 - i * 100))
            conn.execute("INSERT INTO comments(bvid, content) VALUES (?, ?)", (bv, "这个壳子要是能单独出就好了"))
            conn.execute("INSERT INTO comments(bvid, content) VALUES (?, ?)", (bv, f"第{i}条正常评论内容不同"))
    rep_bad = alg.check_no_synthetic_template_echo(bad_db, max_comment_repeat_entities=8)
    assert rep_bad["passed"] is False
    assert rep_bad["findings"][0]["code"] == "synthetic_template_echo"
    assert rep_bad["tables"]["comments"]["top_echo_entities"] == 12

    # 2) Clean DB with unique real comments per video -> MUST PASS
    good_db = tmp_path / "good.db"
    with sqlite3.connect(good_db) as conn:
        conn.execute("CREATE TABLE videos (bvid TEXT PRIMARY KEY, views INT)")
        conn.execute("CREATE TABLE comments (id INTEGER PRIMARY KEY, bvid TEXT, content TEXT)")
        for i in range(12):
            bv = f"BV1real0000{i:02d}"
            conn.execute("INSERT INTO videos VALUES (?, ?)", (bv, 10000 - i * 100))
            conn.execute("INSERT INTO comments(bvid, content) VALUES (?, ?)", (bv, f"视频{i}专属的真实观众点评，完全不重复"))
            conn.execute("INSERT INTO comments(bvid, content) VALUES (?, ?)", (bv, f"关于第{i}期实拍画面的具体反馈讨论"))
    rep_good = alg.check_no_synthetic_template_echo(good_db, max_comment_repeat_entities=8)
    assert rep_good["passed"] is True
    assert rep_good["findings"] == []


def test_preflight_browser_generic_desktop_escape_and_narrow_overlay_gates():
    """Verify preflight_browser catches /desktop shell escapes, floating overlays outside <video>,
    and collapsed narrow-viewport toolbar inputs on ANY Flask site, and passes once fixed.
    """
    from flask import Flask
    import threading
    from werkzeug.serving import make_server
    from playwright.sync_api import sync_playwright

    pb = _load_mod("pb_hardening_test", "tools/coupled-pipeline/preflight_browser.py")

    def _run_probe(app_obj):
        srv = make_server("127.0.0.1", 0, app_obj)
        port = srv.server_port
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                page = b.new_page(viewport={"width": 1280, "height": 800})
                ec = pb._probe_engine_closure(page, f"http://127.0.0.1:{port}", ["/", "/desktop"], app_obj, None, "POST")
                b.close()
                return ec
        finally:
            srv.shutdown()

    # 1) Bad app: /desktop leaks to /space/1, danmaku overlay floats outside video, input crushed to 10px at 900px
    bad_app = Flask("bad_surface")

    @bad_app.route("/")
    def _bad_home():
        return "<html><body><a href='/desktop'>PC</a></body></html>"

    @bad_app.route("/desktop")
    def _bad_desk():
        return (
            "<html><body>"
            "<a href='/space/1'>UP Space Leak</a>"
            "<a href='/desktop/video/1'>Open Video</a>"
            "</body></html>"
        )

    @bad_app.route("/desktop/video/1")
    def _bad_vid():
        return (
            "<html><body style='margin:0;height:100vh;display:flex;flex-direction:column;overflow:hidden'>"
            "<div style='position:relative;flex:1;display:flex;align-items:center;justify-content:center;background:#000'>"
            "  <video style='width:500px;height:280px;display:block;background:#111'></video>"
            "  <div class='d-dm-layer' style='position:absolute;inset:0'>floating in black void</div>"
            "</div>"
            "<div class='d-stage-controls' style='height:48px;display:flex;align-items:center'>"
            "  <input type='text' style='width:12px;height:14px'>"
            "</div>"
            "</body></html>"
        )

    ec_bad = _run_probe(bad_app)
    assert ec_bad["status"] == "failed"
    assert len(ec_bad["desktop_route_escapes"]) == 1
    assert ec_bad["desktop_route_escapes"][0]["escapes"][0]["href"] == "/space/1"
    all_issues = [iss for d in ec_bad["multi_viewport_defects"] for iss in d["issues"]]
    assert any(iss.startswith("overlay_outside_media") for iss in all_issues), all_issues
    assert any(iss.startswith("collapsed_control") for iss in all_issues), all_issues

    # 2) Clean app: /desktop stays inside /desktop, overlay bounded inside video frame, controls full height
    good_app = Flask("good_surface")

    @good_app.route("/")
    def _good_home():
        return "<html><body><a href='/desktop'>PC</a></body></html>"

    @good_app.route("/desktop")
    def _good_desk():
        return (
            "<html><body>"
            "<a href='/desktop/space/1'>UP Space Native</a>"
            "<a href='/desktop/video/1'>Open Video</a>"
            "</body></html>"
        )

    @good_app.route("/desktop/video/1")
    def _good_vid():
        return (
            "<html><body style='margin:0;height:100vh;display:flex;flex-direction:column;overflow:hidden'>"
            "<div style='flex:1;display:flex;align-items:center;justify-content:center;background:#000'>"
            "  <div style='position:relative;width:500px;height:280px;overflow:hidden'>"
            "    <video style='width:100%;height:100%;display:block;background:#111'></video>"
            "    <div class='d-dm-layer' style='position:absolute;inset:8px 0 20px'>bounded inside video</div>"
            "  </div>"
            "</div>"
            "<div class='d-stage-controls' style='height:48px;display:flex;align-items:center;padding:0 12px'>"
            "  <input type='text' style='width:200px;height:32px'>"
            "</div>"
            "</body></html>"
        )

    ec_good = _run_probe(good_app)
    assert ec_good["desktop_route_escapes"] == []
    assert ec_good["multi_viewport_defects"] == []
    assert ec_good["status"] == "passed"


def test_universal_structural_collapse_and_interaction_integrity_domain_neutral(tmp_path: Path):
    """Domain-agnostic structural gates (ZERO vertical/feature keywords):
    - Dynamic multi-surface & parameterized detail-route instantiation via url_map
    - Distinct chrome action-label destination collision (incl. icon-only aria-labels)
    - Parameterized detail sticky-bottom parent-listing fallback collapse
    - API write HTTP 500, phantom 2xx write (0 SQLite diff), and ephemeral frontend-only counter
    """
    import threading
    from flask import Flask, jsonify
    from werkzeug.serving import make_server
    from playwright.sync_api import sync_playwright

    pb = _load_mod("pb_universal_guard", "tools/coupled-pipeline/preflight_browser.py")

    def _init_db(db_file: Path) -> None:
        conn = sqlite3.connect(str(db_file))
        conn.execute("CREATE TABLE IF NOT EXISTS shelf (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT)")
        conn.commit()
        conn.close()

    def _run_gates(app_obj: Flask, cand_dir: Path, routes: list[str], parents: dict[str, str]):
        srv = make_server("127.0.0.1", 0, app_obj, threaded=True)
        port = srv.server_port
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                page = b.new_page(viewport={"width": 1280, "height": 800})
                base = f"http://127.0.0.1:{port}"
                col = pb._probe_structural_destination_collapse(page, base, routes, app_obj, parents)
                integ = pb._probe_universal_interaction_integrity(page, base, cand_dir, routes, app_obj, "/_reset", "POST")
                b.close()
                return col, integ
        finally:
            srv.shutdown()

    # --- 1) Broken neutral Library app exhibiting all 5 structural anti-patterns ---
    bad_dir = tmp_path / "bad_lib"
    bad_dir.mkdir()
    bad_db = bad_dir / "lib.db"
    _init_db(bad_db)

    bad_app = Flask("bad_lib")

    @bad_app.route("/")
    def _b_home():
        return "<a href='/m'>Mobile</a>"

    @bad_app.route("/m")
    def _b_m():
        return "<a href='/m/catalog'>Catalog</a>"

    @bad_app.route("/m/catalog")
    def _b_cat():
        # Two distinct icon-only aria-labels in the same header collapsing onto identical /m/orders!
        return (
            "<html><body style='margin:0'>"
            "<header class='m-topbar'>"
            "  <a href='/m/orders' aria-label='Reading Bag' style='display:inline-block;width:32px;height:32px'>B</a>"
            "  <a href='/m/orders' aria-label='Past Orders' style='display:inline-block;width:32px;height:32px'>O</a>"
            "</header>"
            "<a href='/m/catalog/item/book-1'>Book 1</a>"
            "</body></html>"
        )

    @bad_app.route("/m/orders")
    def _b_orders():
        return "<html><body><h1>Orders</h1></body></html>"

    @bad_app.route("/m/catalog/item/<item_id>")
    def _b_item(item_id: str):
        return (
            "<html><body style='margin:0;min-height:100vh'>"
            "<header class='m-topbar'>"
            "  <a href='/m/catalog' aria-label='Back' style='display:inline-block;width:32px;height:32px'>&lt;</a>"
            "  <span id='tray-badge' class='badge'>0</span>"
            "</header>"
            "<footer style='position:fixed;left:0;right:0;bottom:0;height:56px;display:flex;gap:8px'>"
            # Sticky bottom action link collapsing back to parent listing rule /m/catalog!
            "  <a href='/m/catalog?genre=scifi'>Author</a>"
            # Ephemeral frontend-only counter button (no DB, no localStorage -> vanishes on reload!)
            "  <button id='btn-fake-ui' onclick=\"document.getElementById('tray-badge').textContent='1'\">Bookmark</button>"
            # Write API returning 200 OK without touching SQLite (phantom write!)
            "  <button id='btn-phantom' onclick=\"fetch('/m/api/phantom',{method:'POST'})\">PhantomSave</button>"
            # Write API crashing with HTTP 500!
            "  <button id='btn-err' onclick=\"fetch('/m/api/crash',{method:'POST'})\">SyncNote</button>"
            "</footer>"
            "</body></html>"
        )

    @bad_app.route("/m/api/phantom", methods=["POST"])
    def _b_phantom():
        return jsonify({"ok": True})

    @bad_app.route("/m/api/crash", methods=["POST"])
    def _b_crash():
        return jsonify({"ok": False}), 500

    @bad_app.route("/_reset", methods=["POST"])
    def _b_reset():
        return jsonify({"ok": True})

    # Verify generic surface & parameterized route discovery
    assert pb._discover_surface_roots(bad_app) == ["/", "/m"]
    sampled, parents = pb._instantiate_parameterized_routes(
        bad_app, [("/m/catalog", "/m/catalog/item/book-1")], {"/", "/m", "/m/catalog"}
    )
    assert sampled == ["/m/catalog/item/book-1"]
    assert parents == {"/m/catalog/item/book-1": "/m/catalog"}

    col_bad, integ_bad = _run_gates(bad_app, bad_dir, ["/m/catalog", "/m/catalog/item/book-1"], parents)
    assert col_bad["status"] == "failed"
    assert len(col_bad["distinct_action_destination_collisions"]) == 1
    assert set(col_bad["distinct_action_destination_collisions"][0]["distinct_labels"]) == {"Reading Bag", "Past Orders"}
    assert len(col_bad["detail_action_parent_fallbacks"]) == 1
    assert col_bad["detail_action_parent_fallbacks"][0]["label"] == "Author"

    assert integ_bad["status"] == "failed"
    assert any(e["label"] == "Bookmark" for e in integ_bad["ephemeral_frontend_only_mutations"])
    assert any(e["label"] == "PhantomSave" for e in integ_bad["phantom_write_apis"])
    assert any(e["label"] == "SyncNote" for e in integ_bad["api_write_http_errors"])

    # --- 2) Clean neutral Library app passes with ZERO false positives ---
    good_dir = tmp_path / "good_lib"
    good_dir.mkdir()
    good_db = good_dir / "lib.db"
    _init_db(good_db)

    good_app = Flask("good_lib")

    @good_app.route("/")
    def _g_home():
        return "<a href='/m'>Mobile</a>"

    @good_app.route("/m")
    def _g_m():
        return "<a href='/m/catalog'>Catalog</a>"

    @good_app.route("/m/catalog")
    def _g_cat():
        return (
            "<html><body style='margin:0'>"
            "<header class='m-topbar'>"
            "  <a href='/m/bag' aria-label='Reading Bag' style='display:inline-block;width:32px;height:32px'>B</a>"
            "  <a href='/m/orders' aria-label='Past Orders' style='display:inline-block;width:32px;height:32px'>O</a>"
            "</header>"
            "<a href='/m/catalog/item/book-1'>Book 1</a>"
            "</body></html>"
        )

    @good_app.route("/m/bag")
    def _g_bag():
        return "<html><body><h1>Bag</h1></body></html>"

    @good_app.route("/m/orders")
    def _g_orders():
        return "<html><body><h1>Orders</h1></body></html>"

    @good_app.route("/m/author/<aid>")
    def _g_author(aid: str):
        return f"<html><body><h1>Author {aid}</h1></body></html>"

    @good_app.route("/m/catalog/item/<item_id>")
    def _g_item(item_id: str):
        conn = sqlite3.connect(str(good_db))
        cnt = conn.execute("SELECT COUNT(*) FROM shelf WHERE item_id=?", (item_id,)).fetchone()[0]
        conn.close()
        return (
            f"<html><body style='margin:0;min-height:100vh'>"
            "<header class='m-topbar'>"
            "  <a href='/m/catalog' aria-label='Back' style='display:inline-block;width:32px;height:32px'>&lt;</a>"
            f"  <span id='tray-badge' class='badge'>{cnt}</span>"
            "</header>"
            "<footer style='position:fixed;left:0;right:0;bottom:0;height:56px;display:flex;gap:8px'>"
            "  <a href='/m/author/a1'>Author</a>"
            "  <button id='btn-save' onclick=\"fetch('/m/api/shelf',{method:'POST'}).then(r=>r.json()).then(d=>{document.getElementById('tray-badge').textContent=d.cnt})\">Shelf</button>"
            "</footer>"
            "</body></html>"
        )

    @good_app.route("/m/api/shelf", methods=["POST"])
    def _g_shelf():
        conn = sqlite3.connect(str(good_db))
        conn.execute("INSERT INTO shelf(item_id) VALUES ('book-1')")
        conn.commit()
        cnt = conn.execute("SELECT COUNT(*) FROM shelf WHERE item_id='book-1'").fetchone()[0]
        conn.close()
        return jsonify({"ok": True, "cnt": cnt})

    @good_app.route("/_reset", methods=["POST"])
    def _g_reset():
        conn = sqlite3.connect(str(good_db))
        conn.execute("DELETE FROM shelf")
        conn.commit()
        conn.close()
        return jsonify({"ok": True})

    col_good, integ_good = _run_gates(good_app, good_dir, ["/m/catalog", "/m/catalog/item/book-1"], parents)
    assert col_good["status"] == "passed", col_good
    assert integ_good["status"] == "passed", integ_good

