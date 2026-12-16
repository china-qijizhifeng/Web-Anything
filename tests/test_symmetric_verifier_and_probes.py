"""Tests for the 4 methodological Web-Anything upgrades:
1. Transient loading settle/classification & decoupled headless Auto-Recapture.
2. Policy Engine decoupling (minor/high-SSIM nitpicks/exhausted evidence_gap -> P1;
   Non-Waivable Hard P0 Kernel never waived).
3. Symmetric Fork-Join Sharded Verifier (parallel isolated runtime clones, Shard Lock-in,
   base-hash invalidation, Global Integration merge, Regression-First Cycle 2+).
4. 0-LLM preflight_browser boundary scoping, <nav>-vs-<header> separation, Auth Isolation
   Probe, and Cross-Route State Bleed Probe.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
PIPELINE_DIR = REPO_ROOT / "tools" / "coupled-pipeline"
for _p in (str(SRC_DIR), str(PIPELINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from webanything.capture_quality import classify_source_snapshot_quality  # noqa: E402
import preflight_browser as pb  # noqa: E402
import validate_verifier_artifacts as vva  # noqa: E402
import verifier_shards as vs  # noqa: E402


def _find_node() -> str | None:
    for cand in [
        os.environ.get("WEBANYTHING_NODE"),
        shutil.which("node"),
        "/Users/xietianci/Documents/Codex/2026-11-12/ge-mi/work/runtime/node-v24.22.3-darwin-arm64/bin/node",
        "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node",
    ]:
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def test_capture_quality_detects_transient_loading_without_false_positives() -> None:
    loading_snap = {
        "title": "Cohere Transcribe 2.0 - a Hugging Face Space",
        "body_text": "CohereLabs/cohere-transcribe-2.0\nFetching metadata...\nRefreshing",
        "action_count": 10,
    }
    res = classify_source_snapshot_quality(loading_snap, url="https://huggingface.co/spaces/CohereLabs/cohere-transcribe-2.0")
    assert res["quality"] == "transient_loading"
    assert res["is_transient_loading"] is True
    assert res["is_headless_degraded"] is True

    rich_doc_snap = {
        "title": "Loading Data Guide",
        "body_text": "Loading workspace data is fast. " + ("Detailed documentation paragraph. " * 30),
        "action_count": 40,
    }
    ok = classify_source_snapshot_quality(rich_doc_snap, url="https://docs.example.com/loading")
    assert ok["quality"] == "ok"
    assert ok["is_transient_loading"] is False


def test_policy_engine_promotes_high_ssim_minor_and_recapture_exhausted_only_when_hard_kernel_passes(tmp_path: Path) -> None:
    # Case A: 0.995 core SSIM + minor + high-SSIM 1280 nitpick + recapture-exhausted evidence_gap -> promoted to passed!
    v1 = tmp_path / "v_pass"
    v1.mkdir()
    recap = tmp_path / "recapture-attempts.json"
    recap.write_text(json.dumps({"attempted_routes": ["/drive/file/4"]}), encoding="utf-8")
    (v1 / "preflight-reset.json").write_text(json.dumps({"status": "passed"}), encoding="utf-8")
    (v1 / "preflight-browser.json").write_text(json.dumps({"status": "passed", "critical_failures": []}), encoding="utf-8")
    (v1 / "preflight-diff.json").write_text(
        json.dumps(
            {
                "mean_ssim": 0.9953,
                "routes": [
                    {"route": "/project", "visual": {"ssim": 0.9684}},
                    {"route": "/drive/file/4", "visual": {"ssim": 0.96}},
                ],
            }
        ),
        encoding="utf-8",
    )
    (v1 / "sdk-run.json").write_text(json.dumps({"turn_status": "completed", "candidate_unchanged": True}), encoding="utf-8")
    (v1 / "verifier-result.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "site_id": "overleaf",
                "status": "failed",
                "candidate_unchanged": True,
                "gates": {
                    "candidate_integrity": "passed",
                    "runtime_hygiene": "passed",
                    "sqlite_persistence_reset": "passed",
                    "visual_fidelity": "failed",
                },
            }
        ),
        encoding="utf-8",
    )
    (v1 / "repair-package.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "site_id": "overleaf",
                "failures": [
                    {
                        "id": "MINOR-01",
                        "gate": "visual_fidelity",
                        "severity": "minor",
                        "routing_action": "local_repair",
                        "route": "/project",
                        "expected": "Icon shade matches",
                        "observed": "Slight icon color difference",
                    },
                    {
                        "id": "COMPACT-01",
                        "gate": "visual_fidelity",
                        "severity": "major",
                        "routing_action": "local_repair",
                        "route": "/project",
                        "expected": "Search input shrinks to 596px in 1280 compact DOM",
                        "observed": "Search input stays 689px wide in 1280 compact viewport",
                    },
                    {
                        "id": "GAP-01",
                        "gate": "visual_fidelity",
                        "severity": "major",
                        "routing_action": "evidence_gap",
                        "route": "/drive/file/4",
                        "expected": "Capture source editor DOM",
                        "observed": "Local docs opens and saves changes across reload. No authorized source capture.",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    s1 = vva.validate_and_normalize(v1, recapture_attempts_path=recap, write_files=True)
    assert s1["verifier_status"] == "passed"
    assert s1["promoted_by_policy_engine"] is True
    assert s1["p0_p1_summary"] == {"p0_blockers": 0, "p1_warnings": 3}
    vr1 = json.loads((v1 / "verifier-result.json").read_text(encoding="utf-8"))
    assert vr1["status"] == "passed"
    assert vr1["promoted_by_policy_engine"] is True

    # Case B: Non-Waivable Hard P0 (`account_isolation`) MUST NEVER be waived even at SSIM 0.999 and severity=minor!
    v2 = tmp_path / "v_hard_block"
    v2.mkdir()
    (v2 / "preflight-reset.json").write_text(json.dumps({"status": "passed"}), encoding="utf-8")
    (v2 / "preflight-browser.json").write_text(json.dumps({"status": "passed", "critical_failures": []}), encoding="utf-8")
    (v2 / "preflight-diff.json").write_text(json.dumps({"mean_ssim": 0.999, "routes": [{"route": "/", "visual": {"ssim": 0.999}}]}), encoding="utf-8")
    (v2 / "verifier-result.json").write_text(
        json.dumps({"schema_version": 2, "site_id": "notion", "status": "failed", "gates": {"account_isolation": "failed"}}),
        encoding="utf-8",
    )
    (v2 / "repair-package.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "site_id": "notion",
                "failures": [
                    {
                        "id": "AUTH-01",
                        "gate": "account_isolation",
                        "severity": "minor",
                        "routing_action": "evidence_gap",
                        "route": "/login",
                        "expected": "Unknown email rejected",
                        "observed": "Bogus email hijacked seeded workspace",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    s2 = vva.validate_and_normalize(v2, frozen_source_evidence=True, write_files=True)
    assert s2["verifier_status"] == "failed"
    assert s2["promoted_by_policy_engine"] is False
    assert s2["p0_p1_summary"]["p0_blockers"] == 1

    # Case C: Regression-bounded Cycle 2 demotes brand-new non-critical discovery to P1, keeps critical regression as P0
    prev_rp = tmp_path / "prev-repair.json"
    prev_rp.write_text(
        json.dumps({"failures": [{"id": "OLD-01", "gate": "workflow_depth", "route": "/old", "priority": "P0"}]}),
        encoding="utf-8",
    )
    v3 = tmp_path / "v_c2"
    v3.mkdir()
    (v3 / "verifier-result.json").write_text(json.dumps({"schema_version": 2, "site_id": "demo", "status": "failed", "gates": {}}), encoding="utf-8")
    (v3 / "repair-package.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "site_id": "demo",
                "failures": [
                    {"id": "NEW-STYLE", "gate": "visual_fidelity", "severity": "major", "routing_action": "local_repair", "route": "/random-corner", "observed": "Slightly different card margin"},
                    {"id": "NEW-CRIT", "gate": "workflow_depth", "severity": "critical", "routing_action": "local_repair", "route": "/checkout", "observed": "Submit returns HTTP 500 crash"},
                ],
            }
        ),
        encoding="utf-8",
    )
    s3 = vva.validate_and_normalize(v3, previous_repair_path=prev_rp, regression_bounded=True, write_files=True)
    assert s3["p0_p1_summary"] == {"p0_blockers": 1, "p1_warnings": 1}
    rp3 = json.loads((v3 / "repair-package.json").read_text(encoding="utf-8"))
    assert [f["id"] for f in rp3["p0_failures"]] == ["NEW-CRIT"]
    assert [f["id"] for f in rp3["p1_warnings"]] == ["NEW-STYLE"]


def test_verifier_shards_isolation_lockin_and_base_invalidation(tmp_path: Path) -> None:
    cand = tmp_path / "sites" / "demo"
    (cand / "modules").mkdir(parents=True)
    (cand / "static" / "media").mkdir(parents=True)
    (cand / "instance").mkdir(parents=True)
    (cand / "app.py").write_text("APP_V = 1\n", encoding="utf-8")
    (cand / "modules" / "wave2_a.py").write_text("A_V = 1\n", encoding="utf-8")
    (cand / "modules" / "wave2_b.py").write_text("B_V = 1\n", encoding="utf-8")
    (cand / "static" / "media" / "big.bin").write_bytes(b"0123456789")
    (cand / "instance" / "app.db").write_bytes(b"SEED_DB")

    plan_path = tmp_path / "wave-plan.json"
    plan_path.write_text(
        json.dumps(
            {
                "site_id": "demo",
                "disjoint_check": {"passed": True},
                "wave1_base": {"families": []},
                "wave2_parallel": {
                    "shards": [
                        {"shard_id": "wave2_a", "owned_families": ["a"], "owned_routes": ["/a"], "owned_files": ["modules/wave2_a.py"]},
                        {"shard_id": "wave2_b", "owned_families": ["b"], "owned_routes": ["/b"], "owned_files": ["modules/wave2_b.py"]},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    # 1) Isolated runtime clone symlinks static/ and copies mutable DB independently
    iso = vs.prepare_isolated_candidate(cand, tmp_path / "iso_a")
    assert (iso / "static").is_symlink()
    assert not (iso / "instance").is_symlink()
    (iso / "instance" / "app.db").write_bytes(b"MUTATED_IN_SHARD_A")
    assert (cand / "instance" / "app.db").read_bytes() == b"SEED_DB"

    # 2) Cycle 1: neither shard locked in -> both run; wave2_a passes, wave2_b fails
    lock_file = tmp_path / "verified-shards.json"
    v1 = tmp_path / "v1"
    s1_dir = v1 / "shards"
    p1 = vs.plan_verifier_shards(cand, plan_path, lock_file, s1_dir)
    assert p1["shards_to_run"] == ["wave2_a", "wave2_b"]
    assert p1["shards_cached"] == []

    (s1_dir / "shard-verify-wave2_a.json").write_text(json.dumps({"shard_id": "wave2_a", "status": "passed", "p0_failures": [], "p1_warnings": []}), encoding="utf-8")
    (s1_dir / "shard-verify-wave2_b.json").write_text(
        json.dumps({"shard_id": "wave2_b", "status": "failed", "p0_failures": [{"id": "B-01", "gate": "workflow_depth", "route": "/b", "priority": "P0"}], "p1_warnings": []}),
        encoding="utf-8",
    )
    (v1 / "verifier-result.json").write_text(json.dumps({"status": "passed", "site_id": "demo"}), encoding="utf-8")
    (v1 / "repair-package.json").write_text(json.dumps({"schema_version": 2, "site_id": "demo", "failures": []}), encoding="utf-8")
    merged = vs.merge_shard_verifier_reports(v1, s1_dir, plan_path, lock_file, cand)
    assert merged["passed_shards"] == ["wave2_a"]
    assert merged["failed_shards"] == ["wave2_b"]
    # Hallucinated global passed MUST be downgraded to failed because wave2_b had P0!
    assert json.loads((v1 / "verifier-result.json").read_text())["status"] == "failed"
    assert len(json.loads((v1 / "repair-package.json").read_text())["failures"]) == 1

    # 3) Cycle 2: ONLY wave2_b modified -> wave2_a is LOCKED IN (cached), only wave2_b runs!
    (cand / "modules" / "wave2_b.py").write_text("B_V = 2\n", encoding="utf-8")
    s2_dir = tmp_path / "v2" / "shards"
    p2 = vs.plan_verifier_shards(cand, plan_path, lock_file, s2_dir)
    assert p2["shards_cached"] == ["wave2_a"]
    assert p2["shards_to_run"] == ["wave2_b"]
    assert json.loads((s2_dir / "shard-verify-wave2_a.json").read_text())["cached_lock_in"] is True

    # 4) Cycle 3: shared app.py modified -> base_hash changes -> invalidates wave2_a lock-in too!
    (cand / "app.py").write_text("APP_V = 2\n", encoding="utf-8")
    p3 = vs.plan_verifier_shards(cand, plan_path, lock_file, tmp_path / "v3" / "shards")
    assert p3["shards_cached"] == []
    assert p3["shards_to_run"] == ["wave2_a", "wave2_b"]


def test_verifier_prompt_emits_shard_global_and_regression_directives(tmp_path: Path) -> None:
    node = _find_node()
    if not node:
        pytest.skip("Node executable not available")
    ws = tmp_path / "workspace"
    cand = ws / "sites" / "demo"
    cand.mkdir(parents=True)
    (cand / "app.py").write_text("print('ok')\n", encoding="utf-8")
    iso = tmp_path / "iso_a"
    iso.mkdir()
    b_out = tmp_path / "b_out"
    b_out.mkdir()
    (b_out / "build-result.json").write_text(json.dumps({"status": "passed"}), encoding="utf-8")
    st = tmp_path / "state.json"
    st.write_text("{}", encoding="utf-8")
    plan = tmp_path / "wave-plan.json"
    plan.write_text(
        json.dumps({"site_id": "demo", "wave2_parallel": {"shards": [{"shard_id": "wave2_a", "owned_families": ["docs"], "owned_routes": ["/p/1"], "owned_files": ["modules/wave2_a.py"]}]}}),
        encoding="utf-8",
    )
    prev_rp = tmp_path / "prev-rp.json"
    prev_rp.write_text(json.dumps({"p0_failures": [{"id": "PREV-1", "gate": "workflow_depth", "route": "/p/1", "observed": "Old bug"}]}), encoding="utf-8")
    shards_dir = tmp_path / "shards"
    shards_dir.mkdir()
    (shards_dir / "shard-verify-wave2_a.json").write_text(json.dumps({"shard_id": "wave2_a", "status": "passed", "cached_lock_in": True, "p0_failures": [], "p1_warnings": []}), encoding="utf-8")

    # Shard mode prompt
    r_sh = subprocess.run(
        [
            node, str(PIPELINE_DIR / "run_independent_verifier.mjs"),
            "--workspace", str(ws), "--output", str(tmp_path / "v_sh"), "--builder-output", str(b_out),
            "--source-url", "https://demo.example.com", "--site-id", "demo", "--storage-state", str(st),
            "--verify-mode", "shard", "--shard", "wave2_a", "--wave-plan", str(plan),
            "--shard-reports-dir", str(shards_dir), "--isolated-candidate-dir", str(iso),
            "--previous-repair", str(prev_rp), "--print-prompt",
        ],
        capture_output=True, text=True, check=True,
    )
    assert "SYMMETRIC FORK-JOIN SHARD VERIFIER MODE" in r_sh.stdout
    assert "REGRESSION-FIRST VERIFICATION CONTRACT" in r_sh.stdout
    assert "PREV-1" in r_sh.stdout
    assert str(iso) in r_sh.stdout
    assert "HIERARCHICAL VISUAL FIDELITY POLICY" in r_sh.stdout
    assert "NON-WAIVABLE HARD P0 KERNEL" in r_sh.stdout

    # Global mode prompt
    r_gl = subprocess.run(
        [
            node, str(PIPELINE_DIR / "run_independent_verifier.mjs"),
            "--workspace", str(ws), "--output", str(tmp_path / "v_gl"), "--builder-output", str(b_out),
            "--source-url", "https://demo.example.com", "--site-id", "demo", "--storage-state", str(st),
            "--verify-mode", "global", "--wave-plan", str(plan), "--shard-reports-dir", str(shards_dir),
            "--print-prompt",
        ],
        capture_output=True, text=True, check=True,
    )
    assert "SYMMETRIC FORK-JOIN GLOBAL INTEGRATION VERIFIER MODE" in r_gl.stdout
    assert "cached_lock_in=true" in r_gl.stdout


def test_preflight_browser_boundary_collisions_and_saas_probes(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "app.py").write_text(
        '''from flask import Flask, request, redirect, make_response

app = Flask(__name__)
MESSAGES = []
LOGGED_IN = {"email": "alice@local.invalid"}

@app.route("/_reset", methods=["POST"])
def reset():
    MESSAGES.clear()
    LOGGED_IN["email"] = "alice@local.invalid"
    return {"ok": True}

@app.route("/")
def home():
    return """<!doctype html><html><body>
      <header class="repo-heading">
        <h1><a href="/datasets/demo/data">data</a></h1>
        <nav><a href="/datasets/demo/data">Dataset card</a><a href="/datasets/demo/files">Files</a></nav>
      </header>
      <main><p>Welcome alice@local.invalid</p><a href="/docs/getting-started/guide">Docs</a><a href="/chat">Chat</a><a href="/settings/webhooks">Webhooks</a></main>
    </body></html>"""

@app.route("/datasets/demo/data")
def ds_data():
    return home()

@app.route("/datasets/demo/files")
def ds_files():
    return "<!doctype html><html><body><h1>Files</h1></body></html>"

@app.route("/docs/getting-started/guide")
def docs_guide():
    # Boundary route with colliding links -> MUST be warning, NOT critical!
    return """<!doctype html><html><body>
      <header><a href="/docs/getting-started/guide">Webinars</a><a href="/docs/getting-started/guide">Part 1 Tutorial</a></header>
      <main><h1>Guide</h1></main>
    </body></html>"""

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        # Deliberate auth-isolation bug: accepts ANY email and exposes alice@local.invalid!
        return redirect("/settings/profile")
    return """<!doctype html><html><body>
      <form method="POST"><input type="email" name="email"><button type="submit">Sign in</button></form>
    </body></html>"""

@app.route("/settings/profile")
def profile():
    return f"<!doctype html><html><body><h1>Profile</h1><p>Signed in as {LOGGED_IN['email']}</p></body></html>"

@app.route("/chat", methods=["GET", "POST"])
def chat():
    if request.method == "POST":
        msg = request.form.get("msg", "")
        if msg:
            MESSAGES.append(msg)
    items = "".join(f"<p>{m}</p>" for m in MESSAGES)
    return f"""<!doctype html><html><body>
      <h1>Chat</h1>
      <form method="POST"><input type="text" name="msg"><button type="submit">Send</button></form>
      <div id="log">{items}</div>
    </body></html>"""

@app.route("/settings/webhooks")
def webhooks():
    # Deliberate cross-route state bleed bug: renders chat MESSAGES in webhooks footer!
    leaked = "".join(f"<p>{m}</p>" for m in MESSAGES)
    return f"<!doctype html><html><body><h1>Webhooks</h1><footer>{leaked}</footer></body></html>"
''',
        encoding="utf-8",
    )

    rep = pb.run_browser_preflight(site, all_routes=True, probe_mutations=True, probe_ctas=True)
    il = rep["interaction_and_layout_audit"]
    sca = il["structural_collapse_audit"]
    # 1) <header> breadcrumb vs <nav> default tab MUST NOT false-collide!
    assert sca["distinct_action_destination_collisions"] == []
    # 2) /docs/guide is a P1 boundary route -> warning, NOT critical failure!
    assert len(sca["boundary_destination_collisions"]) == 1
    assert not any("distinct_action_destination_collisions" in c for c in rep["critical_failures"])
    # 3) 0-LLM Auth Isolation Probe catches bogus-email hijack of alice@local.invalid!
    assert il["auth_isolation_probe"]["status"] == "failed"
    assert any("auth_isolation_breach" in c for c in rep["critical_failures"])
    # 4) 0-LLM Cross-Route State Bleed Probe catches /chat leaking into /settings/webhooks!
    assert il["cross_route_state_bleed"]["status"] == "failed"
    assert any("cross_route_state_bleed" in c for c in rep["critical_failures"])


def test_symmetric_fork_join_verifier_parallel_and_lockin_in_supervisor(tmp_path: Path) -> None:
    run_root = tmp_path / "run"
    ws = run_root / "workspace"
    cand = ws / "sites" / "demo"
    (cand / "modules").mkdir(parents=True)
    (cand / "static").mkdir(parents=True)
    (cand / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")
    (cand / "modules" / "wave2_a.py").write_text("A = 1\n", encoding="utf-8")
    (cand / "modules" / "wave2_b.py").write_text("B = 1\n", encoding="utf-8")
    (run_root / "requirements.md").write_text("# Demo\n", encoding="utf-8")
    sess = run_root / ".session"
    sess.mkdir(parents=True)
    (sess / "browser-state.json").write_text("{}", encoding="utf-8")
    # Existing passing build-result so Cycle 1 enters Symmetric Fork-Join Verifier directly
    b0 = run_root / "sdk-output-auto-b0"
    b0.mkdir()
    (b0 / "build-result.json").write_text(
        json.dumps({"schema_version": 2, "site_id": "demo", "status": "partial", "synthesized_by_controller": True, "checks": {"preflight_reset": "passed", "preflight_browser": "passed"}}),
        encoding="utf-8",
    )

    wg = ws / "evidence" / "web_graph"
    wg.mkdir(parents=True)
    (wg / "graph.json").write_text("{}", encoding="utf-8")
    (wg / "wave-plan.json").write_text(
        json.dumps(
            {
                "site_id": "demo",
                "disjoint_check": {"passed": True},
                "wave1_base": {"families": []},
                "wave2_parallel": {
                    "shards": [
                        {"shard_id": "wave2_a", "owned_families": ["a"], "owned_routes": ["/a"], "owned_files": ["modules/wave2_a.py"]},
                        {"shard_id": "wave2_b", "owned_families": ["b"], "owned_routes": ["/b"], "owned_files": ["modules/wave2_b.py"]},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    trace_file = tmp_path / "trace.jsonl"
    fake_node = tmp_path / "fake_node.py"
    fake_node.write_text(
        f'''#!{sys.executable}
import json, os, sys, time
from pathlib import Path

script = Path(sys.argv[1]).name
argv = sys.argv[2:]
def opt(flag, default=""):
    return argv[argv.index(flag) + 1] if flag in argv else default

out = Path(opt("--output"))
out.mkdir(parents=True, exist_ok=True)
site_id = opt("--site-id")
ws = Path(opt("--workspace"))
cand = ws / "sites" / site_id
t0 = time.time()

if script == "run_coupled_builder.mjs":
    # Repair ONLY wave2_b so wave2_a stays unchanged for Shard Lock-in on Cycle 2!
    (cand / "modules" / "wave2_b.py").write_text("B = 2\\n", encoding="utf-8")
    (out / "build-result.json").write_text(json.dumps({{"schema_version": 2, "site_id": site_id, "status": "passed", "checks": {{"preflight_reset": "passed", "preflight_browser": "passed"}}}}))
    (out / "sdk-run.json").write_text(json.dumps({{"site_id": site_id, "turn_status": "completed"}}))
elif script == "run_independent_verifier.mjs":
    mode = opt("--verify-mode", "monolithic")
    shard = opt("--shard")
    sdir = Path(opt("--shard-reports-dir")) if "--shard-reports-dir" in argv else out
    iso = opt("--isolated-candidate-dir")
    if mode == "shard":
        time.sleep(0.5)
        b_txt = (cand / "modules" / "wave2_b.py").read_text()
        if shard == "wave2_a":
            rep = {{"schema_version": 1, "shard_id": "wave2_a", "status": "passed", "p0_failures": [], "p1_warnings": []}}
        else:
            if "B = 2" in b_txt:
                rep = {{"schema_version": 1, "shard_id": "wave2_b", "status": "passed", "p0_failures": [], "p1_warnings": []}}
            else:
                rep = {{"schema_version": 1, "shard_id": "wave2_b", "status": "failed", "p0_failures": [{{"id": "B-01", "gate": "workflow_depth", "severity": "critical", "priority": "P0", "route": "/b", "observed": "Needs B=2"}}], "p1_warnings": []}}
        (sdir / f"shard-verify-{{shard}}.json").write_text(json.dumps(rep))
        (out / "verifier-result.json").write_text(json.dumps({{"site_id": site_id, "status": rep["status"]}}))
        (out / "repair-package.json").write_text(json.dumps({{"schema_version": 2, "site_id": site_id, "failures": rep["p0_failures"]}}))
        (out / "sdk-run.json").write_text(json.dumps({{"site_id": site_id, "turn_status": "completed", "candidate_unchanged": True}}))
    elif mode == "global":
        all_p0 = []
        for sp in sorted(sdir.glob("shard-verify-*.json")):
            d = json.loads(sp.read_text())
            all_p0.extend(d.get("p0_failures") or [])
        st = "failed" if all_p0 else "passed"
        (out / "verifier-result.json").write_text(json.dumps({{"schema_version": 2, "site_id": site_id, "status": st, "candidate_unchanged": True, "gates": {{"candidate_integrity": "passed"}}}}))
        (out / "repair-package.json").write_text(json.dumps({{"schema_version": 2, "site_id": site_id, "failures": all_p0}}))
        (out / "sdk-run.json").write_text(json.dumps({{"site_id": site_id, "turn_status": "completed", "candidate_unchanged": True}}))
    with open({str(trace_file)!r}, "a") as fh:
        fh.write(json.dumps({{"script": script, "mode": mode, "shard": shard, "iso_exists": bool(iso and Path(iso).is_dir()), "start": t0, "end": time.time()}}) + "\\n")
''',
        encoding="utf-8",
    )
    fake_node.chmod(fake_node.stat().st_mode | stat.S_IXUSR)

    env = dict(os.environ)
    env.update(
        {
            "WEBANYTHING_NODE": str(fake_node),
            "WEBANYTHING_PYTHON": sys.executable,
            "WEBANYTHING_CODEX_AUTH_MODE": "responses_api",
            "WEBANYTHING_RESPONSES_BASE_URL": "http://127.0.0.1:9",
            "WEBANYTHING_RESPONSES_API_KEY": "test-key",
            "WEBANYTHING_PROVIDER_PREFLIGHT": "0",
            "WEBANYTHING_FULL_PRESCAN": "0",
            "WEBANYTHING_PARALLEL_WAVES": "1",
            "WEBANYTHING_PARALLEL_VERIFY": "1",
            "WEBANYTHING_WAVE_CONCURRENCY": "2",
            "WEBANYTHING_PREFLIGHT_RESET": "0",
            "WEBANYTHING_PREFLIGHT_BROWSER": "0",
            "WEBANYTHING_PREFLIGHT_DIFF": "0",
            "WEBANYTHING_PREFLIGHT_ANTI_LAZINESS": "0",
            "WEBANYTHING_AUTO_RECAPTURE": "0",
        }
    )
    # Also stub preflight_reset via a harmless candidate that passes reset? Wait: preflight_reset runs directly!
    # Give our demo candidate a valid /_reset endpoint + seed so real preflight_reset.py passes!
    (cand / "app.py").write_text(
        'from flask import Flask\napp = Flask(__name__)\n@app.route("/")\ndef index(): return "<h1>Demo</h1>"\n@app.route("/_reset", methods=["POST"])\ndef reset(): return {"ok": True}\n',
        encoding="utf-8",
    )

    proc = subprocess.run(
        [str(PIPELINE_DIR / "run_site_to_completion.sh"), "demo", "https://demo.example.com", str(run_root), "2"],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"

    events = [json.loads(line) for line in trace_file.read_text().splitlines() if line.strip()]
    shard_events = [e for e in events if e["mode"] == "shard"]
    # Cycle 1 ran BOTH wave2_a & wave2_b in parallel (overlapping timestamps!) with isolated runtime dirs!
    c1_a = [e for e in shard_events if e["shard"] == "wave2_a"]
    c1_b = [e for e in shard_events if e["shard"] == "wave2_b"]
    assert len(c1_a) == 1, f"wave2_a should run ONLY in Cycle 1 and be locked-in on Cycle 2! got {len(c1_a)}"
    assert len(c1_b) == 2, f"wave2_b should run in Cycle 1 and re-run in Cycle 2! got {len(c1_b)}"
    assert c1_a[0]["iso_exists"] is True
    assert c1_b[0]["iso_exists"] is True
    # Real wall-clock parallel overlap between Cycle 1 wave2_a and wave2_b!
    assert min(c1_a[0]["end"], c1_b[0]["end"]) > max(c1_a[0]["start"], c1_b[0]["start"])
    assert "Lock-in: reusing cached pass for unchanged shard(s): wave2_a" in proc.stdout


def test_recapture_url_path_demotion_and_dedup_caps(tmp_path: Path) -> None:
    from webanything.route_scope import classify_route_scope

    assert classify_route_scope("/research/colaboratory/intl/de/faq.html")["tier"] == "boundary"
    assert classify_route_scope("/zh-cn/product/docs")["tier"] == "core"

    vdir = tmp_path / "v_recap"
    vdir.mkdir()
    attempts = tmp_path / "recapture-attempts.json"
    attempts.write_text(
        json.dumps({"attempted_routes": ["https://drive.google.com/drive/file/7"]}),
        encoding="utf-8",
    )
    (vdir / "preflight-diff.json").write_text(
        json.dumps({"mean_ssim": 0.94, "routes": [{"route": "/drive/my-drive", "ssim": 0.94}]}),
        encoding="utf-8",
    )
    (vdir / "verifier-result.json").write_text(
        json.dumps(
            {
                "site_id": "demo",
                "status": "failed",
                "candidate_unchanged": True,
                "gates": {"visual_fidelity": "failed"},
            }
        ),
        encoding="utf-8",
    )
    (vdir / "repair-package.json").write_text(
        json.dumps(
            {
                "site_id": "demo",
                "status": "failed",
                "failures": [
                    {
                        "id": "GAP-1",
                        "gate": "visual_fidelity",
                        "severity": "major",
                        "routing_action": "evidence_gap",
                        "route": "/drive/file/7",
                        "expected": "Source preview match",
                        "observed": "No loaded in-origin source; source shows Google HTTP 404.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    summary = vva.validate_and_normalize(vdir, recapture_attempts_path=attempts)
    assert summary["verifier_status"] == "passed"
    assert summary["promoted_by_policy_engine"] is True
    assert summary["p0_p1_summary"]["p0_blockers"] == 0
    assert summary["p0_p1_summary"]["p1_warnings"] == 1

    # Also verify fidelity_ledger skips already-attempted URLs, skips boundary routes, and caps per-family
    import fidelity_ledger as fl

    cand = tmp_path / "cand_fl"
    cand.mkdir()
    (cand / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n@app.route('/')\ndef h(): return 'ok'\n")
    ev = tmp_path / "ev_fl"
    (ev / "web_graph").mkdir(parents=True)
    (ev / "authorized-browser-export" / "routes").mkdir(parents=True)
    (ev / "web_graph" / "static_prior.json").write_text(json.dumps({"seed_url": "https://demo.example.com"}))
    rp = tmp_path / "rp_fl.json"
    rp.write_text(
        json.dumps(
            {
                "failures": [
                    {"route": "/drive/file/7", "routing_action": "evidence_gap", "observed": "already tried"},
                    {"route": "/research/colaboratory/faq.html", "routing_action": "evidence_gap", "observed": "boundary"},
                    {"route": "/items/a", "routing_action": "evidence_gap", "observed": "gap a"},
                    {"route": "/items/b", "routing_action": "evidence_gap", "observed": "gap b"},
                    {"route": "/items/c", "routing_action": "evidence_gap", "observed": "gap c"},
                    {"route": "/items/d", "routing_action": "evidence_gap", "observed": "gap d"},
                ]
            }
        )
    )
    res = fl.build_fidelity_ledger(
        candidate_root=cand,
        evidence_dir=ev,
        repair_package_path=rp,
        recapture_attempts_path=attempts,
        max_recapture_per_family=2,
    )
    enq_urls = [r["url"] for r in res["recapture_bundle"]["requests"]]
    assert not any("/drive/file/7" in u for u in enq_urls), f"Should skip attempted URL: {enq_urls}"
    assert not any("faq.html" in u for u in enq_urls), f"Should skip boundary FAQ URL: {enq_urls}"
    assert len(enq_urls) == 2, f"Should cap /items/* family at 2: {enq_urls}"

