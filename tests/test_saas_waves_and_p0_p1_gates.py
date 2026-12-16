"""Unit & integration tests for generic SaaS boundary scoping, real Fork-Join parallel waves,
controller preflight recovery, and P0/P1 tiered Verifier gates.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools" / "coupled-pipeline"
SRC_DIR = REPO_ROOT / "src"

for p in (str(SRC_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from capture_scope import classify_route_scope, is_boundary_route, is_non_c_end_family, summarize_route_scopes  # noqa: E402
import validate_verifier_artifacts as vva  # noqa: E402
import wave_planner as wp  # noqa: E402


def _node_bin() -> str:
    for cand in (
        os.environ.get("WEBANYTHING_NODE"),
        "/Users/xietianci/Documents/Codex/2026-11-12/ge-mi/work/runtime/node-v24.22.3-darwin-arm64/bin/node",
        "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node",
    ):
        if cand and Path(cand).is_file():
            return cand
    return "node"


def test_route_scope_classifies_core_vs_saas_and_consumer_boundaries() -> None:
    # Core product routes stay P0 core
    for r in ("/", "/project/123", "/models", "/datasets", "/issues/42", "/drive/my-drive", "/zh-cn/product/docs", "/search"):
        info = classify_route_scope(r)
        assert info["tier"] == "core", (r, info)
        assert info["gate_priority"] == "P0"

    # Generic SaaS marketing / sales / legal / external OAuth become P1 boundaries (including locale-prefixed!)
    expected = {
        "/pricing": "marketing_sales",
        "/zh-cn/pricing": "marketing_sales",
        "/zh-cn/enterprise": "marketing_sales",
        "/contact-sales": "marketing_sales",
        "/webinars/2026": "marketing_sales",
        "/for/universities": "marketing_sales",
        "/security": "marketing_sales",
        "/legal/terms": "legal_help",
        "/en/privacy-policy": "legal_help",
        "/help/getting-started": "legal_help",
        "/support": "legal_help",
        "/auth/google": "external_auth",
        "/login/oauth/authorize": "external_auth",
        "/users/auth/orcid": "external_auth",
        "/huahuo/campaign": "non_c_end",
    }
    for route, cat in expected.items():
        info = classify_route_scope(route)
        assert info["tier"] == "boundary", (route, info)
        assert info["category"] == cat, (route, info)
        assert info["gate_priority"] == "P1"
        assert is_boundary_route(route) is True

    # Host-based rules
    assert classify_route_scope("/", "https://help.example.com/article/1")["category"] == "legal_help"
    assert classify_route_scope("/", "https://blog.example.com/launch")["category"] == "marketing_sales"
    assert is_non_c_end_family("/feed", "https://ir.example.com/feed") is True

    summary = summarize_route_scopes(["/", "/project/1", "/pricing", "/legal", "/auth/orcid"])
    assert summary["core_count"] == 2
    assert summary["boundary_count"] == 3


def test_wave_planner_strips_locale_prefixes_and_separates_p1_boundaries(tmp_path: Path) -> None:
    gdir = tmp_path / "web_graph"
    gdir.mkdir()
    graph = {
        "app_id": "saas_demo",
        "templates": [
            {"template_id": "t0", "activity": "/", "title_hint": "Home", "page_archetype": "interactive_app", "in_page_states": []},
            {"template_id": "t1", "activity": "/zh-cn/workspace", "title_hint": "Workspace", "page_archetype": "interactive_app", "in_page_states": [{"state_id": "s1"}]},
            {"template_id": "t2", "activity": "/zh-cn/docs", "title_hint": "Docs", "page_archetype": "interactive_app", "in_page_states": [{"state_id": "s2"}]},
            {"template_id": "t3", "activity": "/zh-cn/templates", "title_hint": "Templates", "page_archetype": "interactive_app", "in_page_states": []},
            {"template_id": "t4", "activity": "/zh-cn/pricing", "title_hint": "Pricing", "page_archetype": "editorial", "in_page_states": []},
            {"template_id": "t5", "activity": "/zh-cn/enterprise", "title_hint": "Enterprise", "page_archetype": "editorial", "in_page_states": []},
            {"template_id": "t6", "activity": "/zh-cn/legal", "title_hint": "Legal", "page_archetype": "editorial", "in_page_states": []},
            {"template_id": "t7", "activity": "/auth/google", "title_hint": "Google SSO", "page_archetype": "auth_wall", "in_page_states": []},
        ],
    }
    (gdir / "graph.json").write_text(json.dumps(graph), encoding="utf-8")

    plan = wp.plan_waves_from_prescan(gdir, max_shards=3)
    assert plan["disjoint_check"]["passed"] is True
    w2_fams = {f for s in plan["wave2_parallel"]["shards"] for f in s["owned_families"]}
    assert w2_fams == {"workspace", "docs", "templates"}
    assert "zh_cn" not in w2_fams

    bnd_ids = {b["id"] for b in plan["boundary_families"]}
    assert bnd_ids == {"pricing", "enterprise", "legal", "auth"}
    assert all(b["target_depth_tier"] == "boundary_shell" and b["gate_priority"] == "P1" for b in plan["boundary_families"])


def test_validator_assigns_p0_vs_p1_priority_and_sorts_blockers_first(tmp_path: Path) -> None:
    vdir = tmp_path / "verifier-v1"
    vdir.mkdir()
    (vdir / "verifier-result.json").write_text(
        json.dumps({"schema_version": 2, "site_id": "overleaf", "status": "failed", "gates": {"workflows": {"status": "failed"}}}),
        encoding="utf-8",
    )
    (vdir / "repair-package.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "site_id": "overleaf",
                "failures": [
                    {
                        "id": "F-P1-OAUTH",
                        "gate": "workflows",
                        "severity": "major",
                        "routing_action": "local_repair",
                        "route": "/auth/orcid",
                        "expected": "ORCID login completes",
                        "observed": "Provider ORCID unavailable offline",
                    },
                    {
                        "id": "F-P1-PRICING",
                        "gate": "visual_source",
                        "severity": "minor",
                        "routing_action": "local_repair",
                        "route": "/pricing",
                        "expected": "Pricing card matches",
                        "observed": "Below fold spacing differs",
                    },
                    {
                        "id": "F-P0-EDITOR",
                        "gate": "workflows",
                        "severity": "critical",
                        "routing_action": "local_repair",
                        "route": "/project/abc",
                        "expected": "Save persists LaTeX edit across reload",
                        "observed": "Reload reverted tex body",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    summary = vva.validate_and_normalize(vdir, write_files=True)
    assert summary["status"] == "valid"
    assert summary["p0_p1_summary"] == {"p0_blockers": 1, "p1_warnings": 2}
    rp = json.loads((vdir / "repair-package.json").read_text(encoding="utf-8"))
    assert [f["id"] for f in rp["failures"]] == ["F-P0-EDITOR", "F-P1-OAUTH", "F-P1-PRICING"]
    assert rp["p0_failures"][0]["id"] == "F-P0-EDITOR"
    assert {f["id"] for f in rp["p1_warnings"]} == {"F-P1-OAUTH", "F-P1-PRICING"}


def test_validator_downgrades_passed_when_preflight_reset_failed(tmp_path: Path) -> None:
    vdir = tmp_path / "verifier-v2"
    vdir.mkdir()
    (vdir / "verifier-result.json").write_text(
        json.dumps({"schema_version": 2, "site_id": "demo", "status": "passed", "gates": {}}),
        encoding="utf-8",
    )
    (vdir / "preflight-reset.json").write_text(
        json.dumps({"status": "failed", "warnings": ["db mismatch after /_reset"]}),
        encoding="utf-8",
    )
    summary = vva.validate_and_normalize(vdir, write_files=True)
    assert summary["downgraded_from_passed"] is True
    assert summary["verifier_status"] == "failed"


def test_builder_prompt_supports_fork_join_waves_and_soft_budget(tmp_path: Path) -> None:
    plan_path = tmp_path / "wave-plan.json"
    plan = {
        "site_id": "demo",
        "wave1_base": {"owned_families": ["home"], "owned_routes": ["/"]},
        "boundary_families": [{"id": "pricing", "scope_category": "marketing_sales"}],
        "wave2_parallel": {
            "shards": [
                {
                    "shard_id": "wave2_a",
                    "owned_families": ["workspace"],
                    "owned_routes": ["/workspace"],
                    "owned_files": ["modules/wave2_a.py", "seeds/10_wave2_a.py"],
                    "forbidden_shared_files": ["app.py", "db.py"],
                    "exports": {
                        "route_installer": "modules/wave2_a.py::install(app, get_conn)",
                        "seed_fragment": "seeds/10_wave2_a.py::apply_seed(conn)",
                    },
                },
                {
                    "shard_id": "wave2_b",
                    "owned_families": ["docs"],
                    "owned_routes": ["/docs"],
                    "owned_files": ["modules/wave2_b.py", "seeds/20_wave2_b.py"],
                    "forbidden_shared_files": ["app.py", "db.py"],
                },
            ]
        },
        "disjoint_check": {"passed": True},
    }
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    builder_js = (TOOLS_DIR / "run_coupled_builder.mjs").as_uri()
    script = f"""
