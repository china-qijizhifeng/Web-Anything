#!/usr/bin/env python3
"""Kakashi Stage 0: Export Web-First Shared Database, Media & API Contract (`web_contract.json`).

Reads an already-verified Web site directory (`sites/<site>/`) and emits a deterministic
machine-readable contract containing:
- SQLite schema, row counts, and representative sample rows (from `instance_seed/seed.db` or `instance/app.db`)
- All harvested high-res local media / official icon directories & file counts (`static/`)
- All Flask routes & REST mutation APIs (`/api/*`, `/_reset`)

Downstream Mobile (`/m`) & PC Desktop (`/desktop`) builders bind EVERY card/avatar/list/action
directly to this single source of truth — zero screenshot cropping, zero isolated fake mock data.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path
from typing import Any


def export_web_contract(site_dir: Path, out_path: Path) -> dict[str, Any]:
    site_dir = site_dir.resolve()
    db_candidates = [
        site_dir / "instance_seed" / "seed.db",
        site_dir / "instance" / "app.db",
        site_dir / "app.db",
    ]
    db_path = next((p for p in db_candidates if p.is_file()), None)

    tables: dict[str, Any] = {}
    if db_path:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        for (tname,) in cur.fetchall():
            cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{tname}")').fetchall()]
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
            samples = [
                {k: (str(row[k])[:120] if isinstance(row[k], str) else row[k]) for k in row.keys()}
                for row in conn.execute(f'SELECT * FROM "{tname}" LIMIT 2').fetchall()
            ]
            tables[tname] = {"columns": cols, "row_count": cnt, "samples": samples}
        conn.close()

    # Inventory static media buckets
    static_dir = site_dir / "static"
    media_buckets: dict[str, dict[str, Any]] = {}
    if static_dir.is_dir():
        for p in sorted(static_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(static_dir)
            bucket = rel.parts[0] if len(rel.parts) > 1 else "_root"
            rec = media_buckets.setdefault(bucket, {"count": 0, "exts": {}, "examples": []})
            rec["count"] += 1
            ext = p.suffix.lower() or "(none)"
            rec["exts"][ext] = rec["exts"].get(ext, 0) + 1
            if len(rec["examples"]) < 6:
                rec["examples"].append(f"/static/{rel.as_posix()}")

    # Extract Flask routes across *.py
    route_re = re.compile(r"@\w+\.(?:route|get|post|put|delete)\(\s*['\"]([^'\"]+)['\"]([^)]*)\)")
    routes: list[dict[str, str]] = []
    for pyf in sorted(site_dir.glob("*.py")):
        txt = pyf.read_text(encoding="utf-8", errors="ignore")
        for m in route_re.finditer(txt):
            routes.append({"file": pyf.name, "path": m.group(1), "meta": m.group(2).strip()[:60]})

    contract = {
        "schema_version": "kakashi_web_contract_v1",
        "site_id": site_dir.name,
        "site_dir": str(site_dir),
        "db_path": str(db_path) if db_path else None,
        "tables": tables,
        "media_buckets": media_buckets,
        "api_routes": [r for r in routes if "/api/" in r["path"] or r["path"] == "/_reset"],
        "web_routes_count": len([r for r in routes if not r["path"].startswith(("/m", "/desktop", "/api"))]),
        "mobile_routes_count": len([r for r in routes if r["path"].startswith("/m") or r["file"].startswith("mobile")]),
        "desktop_routes_count": len([r for r in routes if r["path"].startswith("/desktop") or r["file"].startswith("desktop")]),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(contract, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return contract


def main() -> None:
    ap = argparse.ArgumentParser(description="Export Kakashi Web Contract from a verified Web site.")
    ap.add_argument("--site-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    c = export_web_contract(args.site_dir, args.out)
    print(
        f"Exported Web Contract for {c['site_id']}: {len(c['tables'])} tables, "
        f"{sum(b['count'] for b in c['media_buckets'].values())} static assets, "
        f"{len(c['api_routes'])} API routes -> {args.out}"
    )


if __name__ == "__main__":
    main()
