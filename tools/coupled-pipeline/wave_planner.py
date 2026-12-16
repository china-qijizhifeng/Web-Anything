#!/usr/bin/env python3
"""Fork-Join Wave Planner, 3-Tier Coverage Contract Validator, and Split Verifier Scheduler.

Codifies the empirically validated multi-agent Full-mode build strategy:
  - Wave 1 (Serial Base Layer): shared shell, single baseline clock, auth/session,
    unified SQLite schema, and primary transactional exemplar.
  - Wave 2 (Parallel Disjoint Shards): contract-isolated feature shards owning
    exclusive `modules/<shard>.py`, `seeds/<idx>_<shard>.py`, `templates/<family>_*`,
    and `static/<shard>.*` without touching shared hotspots (`app.py`, `seed.db`, etc.).
  - Wave 3 (Serial Integrator + Deterministic Preflight): merges declarative seed
    fragments via `tools/build_seed.py`, validates 3-tier `coverage-manifest.json`,
    and runs `preflight_reset.py` + `preflight_browser.py`.
  - Wave 4 (Split Independent Verifier): runs Read-Only visual/navigation/search
    batches concurrently while isolating Stateful write + `/_reset` checks into a
    single serial batch to prevent SQLite race conditions.

Subcommands:
  plan               Build `wave-plan.json` from `evidence/web_graph/` or `coverage-manifest.json`.
  check-disjoint     Verify zero write-set collisions across Wave 2 parallel shards.
  validate-manifest  Validate 3-tier depth contract (`boundary_shell` | `interactive_read` |
                     `stateful_closed_loop`) on a `coverage-manifest.json`.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit


# Keep the capture auditor and planner aligned without importing Pillow at plan time.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture_scope import classify_route_scope, is_non_c_end_family

ANTI_LAZINESS_EXIT_GATES = (
    "no_mega_stub", "no_dead_or_collapsed_entry",
    "mutation_reload_persistence", "no_hardcoded_catalog", "no_empty_detail_engagement", "no_placeholder_metadata",
)

VALID_DEPTH_TIERS = ("boundary_shell", "interactive_read", "stateful_closed_loop")
VALID_BOUNDARY_ARCHETYPES = {"qr_only_boundary", "auth_wall", "external_boundary"}

BASE_FAMILY_RE = re.compile(
    r"(^/$|home|shell|auth|login|signin|account|order|notification|profile|myinfo|core|nav)",
    re.IGNORECASE,
)

TRANSACTIONAL_FAMILY_RE = re.compile(
    r"(hotel|flight|train|vacation|tour|order|account|cart|checkout|gift|book|commerce|payment|shop|ticket|wallet)",
    re.IGNORECASE,
)

BOUNDARY_FAMILY_RE = re.compile(
    r"(bus|ferry|car|rental|transfer|charter|boundary|qr|app[-_]?download)",
    re.IGNORECASE,
)

SHARED_HOTSPOT_FILES: tuple[str, ...] = (
    "app.py",
    "db.py",
    "site_config.json",
    "instance_seed/seed.db",
    "instance/app.db",
    "seed.db",
    "instance.db",
    "coverage-manifest.json",
    "templates/base.html",
    "templates/_header.html",
    "templates/_sidebar.html",
    "templates/_footer.html",
    "static/shell.js",
    "assets/mirror.js",
)


def _slug(raw: str, fallback: str = "family") -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", str(raw or "")).strip("_").lower()
    return (s or fallback)[:32]


def infer_required_depth_tier(family: dict[str, Any]) -> str:
    """Infer the expected 3-tier coverage depth for a route family."""
    explicit = str(family.get("depth_tier") or family.get("recommended_depth_tier") or "").strip()
    if explicit in VALID_DEPTH_TIERS:
        return explicit
    archetype = str(family.get("source_archetype") or family.get("page_archetype") or "").strip().lower()
    if archetype in VALID_BOUNDARY_ARCHETYPES:
        return "boundary_shell"
    blob = " ".join(
        str(family.get(k) or "")
        for k in ("id", "name", "route", "canonical_family_name", "activity", "title_hint")
    )
    if family.get("risk_gate_count", 0) > 0 or TRANSACTIONAL_FAMILY_RE.search(blob):
        return "stateful_closed_loop"
    if archetype == "editorial":
        return "interactive_read"
    return "interactive_read"


def _load_exploration_gate(graph_dir: Path) -> dict[str, Any] | None:
    cov_path = graph_dir / "coverage_report.json"
    if not cov_path.is_file():
        return None
    try:
        cov = json.loads(cov_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return {
        "stop_reason": str(cov.get("stop_reason") or "unknown"),
        "is_exploration_complete": bool(cov.get("is_exploration_complete")),
        "nav_family_coverage_pct": float(cov.get("nav_family_coverage_pct") or 0.0),
        "uncaptured_nav_families_count": int(cov.get("uncaptured_nav_families_count") or 0),
        "auth_gated_routes_count": int(cov.get("auth_gated_routes_count") or 0),
        "remaining_frontier_count": int(cov.get("remaining_frontier_count") or 0),
        "in_page_states_total": int(cov.get("in_page_states_total") or 0),
        "js_discovered_routes_total": int(cov.get("js_discovered_routes_total") or 0),
    }


def _families_from_prescan(graph_dir: Path) -> tuple[str, list[dict[str, Any]]]:
    graph_path = graph_dir / "graph.json"
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    site_id = str(graph.get("app_id") or graph.get("site_id") or graph_dir.name)
    risk_path = graph_dir / "risk_gates.json"
    risk_by_route: dict[str, int] = {}
    risk_ids_by_route: dict[str, list[str]] = {}
    if risk_path.is_file():
        try:
            rg = json.loads(risk_path.read_text(encoding="utf-8"))
            for item in rg.get("risk_gates") or []:
                r = str(item.get("route") or "/")
                risk_by_route[r] = risk_by_route.get(r, 0) + 1
                gid = str(item.get("gate_id") or "").strip()
                if gid:
                    risk_ids_by_route.setdefault(r, [])
                    if gid not in risk_ids_by_route[r]:
                        risk_ids_by_route[r].append(gid)
        except Exception:
            pass

    _locale_seg_re = re.compile(r"^[a-z]{2}(?:-[a-z]{2,4})?$", re.IGNORECASE)
    grouped: dict[str, dict[str, Any]] = {}
    for tpl in graph.get("templates") or []:
        route = str(tpl.get("activity") or tpl.get("canonical_family_name") or "/")
        path_only = urlsplit(route).path.strip("/")
        path_parts = [p for p in path_only.split("/") if p]
        if len(path_parts) >= 2 and _locale_seg_re.match(path_parts[0]):
            seg = path_parts[1]
        elif path_parts:
            seg = path_parts[0]
        else:
            seg = "home"
        if is_non_c_end_family("", route) and urlsplit(route).hostname:
            seg = urlsplit(route).hostname.split(".", 1)[0]
        fam_id = _slug(seg, fallback="home")
        archetype = str(tpl.get("page_archetype") or ("auth_wall" if tpl.get("auth_redirect_detected") else "interactive_app"))
        entry = grouped.setdefault(
            fam_id,
            {
                "id": fam_id,
                "routes": [],
                "template_ids": [],
                "source_archetype": archetype,
                "risk_gate_count": 0,
                "risk_gates": [],
                "in_page_states": [],
                "in_page_states_count": 0,
                "title_hints": [],
                "seo_noise_detected": False,
                "route_units": [],
            },
        )
        # Preserve source association so an overweight coarse family can be
        # refined without inventing a distribution of states or risk gates.
        entry["route_units"].append({
            "routes": [route],
            "template_ids": [str(tpl["template_id"])] if tpl.get("template_id") else [],
            "risk_gates": list(risk_ids_by_route.get(route, [])),
            "risk_gate_count": risk_by_route.get(route, 0),
            "in_page_states_count": len(tpl.get("in_page_states") or []),
        })
        if route not in entry["routes"]:
            entry["routes"].append(route)
            entry["risk_gate_count"] += risk_by_route.get(route, 0)
            for gid in risk_ids_by_route.get(route, ()):
                if gid not in entry["risk_gates"]:
                    entry["risk_gates"].append(gid)
        tpl_id = str(tpl.get("template_id") or "").strip()
        if tpl_id and tpl_id not in entry["template_ids"]:
            entry["template_ids"].append(tpl_id)
        for st in tpl.get("in_page_states") or []:
            if isinstance(st, dict):
                entry["in_page_states"].append(
                    {
                        "state_id": str(st.get("state_id") or ""),
                        "trigger_label": str(st.get("trigger_label") or "")[:60],
                        "transition_kind": str(st.get("transition_kind") or "in_page_update"),
                    }
                )
        entry["in_page_states_count"] = len(entry["in_page_states"])
        if tpl.get("title_hint"):
            entry["title_hints"].append(str(tpl["title_hint"])[:60])
        if tpl.get("seo_noise", {}).get("seo_noise_detected"):
            entry["seo_noise_detected"] = True
        if archetype == "interactive_app":
            entry["source_archetype"] = "interactive_app"

    families: list[dict[str, Any]] = []
    for fam in grouped.values():
        fam["recommended_depth_tier"] = infer_required_depth_tier(fam)
        families.append(fam)
    return site_id, families


def _family_weight(family: dict[str, Any]) -> int:
    tier_weight = {"stateful_closed_loop": 3, "interactive_read": 2, "boundary_shell": 1}
    return (tier_weight[infer_required_depth_tier(family)] * 3
            + max(1, len(set(family.get("routes") or [])))
            + max(len(family.get("in_page_states") or []), int(family.get("in_page_states_count") or 0))
            + 2 * max(len(set(family.get("risk_gates") or [])), int(family.get("risk_gate_count") or 0)))


def _refine_overweight_family(family: dict[str, Any], limit: int | None) -> list[dict[str, Any]]:
    """Split only when capture supplies route-associated evidence; preserve lineage.

    Query variants and units sharing a template or risk gate remain inseparable.
    An indivisible unit exceeding the budget is explicitly reported by the plan.
    """
    units = family.get("route_units") or []
    if not limit or _family_weight(family) <= limit or len(units) < 2:
        return [family]

    def combine(group):
        merged = {k: v for k, v in family.items() if k not in {"route_units", "in_page_states"}}
        for key in ("routes", "template_ids", "risk_gates"):
            merged[key] = list(dict.fromkeys(v for unit in group for v in unit.get(key, [])))
        merged["in_page_states_count"] = sum(int(u.get("in_page_states_count") or 0) for u in group)
        # Risk counts are per route; repeated templates for a route do not add gates.
        per_route = {}
        for unit in group:
            for route in unit.get("routes", []):
                per_route[route] = max(per_route.get(route, 0), int(unit.get("risk_gate_count") or 0))
        merged["risk_gate_count"] = max(len(merged["risk_gates"]), sum(per_route.values()))
        merged["depth_tier"] = infer_required_depth_tier(family)
        return merged

    # Fail closed if a caller supplied partial route evidence.
    complete = combine(units)
    if (set(complete["routes"]) != set(family.get("routes") or [])
            or set(complete["template_ids"]) != set(family.get("template_ids") or [])
            or set(complete["risk_gates"]) != set(family.get("risk_gates") or [])
            or complete["in_page_states_count"] != int(family.get("in_page_states_count") or 0)
            or complete["risk_gate_count"] != int(family.get("risk_gate_count") or 0)):
        return [family]
    groups = []
    for unit in units:
        keys = ({("path", urlsplit(r).path) for r in unit.get("routes", [])}
                | {("template", t) for t in unit.get("template_ids", [])}
                | {("risk", g) for g in unit.get("risk_gates", [])})
        merged_units = [unit]
        remaining = []
        for old_keys, old_units in groups:
            if keys & old_keys:
                keys |= old_keys
                merged_units.extend(old_units)
            else:
                remaining.append((old_keys, old_units))
        # A newly merged component may bridge earlier components.
        while any(keys & k for k, _ in remaining):
            rest = []
            for old_keys, old_units in remaining:
                if keys & old_keys:
                    keys |= old_keys
                    merged_units.extend(old_units)
                else:
                    rest.append((old_keys, old_units))
            remaining = rest
        groups = remaining + [(keys, merged_units)]
    components = [u for _, u in groups]
    components.sort(key=lambda u: (-_family_weight(combine(u)), tuple(combine(u)["routes"])))
    bins = []
    for component in components:
        eligible = [i for i, bucket in enumerate(bins) if _family_weight(combine(bucket + component)) <= limit]
        if eligible:
            idx = min(eligible, key=lambda i: _family_weight(combine(bins[i])))
            bins[idx].extend(component)
        else:
            bins.append(list(component))
    if len(bins) == 1:
        return [family]
    return [{**combine(bucket), "id": f"{family['id']}__part_{i + 1}",
             "parent_family_id": family["id"]} for i, bucket in enumerate(bins)]


def plan_waves_from_families(
    site_id: str,
    families: list[dict[str, Any]],
    *,
    max_shards: int = 3,
    readonly_verifier_batches: int = 2,
    exploration_gate: dict[str, Any] | None = None,
    exclude_non_c_end: bool = True,
    separate_boundary_families: bool = False,
    max_families_per_shard: int | None = None,
    max_weight_per_shard: int | None = None,
) -> dict[str, Any]:
    """Generate a deterministic Fork-Join Wave Plan with 4-way disjoint subgraph ownership."""
    for name, limit in (("max_families_per_shard", max_families_per_shard),
                        ("max_weight_per_shard", max_weight_per_shard)):
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise ValueError(f"{name} must be a positive integer")
    max_shards = max(1, min(6, int(max_shards)))
    readonly_verifier_batches = max(1, min(4, int(readonly_verifier_batches)))
    tier_weight = {"stateful_closed_loop": 3, "interactive_read": 2, "boundary_shell": 1}

    wave1_families: list[dict[str, Any]] = []
    shardable_families: list[dict[str, Any]] = []
    excluded_families: list[dict[str, Any]] = []
    boundary_families: list[dict[str, Any]] = []
    families = [part for family in families
                for part in _refine_overweight_family(family, max_weight_per_shard)]
    for fam in families:
        fid = str(fam.get("id") or fam.get("name") or "family")
        routes = list(dict.fromkeys(str(r) for r in (fam.get("routes") or []) if str(r)))
        tier = infer_required_depth_tier(fam)
        risk_gates = list(dict.fromkeys(str(g) for g in (fam.get("risk_gates") or []) if str(g)))
        risk_gate_count = max(len(risk_gates), int(fam.get("risk_gate_count") or 0))
        in_page_states = list(fam.get("in_page_states") or [])
        in_page_states_count = max(len(in_page_states), int(fam.get("in_page_states_count") or 0))
        complexity_weight = (
            tier_weight.get(tier, 1) * 3
            + max(1, len(routes))
            + in_page_states_count
            + risk_gate_count * 2
        )
        # Classify Core Product Surface (P0) vs Peripheral SaaS Boundary (P1)
        route_scopes = [classify_route_scope(r, r if "://" in r else "") for r in routes] if routes else [classify_route_scope("/" + fid.strip("/"))]
        if all(sc["tier"] == "boundary" for sc in route_scopes):
            scope_tier = "boundary"
            scope_category = str(route_scopes[0]["category"])
            gate_priority = "P1"
        else:
            scope_tier = "core"
            scope_category = "core_app"
            gate_priority = "P0"

        enriched = {
            "id": fid,
            "routes": routes,
            "template_ids": list(fam.get("template_ids") or []),
            "source_archetype": fam.get("source_archetype") or fam.get("page_archetype") or "interactive_app",
            "target_depth_tier": tier,
            "scope_tier": scope_tier,
            "scope_category": scope_category,
            "gate_priority": gate_priority,
            "risk_gate_count": risk_gate_count,
            "risk_gates": risk_gates,
            "in_page_states_count": in_page_states_count,
            "complexity_weight": complexity_weight,
            "seo_noise_detected": bool(fam.get("seo_noise_detected")),
        }
        if exclude_non_c_end and (
            enriched["source_archetype"] == "b2b_out_of_scope"
            or is_non_c_end_family("/" + fid.strip("/"))
            or (routes and all(is_non_c_end_family(urlsplit(r).path, r) for r in routes))
        ):
            excluded_families.append(enriched)
            continue
        is_base = (
            "/" in routes
            or bool(BASE_FAMILY_RE.search(fid))
            or any(r in {"/", "/signin", "/login", "/orders", "/my/home"} for r in routes)
        )
        if separate_boundary_families and scope_tier == "boundary" and (scope_category == "external_auth" or not is_base):
            boundary_entry = {
                **enriched,
                "source_archetype": "external_boundary",
                "target_depth_tier": "boundary_shell",
                "gate_priority": "P1",
            }
            boundary_families.append(boundary_entry)
            continue
        if fam.get("parent_family_id"):
            enriched["parent_family_id"] = fam["parent_family_id"]
        if is_base:
            wave1_families.append(enriched)
        else:
            shardable_families.append(enriched)

    # Sort shardable families by descending complexity weight (LPT bin-packing) so heavier
    # stateful/interactive subgraphs spread evenly across mutually-exclusive Wave 2 shards.
    shardable_families.sort(
        key=lambda f: (-int(f["complexity_weight"]), -tier_weight.get(f["target_depth_tier"], 1), f["id"])
    )

    dynamic = max_families_per_shard is not None or max_weight_per_shard is not None
    if dynamic:
        num_shards = max(
            math.ceil(len(shardable_families) / max_families_per_shard) if max_families_per_shard else 0,
            math.ceil(sum(f["complexity_weight"] for f in shardable_families) / max_weight_per_shard)
            if max_weight_per_shard else 0,
        )
        num_shards = min(num_shards, len(shardable_families))
    else:
        num_shards = min(max_shards, len(shardable_families))
    # Retry from scratch with one more bucket if cardinality/weight constraints
    # make the lower bound infeasible; otherwise the final shard can be a tiny tail.
    while True:
        buckets: list[list[dict[str, Any]]] = [[] for _ in range(num_shards)]
        bucket_loads = [0 for _ in range(num_shards)]
        for fam in shardable_families:
            weight = int(fam["complexity_weight"])
            eligible = [i for i in range(num_shards) if not dynamic or (
                (max_families_per_shard is None or len(buckets[i]) < max_families_per_shard)
                and (max_weight_per_shard is None or bucket_loads[i] + weight <= max_weight_per_shard
                     or not buckets[i])
            )]
            if not eligible:
                break
            target_idx = min(eligible, key=lambda i: (bucket_loads[i], len(buckets[i]), i))
            buckets[target_idx].append(fam)
            bucket_loads[target_idx] += weight
        else:
            break
        num_shards += 1
    buckets = [bucket for bucket in buckets if bucket]

    wave2_shards: list[dict[str, Any]] = []
    for idx, fams in enumerate(buckets):
        letter = chr(ord("a") + idx) if idx < 26 else f"s{idx + 1:03d}"
        shard_id = f"wave2_{letter}"
        seed_prefix = f"{10 + idx * 10:02d}"
        owned_files: list[str] = [
            f"modules/{shard_id}.py",
            f"seeds/{seed_prefix}_{shard_id}.py",
            f"static/{shard_id}.css",
            f"static/{shard_id}.js",
        ]
        owned_families: list[str] = []
        owned_routes: list[str] = []
        owned_risk_gates: list[str] = []
        owned_in_page_count = 0
        shard_weight = 0
        for fam in fams:
            fslug = _slug(fam["id"])
            owned_files.append(f"templates/{fslug}_*.html")
            owned_families.append(fam["id"])
            for r in fam["routes"]:
                if r not in owned_routes:
                    owned_routes.append(r)
            for g in fam["risk_gates"]:
                if g not in owned_risk_gates:
                    owned_risk_gates.append(g)
            owned_in_page_count += int(fam["in_page_states_count"])
            shard_weight += int(fam["complexity_weight"])
        wave2_shards.append(
            {
                "shard_id": shard_id,
                "anti_laziness_exit_gates": list(ANTI_LAZINESS_EXIT_GATES),
                "weight_limit_exceeded": bool(max_weight_per_shard and shard_weight > max_weight_per_shard),
                "families": fams,
                "owned_families": owned_families,
                "owned_routes": owned_routes,
                "owned_risk_gates": owned_risk_gates,
                "owned_in_page_states_count": owned_in_page_count,
                "complexity_weight": shard_weight,
                "owned_files": owned_files,
                "forbidden_shared_files": list(SHARED_HOTSPOT_FILES),
                "exports": {
                    "route_installer": f"modules/{shard_id}.py::install(app, get_conn)",
                    "seed_fragment": f"seeds/{seed_prefix}_{shard_id}.py::apply_seed(conn)",
                },
            }
        )

    wave1_owned_families = [f["id"] for f in wave1_families]
    wave1_owned_routes = list(dict.fromkeys(r for f in wave1_families for r in f["routes"]))
    wave1_owned_risk_gates = list(dict.fromkeys(g for f in wave1_families for g in f["risk_gates"]))
    wave1_in_page_count = sum(int(f["in_page_states_count"]) for f in wave1_families)
    wave1_weight = sum(int(f["complexity_weight"]) for f in wave1_families)

    # Build Wave 4 Split Independent Verifier plan (Parallel Read-Only + Serial Stateful)
    all_families = wave1_families + shardable_families
    readonly_targets = [
        f for f in all_families if f["target_depth_tier"] in {"boundary_shell", "interactive_read"}
    ]
    stateful_targets = [
        f for f in all_families if f["target_depth_tier"] == "stateful_closed_loop"
    ]
    # Also include nav/shell read-only smoke checks even if all families are stateful
    if not readonly_targets and all_families:
        readonly_targets = [{"id": "global-nav-and-visual-shell", "routes": ["/"], "target_depth_tier": "interactive_read"}]

    ro_batch_count = min(readonly_verifier_batches, max(1, len(readonly_targets)))
    ro_batches: list[dict[str, Any]] = [
        {"batch_id": f"verify_readonly_{i + 1}", "mode": "read_only_parallel", "families": []}
        for i in range(ro_batch_count)
    ]
    for idx, fam in enumerate(readonly_targets):
        ro_batches[idx % ro_batch_count]["families"].append(fam["id"])

    verifier_plan = {
        "parallel_readonly_batches": ro_batches,
        "serial_stateful_batch": {
            "batch_id": "verify_stateful_serial",
            "mode": "stateful_serial_with_reset",
            "families": [f["id"] for f in stateful_targets],
            "required_assertions": [
                "sql_write_persists_across_reload",
                "zero_unintended_table_wipes",
                "post_reset_byte_identical",
            ],
        },
    }

    plan: dict[str, Any] = {
        "schema_version": 2,
        "site_id": site_id,
        "architecture": "fork_join_wave_v2_disjoint_subgraph",
        "excluded_non_c_end_families": excluded_families,
        "boundary_families": boundary_families,
        "scope_policy": {
            "core_gate_priority": "P0",
            "boundary_gate_priority": "P1",
            "boundary_family_count": len(boundary_families),
            "boundary_route_count": sum(len(f.get("routes") or []) for f in boundary_families),
            "rule": "Peripheral SaaS marketing, pricing/sales, legal/help, and third-party OAuth routes require clean non-404 boundary handoffs (P1 warning) rather than 1:1 transactional closure.",
        },
        "wave1_5_ingest": {
            "execution": "serial_deterministic_zero_llm",
            "llm_calls": 0,
            "contract": "two_phase_hydration",
            "phase1": {
                "after": "wave1_base", "before": "wave2_parallel",
                "purpose": "thin sample for Phase 1 craft verification",
                "command": "python tools/coupled-pipeline/capture_ingestor.py compile-catalog --capture-dir <capture_dir> --site-dir <site_dir> --max-per-vertical 3",
                "max_per_vertical": 3,
            },
            "phase2": {
                "after": "wave4_verifier", "requires": "wave4_verifier_passed",
                "purpose": "full unbounded hydration of all captured candidates; import catalog into SQLite",
                "command": "python tools/coupled-pipeline/capture_ingestor.py compile-catalog --capture-dir <capture_dir> --site-dir <site_dir> --max-per-vertical 0",
                "max_per_vertical": 0,
                "exit_gates": ["no_hardcoded_catalog", "mutation_reload_persistence", "preflight_reset.py"],
            },
        },
        "wave1_base": {
            "execution": "serial",
            "families": wave1_families,
            "owned_families": wave1_owned_families,
            "owned_routes": wave1_owned_routes,
            "owned_risk_gates": wave1_owned_risk_gates,
            "owned_in_page_states_count": wave1_in_page_count,
            "complexity_weight": wave1_weight,
            "owned_shared_files": list(SHARED_HOTSPOT_FILES),
            "exit_gates": ["preflight_reset.py", "preflight_browser.py"],
        },
        "wave2_parallel": {
            "execution": "parallel_disjoint" if len(wave2_shards) > 1 else "serial",
            "shard_count": len(wave2_shards),
            "packing_mode": "complexity_bounded" if dynamic else "legacy_lpt",
            "max_families_per_shard": max_families_per_shard,
            "max_weight_per_shard": max_weight_per_shard,
            "capacity_check": {
                "passed": not any(s["weight_limit_exceeded"] for s in wave2_shards),
                "on_failure": "refine indivisible source families before dispatch; do not treat the plan as within budget",
            },
            "oversized_families": [f["id"] for f in shardable_families
                                   if max_weight_per_shard and f["complexity_weight"] > max_weight_per_shard],
            "shards": wave2_shards,
        },
        "wave3_integrate": {
            "execution": "serial",
            "steps": [
                "python3 -B tools/build_seed.py",
                "validate 3-tier coverage-manifest.json",
                "preflight_reset.py",
                "preflight_browser.py (including Dead CTA, Dead Link, Collapsed Media, Text Overlap probes)",
            ],
        },
        "wave4_verifier": verifier_plan,
    }
    if exploration_gate is not None:
        plan["exploration_gate"] = exploration_gate
    plan["disjoint_check"] = verify_disjoint_shards(plan)
    return plan


def plan_waves_from_prescan(
    graph_dir: Path,
    *,
    max_shards: int = 3,
    readonly_verifier_batches: int = 2,
    exclude_non_c_end: bool = True,
    separate_boundary_families: bool = True,
    max_families_per_shard: int | None = None,
    max_weight_per_shard: int | None = None,
) -> dict[str, Any]:
    site_id, families = _families_from_prescan(graph_dir)
    gate = _load_exploration_gate(graph_dir)
    return plan_waves_from_families(
        site_id,
        families,
        max_shards=max_shards,
        readonly_verifier_batches=readonly_verifier_batches,
        exploration_gate=gate,
        exclude_non_c_end=exclude_non_c_end,
        separate_boundary_families=separate_boundary_families,
        max_families_per_shard=max_families_per_shard,
        max_weight_per_shard=max_weight_per_shard,
    )


def verify_disjoint_shards(wave_plan: dict[str, Any]) -> dict[str, Any]:
    """Confirm strict 4-way mutual exclusion across Wave 1 + Wave 2 shards:
      1. Owned code/template/seed files (zero overlap + zero shared hotspot violations)
      2. Owned route families
      3. Owned concrete routes
      4. Owned risk gates
    """
    wave1 = wave_plan.get("wave1_base") or {}
    shards = (wave_plan.get("wave2_parallel") or {}).get("shards") or []

    file_owner: dict[str, str] = {}
    collisions: list[dict[str, str]] = []
    hotspot_violations: list[dict[str, str]] = []
    hotspots = set(SHARED_HOTSPOT_FILES)

    family_owner: dict[str, str] = {}
    family_collisions: list[dict[str, str]] = []

    route_owner: dict[str, str] = {}
    route_collisions: list[dict[str, str]] = []

    gate_owner: dict[str, str] = {}
    risk_gate_collisions: list[dict[str, str]] = []

    def _extract_ownership(unit: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
        fams = [str(x) for x in (unit.get("owned_families") or []) if str(x)]
        routes = [str(x) for x in (unit.get("owned_routes") or []) if str(x)]
        gates = [str(x) for x in (unit.get("owned_risk_gates") or []) if str(x)]
        if not fams and unit.get("families"):
            fams = [str(f.get("id")) for f in unit["families"] if isinstance(f, dict) and f.get("id")]
        if not routes and unit.get("families"):
            routes = list(
                dict.fromkeys(
                    str(r)
                    for f in unit["families"]
                    if isinstance(f, dict)
                    for r in (f.get("routes") or [])
                    if str(r)
                )
            )
        if not gates and unit.get("families"):
            gates = list(
                dict.fromkeys(
                    str(g)
                    for f in unit["families"]
                    if isinstance(f, dict)
                    for g in (f.get("risk_gates") or [])
                    if str(g)
                )
            )
        return fams, routes, gates

    def _register_subgraph(owner_id: str, unit: dict[str, Any]) -> None:
        fams, routes, gates = _extract_ownership(unit)
        for fid in fams:
            if fid in family_owner and family_owner[fid] != owner_id:
                family_collisions.append({"family": fid, "owner_a": family_owner[fid], "owner_b": owner_id})
            else:
                family_owner[fid] = owner_id
        for route in routes:
            if route in route_owner and route_owner[route] != owner_id:
                route_collisions.append({"route": route, "owner_a": route_owner[route], "owner_b": owner_id})
            else:
                route_owner[route] = owner_id
        for gid in gates:
            if gid in gate_owner and gate_owner[gid] != owner_id:
                risk_gate_collisions.append({"gate_id": gid, "owner_a": gate_owner[gid], "owner_b": owner_id})
            else:
                gate_owner[gid] = owner_id

    if wave1:
        _register_subgraph("wave1_base", wave1)

    shard_weights: dict[str, int] = {}
    for shard in shards:
        sid = str(shard.get("shard_id") or "unknown")
        shard_weights[sid] = int(shard.get("complexity_weight") or len(shard.get("families") or []))
        _register_subgraph(sid, shard)
        for fpath in shard.get("owned_files") or []:
            norm = str(fpath).strip().lstrip("./")
            if norm in hotspots:
                hotspot_violations.append({"shard_id": sid, "file": norm})
            if norm in file_owner and file_owner[norm] != sid:
                collisions.append({"file": norm, "shard_a": file_owner[norm], "shard_b": sid})
            else:
                file_owner[norm] = sid

    positive_weights = [w for w in shard_weights.values() if w > 0]
    load_balance_ratio = (
        round(max(positive_weights) / min(positive_weights), 2)
        if len(positive_weights) >= 2
        else 1.0
    )

    passed = (
        not collisions
        and not hotspot_violations
        and not family_collisions
        and not route_collisions
        and not risk_gate_collisions
    )
    return {
        "passed": passed,
        "collisions": collisions,
        "hotspot_violations": hotspot_violations,
        "family_collisions": family_collisions,
        "route_collisions": route_collisions,
        "risk_gate_collisions": risk_gate_collisions,
        "partition_summary": {
            "total_families": len(family_owner),
            "total_routes": len(route_owner),
            "total_risk_gates": len(gate_owner),
            "shard_weights": shard_weights,
            "load_balance_ratio": load_balance_ratio,
        },
    }


def validate_coverage_manifest(manifest: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
    """Validate the 3-Tier Coverage Depth Contract on a site's `coverage-manifest.json`."""
    families = manifest.get("families") or []
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    tier_counts: dict[str, int] = {t: 0 for t in VALID_DEPTH_TIERS}
    untyped_count = 0

    for fam in families:
        if not isinstance(fam, dict):
            continue
        fid = str(fam.get("id") or fam.get("name") or "unknown")
        status = str(fam.get("status") or "pending").lower()
        tier = str(fam.get("depth_tier") or "").strip()
        archetype = str(fam.get("source_archetype") or "").strip().lower()

        if status not in {"implemented", "verified", "passed"}:
            if strict:
                violations.append({"family": fid, "code": "FAMILY_INCOMPLETE", "detail": f"status={status!r}"})
            continue

        if tier not in VALID_DEPTH_TIERS:
            untyped_count += 1
            msg = {
                "family": fid,
                "code": "MISSING_DEPTH_TIER",
                "detail": "Implemented family must declare depth_tier in {boundary_shell, interactive_read, stateful_closed_loop}",
            }
            if strict:
                violations.append(msg)
            else:
                warnings.append(msg)
            continue

        tier_counts[tier] += 1

        if tier == "boundary_shell":
            if archetype not in VALID_BOUNDARY_ARCHETYPES:
                violations.append(
                    {
                        "family": fid,
                        "code": "UNJUSTIFIED_BOUNDARY_SHELL",
                        "detail": f"boundary_shell requires source_archetype in {sorted(VALID_BOUNDARY_ARCHETYPES)}, got {archetype!r}",
                    }
                )
        elif tier == "interactive_read":
            if TRANSACTIONAL_FAMILY_RE.search(fid) and archetype not in VALID_BOUNDARY_ARCHETYPES and not BOUNDARY_FAMILY_RE.search(fid):
                violations.append(
                    {
                        "family": fid,
                        "code": "SHALLOW_TRANSACTIONAL_FAMILY",
                        "detail": f"Transactional family {fid!r} is only interactive_read; expected stateful_closed_loop",
                    }
                )
        elif tier == "stateful_closed_loop":
            write_routes = fam.get("write_routes") or []
            tables = fam.get("tables") or []
            if not write_routes or not tables:
                violations.append(
                    {
                        "family": fid,
                        "code": "MISSING_STATEFUL_EVIDENCE",
                        "detail": "stateful_closed_loop requires non-empty write_routes and tables",
                    }
                )

    return {
        "schema_version": 1,
        "passed": len(violations) == 0,
        "families_total": len(families),
        "tier_counts": tier_counts,
        "untyped_implemented_count": untyped_count,
        "violations": violations,
        "warnings": warnings,
    }