import {{ buildPrompt }} from {json.dumps(builder_js)};
const base = {{
  workspace: {json.dumps(str(tmp_path))},
  output: {json.dumps(str(tmp_path / "out"))},
  sourceUrl: "https://example.com/",
  siteId: "demo",
  storageState: {json.dumps(str(tmp_path / "state.json"))},
  timeoutMinutes: 45,
  browserBackend: "direct",
  resume: false,
  wavePlan: {json.dumps(str(plan_path))},
}};
const w1 = buildPrompt({{ ...base, wave: "wave1" }}, "Build demo");
const w2 = buildPrompt({{ ...base, wave: "wave2", shard: "wave2_a" }}, "Build demo");
const w3 = buildPrompt({{ ...base, wave: "wave3", resume: true }}, "Build demo");
console.log(JSON.stringify({{ w1, w2, w3 }}));
"""
    res = subprocess.run([_node_bin(), "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)
    assert "FORK-JOIN WAVE 1" in out["w1"]
    assert "pricing" in out["w1"]
    assert "FORK-JOIN WAVE 2 PARALLEL DISJOINT SHARD (wave2_a)" in out["w2"]
    assert "STRICTLY FORBIDDEN SHARED FILES" in out["w2"]
    assert "shard-result.json" in out["w2"]
    assert "FORK-JOIN WAVE 3 (SERIAL INTEGRATOR" in out["w3"]
    assert "Soft pacing discipline" in out["w1"]


def test_run_site_to_completion_dispatches_parallel_wave2_shards_and_passes(tmp_path: Path) -> None:
    """End-to-end orchestration test with a mock node stub verifying real Fork-Join Wave 1 -> parallel Wave 2 -> Wave 3 -> Verifier."""
    run_root = tmp_path / "run_demo"
    ws = run_root / "workspace"
    ev = ws / "evidence" / "web_graph"
    ev.mkdir(parents=True)
    (ws / "sites").mkdir(parents=True)
    (run_root / ".session").mkdir(parents=True)
    (run_root / ".session" / "browser-state.json").write_text('{"cookies":[],"origins":[]}\n', encoding="utf-8")
    (run_root / "requirements.md").write_text("# Full mode demo\n", encoding="utf-8")

    # Write a 2-shard disjoint wave-plan.json
    plan = wp.plan_waves_from_families(
        "demo",
        [
            {"id": "home", "routes": ["/"], "source_archetype": "interactive_app"},
            {"id": "workspace", "routes": ["/workspace"], "source_archetype": "interactive_app"},
            {"id": "docs", "routes": ["/docs"], "source_archetype": "interactive_app"},
        ],
        max_shards=2,
    )
    assert plan["disjoint_check"]["passed"] is True
    (ev / "wave-plan.json").write_text(json.dumps(plan), encoding="utf-8")

    trace_file = run_root / "dispatch-trace.jsonl"
    fake_node = tmp_path / "fake_node.py"
    fake_node.write_text(
        f"""#!/usr/bin/env python3
