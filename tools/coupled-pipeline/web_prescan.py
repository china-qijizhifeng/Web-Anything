#!/usr/bin/env python3
"""CLI for WebAnything's 0-LLM DSW-Hybrid Web Breadth Pre-Scanner & Login Bridge.

Subcommands:
  scan              Run 0-LLM deterministic breadth pre-scan (supports `--converge` natural
                    convergence + `--probe-in-page` L1->L2 click probing) and emit WebAnything
                    evidence + DSW-compatible `graph.json`, `risk_gates.json`,
                    `coverage_report.json`, and `checkpoint.json`.
  recapture         Incrementally re-capture targeted URLs (from `coverage_report.json`,
                    `recapture_requests.json`, or `--target-url`) on top of an existing checkpoint.
  login-bridge      Open a headed browser window for manual sign-in and persist Playwright
                    storage_state (zero secret printing) before `scan` or `scan --resume`.
  export-dsw-graph  Convert any existing WebAnything `evidence/` directory offline into a
                    DSW Inspector Dashboard-compatible AppGraph v2 bundle.
  audit             Compute and print the 4-class Web coverage report from an evidence dir.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from webanything.web_graph_explorer import (  # noqa: E402
    WebGraphExplorer,
    WebPrescanConfig,
    export_evidence_dir_to_dsw_graph,
    run_login_bridge,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_prescan.py",
        description="WebAnything 0-LLM DSW-Hybrid Web Pre-Scanner, Login Bridge & DSW Graph Exporter",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Run 0-LLM deterministic breadth pre-scan (Full mode)")
    p_scan.add_argument("--site-id", required=True, help="Site slug (e.g. bilibili)")
    p_scan.add_argument("--name", default="", help="Display name (defaults to --site-id)")
    p_scan.add_argument("--url", required=True, help="Entry source URL (e.g. https://www.bilibili.com/)")
    p_scan.add_argument("--evidence-dir", required=True, help="Target WebAnything evidence directory")
    p_scan.add_argument("--storage-state", default="", help="Optional Playwright storage_state JSON path")
    p_scan.add_argument("--allow-host", action="append", default=[], help="Extra allowed sibling/CDN host")
    p_scan.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Max total pages to capture (default: 16, or 120 when --converge is enabled)",
    )
    p_scan.add_argument(
        "--max-depth",
        type=int,
        default=None,
        help="Max BFS link depth from entry (default: 2, or 4 when --converge is enabled)",
    )
    p_scan.add_argument(
        "--max-family-deep",
        type=int,
        default=2,
        help="Max captured instances per parameterized route family (default: 2)",
    )
    p_scan.add_argument(
        "--converge",
        action="store_true",
        help="Run until natural frontier exhaustion or zero-gain convergence with in-page L1->L2 probing",
    )
    p_scan.add_argument(
        "--probe-in-page",
        action="store_true",
        help="Safely click representative non-link controls (tabs/filters/JS cards) on each page",
    )
    p_scan.add_argument(
        "--max-in-page-probes",
        type=int,
        default=4,
        help="Max representative in-page click probes per captured page (default: 4)",
    )
    p_scan.add_argument(
        "--max-zero-gain",
        type=int,
        default=8,
        help="Consecutive zero-gain pages before natural convergence stop (default: 8)",
    )
    p_scan.add_argument("--width", type=int, default=1440)
    p_scan.add_argument("--height", type=int, default=1000)
    p_scan.add_argument("--resume", action="store_true", help="Resume from checkpoint.json and re-probe auth-gated routes")
    p_scan.add_argument("--headed", action="store_true", help="Run Chromium in visible headed mode (useful for headless-degraded sites)")
    p_scan.add_argument("--cdp-url", default="", help="Optional authorized local Chrome CDP HTTP/WS URL")
    p_scan.add_argument("--dsw-graph-out", default="", help="Optional extra export directory for DSW Inspector Dashboard")

    p_recap = sub.add_parser("recapture", help="Targeted incremental recapture on top of existing checkpoint.json")
    p_recap.add_argument("--site-id", required=True, help="Site slug")
    p_recap.add_argument("--name", default="", help="Display name (defaults to --site-id)")
    p_recap.add_argument("--url", required=True, help="Entry source URL")
    p_recap.add_argument("--evidence-dir", required=True, help="Existing WebAnything evidence directory")
    p_recap.add_argument("--storage-state", default="", help="Optional Playwright storage_state JSON path")
    p_recap.add_argument("--allow-host", action="append", default=[], help="Extra allowed sibling/CDN host")
    p_recap.add_argument(
        "--requests",
        default="",
        help="Optional JSON file (recapture_requests.json or coverage_report.json) listing URLs to recapture",
    )
    p_recap.add_argument("--target-url", action="append", default=[], help="Explicit target URL to recapture (repeatable)")
    p_recap.add_argument("--max-pages", type=int, default=0, help="Optional page ceiling (0 = auto expand)")
    p_recap.add_argument("--max-depth", type=int, default=2)
    p_recap.add_argument("--max-family-deep", type=int, default=2)
    p_recap.add_argument("--max-in-page-probes", type=int, default=4)
    p_recap.add_argument("--width", type=int, default=1440)
    p_recap.add_argument("--height", type=int, default=1000)
    p_recap.add_argument(
        "--converge",
        action="store_true",
        help="Continue crawling newly discovered authenticated child links & in-page states until natural convergence",
    )
    p_recap.add_argument(
        "--headed",
        action="store_true",
        help="Run Chromium in visible headed mode to recapture headless-degraded routes cleanly",
    )
    p_recap.add_argument("--cdp-url", default="", help="Optional authorized local Chrome CDP HTTP/WS URL")
    p_recap.add_argument("--dsw-graph-out", default="", help="Optional extra export directory for DSW Inspector Dashboard")

    p_login = sub.add_parser("login-bridge", help="Open headed Chromium to log in manually and save storage_state")
    p_login.add_argument("--url", required=True, help="Entry or login URL")
    p_login.add_argument("--storage-state", required=True, help="Path to save Playwright storage_state JSON")
    p_login.add_argument("--width", type=int, default=1440)
    p_login.add_argument("--height", type=int, default=1000)

    p_exp = sub.add_parser("export-dsw-graph", help="Convert existing WebAnything evidence/ dir into DSW AppGraph v2")
    p_exp.add_argument("--evidence-dir", required=True, help="Existing WebAnything evidence directory")
    p_exp.add_argument("--out-dir", required=True, help="Target DSW graph directory")
    p_exp.add_argument("--site-id", required=True, help="Site slug")
    p_exp.add_argument("--name", default="", help="Display name")
    p_exp.add_argument("--url", required=True, help="Seed source URL")

    p_aud = sub.add_parser("audit", help="Run offline 4-class coverage audit on an existing evidence directory")
    p_aud.add_argument("--evidence-dir", required=True, help="Existing WebAnything evidence directory")
    p_aud.add_argument("--site-id", required=True, help="Site slug")
    p_aud.add_argument("--url", required=True, help="Seed source URL")

    return parser


def _load_recapture_targets(
    requests_path: str, explicit_urls: list[str]
) -> tuple[list[str], list[dict[str, object]]]:
    urls: list[str] = [u.strip() for u in explicit_urls if str(u).strip()]
    action_paths: list[dict[str, object]] = []
    if requests_path:
        data = json.loads(Path(requests_path).read_text(encoding="utf-8"))
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = (
                data.get("requests")
                or data.get("suggested_recapture")
                or data.get("urls")
                or data.get("remaining_frontier_sample")
                or []
            )
            for ap in data.get("action_paths") or []:
                if isinstance(ap, dict) and ap.get("url") and ap.get("steps"):
                    action_paths.append(ap)
        else:
            items = []
        for item in items:
            if isinstance(item, str) and item.strip():
                urls.append(item.strip())
            elif isinstance(item, dict):
                if item.get("steps") and (item.get("url") or item.get("requested_url") or item.get("target_url")):
                    action_paths.append(
                        {
                            "url": str(item.get("url") or item.get("requested_url") or item.get("target_url")).strip(),
                            "state_id": str(item.get("state_id") or item.get("id") or ""),
                            "steps": list(item.get("steps") or []),
                        }
                    )
                    continue
                cand = str(item.get("url") or item.get("requested_url") or item.get("target_url") or "").strip()
                if cand:
                    urls.append(cand)
    return list(dict.fromkeys(urls)), action_paths


def _load_recapture_urls(requests_path: str, explicit_urls: list[str]) -> list[str]:
    urls, _ = _load_recapture_targets(requests_path, explicit_urls)
    return urls


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd == "scan":
        converge = bool(args.converge)
        max_pages = args.max_pages if args.max_pages is not None else (120 if converge else 16)
        max_depth = args.max_depth if args.max_depth is not None else (4 if converge else 2)
        max_probes = max(8, int(args.max_in_page_probes)) if converge and args.max_in_page_probes == 4 else max(0, int(args.max_in_page_probes))
        cfg = WebPrescanConfig(
            site_id=args.site_id,
            display_name=args.name or args.site_id,
            seed_url=args.url,
            evidence_dir=Path(args.evidence_dir).resolve(),
            storage_state_path=Path(args.storage_state).resolve() if args.storage_state else None,
            extra_allowed_hosts=tuple(args.allow_host or ()),
            max_pages=max_pages,
            max_depth=max_depth,
            max_family_deep=args.max_family_deep,
            viewport_width=args.width,
            viewport_height=args.height,
            resume=bool(args.resume),
            dsw_graph_out=Path(args.dsw_graph_out).resolve() if args.dsw_graph_out else None,
            converge=converge,
            probe_in_page=bool(args.probe_in_page or converge),
            max_in_page_probes_per_page=max_probes,
            max_zero_gain_streak=max(1, int(args.max_zero_gain)),
            headless=not bool(args.headed),
            cdp_url=str(args.cdp_url or "").strip(),
        )
        summary = WebGraphExplorer(cfg).scan()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "recapture":
        ev_dir = Path(args.evidence_dir).resolve()
        target_urls, action_paths = _load_recapture_targets(args.requests, list(args.target_url or []))
        if not target_urls and not action_paths:
            print("error: provide --requests <json> or at least one --target-url", file=sys.stderr)
            return 2
        prior_count = 0
        ckpt_path = ev_dir / "web_graph" / "checkpoint.json"
        if ckpt_path.is_file():
            try:
                prior_count = len(json.loads(ckpt_path.read_text(encoding="utf-8")).get("captured_records") or [])
            except Exception:
                prior_count = 0
        converge_recap = bool(getattr(args, "converge", False))
        default_cap = prior_count + len(target_urls) + (48 if converge_recap else 8)
        max_pages = args.max_pages if args.max_pages > 0 else default_cap
        max_probes = max(8, int(args.max_in_page_probes)) if converge_recap and args.max_in_page_probes == 4 else max(0, int(args.max_in_page_probes))
        cfg = WebPrescanConfig(
            site_id=args.site_id,
            display_name=args.name or args.site_id,
            seed_url=args.url,
            evidence_dir=ev_dir,
            storage_state_path=Path(args.storage_state).resolve() if args.storage_state else None,
            extra_allowed_hosts=tuple(args.allow_host or ()),
            max_pages=max_pages,
            max_depth=max(args.max_depth, 3) if converge_recap else args.max_depth,
            max_family_deep=args.max_family_deep,
            viewport_width=args.width,
            viewport_height=args.height,
            resume=True,
            dsw_graph_out=Path(args.dsw_graph_out).resolve() if args.dsw_graph_out else None,
            converge=converge_recap,
            probe_in_page=True,
            max_in_page_probes_per_page=max_probes,
            headless=not bool(args.headed),
            cdp_url=str(args.cdp_url or "").strip(),
            recapture_urls=tuple(target_urls),
            recapture_action_paths=tuple(action_paths),
        )
        summary = WebGraphExplorer(cfg).scan()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "login-bridge":
        res = run_login_bridge(
            url=args.url,
            storage_state_path=Path(args.storage_state).resolve(),
            viewport_width=args.width,
            viewport_height=args.height,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "export-dsw-graph":
        res = export_evidence_dir_to_dsw_graph(
            Path(args.evidence_dir).resolve(),
            Path(args.out_dir).resolve(),
            site_id=args.site_id,
            display_name=args.name or args.site_id,
            seed_url=args.url,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "audit":
        ev_dir = Path(args.evidence_dir).resolve()
        res = export_evidence_dir_to_dsw_graph(
            ev_dir,
            ev_dir / "web_graph",
            site_id=args.site_id,
            display_name=args.site_id,
            seed_url=args.url,
        )
        print(json.dumps(res["coverage"], ensure_ascii=False, indent=2))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