def plan_targeted_repair_waves(
    affected_shards_data: dict[str, Any],
    *,
    site_id: str = "",
    max_shards: int = 3,
) -> dict[str, Any]:
    """Build a disjoint targeted repair plan from `affected_shards.json`, freezing verified 1:1 routes."""
    frozen = list(affected_shards_data.get("frozen_verified_routes") or [])
    raw_shards = [
        s
        for s in (affected_shards_data.get("affected_shards") or [])
        if isinstance(s, dict) and s.get("needs_local_repair")
    ]
    repair_families: list[dict[str, Any]] = []
    for sh in raw_shards:
        fam = _slug(str(sh.get("family") or "family"))
        routes = [
            str(r.get("local_route") or r.get("source_route") or "/")
            for r in (sh.get("routes") or [])
            if isinstance(r, dict)
        ]
        repair_families.append(
            {
                "id": fam,
                "routes": list(dict.fromkeys(routes)),
                "source_archetype": "interactive_app",
                "depth_tier": "stateful_closed_loop",
                "risk_gate_count": 0,
                "in_page_states_count": len(routes),
                "defect_count": len(sh.get("routes") or []),
            }
        )
    base_plan = plan_waves_from_families(
        site_id or "site",
        repair_families,
        max_shards=max(1, min(max_shards, max(1, len(repair_families)))),
    )
    return {
        "schema_version": 1,
        "mode": "targeted_repair",
        "site_id": site_id or "site",
        "is_fully_1to1": bool(affected_shards_data.get("is_fully_1to1")),
        "frozen_verified_routes": frozen,
        "affected_family_count": len(repair_families),
        "wave1_base": base_plan["wave1_base"],
        "wave2_parallel": base_plan["wave2_parallel"],
        "disjoint_check": base_plan["disjoint_check"],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="WebAnything Fork-Join Wave Planner & 3-Tier Coverage Validator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_plan = sub.add_parser("plan", help="Generate wave-plan.json from web_graph dir or coverage-manifest.json")
    p_plan.add_argument("--graph-dir", type=Path, default=None, help="Path to evidence/web_graph directory")
    p_plan.add_argument("--manifest", type=Path, default=None, help="Path to coverage-manifest.json")
    p_plan.add_argument("--out", type=Path, required=True, help="Output wave-plan.json path")
    p_plan.add_argument("--max-shards", type=int, default=3)
    p_plan.add_argument("--max-families-per-shard", type=int)
    p_plan.add_argument("--max-weight-per-shard", type=int)
    p_plan.add_argument("--micro-shards", action="store_true", help="Default bounds: 3 families / weight 90")
    p_plan.add_argument("--no-exclude-b2b", action="store_true")
    p_plan.add_argument(
        "--include-boundary-in-shards",
        action="store_true",
        help="Keep SaaS marketing/legal/OAuth boundary families inside Wave 2 shards instead of separating them into P1 boundary_families",
    )
    p_plan.add_argument("--readonly-batches", type=int, default=2)
    p_plan.add_argument(
        "--require-complete",
        action="store_true",
        help="Fail with exit code 3 if coverage_report.json reports exploration is not yet complete",
    )

    p_rep = sub.add_parser("plan-repair", help="Generate targeted disjoint repair wave plan from affected_shards.json")
    p_rep.add_argument("--affected-shards", type=Path, required=True, help="Path to affected_shards.json")
    p_rep.add_argument("--site-id", type=str, default="")
    p_rep.add_argument("--out", type=Path, required=True, help="Output repair-wave-plan.json path")
    p_rep.add_argument("--max-shards", type=int, default=3)

    p_disjoint = sub.add_parser("check-disjoint", help="Verify Wave 2 shards have zero write collisions")
    p_disjoint.add_argument("wave_plan", type=Path)

    p_val = sub.add_parser("validate-manifest", help="Validate 3-tier depth contract on coverage-manifest.json")
    p_val.add_argument("manifest", type=Path)
    p_val.add_argument("--non-strict", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd == "plan":
        packing = {
            "exclude_non_c_end": not args.no_exclude_b2b,
            "separate_boundary_families": not args.include_boundary_in_shards,
            "max_families_per_shard": args.max_families_per_shard if args.max_families_per_shard is not None else (3 if args.micro_shards else None),
            "max_weight_per_shard": args.max_weight_per_shard if args.max_weight_per_shard is not None else (90 if args.micro_shards else None),
        }
        if any(packing[k] is not None and packing[k] < 1 for k in ("max_families_per_shard", "max_weight_per_shard")):
            print("error: shard limits must be positive", file=sys.stderr)
            return 2
        if args.graph_dir is not None and (args.graph_dir / "graph.json").is_file():
            plan = plan_waves_from_prescan(
                args.graph_dir.resolve(),
                max_shards=args.max_shards,
                readonly_verifier_batches=args.readonly_batches,
                **packing,
            )
        elif args.manifest is not None and args.manifest.is_file():
            data = json.loads(args.manifest.read_text(encoding="utf-8"))
            plan = plan_waves_from_families(
                str(data.get("site_id") or args.manifest.parent.name),
                list(data.get("families") or []),
                max_shards=args.max_shards,
                readonly_verifier_batches=args.readonly_batches,
                **packing,
            )
        else:
            print("error: provide --graph-dir (with graph.json) or --manifest", file=sys.stderr)
            return 2
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        gate = plan.get("exploration_gate")
        capacity_ok = plan["wave2_parallel"]["capacity_check"]["passed"]
        gate_ok = True
        if args.require_complete and isinstance(gate, dict) and not gate.get("is_exploration_complete"):
            gate_ok = False
        print(
            json.dumps(
                {
                    "status": "ok" if (plan["disjoint_check"]["passed"] and capacity_ok and gate_ok) else "gated",
                    "out": str(args.out),
                    "shards": plan["wave2_parallel"]["shard_count"],
                    "disjoint": plan["disjoint_check"]["passed"],
                    "exploration_complete": gate.get("is_exploration_complete") if isinstance(gate, dict) else None,
                    "partition_summary": plan["disjoint_check"].get("partition_summary"),
                },
                ensure_ascii=False,
            )
        )
        if not plan["disjoint_check"]["passed"] or not capacity_ok:
            return 2
        if not gate_ok:
            return 3
        return 0

    if args.cmd == "plan-repair":
        raw = json.loads(args.affected_shards.read_text(encoding="utf-8"))
        plan = plan_targeted_repair_waves(raw, site_id=args.site_id, max_shards=args.max_shards)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "status": "ok" if plan["disjoint_check"]["passed"] else "collision",
                    "out": str(args.out),
                    "affected_families": plan["affected_family_count"],
                    "frozen_verified_routes": len(plan["frozen_verified_routes"]),
                    "disjoint": plan["disjoint_check"]["passed"],
                },
                ensure_ascii=False,
            )
        )
        return 0 if plan["disjoint_check"]["passed"] else 2

    if args.cmd == "check-disjoint":
        plan = json.loads(args.wave_plan.read_text(encoding="utf-8"))
        res = verify_disjoint_shards(plan)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["passed"] else 2

    if args.cmd == "validate-manifest":
        data = json.loads(args.manifest.read_text(encoding="utf-8"))
        res = validate_coverage_manifest(data, strict=not args.non_strict)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["passed"] else 2

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