import json, pathlib, sys, time
args = sys.argv[1:]
script = pathlib.Path(args[0]).name
def flag(name, default=""):
    return args[args.index(name) + 1] if name in args else default

out = pathlib.Path(flag("--output"))
ws = pathlib.Path(flag("--workspace"))
site = flag("--site-id")
wave = flag("--wave")
shard = flag("--shard")
out.mkdir(parents=True, exist_ok=True)
cand = ws / "sites" / site
cand.mkdir(parents=True, exist_ok=True)

t_start = time.time()
if wave == "wave2":
    time.sleep(0.35)  # Prove Wave 2 shards overlap in wall-clock time!
t_end = time.time()

with open({str(trace_file)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"script": script, "wave": wave, "shard": shard, "t_start": t_start, "t_end": t_end}}) + "\\n")

if script == "run_coupled_builder.mjs":
    if wave == "wave1":
        (cand / "app.py").write_text("from flask import Flask\\napp = Flask(__name__)\\n", encoding="utf-8")
    elif wave == "wave2":
        (cand / f"mod_{{shard}}.py").write_text("# shard\\n", encoding="utf-8")
        (out / "shard-result.json").write_text(json.dumps({{"site_id": site, "wave": wave, "shard_id": shard, "status": "passed"}}), encoding="utf-8")
    elif wave == "wave3":
        # Intentionally use hyphenated preflight keys to also verify _chk_passed hyphen compatibility!
        (out / "build-result.json").write_text(json.dumps({{"site_id": site, "status": "partial", "checks": {{"preflight-reset": "passed", "preflight-browser": "passed"}}}}), encoding="utf-8")
    (out / "sdk-run.json").write_text(json.dumps({{"site_id": site, "turn_status": "completed"}}), encoding="utf-8")
