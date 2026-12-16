#!/usr/bin/env python3
"""Validate, normalize, synthesize fallback, and track cross-cycle resolution of Verifier artifacts.

Solves three structural Verifier failure modes observed in WebAnything ablations:
1. Missing/malformed repair-package.json on failed runs (observed in 11/16 A2 and 6/16 A3 runs)
   -> deterministically synthesizes schema-valid failures from preflight-*.json & failed gates.
2. Unstructured routing -> enforces mandatory `id`, `gate`, `severity`, `routing_action`
   (`local_repair` | `evidence_gap`), `route`, `expected`, `observed`, `evidence_paths`.
3. Dead retry loops -> compares current failures against previous cycle's repair package,
   writes `repair-consumed.json`, and auto-escalates `local_repair` failures unresolved for
   >= 2 consecutive cycles into `evidence_gap` (triggering targeted source recapture).
4. Hallucinated pass protection -> downgrades `verifier-result.json` from `passed` to `failed`
   if deterministic `preflight-browser.json` recorded critical runtime failures.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture_scope import classify_route_scope


VALID_SEVERITIES = {"critical", "major", "minor"}
VALID_PRIORITIES = {"P0", "P1"}
VALID_ROUTING = {"local_repair", "evidence_gap"}
P0_CRITICAL_GATES = {
    "preflight_reset",
    "offline_isolation",
    "js_runtime",
    "broken_images",
    "homepage_render",
    "task_workflow",
    "candidate_integrity",
    "integrity",
    "persistence_reset",
    "sqlite_reset",
    "sqlite_and_reset",
}
P1_EXTERNAL_AUTH_RE = re.compile(
    r"(?:oauth|sso|saml|oidc|provider[-_ ]?(?:google|orcid|ieee|apple|github|microsoft|facebook)|"
    r"contact[-_ ]?sales|enterprise[-_ ]?sales|webinar|consultant|unlisted.*404)",
    re.IGNORECASE,
)
EVIDENCE_GAP_HINTS = re.compile(
    r"(uncaptured|evidence.?gap|not captured|no captured|missing source|lacks? (?:the )?(?:captured|source|rendered)|"
    r"targeted recapture|recapture|absent from e0|not present in evidence)",
    re.IGNORECASE,
)


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _normalize_severity(raw: Any, gate: str = "") -> str:
    val = str(raw or "").strip().lower()
    if val in VALID_SEVERITIES:
        return val
    if val in {"blocker", "high", "p0", "fatal"}:
        return "critical"
    if val in {"medium", "p1", "moderate"}:
        return "major"
    if val in {"low", "p2", "cosmetic"}:
        return "minor"
    if gate in {"preflight_reset", "offline_isolation", "js_runtime", "broken_images", "homepage_render", "task_workflow"}:
        return "critical"
    return "major"


def _infer_routing_action(item: dict[str, Any]) -> str:
    raw = str(item.get("routing_action") or item.get("routing") or item.get("category") or "").strip().lower()
    if raw in VALID_ROUTING:
        return raw
    if raw in {"recapture", "capture_gap", "missing_evidence", "source_recapture"}:
        return "evidence_gap"
    if raw in {"local", "repair", "code_fix", "local_fix"}:
        return "local_repair"
    blob = " ".join(
        str(item.get(k) or "") for k in ("gate", "expected", "observed", "reason", "detail", "id")
    )
    if EVIDENCE_GAP_HINTS.search(blob):
        return "evidence_gap"
    return "local_repair"


def _normalize_evidence_paths(raw: Any, verifier_dir: Path, extra_roots: list[Path]) -> list[str]:
    if isinstance(raw, str) and raw.strip():
        raw_list = [raw.strip()]
    elif isinstance(raw, list):
        raw_list = [str(x).strip() for x in raw if isinstance(x, str) and x.strip()]
    else:
        raw_list = []

    kept: list[str] = []
    for entry in raw_list:
        p = Path(entry)
        if p.is_absolute():
            if p.is_file():
                kept.append(entry)
            continue
        if ".." in p.parts:
            continue
        if (verifier_dir / p).is_file() or any((r / p).is_file() for r in extra_roots):
            kept.append(entry)
    return kept


def _failure_signature(item: dict[str, Any]) -> str:
    gate = str(item.get("gate") or "general").strip().lower()
    route = str(item.get("route") or "/").strip().lower()
    # Keep first path segment or exact route (without ephemeral query noise)
    route_base = route.split("?", 1)[0] or "/"
    return f"{gate}::{route_base}"


def normalize_failure(
    item: dict[str, Any],
    index: int,
    verifier_dir: Path,
    extra_roots: list[Path],
) -> dict[str, Any]:
    gate = str(item.get("gate") or item.get("check") or "verification").strip() or "verification"
    fid = str(item.get("id") or item.get("failure_id") or "").strip()
    if not fid:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", gate).strip("-")[:24] or "issue"
        fid = f"VF-{index:02d}-{slug}"
    route = str(item.get("route") or item.get("candidate_route") or item.get("source_route") or "/").strip() or "/"
    expected = str(item.get("expected") or item.get("expected_behavior") or f"Gate {gate} passes on {route}").strip()
    observed = str(item.get("observed") or item.get("actual") or item.get("detail") or "Mismatch observed").strip()
    severity = _normalize_severity(item.get("severity"), gate)
    routing = _infer_routing_action(item)
    scope_info = classify_route_scope(route, route if "://" in route else "")
    explicit_prio = str(item.get("priority") or "").strip().upper()
    if explicit_prio in VALID_PRIORITIES:
        priority = explicit_prio
    else:
        gate_low = gate.lower()
        text_blob = f"{fid} {gate} {route} {expected} {observed}"
        if gate_low in P0_CRITICAL_GATES:
            priority = "P0"
        elif scope_info["tier"] == "boundary" or P1_EXTERNAL_AUTH_RE.search(text_blob):
            priority = "P1"
        else:
            priority = "P0"
    evidence_paths = _normalize_evidence_paths(
        item.get("evidence_paths") or item.get("evidence"), verifier_dir, extra_roots
    )
    if not evidence_paths:
        for fallback_name in ("preflight-browser.json", "preflight-diff.json", "preflight-reset.json", "verifier-result.json"):
            if (verifier_dir / fallback_name).is_file():
                evidence_paths = [fallback_name]
                break

    normalized = dict(item)
    normalized.update(
        {
            "id": fid,
            "gate": gate,
            "priority": priority,
            "scope_tier": scope_info["tier"],
            "scope_category": scope_info["category"],
            "severity": severity,
            "routing_action": routing,
            "route": route,
            "expected": expected,
            "observed": observed,
            "evidence_paths": evidence_paths,
        }
    )
    return normalized


def _synthesize_fallback_failures(verifier_dir: Path) -> list[dict[str, Any]]:
    """Build structured repair items from preflight telemetry & failed gates when LLM omitted them."""
    synthesized: list[dict[str, Any]] = []

    pf_reset = _read_json(verifier_dir / "preflight-reset.json")
    if isinstance(pf_reset, dict) and pf_reset.get("status") != "passed":
        synthesized.append(
            {
                "id": "PF-01-preflight-reset",
                "gate": "preflight_reset",
                "severity": "critical",
                "routing_action": "local_repair",
                "route": "/_reset",
                "expected": "Deterministic reset, static hygiene, DB grounding, and local route/asset audit pass",
                "observed": json.dumps(
                    {
                        "status": pf_reset.get("status"),
                        "warnings": pf_reset.get("warnings", [])[:3],
                        "static_hygiene": pf_reset.get("static_hygiene"),
                        "db_grounding": pf_reset.get("db_grounding"),
                    },
                    ensure_ascii=False,
                )[:600],
                "evidence_paths": ["preflight-reset.json"],
            }
        )

    pf_browser = _read_json(verifier_dir / "preflight-browser.json")
    if isinstance(pf_browser, dict) and pf_browser.get("repair_candidates"):
        for cand in pf_browser["repair_candidates"]:
            if isinstance(cand, dict):
                synthesized.append(dict(cand))

    pf_diff = _read_json(verifier_dir / "preflight-diff.json")
    if isinstance(pf_diff, dict) and pf_diff.get("repair_candidates"):
        for cand in pf_diff["repair_candidates"]:
            if isinstance(cand, dict):
                synthesized.append(dict(cand))

    result = _read_json(verifier_dir / "verifier-result.json")
    if isinstance(result, dict) and isinstance(result.get("gates"), dict):
        for gate_name, gate_val in result["gates"].items():
            g_status = gate_val.get("status") if isinstance(gate_val, dict) else gate_val
            if str(g_status).lower() in {"failed", "fail", "error"}:
                if any(item.get("gate") == gate_name for item in synthesized):
                    continue
                synthesized.append(
                    {
                        "id": f"VG-{gate_name}",
                        "gate": gate_name,
                        "severity": _normalize_severity(None, gate_name),
                        "routing_action": _infer_routing_action({"gate": gate_name, "observed": str(gate_val)}),
                        "route": "/",
                        "expected": f"Independent gate '{gate_name}' passes with persisted evidence",
                        "observed": str(gate_val)[:400],
                        "evidence_paths": ["verifier-result.json"],
                    }
                )
    return synthesized


def validate_and_normalize(
    verifier_dir: Path,
    *,
    previous_repair_path: Path | None = None,
    workspace_evidence_dir: Path | None = None,
    escalate_after_cycles: int = 2,
    write_files: bool = True,
) -> dict[str, Any]:
    verifier_dir = verifier_dir.resolve()
    extra_roots = [workspace_evidence_dir.resolve()] if workspace_evidence_dir and workspace_evidence_dir.is_dir() else []

    result_path = verifier_dir / "verifier-result.json"
    repair_path = verifier_dir / "repair-package.json"
    result = _read_json(result_path)
    if not isinstance(result, dict):
        return {
            "schema_version": 1,
            "status": "invalid",
            "errors": ["verifier-result.json is missing or not a JSON object"],
        }

    site_id = str(result.get("site_id") or "")
    status = str(result.get("status") or "failed")
    warnings: list[str] = []
    downgraded_from_passed = False

    # Anti-hallucination guard: never accept `passed` if deterministic browser or reset preflight failed critically
    pf_reset = _read_json(verifier_dir / "preflight-reset.json")
    pf_browser = _read_json(verifier_dir / "preflight-browser.json")
    if status == "passed" and isinstance(pf_browser, dict) and pf_browser.get("critical_failures"):
        status = "failed"
        result["status"] = "failed"
        if not isinstance(result.get("gates"), dict):
            result["gates"] = {}
        result["gates"]["preflight_browser"] = {
            "status": "failed",
            "priority": "P0",
            "critical_failures": pf_browser["critical_failures"],
        }
        downgraded_from_passed = True
        warnings.append(
            f"Downgraded hallucinated passed status due to critical preflight_browser failures: {pf_browser['critical_failures']}"
        )
    if status == "passed" and isinstance(pf_reset, dict) and pf_reset.get("status") == "failed":
        status = "failed"
        result["status"] = "failed"
        if not isinstance(result.get("gates"), dict):
            result["gates"] = {}
        result["gates"]["preflight_reset"] = {
            "status": "failed",
            "priority": "P0",
            "warnings": pf_reset.get("warnings", []),
        }
        downgraded_from_passed = True
        warnings.append("Downgraded hallucinated passed status due to failed preflight_reset.json")

    raw_repair = _read_json(repair_path)
    if not isinstance(raw_repair, dict):
        raw_repair = {"schema_version": 2, "site_id": site_id, "failures": []}
    raw_failures = raw_repair.get("failures")
    if not isinstance(raw_failures, list):
        raw_failures = []

    synthesized_fallback = False
    if status == "failed" and not raw_failures:
        raw_failures = _synthesize_fallback_failures(verifier_dir)
        synthesized_fallback = True
        if raw_failures:
            warnings.append(f"Synthesized {len(raw_failures)} fallback failures from preflight/gates")
        else:
            raw_failures = [
                {
                    "id": "VF-01-unspecified",
                    "gate": "verification",
                    "severity": "major",
                    "routing_action": "local_repair",
                    "route": "/",
                    "expected": "All independent Verifier gates pass",
                    "observed": "Verifier exited with status=failed without emitting concrete failures",
                    "evidence_paths": ["verifier-result.json"],
                }
            ]
            warnings.append("Verifier failed with empty repair-package.json; emitted generic fallback failure")

    normalized_failures: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, raw_item in enumerate(raw_failures, 1):
        if not isinstance(raw_item, dict):
            continue
        norm = normalize_failure(raw_item, idx, verifier_dir, extra_roots)
        if norm["id"] in seen_ids:
            norm["id"] = f"{norm['id']}-{idx}"
        seen_ids.add(norm["id"])
        normalized_failures.append(norm)

    # Cross-cycle consumption & stuck-loop escalation
    repair_consumed: dict[str, Any] = {
        "schema_version": 1,
        "site_id": site_id,
        "has_previous_cycle": False,
        "previous_total": 0,
        "resolved_ids": [],
        "unresolved_repeated": [],
        "escalated_to_evidence_gap": [],
    }
    prev_repair = _read_json(previous_repair_path) if previous_repair_path else None
    if isinstance(prev_repair, dict) and isinstance(prev_repair.get("failures"), list) and prev_repair["failures"]:
        repair_consumed["has_previous_cycle"] = True
        prev_list = [f for f in prev_repair["failures"] if isinstance(f, dict)]
        repair_consumed["previous_total"] = len(prev_list)
        prev_by_id = {str(f.get("id") or ""): f for f in prev_list if f.get("id")}
        prev_by_sig = {_failure_signature(f): f for f in prev_list}
        matched_prev_ids: set[str] = set()

        for cur in normalized_failures:
            sig = _failure_signature(cur)
            matched = prev_by_id.get(cur["id"]) or prev_by_sig.get(sig)
            if matched is not None:
                prev_id = str(matched.get("id") or sig)
                matched_prev_ids.add(prev_id)
                prev_streak = int(matched.get("consecutive_cycles") or 1)
                cur_streak = prev_streak + 1
                cur["consecutive_cycles"] = cur_streak
                repair_consumed["unresolved_repeated"].append(
                    {"id": cur["id"], "previous_id": prev_id, "signature": sig, "consecutive_cycles": cur_streak}
                )
                if cur["routing_action"] == "local_repair" and cur_streak >= escalate_after_cycles:
                    cur["routing_action"] = "evidence_gap"
                    cur["escalated_from_local_repair"] = True
                    cur["escalation_note"] = (
                        f"Unresolved across {cur_streak} consecutive cycles; perform targeted source recapture before retrying local edits."
                    )
                    repair_consumed["escalated_to_evidence_gap"].append(cur["id"])
            else:
                cur["consecutive_cycles"] = 1

        for pf in prev_list:
            pid = str(pf.get("id") or _failure_signature(pf))
            if pid not in matched_prev_ids:
                repair_consumed["resolved_ids"].append(pid)
    else:
        for cur in normalized_failures:
            cur.setdefault("consecutive_cycles", 1)

    # Sort failures so P0 core blockers always appear ahead of P1 peripheral advisories.
    normalized_failures.sort(key=lambda f: (0 if f.get("priority") == "P0" else 1, f.get("id", "")))
    p0_failures = [f for f in normalized_failures if f.get("priority") == "P0"]
    p1_advisories = [f for f in normalized_failures if f.get("priority") == "P1"]

    local_count = sum(1 for f in normalized_failures if f["routing_action"] == "local_repair")
    gap_count = sum(1 for f in normalized_failures if f["routing_action"] == "evidence_gap")

    updated_repair = {
        "schema_version": 2,
        "site_id": site_id,
        "status": status,
        "synthesized_fallback": synthesized_fallback,
        "routing_summary": {
            "total": len(normalized_failures),
            "p0_blockers": len(p0_failures),
            "p1_warnings": len(p1_advisories),
            "local_repair": local_count,
            "evidence_gap": gap_count,
            "escalated": len(repair_consumed["escalated_to_evidence_gap"]),
        },
        "failures": normalized_failures,
        "p0_failures": p0_failures,
        "p1_warnings": p1_advisories,
    }

    summary = {
        "schema_version": 1,
        "status": "valid",
        "verifier_status": status,
        "downgraded_from_passed": downgraded_from_passed,
        "synthesized_fallback": synthesized_fallback,
        "routing_summary": updated_repair["routing_summary"],
        "p0_p1_summary": {
            "p0_blockers": len(p0_failures),
            "p1_warnings": len(p1_advisories),
        },
        "repair_consumed": repair_consumed,
        "warnings": warnings,
    }

    if write_files:
        if downgraded_from_passed:
            result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        repair_path.write_text(json.dumps(updated_repair, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (verifier_dir / "repair-consumed.json").write_text(
            json.dumps(repair_consumed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (verifier_dir / "verifier-artifact-validation.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate & normalize Verifier repair artifacts")
    parser.add_argument("verifier_dir", type=Path)
    parser.add_argument("--previous-repair", type=Path, default=None)
    parser.add_argument("--workspace-evidence", type=Path, default=None)
    parser.add_argument("--escalate-after-cycles", type=int, default=2)
    args = parser.parse_args()

    summary = validate_and_normalize(
        args.verifier_dir,
        previous_repair_path=args.previous_repair,
        workspace_evidence_dir=args.workspace_evidence,
        escalate_after_cycles=args.escalate_after_cycles,
        write_files=True,
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary.get("status") == "valid" else 1


if __name__ == "__main__":
    raise SystemExit(main())
