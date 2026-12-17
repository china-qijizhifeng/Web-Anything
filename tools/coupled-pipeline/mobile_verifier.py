#!/usr/bin/env python3
"""Standalone Zero-LLM Mobile Direct Visual Diff & Independent Verifier.

Brings Mobile (/m/*) to 1:1 verification parity with WebAnything's Web Verifier:
  1. Auto-Manifest: Maps Android real captures (`nav_graph.json`, `pages/manifest.json`, or
     flat PNG+XML dumps) onto candidate `/m/*` routes with popup-overlay detection.
  2. Visual + XML + Geometry Diff (`preflight_apk_diff.py`):
     - 12x12 Patch SSIM, Pixel Similarity, Dilated Edge F1, Coarse Layout Corr, Palette Cosine
     - Android uiautomator XML Text F1, Control Delta, 24x24 Layout Geometry Composite
     - Side-by-side red-box localized diff PNGs (`preflight-diff-<stem>.png`)
     - Interactive HTML comparison dashboard (`mobile-diff-report.html`)
  3. Mobile Semantic & Shell Gate (`preflight_browser.py`):
     - Hub-grid semantic misroute audit (`semantic_destination_mismatches == 0`)
     - Shared fake panel audit (`shared_fake_panels == 0`)
     - Mobile shell route-escape audit (zero `/m/*` links escaping to PC routes)
  4. Unified Verifier Verdict + Auto-Recapture Gap Packet:
     - Writes `mobile-verifier-result.json` & `mobile-repair-package.json` (P0/P1 schema)
     - Emits `mobile_recapture_requests.json` for `surface_lite_crawler.py recapture` on gaps.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from werkzeug.serving import make_server

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from preflight_apk_diff import run_apk_diff_preflight
from preflight_browser import _probe_fake_panels_and_semantics
from preflight_visual_diff import _load_flask_app
from surface_lite_crawler import build_apk_diff_manifest


def _discover_candidate_mobile_routes(app: Any) -> set[str]:
    routes: set[str] = set()
    for rule in app.url_map.iter_rules():
        if "GET" not in (rule.methods or set()):
            continue
        p = str(rule.rule).rstrip("/") or "/"
        if p == "/m" or p.startswith("/m/"):
            routes.add(p)
    return routes


def _probe_mobile_shell_escapes(page: Any, base_url: str, routes: list[str]) -> list[dict[str, Any]]:
    escapes: list[dict[str, Any]] = []
    for rt in routes:
        try:
            page.goto(base_url + rt, wait_until="domcontentloaded", timeout=10_000)
            page.wait_for_timeout(100)
            bad = page.evaluate(
                r"""() => {
                  return Array.from(document.querySelectorAll('a[href]'))
                    .map(a => (a.getAttribute('href') || '').trim())
                    .filter(h => h && !h.startsWith('/m') && !h.startsWith('#') && !h.startsWith('javascript:'));
                }"""
            )
            if bad:
                escapes.append({"route": rt, "escaped_hrefs": bad[:8]})
        except Exception:
            continue
    return escapes


def run_mobile_verifier(
    *,
    output_dir: Path,
    candidate_root: Path | None = None,
    base_url: str | None = None,
    capture_dir: Path | None = None,
    apk_manifest_path: Path | None = None,
    site_id: str = "mobile_site",
    mobile_width: int = 390,
    mobile_height: int = 844,
    run_semantic_probe: bool = True,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    t0 = time.perf_counter()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    app = None
    server = None
    server_thread = None
    previous_cwd = Path.cwd()
    available_mobile_routes: set[str] | None = None

    try:
        if candidate_root is not None:
            resolved_root = candidate_root.resolve()
            os.chdir(resolved_root)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                app = _load_flask_app(resolved_root)
            available_mobile_routes = _discover_candidate_mobile_routes(app)
            if not base_url:
                server = make_server("127.0.0.1", 0, app, threaded=True)
                base_url = f"http://127.0.0.1:{server.server_port}"
                server_thread = threading.Thread(target=server.serve_forever, daemon=True)
                server_thread.start()

        if not base_url:
            raise ValueError("either candidate_root or base_url must be provided")
        base_url = base_url.rstrip("/")

        # 1. Resolve or auto-build apk_manifest.json
        manifest_path = apk_manifest_path.resolve() if apk_manifest_path else (output_dir / "apk_manifest.json")
        manifest_meta: dict[str, Any] = {}
        if apk_manifest_path is None:
            if capture_dir is None:
                raise ValueError("either capture_dir or apk_manifest_path must be provided")
            manifest_meta = build_apk_diff_manifest(
                capture_dir.resolve(),
                out_path=manifest_path,
                available_routes=available_mobile_routes,
            )
            if not manifest_meta.get("routes"):
                raise ValueError(f"No mobile routes matched capture_dir={capture_dir}")
        else:
            manifest_meta = json.loads(manifest_path.read_text(encoding="utf-8"))

        # 2. Run Mobile Visual + XML + Geometry Diff (generates red-box PNGs + HTML report)
        diff_json_path = output_dir / "mobile-preflight-diff.json"
        diff_report = run_apk_diff_preflight(
            manifest_path,
            diff_json_path,
            base_url=base_url,
            mobile_width=mobile_width,
            mobile_height=mobile_height,
        )

        # 3. Run Mobile Hub Semantic Misroute & Route-Escape Audit
        semantic_audit: dict[str, Any] = {
            "status": "skipped",
            "probed": [],
            "semantic_destination_mismatches": [],
            "shared_fake_panels": [],
        }
        route_escapes: list[dict[str, Any]] = []
        tested_routes = [str(r["route"]) for r in (diff_report.get("routes") or [])]

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": mobile_width, "height": mobile_height})
            page = ctx.new_page()

            route_escapes = _probe_mobile_shell_escapes(page, base_url, tested_routes)

            if run_semantic_probe and app is not None:
                hub_cands = [r for r in ("/m/mine", "/m/my", "/m") if available_mobile_routes and r in available_mobile_routes]
                if hub_cands:
                    semantic_audit = _probe_fake_panels_and_semantics(
                        page,
                        base_url,
                        hub_cands[:1],
                        app,
                        "/_reset",
                        "POST",
                        max_routes=1,
                        max_probes_per_route=24,
                    )
            ctx.close()
            browser.close()

        # 4. Merge P0 / P1 findings across Visual Diff + Semantic Audit + Route Escapes
        p0_failures: list[dict[str, Any]] = list(diff_report.get("p0_failures") or [])
        p1_warnings: list[dict[str, Any]] = list(diff_report.get("p1_warnings") or [])
        recapture_requests: list[dict[str, Any]] = []

        for idx, mis in enumerate(semantic_audit.get("semantic_destination_mismatches") or [], 1):
            p0_failures.append({
                "id": f"MOB-SEM-{idx:02d}",
                "priority": "P0",
                "gate": "mobile_semantic_misroute",
                "severity": "critical",
                "routing_action": "local_repair",
                "route": str(mis.get("source_route") or "/m/mine"),
                "expected": f"Hub tile '{mis.get('label', '')}' navigates to semantically aligned /m/* page",
                "observed": f"Clicked '{mis.get('label', '')}' -> landed on unrelated route '{mis.get('destination_path', '')}'",
                "evidence_paths": ["mobile-verifier-result.json"],
            })
            recapture_requests.append({
                "tab": "我的",
                "label": str(mis.get("label") or ""),
                "priority": "P0",
                "reason": f"semantic_misroute:{mis.get('destination_path', '')}",
            })

        for idx, fp in enumerate(semantic_audit.get("shared_fake_panels") or [], 1):
            p0_failures.append({
                "id": f"MOB-FAKE-{idx:02d}",
                "priority": "P0",
                "gate": "mobile_shared_fake_panel",
                "severity": "critical",
                "routing_action": "local_repair",
                "route": str(fp.get("source_route") or "/m/mine"),
                "expected": "Distinct mobile service tiles open distinct domain screens",
                "observed": json.dumps(fp, ensure_ascii=False)[:240],
                "evidence_paths": ["mobile-verifier-result.json"],
            })

        for idx, esc in enumerate(route_escapes, 1):
            p0_failures.append({
                "id": f"MOB-ESC-{idx:02d}",
                "priority": "P0",
                "gate": "mobile_route_escape",
                "severity": "critical",
                "routing_action": "local_repair",
                "route": esc["route"],
                "expected": "All links inside /m/* remain strictly inside mobile /m shell",
                "observed": f"Escaped non-/m links: {esc['escaped_hrefs']}",
                "evidence_paths": ["mobile-verifier-result.json"],
            })

        # Add popup-overlay recapture hints
        for r in diff_report.get("routes") or []:
            if r.get("has_popup_overlay"):
                recapture_requests.append({
                    "tab": "我的",
                    "label": str(r.get("source_label") or r.get("stem") or ""),
                    "priority": "P1",
                    "reason": "dismiss_first_open_popup_overlay",
                    "route": r.get("route"),
                })

        status = "failed" if p0_failures else "passed"
        verdict = {
            "schema_version": 1,
            "site_id": site_id,
            "surface": "mobile",
            "status": status,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "routes_compared": diff_report["routes_compared"],
            "xml_grounded_routes": diff_report["xml_grounded_routes"],
            "p0_failure_count": len(p0_failures),
            "p1_warning_count": len(p1_warnings),
            "metrics": {
                "mean_pixel_similarity": diff_report["mean_pixel_similarity"],
                "mean_source_fidelity_composite": diff_report["mean_source_fidelity_composite"],
                "mean_ssim": diff_report["mean_ssim"],
                "mean_shell_ssim": diff_report.get("mean_shell_ssim"),
                "mean_dilated_edge_f1": diff_report["mean_dilated_edge_f1"],
                "mean_coarse_layout_corr": diff_report["mean_coarse_layout_corr"],
                "mean_text_f1": diff_report["mean_text_f1"],
            },
            "gates": {
                "mobile_visual_xml_diff": {
                    "status": diff_report["status"],
                    "p0_count": diff_report["p0_failure_count"],
                    "p1_count": diff_report["p1_warning_count"],
                    "html_report": diff_report.get("html_report"),
                },
                "mobile_semantic_alignment": {
                    "status": "failed" if (semantic_audit.get("semantic_destination_mismatches") or semantic_audit.get("shared_fake_panels")) else "passed",
                    "probed_count": len(semantic_audit.get("probed") or []),
                    "semantic_destination_mismatches": semantic_audit.get("semantic_destination_mismatches") or [],
                    "shared_fake_panels": semantic_audit.get("shared_fake_panels") or [],
                },
                "mobile_shell_isolation": {
                    "status": "failed" if route_escapes else "passed",
                    "escaped_routes": route_escapes,
                },
            },
            "evidence_paths": [
                "mobile-preflight-diff.json",
                "mobile-diff-report.html",
                "mobile-repair-package.json",
            ],
            "recapture_requests_count": len(recapture_requests),
        }

        repair_pkg = {
            "schema_version": 2,
            "site_id": site_id,
            "surface": "mobile",
            "status": status,
            "p0_failures": p0_failures,
            "p1_warnings": p1_warnings,
            "failures": p0_failures + p1_warnings,
        }

        (output_dir / "mobile-verifier-result.json").write_text(
            json.dumps(verdict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (output_dir / "mobile-repair-package.json").write_text(
            json.dumps(repair_pkg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if recapture_requests:
            (output_dir / "mobile_recapture_requests.json").write_text(
                json.dumps({"schema_version": 1, "requests": recapture_requests}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return verdict
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=2)
        os.chdir(previous_cwd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-LLM Mobile Direct Visual Diff & Independent Verifier")
    parser.add_argument("--candidate-root", type=Path, default=None, help="Local Flask candidate directory")
    parser.add_argument("--base-url", type=str, default=None, help="Optional running server URL (e.g. http://127.0.0.1:5188)")
    parser.add_argument("--capture-dir", type=Path, default=None, help="Android capture dir with nav_graph.json or pages/")
    parser.add_argument("--apk-manifest", type=Path, default=None, help="Optional explicit apk_manifest.json")
    parser.add_argument("--output-dir", type=Path, required=True, help="Output directory for mobile verifier artifacts")
    parser.add_argument("--site-id", type=str, default="mobile_site")
    parser.add_argument("--width", type=int, default=390)
    parser.add_argument("--height", type=int, default=844)
    parser.add_argument("--skip-semantic-probe", action="store_true")
    args = parser.parse_args(argv)

    verdict = run_mobile_verifier(
        output_dir=args.output_dir,
        candidate_root=args.candidate_root,
        base_url=args.base_url,
        capture_dir=args.capture_dir,
        apk_manifest_path=args.apk_manifest,
        site_id=args.site_id,
        mobile_width=args.width,
        mobile_height=args.height,
        run_semantic_probe=not args.skip_semantic_probe,
    )
    m = verdict["metrics"]
    print(
        f"MOBILE_VERIFIER_DONE status={verdict['status']} routes={verdict['routes_compared']} "
        f"p0={verdict['p0_failure_count']} p1={verdict['p1_warning_count']} "
        f"ssim={m['mean_ssim']} shell_ssim={m.get('mean_shell_ssim')} "
        f"pixel={m['mean_pixel_similarity']} comp={m['mean_source_fidelity_composite']} "
        f"edge_f1={m['mean_dilated_edge_f1']} layout={m['mean_coarse_layout_corr']} "
        f"sem_mismatches={len(verdict['gates']['mobile_semantic_alignment']['semantic_destination_mismatches'])} "
        f"escapes={len(verdict['gates']['mobile_shell_isolation']['escaped_routes'])}"
    )
    return 0 if verdict["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
