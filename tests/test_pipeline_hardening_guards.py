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