elif script == "run_independent_verifier.mjs":
    (out / "verifier-result.json").write_text(json.dumps({{"site_id": site, "status": "passed", "gates": {{"core": {{"status": "passed", "priority": "P0"}}}}, "p1_warnings": []}}), encoding="utf-8")
    (out / "repair-package.json").write_text(json.dumps({{"schema_version": 2, "site_id": site, "failures": []}}), encoding="utf-8")
    (out / "sdk-run.json").write_text(json.dumps({{"site_id": site, "turn_status": "completed", "candidate_unchanged": True}}), encoding="utf-8")
""",
        encoding="utf-8",
    )
    fake_node.chmod(fake_node.stat().st_mode | stat.S_IXUSR)

    env = os.environ.copy()
    env.update(
        {
            "WEBANYTHING_NODE": str(fake_node),
            "WEBANYTHING_PROVIDER_PREFLIGHT": "0",
            "WEBANYTHING_FULL_PRESCAN": "0",
            "WEBANYTHING_PARALLEL_WAVES": "1",
            "WEBANYTHING_WAVE_CONCURRENCY": "2",
            "WEBANYTHING_RESPONSES_BASE_URL": "http://127.0.0.1:1",
            "WEBANYTHING_RESPONSES_API_KEY": "test-dummy",
            "WEBANYTHING_COUPLED_TIMEOUT_MINUTES": "30",
        }
    )
    runner = TOOLS_DIR / "run_site_to_completion.sh"
    proc = subprocess.run(
        [str(runner), "demo", "https://example.com/", str(run_root), "2"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"

    events = [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    waves_seen = [(e["script"], e["wave"], e["shard"]) for e in events]
    assert ("run_coupled_builder.mjs", "wave1", "") in waves_seen
    assert ("run_coupled_builder.mjs", "wave2", "wave2_a") in waves_seen
    assert ("run_coupled_builder.mjs", "wave2", "wave2_b") in waves_seen
    assert ("run_coupled_builder.mjs", "wave3", "") in waves_seen
    assert ("run_independent_verifier.mjs", "", "") in waves_seen

    # Verify true wall-clock overlap between wave2_a and wave2_b!
    w2 = [e for e in events if e["wave"] == "wave2"]
    assert len(w2) == 2
    assert max(w2[0]["t_start"], w2[1]["t_start"]) < min(w2[0]["t_end"], w2[1]["t_end"]), (
        f"Expected Wave 2 shards to execute concurrently, got {w2}"
    )
