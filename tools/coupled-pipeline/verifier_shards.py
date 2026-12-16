#!/usr/bin/env python3
"""Deterministic helpers for Symmetric Fork-Join Sharded Verification.

Provides four composable primitives used by `run_site_to_completion.sh`:
1. `plan`: Compute per-shard + shared-base content hashes, reuse locked-in passed
   shards whose module & base files are unchanged since their last pass, and emit
   the exact list of shards that must be re-verified.
2. `isolate`: Create a fast (<50ms) isolated runtime copy of the candidate site
   for each parallel Shard Verifier — symlinking heavy read-only `static/` media
   while copying mutable code, templates, seeds, and `instance/` SQLite DB so
   concurrent `/_reset` + write tests never collide.
3. `merge`: Deterministically fold all `shard-verify-*.json` findings into the
   unified `verifier-result.json` + `repair-package.json` (guaranteeing zero
   dropped shard P0s) and persist newly passed shard hashes into
   `verified-shards.json` for Cycle 2+ lock-in.
4. `record-recapture`: Append attempted Auto-Recapture URLs/routes into
   `recapture-attempts.json` so uncapturable cross-domain / anti-bot targets
   are tried once rather than deadlocking across infinite cycles.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any


SHARED_BASE_NAMES = frozenset({"app.py", "db.py", "models.py", "shared.py", "utils.py", "config.py"})
IGNORED_DIR_NAMES = frozenset({"__pycache__", ".pytest_cache", ".git", "node_modules"})
SYMLINK_ASSET_DIRS = frozenset({"static"})


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _hash_files(root: Path, rel_paths: list[str]) -> str:
    h = hashlib.sha256()
    for rel in sorted(set(rel_paths)):
        p = root / rel
        if not p.is_file():
            continue
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(p.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def _collect_all_code_relpaths(candidate_root: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(candidate_root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIR_NAMES)
        dp = Path(dirpath)
        rel_dir = dp.relative_to(candidate_root)
        # Skip runtime mutable DB files when computing static code hashes
        if rel_dir.parts and rel_dir.parts[0] == "instance":
            continue
        for fn in sorted(filenames):
            if fn.endswith((".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3")):
                continue
            out.append(str((rel_dir / fn).as_posix()))
    return out


def compute_shard_hashes(candidate_root: Path, wave_plan: dict[str, Any]) -> dict[str, Any]:
    """Compute `(base_hash, shard_hashes)` from candidate files and wave-plan ownership."""
    all_files = _collect_all_code_relpaths(candidate_root)
    shards = (wave_plan.get("wave2_parallel") or {}).get("shards") or []

    owned_by_shard: dict[str, list[str]] = {}
    all_owned: set[str] = set()
    for sh in shards:
        sid = str(sh.get("shard_id") or "").strip()
        if not sid:
            continue
        explicit = [str(f).strip() for f in (sh.get("owned_files") or []) if str(f).strip()]
        # Also include any files whose path contains the shard id (e.g. templates/wave2_a/*, static/wave2_a.css)
        matched = [f for f in all_files if f in explicit or f"/{sid}." in f"/{f}" or f"/{sid}/" in f"/{f}" or f"_{sid}." in f]
        owned_by_shard[sid] = sorted(set(matched))
        all_owned.update(owned_by_shard[sid])

    # Shared base files = everything NOT exclusively owned by a wave2 shard (excluding heavy captured binary media)
    base_files = [
        f for f in all_files
        if f not in all_owned
        and not f.startswith(("static/captured/", "static/official/", "static/media/"))
    ]
    base_hash = _hash_files(candidate_root, base_files)

    shard_hashes: dict[str, str] = {}
    for sid, files in owned_by_shard.items():
        shard_hashes[sid] = _hash_files(candidate_root, files) if files else "empty"

    return {
        "base_hash": base_hash,
        "base_file_count": len(base_files),
        "shard_hashes": shard_hashes,
        "shard_file_counts": {sid: len(fs) for sid, fs in owned_by_shard.items()},
    }


def plan_verifier_shards(
    candidate_root: Path,
    wave_plan_path: Path,
    verified_shards_path: Path,
    out_shards_dir: Path,
) -> dict[str, Any]:
    """Determine which shards can reuse locked-in passes vs which must run now."""
    wave_plan = _read_json(wave_plan_path)
    if not isinstance(wave_plan, dict):
        return {"shards_to_run": [], "shards_cached": [], "error": "missing_or_invalid_wave_plan"}

    hashes = compute_shard_hashes(candidate_root, wave_plan)
    lock_registry = _read_json(verified_shards_path)
    if not isinstance(lock_registry, dict):
        lock_registry = {"schema_version": 1, "shards": {}}
    locked_map = lock_registry.get("shards") if isinstance(lock_registry.get("shards"), dict) else {}

    out_shards_dir.mkdir(parents=True, exist_ok=True)
    shards = (wave_plan.get("wave2_parallel") or {}).get("shards") or []
    to_run: list[str] = []
    cached: list[str] = []

    for sh in shards:
        sid = str(sh.get("shard_id") or "").strip()
        if not sid:
            continue
        cur_base = hashes["base_hash"]
        cur_mod = hashes["shard_hashes"].get(sid, "empty")
        prev = locked_map.get(sid) if isinstance(locked_map.get(sid), dict) else None
        if (
            prev
            and prev.get("status") == "passed"
            and prev.get("base_hash") == cur_base
            and prev.get("module_hash") == cur_mod
        ):
            cached.append(sid)
            cached_report = {
                "schema_version": 1,
                "shard_id": sid,
                "status": "passed",
                "cached_lock_in": True,
                "base_hash": cur_base,
                "module_hash": cur_mod,
                "locked_at_epoch": prev.get("verified_at_epoch"),
                "owned_families": sh.get("owned_families") or [],
                "owned_routes": sh.get("owned_routes") or [],
                "p0_failures": [],
                "p1_warnings": prev.get("p1_warnings") or [],
            }
            (out_shards_dir / f"shard-verify-{sid}.json").write_text(
                json.dumps(cached_report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        else:
            to_run.append(sid)

    return {
        "schema_version": 1,
        "base_hash": hashes["base_hash"],
        "shard_hashes": hashes["shard_hashes"],
        "shards_to_run": to_run,
        "shards_cached": cached,
    }


def prepare_isolated_candidate(candidate_root: Path, dest_dir: Path) -> Path:
    """Create a fast isolated runtime clone of candidate_root with read-only symlinked static assets."""
    candidate_root = candidate_root.resolve()
    dest_dir = dest_dir.resolve()
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    for entry in sorted(candidate_root.iterdir()):
        if entry.name in IGNORED_DIR_NAMES:
            continue
        target = dest_dir / entry.name
        if entry.is_dir() and entry.name in SYMLINK_ASSET_DIRS:
            os.symlink(entry, target, target_is_directory=True)
        elif entry.is_dir():
            shutil.copytree(
                entry,
                target,
                symlinks=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
        else:
            shutil.copy2(entry, target)
    return dest_dir


def merge_shard_verifier_reports(
    verifier_dir: Path,
    shards_dir: Path,
    wave_plan_path: Path,
    verified_shards_path: Path,
    candidate_root: Path,
) -> dict[str, Any]:
    """Fold all shard-verify-*.json results into verifier-result.json & repair-package.json and update lock-in registry."""
    wave_plan = _read_json(wave_plan_path) or {}
    hashes = compute_shard_hashes(candidate_root, wave_plan) if isinstance(wave_plan, dict) else {"base_hash": "", "shard_hashes": {}}

    shard_reports: list[dict[str, Any]] = []
    if shards_dir.is_dir():
        for sp in sorted(shards_dir.glob("shard-verify-*.json")):
            data = _read_json(sp)
            if isinstance(data, dict):
                shard_reports.append(data)
        # Fallback: also scan per-shard subdirectories `<shards_dir>/<sid>/repair-package.json`
        seen_sids = {str(r.get("shard_id") or "") for r in shard_reports}
        for sub in sorted(shards_dir.iterdir()):
            if not sub.is_dir():
                continue
            sid = sub.name
            if sid in seen_sids:
                continue
            vr = _read_json(sub / "verifier-result.json")
            rp = _read_json(sub / "repair-package.json")
            if isinstance(vr, dict) or isinstance(rp, dict):
                fails = list((rp or {}).get("failures") or [])
                p0s = [f for f in fails if isinstance(f, dict) and str(f.get("priority") or "P0").upper() == "P0"]
                p1s = [f for f in fails if isinstance(f, dict) and str(f.get("priority") or "").upper() == "P1"]
                st = str((vr or {}).get("status") or ("passed" if not p0s else "failed"))
                rec = {
                    "schema_version": 1,
                    "shard_id": sid,
                    "status": st,
                    "cached_lock_in": False,
                    "p0_failures": p0s,
                    "p1_warnings": p1s,
                }
                shard_reports.append(rec)
                (shards_dir / f"shard-verify-{sid}.json").write_text(
                    json.dumps(rec, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )

    # Update verified-shards.json lock-in registry for passing shards
    lock_reg = _read_json(verified_shards_path)
    if not isinstance(lock_reg, dict):
        lock_reg = {"schema_version": 1, "shards": {}}
    locked_map = lock_reg.setdefault("shards", {})
    now_ts = time.time()

    merged_shard_failures: list[dict[str, Any]] = []
    passed_shards: list[str] = []
    failed_shards: list[str] = []

    for rep in shard_reports:
        sid = str(rep.get("shard_id") or "").strip()
        p0s = [f for f in (rep.get("p0_failures") or []) if isinstance(f, dict)]
        p1s = [f for f in (rep.get("p1_warnings") or []) if isinstance(f, dict)]
        all_f = [f for f in (rep.get("failures") or []) if isinstance(f, dict)]
        if not p0s and not p1s and all_f:
            for f in all_f:
                if str(f.get("priority") or "P0").upper() == "P1":
                    p1s.append(f)
                else:
                    p0s.append(f)
        for f in p0s:
            item = dict(f)
            item.setdefault("priority", "P0")
            item.setdefault("shard_id", sid)
            merged_shard_failures.append(item)
        for f in p1s:
            item = dict(f)
            item.setdefault("priority", "P1")
            item.setdefault("shard_id", sid)
            merged_shard_failures.append(item)

        if rep.get("status") == "passed" and not p0s:
            passed_shards.append(sid)
            if sid:
                locked_map[sid] = {
                    "status": "passed",
                    "base_hash": hashes.get("base_hash", ""),
                    "module_hash": (hashes.get("shard_hashes") or {}).get(sid, "empty"),
                    "verified_at_epoch": now_ts,
                    "p1_warnings": p1s[:20],
                }
        else:
            failed_shards.append(sid)
            if sid and sid in locked_map:
                locked_map[sid]["status"] = "failed"

    verified_shards_path.parent.mkdir(parents=True, exist_ok=True)
    verified_shards_path.write_text(json.dumps(lock_reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Merge shard failures into top-level repair-package.json and verifier-result.json without duplicates
    rp_path = verifier_dir / "repair-package.json"
    vr_path = verifier_dir / "verifier-result.json"
    rp = _read_json(rp_path)
    if not isinstance(rp, dict):
        rp = {"schema_version": 2, "site_id": str((wave_plan or {}).get("site_id") or ""), "failures": []}
    existing_failures = [f for f in (rp.get("failures") or []) if isinstance(f, dict)]
    seen_keys = {
        (str(f.get("id") or ""), str(f.get("gate") or "").lower(), str(f.get("route") or "").split("?", 1)[0].lower())
        for f in existing_failures
    }
    added_count = 0
    for sf in merged_shard_failures:
        key = (str(sf.get("id") or ""), str(sf.get("gate") or "").lower(), str(sf.get("route") or "").split("?", 1)[0].lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        existing_failures.append(sf)
        added_count += 1
    rp["failures"] = existing_failures
    rp_path.write_text(json.dumps(rp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    vr = _read_json(vr_path)
    if isinstance(vr, dict):
        vr["shard_verification_summary"] = {
            "total_shards": len(shard_reports),
            "passed_shards": passed_shards,
            "failed_shards": failed_shards,
            "cached_lock_in_shards": [str(r.get("shard_id") or "") for r in shard_reports if r.get("cached_lock_in")],
        }
        has_shard_p0 = any(
            str(f.get("priority") or "P0").upper() == "P0"
            for f in existing_failures
        )
        if vr.get("status") == "passed" and (failed_shards or has_shard_p0):
            vr["status"] = "failed"
        vr_path.write_text(json.dumps(vr, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "schema_version": 1,
        "total_shards": len(shard_reports),
        "passed_shards": passed_shards,
        "failed_shards": failed_shards,
        "added_shard_failures": added_count,
    }


def record_recapture_attempts(requests_path: Path, attempts_path: Path) -> dict[str, Any]:
    """Record every route/URL attempted by Auto-Recapture so uncapturable targets do not loop infinitely."""
    req = _read_json(requests_path) or {}
    existing = _read_json(attempts_path)
    if not isinstance(existing, dict):
        existing = {"schema_version": 1, "attempted_routes": []}
    seen = set(str(x) for x in (existing.get("attempted_routes") or []) if x)
    added: list[str] = []
    for item in (req.get("requests") or []):
        if isinstance(item, dict):
            for k in ("route", "local_route", "path", "url"):
                val = str(item.get(k) or "").strip()
                if val and val not in seen:
                    seen.add(val)
                    added.append(val)
        elif isinstance(item, str) and item.strip() and item.strip() not in seen:
            seen.add(item.strip())
            added.append(item.strip())
    for ap in (req.get("action_paths") or []):
        if isinstance(ap, dict):
            for k in ("route", "start_route", "target_route", "url"):
                val = str(ap.get(k) or "").strip()
                if val and val not in seen:
                    seen.add(val)
                    added.append(val)
    existing["attempted_routes"] = sorted(seen)
    existing["updated_at_epoch"] = time.time()
    attempts_path.parent.mkdir(parents=True, exist_ok=True)
    attempts_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"total_attempted": len(seen), "newly_recorded": len(added)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Symmetric Fork-Join Verifier shard helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--candidate", type=Path, required=True)
    p_plan.add_argument("--wave-plan", type=Path, required=True)
    p_plan.add_argument("--verified-shards", type=Path, required=True)
    p_plan.add_argument("--out-shards-dir", type=Path, required=True)

    p_iso = sub.add_parser("isolate")
    p_iso.add_argument("--candidate", type=Path, required=True)
    p_iso.add_argument("--dest", type=Path, required=True)

    p_merge = sub.add_parser("merge")
    p_merge.add_argument("--verifier-dir", type=Path, required=True)
    p_merge.add_argument("--shards-dir", type=Path, required=True)
    p_merge.add_argument("--wave-plan", type=Path, required=True)
    p_merge.add_argument("--verified-shards", type=Path, required=True)
    p_merge.add_argument("--candidate", type=Path, required=True)

    p_rec = sub.add_parser("record-recapture")
    p_rec.add_argument("--requests", type=Path, required=True)
    p_rec.add_argument("--attempts", type=Path, required=True)

    args = parser.parse_args()
    if args.cmd == "plan":
        res = plan_verifier_shards(args.candidate, args.wave_plan, args.verified_shards, args.out_shards_dir)
    elif args.cmd == "isolate":
        prepare_isolated_candidate(args.candidate, args.dest)
        res = {"status": "ok", "dest": str(args.dest)}
    elif args.cmd == "merge":
        res = merge_shard_verifier_reports(args.verifier_dir, args.shards_dir, args.wave_plan, args.verified_shards, args.candidate)
    elif args.cmd == "record-recapture":
        res = record_recapture_attempts(args.requests, args.attempts)
    else:
        raise SystemExit(2)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
