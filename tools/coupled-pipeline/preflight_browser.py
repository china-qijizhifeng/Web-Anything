#!/usr/bin/env python3
"""Fast deterministic headless-Chromium preflight audit for a local candidate site.

Catches runtime browser defects that Flask test_client() cannot see:
- Uncaught JS exceptions (pageerror) & console.error messages
- Dynamic external network requests (JS fetch/XHR/fonts/CDN scripts)
- Corrupt/broken <img> elements (naturalWidth === 0)
- Desktop (1440x1000) & compact responsive (1280x800) horizontal overflow
- Local HTTP 4xx/5xx responses across homepage and family-diverse internal routes
- Stateful mutation -> SQLite change -> reload persistence -> /_reset restoration probe
  (catches fake client-only / "?added=1" / "not connected" stub actions and unintended
  table wipes / USE regressions)

Starts the Flask app in-process on an ephemeral loopback port, runs headless
Playwright Chromium with strict offline blocking, resets the DB via /_reset,
and exits cleanly with zero orphan processes.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from werkzeug.serving import make_server


FAKE_ACTION_PATTERNS = re.compile(
    r"(checkout is not connected|not connected|not implemented|coming soon|"
    r"demo only|stub action|disabled in (?:local|demo|preview)|placeholder action)",
    re.IGNORECASE,
)

# High-precision bilingual engineering/simulation copy that leaks internal implementation
# into user-visible UI (subtracted against source text when --evidence-dir is provided).
META_COPY_LEAK_RE = re.compile(
    r"(抽帧播放|抽帧预览|关键帧胶片条|视频关键帧胶片条|零大体积\s*mp4|离线可播放|"
    r"写入本地\s*sqlite|本地\s*sqlite|全本地\s*sqlite|本地复现|本地模拟环境|模拟环境|演示模式|"
    r"真实抓取视频|真实抽帧|webanything\s+local|"
    r"checkout is not connected|local reproduction|local mirror|simulation environment|"
    r"fictional data|sim-user|demo[- ]only|mock site|mock backend|offline playable|placeholder action)",
    re.IGNORECASE,
)

FAKE_QUERY_PARAMS = re.compile(r"[?&](added|saved|liked|subscribed|submitted|booked)=1(?:&|$)", re.IGNORECASE)

SKIP_PROBE_ACTION_RE = re.compile(
    r"(reset|logout|log out|sign out|delete account|remove account|clear all|destroy|purge)",
    re.IGNORECASE,
)

STATEFUL_BUTTON_RE = re.compile(
    r"(like|upvote|favorite|favourite|bookmark|save|follow|subscribe|coin|cart|bag|wishlist|watch.?later|"
    r"点赞|收藏|投币|关注|稍后再看|加入购物车)",
    re.IGNORECASE,
)

PRIMARY_CTA_RE = re.compile(
    r"(预订|领券订|立即预订|立即购买|去支付|提交订单|确认下单|加入购物车|"
    r"book\s*now|buy\s*now|checkout|place\s*order|add\s*to\s*cart|submit\s*order)",
    re.IGNORECASE,
)

CACHE_MAX_AGE_RE = re.compile(r"max-age\s*=\s*(\d+)", re.IGNORECASE)

PROFILE_HUB_ROUTE_RE = re.compile(
    r"(?:^|/)(?:m/)?(?:my|me|profile|account|user|mine|center)(?:/|$)",
    re.IGNORECASE,
)

SEMANTIC_ACTION_EXCLUDE_RE = re.compile(
    r"(加入|添加|立即|一键|去领|取消|删除|清空|导出|分享|已收藏|已签到|add\s*to|remove|clear|delete|claim\s*now)",
    re.IGNORECASE,
)

AUTH_GATE_DEST_RE = re.compile(
    r"(/login|/signin|/auth|请先登录|账号登录|扫码登录|sign\s*in|log\s*in)",
    re.IGNORECASE,
)

# (bucket_id, trigger_pattern, expected_destination_pattern, profile_only_extra_trigger_pattern)
SEMANTIC_DOMAIN_BUCKETS: tuple[
    tuple[str, re.Pattern[str], re.Pattern[str], re.Pattern[str] | None], ...
] = (
    (
        "cart",
        re.compile(r"^(?:旅行|我的)?购物车$|^shopping\s*cart$", re.IGNORECASE),
        re.compile(r"(购物车|待结算|合并下单|shopping\s*cart|\bcart\b|shopping\s*bag)", re.IGNORECASE),
        None,
    ),
    (
        "history",
        re.compile(r"^(?:浏览历史|浏览足迹|最近浏览|我的足迹)$|^browsing\s*history$", re.IGNORECASE),
        re.compile(r"(浏览历史|浏览足迹|最近浏览|历史记录|足迹|history|footprint)", re.IGNORECASE),
        None,
    ),
    (
        "gift_card",
        re.compile(r"^(?:携程)?(?:礼品卡|任我行)(?:商城)?$|^gift\s*cards?$", re.IGNORECASE),
        re.compile(r"(礼品卡|任我行|任我住|gift[_\-\s]*card|购卡|绑卡|卡密)", re.IGNORECASE),
        None,
    ),
    (
        "coupons",
        re.compile(r"^(?:我的|可用)?优惠券$|^领券中心$|^coupons?$", re.IGNORECASE),
        re.compile(r"(优惠券|领券|券包|coupon|立减券|满\s*\d+\s*减|折扣券)", re.IGNORECASE),
        None,
    ),
    (
        "voucher_invoice",
        re.compile(r"^(?:报销凭证|电子发票|发票中心|报销发票)$|^invoices?$", re.IGNORECASE),
        re.compile(r"(报销|凭证|电子发票|发票抬头|开票|税号|invoice|voucher|receipt)", re.IGNORECASE),
        None,
    ),
    (
        "favorites",
        re.compile(r"^(?:我的收藏|收藏夹)$|^favorites?$|^saved$", re.IGNORECASE),
        re.compile(r"(收藏|心愿单|favorites?|saved|bookmarks?)", re.IGNORECASE),
        re.compile(r"^收藏$", re.IGNORECASE),
    ),
    (
        "wallet",
        re.compile(r"^(?:我的钱包|拿去花|生意人贷|信用贷)$|^my\s*wallet$", re.IGNORECASE),
        re.compile(r"(钱包|余额|拿去花|生意人贷|信用贷|额度|银行卡|账单|wallet|balance|credit|loan)", re.IGNORECASE),
        None,
    ),
    (
        "reviews",
        re.compile(r"^(?:待点评|评价中心|我的点评)$|^pending\s*reviews?$", re.IGNORECASE),
        re.compile(r"(待点评|点评|评价|写评价|晒单|reviews?)", re.IGNORECASE),
        None,
    ),
    (
        "checklist",
        re.compile(r"^(?:商旅)?(?:出行清单|出行检查清单|行李清单)$|^packing\s*list$", re.IGNORECASE),
        re.compile(r"(清单|行李|待办|准备事项|checklist|packing)", re.IGNORECASE),
        None,
    ),
)


def _is_loopback(hostname: str | None) -> bool:
    if not hostname:
        return False
    host = hostname.casefold().strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _load_flask_app(candidate_root: Path) -> Any:
    for py_file in candidate_root.glob("*.py"):
        if py_file.stem not in {"app", "__init__"}:
            sys.modules.pop(py_file.stem, None)
    sys.path.insert(0, str(candidate_root))
    spec = importlib.util.spec_from_file_location("_webanything_browser_preflight_app", candidate_root / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    app = getattr(module, "app", None)
    if app is None or not hasattr(app, "url_map"):
        raise ValueError("app.py must expose a Flask app")
    return app


def _discover_runtime_dbs(candidate_root: Path) -> list[Path]:
    dbs: list[Path] = []
    for p in sorted(candidate_root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = set(p.relative_to(candidate_root).parts)
        if any(part in rel_parts for part in ("instance_seed", "seed", "__pycache__", ".git")):
            continue
        if p.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            dbs.append(p)
    return dbs


def _snapshot_dbs(candidate_root: Path) -> dict[str, dict[str, Any]]:
    snap: dict[str, dict[str, Any]] = {}
    for db_path in _discover_runtime_dbs(candidate_root):
        rel = db_path.relative_to(candidate_root).as_posix()
        raw_hash = hashlib.sha256(db_path.read_bytes()).hexdigest()
        tables: dict[str, dict[str, Any]] = {}
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            for (tname,) in rows:
                quoted = '"' + tname.replace('"', '""') + '"'
                count = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
                # Content digest per table (capped at 500 rows for speed)
                sample_rows = conn.execute(f"SELECT * FROM {quoted} LIMIT 500").fetchall()
                digest = hashlib.sha256(repr(sample_rows).encode("utf-8", errors="replace")).hexdigest()[:16]
                tables[tname] = {"rows": int(count), "digest": digest}
            conn.close()
        except Exception:
            pass
        snap[rel] = {"sha256": raw_hash, "tables": tables}
    return snap


def _diff_db_snapshots(
    before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    mutated_dbs: list[str] = []
    mutated_tables: list[str] = []
    unexpected_table_wipes: list[str] = []
    for rel, b_info in before.items():
        a_info = after.get(rel)
        if not a_info:
            continue
        if a_info["sha256"] != b_info["sha256"]:
            mutated_dbs.append(rel)
        for tname, b_tab in b_info["tables"].items():
            a_tab = a_info["tables"].get(tname)
            if a_tab is None:
                unexpected_table_wipes.append(f"{rel}:{tname} (table dropped)")
                continue
            if a_tab["digest"] != b_tab["digest"] or a_tab["rows"] != b_tab["rows"]:
                mutated_tables.append(f"{rel}:{tname} ({b_tab['rows']}->{a_tab['rows']})")
                if b_tab["rows"] >= 3 and a_tab["rows"] == 0:
                    unexpected_table_wipes.append(f"{rel}:{tname} ({b_tab['rows']}->0)")
    return {
        "db_mutated": bool(mutated_dbs or mutated_tables),
        "mutated_dbs": mutated_dbs,
        "mutated_tables": mutated_tables,
        "unexpected_table_wipes": unexpected_table_wipes,
    }


def _select_diverse_subroutes(links: list[str], visited: set[str], limit: int) -> list[str]:
    """Round-robin across first-segment route families so detail pages (e.g. /video/*) are audited too."""
    buckets: dict[str, list[str]] = {}
    order: list[str] = []
    for link in links:
        if link in visited or link.startswith(("/static/", "/asset/")):
            continue
        path_only = urlsplit(link).path.strip("/")
        family = path_only.split("/", 1)[0] if path_only else "_root"
        if family not in buckets:
            buckets[family] = []
            order.append(family)
        if link not in buckets[family]:
            buckets[family].append(link)

    selected: list[str] = []
    while len(selected) < limit and order:
        next_order: list[str] = []
        for fam in order:
            if buckets[fam]:
                cand = buckets[fam].pop(0)
                if cand not in visited:
                    visited.add(cand)
                    selected.append(cand)
                    if len(selected) >= limit:
                        break
            if buckets[fam]:
                next_order.append(fam)
        order = next_order
    return selected


def _parse_extra_viewports(raw: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for token in (raw or "").split(","):
        token = token.strip().lower()
        if not token or "x" not in token:
            continue
        w_s, h_s = token.split("x", 1)
        w, h = int(w_s), int(h_s)
        if w >= 320 and h >= 320:
            out.append((w, h))
    return out


def _probe_stateful_mutation(
    page: Any,
    base_url: str,
    candidate_root: Path,
    candidate_routes: list[str],
    app: Any,
    reset_route: str | None,
    reset_method: str,
) -> dict[str, Any]:
    """Probe real write forms / stateful action buttons for SQLite mutation + reload persistence + USE."""
    write_endpoints = sorted(
        r.rule
        for r in app.url_map.iter_rules()
        if any(m in (r.methods or set()) for m in ("POST", "PUT", "PATCH", "DELETE"))
        and r.rule not in {"/_reset", "/api/reset", "/reset", "/reset/", "/_health"}
    )
    baseline_snap = _snapshot_dbs(candidate_root)
    if not baseline_snap:
        return {
            "status": "skipped",
            "reason": "no runtime sqlite db discovered",
            "write_endpoints_count": len(write_endpoints),
            "attempts": [],
            "fake_mutations": [],
            "unexpected_table_wipes": [],
            "post_reset_byte_identical": None,
        }

    # Prefer detail/interactive routes first, then homepage
    ordered_routes = list(reversed(candidate_routes))
    attempts: list[dict[str, Any]] = []
    fake_mutations: list[dict[str, Any]] = []
    all_wipes: list[str] = []
    verified_persistence = False
    sentinel = f"WA_PROBE_{int(time.time()) % 100000}"

    for route in ordered_routes:
        if verified_persistence and len(attempts) >= 2:
            break
        try:
            page.goto(base_url + route, wait_until="domcontentloaded", timeout=10_000)
            try:
                page.wait_for_load_state("networkidle", timeout=1_200)
            except Exception:
                pass
            page.wait_for_timeout(120)
        except Exception:
            continue

        # Discover candidate write forms (POST forms or JS-handled forms with textarea/text input, excluding search/login)
        candidates = page.evaluate(
            r"""() => {
              const forms = [];
              document.querySelectorAll('form').forEach((f, idx) => {
                const action = (f.getAttribute('action') || '').toLowerCase();
                const method = (f.getAttribute('method') || '').toLowerCase();
                const role = (f.getAttribute('role') || '').toLowerCase();
                if (role === 'search' || action.includes('search') || action.includes('login') || action.includes('logout')) return;
                const field = f.querySelector('textarea, input[type="text"], input:not([type])');
                const submit = f.querySelector('button[type="submit"], input[type="submit"], button:not([type])');
                if (!field || !submit) return;
                const r = field.getBoundingClientRect();
                if (r.width < 10 || r.height < 10) return;
                // Accept explicit POST forms, JS forms with id, or non-search write-like forms (textarea / buy / cart / gift)
                const hasTextarea = !!f.querySelector('textarea');
                const btnText = (submit.innerText || submit.value || '').toLowerCase();
                const writeLike = /(buy|cart|order|comment|post|submit|save|send|checkout|发布|发送|购买)/.test(btnText + ' ' + action);
                if (method === 'post' || (!action && f.id) || hasTextarea || writeLike) {
                  forms.push({
                    index: idx,
                    form_id: f.id || f.className || '',
                    action,
                    method: method || 'get',
                    field_name: field.getAttribute('name') || '',
                    field_tag: field.tagName.toLowerCase(),
                  });
                }
              });

              const buttons = [];
              document.querySelectorAll('button, [role="button"]').forEach((b, idx) => {
                const r = b.getBoundingClientRect();
                if (r.width < 8 || r.height < 8) return;
                const text = (b.innerText || b.getAttribute('aria-label') || '').trim();
                const dataAction = b.getAttribute('data-video-action') || b.getAttribute('data-action') || '';
                if (!dataAction && !text) return;
                buttons.push({
                  index: idx,
                  text: text.slice(0, 60),
                  data_action: dataAction,
                  classes: (b.getAttribute('class') || '').slice(0, 120),
                });
              });
              return { forms: forms.slice(0, 3), buttons: buttons.slice(0, 30) };
            }"""
        )

        # Probe Strategy A: Write form submission -> SQLite diff -> reload persistence
        for f_info in candidates.get("forms", []):
            if verified_persistence:
                break
            if SKIP_PROBE_ACTION_RE.search(f_info.get("action", "") + " " + f_info.get("form_id", "")):
                continue
            before = _snapshot_dbs(candidate_root)
            url_before = page.url
            try:
                form_loc = page.locator("form").nth(f_info["index"])
                # Fill required inputs so HTML5 validation doesn't block submission
                req_inputs = form_loc.locator('input[required]:not([type="hidden"]):not([type="checkbox"])')
                for ri in range(min(4, req_inputs.count())):
                    inp = req_inputs.nth(ri)
                    itype = (inp.get_attribute("type") or "text").lower()
                    inp.fill("probe@example.local" if itype == "email" else sentinel, timeout=2_000)
                field_loc = form_loc.locator('textarea, input[type="text"], input:not([type])').first
                submit_loc = form_loc.locator('button[type="submit"], input[type="submit"], button:not([type])').first
                field_loc.fill(sentinel, timeout=3_000)
                submit_loc.click(timeout=3_000)
                page.wait_for_timeout(400)
                try:
                    page.wait_for_load_state("networkidle", timeout=1_200)
                except Exception:
                    pass
                body_after = page.locator("body").inner_text(timeout=3_000)
                after = _snapshot_dbs(candidate_root)
                diff = _diff_db_snapshots(before, after)
                all_wipes.extend(diff["unexpected_table_wipes"])

                reloaded_persisted = False
                if diff["db_mutated"]:
                    page.reload(wait_until="domcontentloaded", timeout=10_000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=1_200)
                    except Exception:
                        pass
                    page.wait_for_timeout(150)
                    body_reloaded = page.locator("body").inner_text(timeout=3_000)
                    reloaded_persisted = sentinel in body_reloaded

                fake_hit = bool(FAKE_ACTION_PATTERNS.search(body_after)) or (
                    not diff["db_mutated"] and bool(FAKE_QUERY_PARAMS.search(page.url))
                )
                entry = {
                    "kind": "form",
                    "route": route,
                    "target": f_info["form_id"] or f_info["action"] or f"form[{f_info['index']}]",
                    "db_mutated": diff["db_mutated"],
                    "mutated_tables": diff["mutated_tables"],
                    "reload_persisted": reloaded_persisted,
                    "fake_action_signal": fake_hit,
                    "url_changed": page.url != url_before,
                }
                attempts.append(entry)
                if fake_hit:
                    fake_mutations.append(entry)
                if diff["db_mutated"] and reloaded_persisted:
                    verified_persistence = True
            except Exception as exc:
                attempts.append({"kind": "form", "route": route, "error": f"{type(exc).__name__}: {exc}"[:180]})

        # Probe Strategy B: Stateful action button (like/coin/favorite/cart/bookmark)
        if not verified_persistence:
            for b_info in candidates.get("buttons", []):
                label = f"{b_info['data_action']} {b_info['text']}".strip()
                if SKIP_PROBE_ACTION_RE.search(label):
                    continue
                if not b_info["data_action"] and not STATEFUL_BUTTON_RE.search(b_info["text"]):
                    continue
                before = _snapshot_dbs(candidate_root)
                try:
                    btn_loc = page.locator('button, [role="button"]').nth(b_info["index"])
                    cls_before = btn_loc.get_attribute("class") or ""
                    txt_before = (btn_loc.inner_text() or "").strip()
                    btn_loc.click(timeout=3_000)
                    page.wait_for_timeout(350)
                    body_after = page.locator("body").inner_text(timeout=3_000)
                    after = _snapshot_dbs(candidate_root)
                    diff = _diff_db_snapshots(before, after)
                    all_wipes.extend(diff["unexpected_table_wipes"])

                    cls_after = btn_loc.get_attribute("class") or ""
                    txt_after = (btn_loc.inner_text() or "").strip()
                    ui_changed = (cls_after != cls_before) or (txt_after != txt_before)

                    reloaded_persisted = False
                    if diff["db_mutated"]:
                        page.reload(wait_until="domcontentloaded", timeout=10_000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=1_200)
                        except Exception:
                            pass
                        page.wait_for_timeout(150)
                        btn_reloaded = page.locator('button, [role="button"]').nth(b_info["index"])
                        cls_rel = btn_reloaded.get_attribute("class") or ""
                        txt_rel = (btn_reloaded.inner_text() or "").strip()
                        reloaded_persisted = (cls_rel == cls_after and cls_rel != cls_before) or (
                            txt_rel == txt_after and txt_rel != txt_before
                        )

                    fake_hit = bool(FAKE_ACTION_PATTERNS.search(body_after)) or (
                        not diff["db_mutated"] and bool(FAKE_QUERY_PARAMS.search(page.url))
                    )
                    entry = {
                        "kind": "button",
                        "route": route,
                        "target": b_info["data_action"] or b_info["text"],
                        "ui_changed": ui_changed,
                        "db_mutated": diff["db_mutated"],
                        "mutated_tables": diff["mutated_tables"],
                        "reload_persisted": reloaded_persisted,
                        "fake_action_signal": fake_hit,
                    }
                    attempts.append(entry)
                    if fake_hit:
                        fake_mutations.append(entry)
                    if diff["db_mutated"] and reloaded_persisted:
                        verified_persistence = True
                    break  # One button probe per route is plenty
                except Exception as exc:
                    attempts.append({"kind": "button", "route": route, "error": f"{type(exc).__name__}: {exc}"[:180]})
                    break

    # Restore seed state and verify byte-identical restoration!
    post_reset_identical: bool | None = None
    if reset_route:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            app.test_client().open(reset_route, method=reset_method, follow_redirects=True)
        restored_snap = _snapshot_dbs(candidate_root)
        post_reset_identical = all(
            restored_snap.get(rel, {}).get("sha256") == info["sha256"]
            for rel, info in baseline_snap.items()
        )

    if fake_mutations or all_wipes or post_reset_identical is False:
        status = "failed"
    elif verified_persistence:
        status = "passed"
    elif attempts:
        status = "warning"
    else:
        status = "not_applicable"

    return {
        "status": status,
        "verified_reload_persistence": verified_persistence,
        "write_endpoints_count": len(write_endpoints),
        "attempts": attempts[:10],
        "fake_mutations": fake_mutations[:10],
        "unexpected_table_wipes": all_wipes[:10],
        "post_reset_byte_identical": post_reset_identical,
    }


def _probe_dead_ctas(
    page: Any,
    base_url: str,
    candidate_routes: list[str],
    app: Any,
    reset_route: str | None,
    reset_method: str,
    *,
    max_probes: int = 3,
) -> dict[str, Any]:
    """Click up to `max_probes` primary conversion CTAs to catch completely unbound/dead buttons."""
    probed: list[dict[str, Any]] = []
    dead_ctas: list[dict[str, Any]] = []
    mutated_any = False

    for route in candidate_routes:
        if len(probed) >= max_probes:
            break
        try:
            page.goto(base_url + route, wait_until="domcontentloaded", timeout=10_000)
            try:
                page.wait_for_load_state("networkidle", timeout=1_000)
            except Exception:
                pass
            page.wait_for_timeout(100)
        except Exception:
            continue

        cta_candidates = page.evaluate(
            r"""() => {
              const out = [];
              const nodes = document.querySelectorAll('button, a, [role="button"], input[type="submit"]');
              nodes.forEach((el, idx) => {
                const st = getComputedStyle(el);
                if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return;
                if (el.disabled || el.getAttribute('aria-disabled') === 'true') return;
                const r = el.getBoundingClientRect();
                if (r.width < 20 || r.height < 16) return;
                const text = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
                if (!text || text.length > 24) return;
                out.push({
                  index: idx,
                  tag: el.tagName.toLowerCase(),
                  text,
                  href: (el.getAttribute('href') || '').trim(),
                });
              });
              return out;
            }"""
        )

        for cand in cta_candidates or []:
            if len(probed) >= max_probes:
                break
            text = str(cand.get("text") or "").strip()
            if not PRIMARY_CTA_RE.search(text) or SKIP_PROBE_ACTION_RE.search(text):
                continue

            req_count = [0]

            def _on_req(req: Any) -> None:
                parsed = urlsplit(req.url)
                if _is_loopback(parsed.hostname):
                    req_count[0] += 1

            page.on("request", _on_req)
            try:
                url_before = page.url
                sig_before = page.evaluate(
                    r"""() => {
                      const dialogs = document.querySelectorAll('dialog[open], [role="dialog"]:not([hidden])').length;
                      const invalids = document.querySelectorAll(':invalid').length;
                      const txt = (document.body ? document.body.innerText : '').trim();
                      return { len: txt.length, head: txt.slice(0, 600), tail: txt.slice(-400), dialogs, invalids };
                    }"""
                )
                loc = page.locator('button, a, [role="button"], input[type="submit"]').nth(cand["index"])
                loc.click(timeout=2_500)
                page.wait_for_timeout(320)
                try:
                    page.wait_for_load_state("networkidle", timeout=800)
                except Exception:
                    pass
                url_after = page.url
                sig_after = page.evaluate(
                    r"""() => {
                      const dialogs = document.querySelectorAll('dialog[open], [role="dialog"]:not([hidden])').length;
                      const invalids = document.querySelectorAll(':invalid').length;
                      const txt = (document.body ? document.body.innerText : '').trim();
                      return { len: txt.length, head: txt.slice(0, 600), tail: txt.slice(-400), dialogs, invalids };
                    }"""
                )
                url_changed = url_after != url_before
                dom_changed = sig_after != sig_before
                reqs = req_count[0]
                if url_changed or reqs > 0:
                    mutated_any = True
                is_dead = (not url_changed) and (reqs == 0) and (not dom_changed) and (sig_after.get("invalids", 0) == 0)
                entry = {
                    "route": route,
                    "tag": cand["tag"],
                    "label": text,
                    "href": cand["href"],
                    "url_changed": url_changed,
                    "requests_fired": reqs,
                    "dom_changed": dom_changed,
                    "is_dead": is_dead,
                }
                probed.append(entry)
                if is_dead:
                    dead_ctas.append(entry)
                break  # One CTA probe per route keeps audit fast and deterministic
            except Exception as exc:
                probed.append({"route": route, "label": text, "error": f"{type(exc).__name__}: {exc}"[:160]})
                break
            finally:
                try:
                    page.remove_listener("request", _on_req)
                except Exception:
                    pass

    if mutated_any and reset_route:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            app.test_client().open(reset_route, method=reset_method, follow_redirects=True)

    return {
        "status": "failed" if dead_ctas else ("passed" if probed else "not_applicable"),
        "probed_count": len(probed),
        "dead_ctas": dead_ctas,
        "probed": probed,
    }


def _probe_engine_closure(
    page: Any,
    base_url: str,
    candidate_routes: list[str],
    app: Any,
    reset_route: str | None,
    reset_method: str,
    *,
    max_routes: int = 6,
    max_controls_per_route: int = 3,
) -> dict[str, Any]:
    """App-agnostic Engine Closure Gate:
    1) Interactive filter chips & city/category tabs must trigger DOM/URL/API/state changes (zero zombie controls).
    2) Sibling card grids must not collapse >=4 distinct titled cards onto one hardcoded duplicate detail href.
    3) Mobile (/m*) pages must stay inside the /m namespace (no accidental escapes into PC routes lacking back nav).
    """
    dead_engine_controls: list[dict[str, Any]] = []
    duplicate_card_hrefs: list[dict[str, Any]] = []
    mobile_route_escapes: list[dict[str, Any]] = []
    desktop_route_escapes: list[dict[str, Any]] = []
    multi_viewport_defects: list[dict[str, Any]] = []
    probed_controls: list[dict[str, Any]] = []

    # 1 & 2: Duplicate sibling card href scan + interactive filter/tab liveness on primary + core catalog/detail routes
    extra_core_routes: list[str] = []
    for r in sorted(app.url_map.iter_rules(), key=lambda x: x.rule):
        if "GET" not in (r.methods or set()) or "<" in r.rule:
            continue
        if any(
            r.rule == p or r.rule.startswith(p + "/")
            for p in ("/hotels", "/flights", "/trains", "/videos", "/items", "/products", "/courses", "/search", "/docs")
        ):
            extra_core_routes.append(r.rule)
    scan_routes = list(dict.fromkeys(list(candidate_routes) + extra_core_routes[:4]))[: max_routes + 3]
    route_queue = list(scan_routes)
    seen_scan: set[str] = set()
    discovered_detail_routes: list[str] = []
    while route_queue:
        route = route_queue.pop(0)
        if route in seen_scan:
            continue
        seen_scan.add(route)
        try:
            page.goto(base_url + route, wait_until="domcontentloaded", timeout=10_000)
            page.wait_for_timeout(150)

            if len(discovered_detail_routes) < 2:
                found_details = page.evaluate(
                    """() => {
                      const out = [];
                      for (const a of document.querySelectorAll('a[href]')) {
                        const h = (a.getAttribute('href') || '').split('#')[0].split('?')[0];
                        if (/^\\/[a-z][a-z0-9_-]*\\/[0-9a-zA-Z_-]*[0-9][0-9a-zA-Z_-]*$/.test(h) && !h.startsWith('/m/') && !h.startsWith('/assets/')) {
                          if (!out.includes(h)) out.push(h);
                          if (out.length >= 2) break;
                        }
                      }
                      return out;
                    }"""
                )
                for dr in found_details or []:
                    if dr not in seen_scan and dr not in route_queue and len(discovered_detail_routes) < 2:
                        discovered_detail_routes.append(dr)
                        route_queue.append(dr)

            dup_hits = page.evaluate(
                """() => {
                  const hits = [];
                  for (const container of document.querySelectorAll('ul, section, main, [class*="list"], [class*="grid"], [class*="card"]')) {
                    if (container.closest('footer, nav, header, [class*="footer"], [class*="Footer"], [class*="sitemap"], [class*="seo"], [class*="SEO"], [class*="nav"], [class*="Nav"]')) continue;
                    const links = [...container.querySelectorAll(':scope > li > a[href], :scope > a[href], :scope > div > a[href]')];
                    if (links.length < 4) continue;
                    const byHref = new Map();
                    for (const a of links) {
                      if (a.closest('footer, nav, header, [class*="footer"], [class*="Footer"], [class*="sitemap"], [class*="seo"], [class*="SEO"]')) continue;
                      const href = (a.getAttribute('href') || '').split('#')[0];
                      const txt = (a.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
                      if (!href || href === '#' || !txt || txt.length < 4) continue;
                      const cardEl = a.closest('li, article, [class*="card"], [class*="Card"], [class*="item"], [class*="Item"]') || a;
                      const hasMedia = !!(a.querySelector('img, picture, video') || (cardEl && cardEl.querySelector('img, picture, video')));
                      const isEntityDetailHref = /^\\/[a-z][a-z0-9_-]*\\/[0-9a-zA-Z_-]*[0-9][0-9a-zA-Z_-]*$/.test(href.split('?')[0])
                        || /^https?:\\/\\//.test(href);
                      if (!hasMedia && !isEntityDetailHref) continue;
                      if (/\\/results$/.test(href.split('?')[0])) continue;
                      if (!byHref.has(href)) byHref.set(href, new Set());
                      byHref.get(href).add(txt);
                    }
                    for (const [href, titles] of byHref.entries()) {
                      if (titles.size >= 4) {
                        hits.push({ href, distinct_titles: titles.size, sample_titles: [...titles].slice(0, 3) });
                      }
                    }
                  }
                  const uniq = [];
                  for (const h of hits) {
                    if (!uniq.some(u => u.href === h.href)) uniq.push(h);
                  }
                  return uniq.slice(0, 5);
                }"""
            )
            for dh in dup_hits or []:
                duplicate_card_hrefs.append({"route": route, **dh})

            controls = page.evaluate(
                """() => {
                  const sels = [
                    '[class*="filterCondition-filterItem"]',
                    '[data-m-room-filter]',
                    '[data-feed-filter]',
                    '[data-bt-filter]',
                    'button.pas_btn_XmTzE',
                    '[role="tab"]',
                    'button[class*="chip"]',
                    'button[class*="filter"]'
                  ];
                  const seen = new Set();
                  const out = [];
                  for (const sel of sels) {
                    for (const el of document.querySelectorAll(sel)) {
                      if (seen.has(el)) continue;
                      seen.add(el);
                      const r = el.getBoundingClientRect();
                      if (r.width < 20 || r.height < 16 || r.bottom <= 0 || r.top > window.innerHeight * 1.4) continue;
                      const style = getComputedStyle(el);
                      if (style.display === 'none' || style.visibility === 'hidden') continue;
                      const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
                      if (!txt || txt.length > 18) continue;
                      const isActive = el.classList.contains('active') || el.classList.contains('is-active')
                        || el.classList.contains('pas_active_BaFwc') || el.getAttribute('aria-selected') === 'true'
                        || el.getAttribute('aria-pressed') === 'true';
                      if (isActive) continue;
                      out.push({
                        label: txt,
                        el,
                      });
                    }
                  }
                  const uniq = [];
                  for (const it of out) {
                    if (!uniq.some(u => u.label === it.label)) uniq.push(it);
                  }
                  const picked = uniq.slice(0, 4);
                  picked.forEach((it, idx) => {
                    it.el.setAttribute('data-wa-probe-idx', String(idx));
                  });
                  return picked.map((it, idx) => ({ label: it.label, idx }));
                }"""
            )

            for ctrl in (controls or [])[:max_controls_per_route]:
                reqs: list[str] = []
                _on_req = lambda r: reqs.append(r.url)  # noqa: E731
                page.on("request", _on_req)
                try:
                    before_url = page.url
                    before_fp = page.evaluate(
                        """() => {
                          const visCount = [...document.querySelectorAll('article, li, [class*="Card"], [class*="card"], [class*="row"], tr')]
                            .filter(e => e.offsetParent !== null && getComputedStyle(e).display !== 'none').length;
                          const actCount = document.querySelectorAll('.active, .is-active, .pas_active_BaFwc, [aria-pressed="true"], [aria-selected="true"], .is-open, .open, dialog[open]').length;
                          const bodyLen = (document.body.innerText || '').trim().length;
                          const sampleLinks = [...document.querySelectorAll('a[href]')].slice(0, 20).map(a => a.getAttribute('href') + ':' + (a.textContent || '').trim().slice(0, 12)).join('|');
                          return visCount + ':' + actCount + ':' + bodyLen + ':' + sampleLinks;
                        }"""
                    )
                    loc = page.locator(f'[data-wa-probe-idx="{ctrl["idx"]}"]').first
                    loc.scroll_into_view_if_needed(timeout=2_500)
                    loc.click(timeout=2_500)
                    page.wait_for_timeout(320)
                    after_url = page.url
                    after_fp = page.evaluate(
                        """() => {
                          const visCount = [...document.querySelectorAll('article, li, [class*="Card"], [class*="card"], [class*="row"], tr')]
                            .filter(e => e.offsetParent !== null && getComputedStyle(e).display !== 'none').length;
                          const actCount = document.querySelectorAll('.active, .is-active, .pas_active_BaFwc, [aria-pressed="true"], [aria-selected="true"], .is-open, .open, dialog[open]').length;
                          const bodyLen = (document.body.innerText || '').trim().length;
                          const sampleLinks = [...document.querySelectorAll('a[href]')].slice(0, 20).map(a => a.getAttribute('href') + ':' + (a.textContent || '').trim().slice(0, 12)).join('|');
                          return visCount + ':' + actCount + ':' + bodyLen + ':' + sampleLinks;
                        }"""
                    )
                    changed = (after_url != before_url) or (len(reqs) > 0) or (after_fp != before_fp)
                    rec = {
                        "route": route,
                        "label": ctrl["label"],
                        "changed": changed,
                        "url_changed": after_url != before_url,
                        "requests": len(reqs),
                    }
                    probed_controls.append(rec)
                    if not changed:
                        dead_engine_controls.append(rec)
                except Exception:
                    pass
                finally:
                    try:
                        page.remove_listener("request", _on_req)
                    except Exception:
                        pass
        except Exception:
            continue

    # 3: Multi-Surface Namespace Shell-Escape Audit (/m/* AND /desktop/* — static + sampled dynamic detail routes!)
    def _audit_surface_prefix(prefix: str, vp: dict[str, int], target_list: list[dict[str, Any]]) -> list[str]:
        all_static = [
            r.rule
            for r in sorted(app.url_map.iter_rules(), key=lambda x: x.rule)
            if "GET" in (r.methods or set())
            and "<" not in r.rule
            and (r.rule == prefix or r.rule.startswith(prefix + "/"))
        ]
        sampled_dynamic = [
            r for r in candidate_routes
            if (r == prefix or r.startswith(prefix + "/")) and r not in all_static
        ]
        priority = [
            r for r in all_static
            if PROFILE_HUB_ROUTE_RE.search(r) or r in {prefix, prefix + "/", prefix + "/trips", prefix + "/messages", prefix + "/mine"}
        ]
        routes_to_check = list(dict.fromkeys(priority + sampled_dynamic[:4] + all_static))[:16]
        if not routes_to_check:
            return []
        orig_vp = page.viewport_size or {"width": 1440, "height": 1000}
        page.set_viewport_size(vp)
        discovered_detail: list[str] = []
        for sroute in routes_to_check:
            try:
                page.goto(base_url + sroute, wait_until="domcontentloaded", timeout=10_000)
                page.wait_for_timeout(120)
                res = page.evaluate(
                    """(pfx) => {
                      const bad = [];
                      const details = [];
                      for (const a of document.querySelectorAll('a[href]')) {
                        const href = (a.getAttribute('href') || '').trim();
                        if (!href.startsWith('/')) continue;
                        if (href === pfx || href.startsWith(pfx + '/') || href.startsWith(pfx + '?')) {
                          if ((href.includes('/video/') || href.includes('/live/') || href.includes('/pgc/') || href.includes('/detail/')) && details.length < 2) {
                            details.push(href.split('#')[0]);
                          }
                          continue;
                        }
                        if (href.startsWith('/static/') || href.startsWith('/assets/') || href.startsWith('/_')) continue;
                        const txt = (a.textContent || '').trim().replace(/\\s+/g, ' ');
                        if (
                          a.getAttribute('data-desktop-switch') === '1' ||
                          a.getAttribute('data-surface-switch') === '1' ||
                          /电脑版|桌面版|PC版|客户端|Web端|三端|双端|切换/.test(txt)
                        ) continue;
                        if (href === '/triple' || href === '/dual') continue;
                        if (pfx === '/m' && (href === '/desktop' || href.startsWith('/desktop/'))) continue;
                        bad.push({ href, label: txt.slice(0, 30) });
                      }
                      return { bad: bad.slice(0, 10), details };
                    }""",
                    prefix,
                )
                escapes = res.get("bad") or []
                for d_href in res.get("details") or []:
                    if d_href not in discovered_detail:
                        discovered_detail.append(d_href)
                if escapes:
                    target_list.append({"surface": prefix, "route": sroute, "escapes": escapes, "count": len(escapes)})
            except Exception:
                continue
        # Also audit up to 2 discovered dynamic detail routes inside the same surface (e.g. /desktop/video/<id>, /m/video/<id>)
        for droute in [d for d in discovered_detail if d not in routes_to_check][:2]:
            try:
                page.goto(base_url + droute, wait_until="domcontentloaded", timeout=10_000)
                page.wait_for_timeout(120)
                escapes = page.evaluate(
                    """(pfx) => {
                      const bad = [];
                      for (const a of document.querySelectorAll('a[href]')) {
                        const href = (a.getAttribute('href') || '').trim();
                        if (!href.startsWith('/')) continue;
                        if (href === pfx || href.startsWith(pfx + '/') || href.startsWith(pfx + '?')) continue;
                        if (href.startsWith('/static/') || href.startsWith('/assets/') || href.startsWith('/_')) continue;
                        const txt = (a.textContent || '').trim().replace(/\\s+/g, ' ');
                        if (a.getAttribute('data-desktop-switch') === '1' || a.getAttribute('data-surface-switch') === '1' || /电脑版|桌面版|PC版|客户端|Web端|三端|双端|切换/.test(txt)) continue;
                        if (href === '/triple' || href === '/dual') continue;
                        bad.push({ href, label: txt.slice(0, 30) });
                      }
                      return bad.slice(0, 10);
                    }""",
                    prefix,
                )
                if escapes:
                    target_list.append({"surface": prefix, "route": droute, "escapes": escapes, "count": len(escapes)})
            except Exception:
                continue
        page.set_viewport_size(orig_vp)
        return discovered_detail

    mob_details = _audit_surface_prefix("/m", {"width": 390, "height": 844}, mobile_route_escapes)
    desk_details = _audit_surface_prefix("/desktop", {"width": 1180, "height": 730}, desktop_route_escapes)

    # 4: Generic Multi-Viewport Layout, Collapsed-Control & Media-Overlay Containment Audit
    # Checks BOTH standard and narrow/split-pane viewports so overlays never float in black letterbox bars
    # and toolbar inputs never get crushed to 0px on narrow screens.
    mv_targets: list[tuple[str, list[dict[str, int]]]] = []
    if desk_details:
        mv_targets.append((desk_details[0], [{"width": 1180, "height": 730}, {"width": 900, "height": 820}]))
    if mob_details:
        mv_targets.append((mob_details[0], [{"width": 390, "height": 844}, {"width": 360, "height": 780}]))
    # Also include any web media/detail route (e.g. /video/...) found in candidate_routes
    web_media = [r for r in candidate_routes if not r.startswith(("/m/", "/desktop/")) and r not in ("/m", "/desktop") and any(k in r for k in ("/video/", "/watch", "/player", "/live/"))]
    if web_media:
        mv_targets.append((web_media[0], [{"width": 1280, "height": 800}, {"width": 980, "height": 760}]))

    if mv_targets:
        orig_vp = page.viewport_size or {"width": 1440, "height": 1000}
        for route_u, vps in mv_targets:
            for vp in vps:
                try:
                    page.set_viewport_size(vp)
                    page.goto(base_url + route_u, wait_until="domcontentloaded", timeout=10_000)
                    page.wait_for_timeout(200)
                    issues = page.evaluate(
                        """() => {
                          const out = [];
                          const sw = document.documentElement.scrollWidth;
                          const cw = document.documentElement.clientWidth;
                          if (sw > cw + 4) {
                            out.push(`horizontal_overflow:${sw}>${cw}`);
                          }
                          // 1) Media overlay containment: danmaku/subtitle overlay must stay inside rendered media box
                          const vids = [...document.querySelectorAll('video')].filter((v) => {
                            const cs = getComputedStyle(v);
                            const r = v.getBoundingClientRect();
                            return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width >= 180 && r.height >= 100;
                          });
                          for (const v of vids) {
                            const vr = v.getBoundingClientRect();
                            const parent = v.parentElement;
                            if (!parent) continue;
                            const overlays = parent.querySelectorAll('[class*="dm-layer"], [class*="danmaku-layer"], [class*="subtitle-layer"]');
                            for (const ov of overlays) {
                              const cs = getComputedStyle(ov);
                              if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                              const or = ov.getBoundingClientRect();
                              if (or.width === 0 || or.height === 0) continue;
                              if (or.top < vr.top - 4 || or.bottom > vr.bottom + 4 || or.left < vr.left - 4 || or.right > vr.right + 4) {
                                out.push(`overlay_outside_media:${Math.round(or.top)}..${Math.round(or.bottom)}_vs_${Math.round(vr.top)}..${Math.round(vr.bottom)}`);
                              }
                            }
                          }
                          // 2) Controls clipping & collapsed inputs inside visible media/player toolbars
                          const isLockedShell = document.documentElement.scrollHeight <= window.innerHeight + 6;
                          const bars = document.querySelectorAll('[class*="stage-controls"], [class*="player-ctrl"], [class*="player-overlay-controls"]');
                          for (const bar of bars) {
                            const cs = getComputedStyle(bar);
                            if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                            const br = bar.getBoundingClientRect();
                            if (br.width === 0 || br.height === 0) continue;
                            if (isLockedShell && br.bottom > window.innerHeight + 3) {
                              out.push(`controls_clipped_bottom:${Math.round(br.bottom)}>${window.innerHeight}`);
                            }
                            for (const ctrl of bar.querySelectorAll('input[type="text"], input[type="search"], button[type="submit"]')) {
                              const ccs = getComputedStyle(ctrl);
                              if (ccs.display === 'none' || ccs.visibility === 'hidden') continue;
                              const cr = ctrl.getBoundingClientRect();
                              if (cr.width < 28 || cr.height < 18) {
                                out.push(`collapsed_control:${ctrl.tagName}:${Math.round(cr.width)}x${Math.round(cr.height)}`);
                              }
                            }
                          }
                          return out;
                        }"""
                    )
                    if issues:
                        multi_viewport_defects.append({
                            "route": route_u,
                            "viewport": f"{vp['width']}x{vp['height']}",
                            "issues": issues[:8],
                        })
                except Exception:
                    continue
        page.set_viewport_size(orig_vp)

    if reset_route:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            app.test_client().open(reset_route, method=reset_method, follow_redirects=True)

    surface_shell_escapes = mobile_route_escapes + desktop_route_escapes
    has_fail = bool(dead_engine_controls or duplicate_card_hrefs or surface_shell_escapes or multi_viewport_defects)
    return {
        "status": "failed" if has_fail else "passed",
        "probed_controls_count": len(probed_controls),
        "dead_engine_controls": dead_engine_controls[:12],
        "duplicate_card_hrefs": duplicate_card_hrefs[:10],
        "mobile_route_escapes": mobile_route_escapes[:10],
        "desktop_route_escapes": desktop_route_escapes[:10],
        "surface_shell_escapes": surface_shell_escapes[:15],
        "multi_viewport_defects": multi_viewport_defects[:10],
    }


def _match_semantic_bucket(raw_text: str, *, is_profile_hub: bool) -> str | None:
    clean_full = re.sub(r"\s+", " ", (raw_text or "").strip())
    if not clean_full or len(clean_full) > 40:
        return None
    if PRIMARY_CTA_RE.search(clean_full) or SKIP_PROBE_ACTION_RE.search(clean_full):
        return None
    if SEMANTIC_ACTION_EXCLUDE_RE.search(clean_full):
        return None
    lines = [
        re.sub(r"[›>»→]+$", "", ln.strip()).strip()
        for ln in re.split(r"[\r\n·|]+", raw_text or "")
        if ln.strip()
    ]
    # Also strip standalone numeric/unit counters like "3 张" or "(2)"
    candidates: list[str] = []
    for ln in lines:
        stripped = re.sub(r"\(\d+\)$", "", ln).strip()
        if 2 <= len(stripped) <= 16:
            candidates.append(stripped)
    norm_full = re.sub(r"[›>»→\(\)\d]+$", "", clean_full).strip()
    if 2 <= len(norm_full) <= 16 and norm_full not in candidates:
        candidates.append(norm_full)

    for token in candidates:
        for bucket_id, trig_re, _dest_re, profile_re in SEMANTIC_DOMAIN_BUCKETS:
            if trig_re.search(token):
                return bucket_id
            if is_profile_hub and profile_re is not None and profile_re.search(token):
                return bucket_id
    return None


def _probe_fake_panels_and_semantics(
    page: Any,
    base_url: str,
    candidate_routes: list[str],
    app: Any,
    reset_route: str | None,
    reset_method: str,
    *,
    max_routes: int = 4,
    max_probes_per_route: int = 8,
) -> dict[str, Any]:
    """Anti-Fake-Sheet & Semantic Destination Audit Gate:
    1) shared_fake_panels: >=2 distinct semantic domain triggers on the same page opening the
       exact same generic in-page modal/sheet signature (sheet stuffing) OR collapsing onto the
       same unrelated fallback URL.
    2) semantic_destination_mismatches: secondary domain entries (购物车, 浏览历史, 礼品卡, 优惠券,
       报销凭证, 收藏, 我的钱包, 待点评, 出行清单) landing on a modal or page with zero semantic
       overlap with the clicked domain feature.
    """
    bucket_dest_map = {b_id: dest_re for b_id, _t, dest_re, _p in SEMANTIC_DOMAIN_BUCKETS}
    hub_routes: list[str] = []
    for r in sorted(app.url_map.iter_rules(), key=lambda x: x.rule):
        if "GET" not in (r.methods or set()) or "<" in r.rule:
            continue
        if r.rule.startswith(("/api/", "/static/", "/assets/", "/_")):
            continue
        if PROFILE_HUB_ROUTE_RE.search(r.rule):
            hub_routes.append(r.rule)
    scan_routes = list(dict.fromkeys(hub_routes + list(candidate_routes[:2])))[:max_routes]

    probed: list[dict[str, Any]] = []
    shared_fake_panels: list[dict[str, Any]] = []
    semantic_mismatches: list[dict[str, Any]] = []
    orig_vp = page.viewport_size or {"width": 1440, "height": 1000}

    try:
        for route in scan_routes:
            is_mobile_route = route == "/m" or route.startswith("/m/")
            is_profile_hub = bool(PROFILE_HUB_ROUTE_RE.search(route))
            target_vp = {"width": 390, "height": 844} if is_mobile_route else orig_vp
            page.set_viewport_size(target_vp)
            try:
                page.goto(base_url + route, wait_until="domcontentloaded", timeout=10_000)
                page.wait_for_timeout(140)
            except Exception:
                continue

            raw_controls = page.evaluate(
                r"""() => {
                  const out = [];
                  const nodes = document.querySelectorAll('a[href], button, [role="button"]');
                  nodes.forEach((el, idx) => {
                    if (el.closest('footer, [class*="tabbar"], [class*="bottom-nav"]')) return;
                    const st = getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return;
                    if (el.disabled || el.getAttribute('aria-disabled') === 'true') return;
                    const r = el.getBoundingClientRect();
                    if (r.width < 18 || r.height < 14) return;
                    const rawText = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim();
                    if (!rawText || rawText.length > 48) return;
                    out.push({
                      dom_index: idx,
                      raw_text: rawText,
                      href: (el.getAttribute('href') || '').trim(),
                    });
                  });
                  return out;
                }"""
            )

            picked_by_bucket: dict[str, dict[str, Any]] = {}
            for ctrl in raw_controls or []:
                b_id = _match_semantic_bucket(ctrl.get("raw_text", ""), is_profile_hub=is_profile_hub)
                if not b_id or b_id in picked_by_bucket:
                    continue
                picked_by_bucket[b_id] = {**ctrl, "bucket": b_id}
                if len(picked_by_bucket) >= max_probes_per_route:
                    break

            if not picked_by_bucket:
                continue

            route_outcomes: list[dict[str, Any]] = []
            for b_id, item in picked_by_bucket.items():
                try:
                    page.goto(base_url + route, wait_until="domcontentloaded", timeout=10_000)
                    page.wait_for_timeout(120)
                    before = page.evaluate(
                        r"""() => {
                          const lines = (document.body ? document.body.innerText : '')
                            .split(/\n+/).map(s => s.trim()).filter(Boolean);
                          return {
                            path: location.pathname + location.search + location.hash,
                            lines: lines.slice(0, 600),
                          };
                        }"""
                    )
                    loc = page.locator('a[href], button, [role="button"]').nth(int(item["dom_index"]))
                    loc.scroll_into_view_if_needed(timeout=2_000)
                    loc.click(timeout=2_500)
                    page.wait_for_timeout(240)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=1_500)
                    except Exception:
                        pass
                    after = page.evaluate(
                        r"""(beforeLines) => {
                          const beforeSet = new Set(beforeLines || []);
                          const bodyText = document.body ? document.body.innerText : '';
                          const lines = bodyText.split(/\n+/).map(s => s.trim()).filter(Boolean);
                          const added = lines.filter(l => !beforeSet.has(l)).slice(0, 40).join(' ');
                          const modalSel = 'dialog[open], [role="dialog"], [class*="modal"], [class*="sheet"], [class*="drawer"], [class*="popup"]';
                          let modalHeading = '';
                          let modalText = '';
                          for (const m of document.querySelectorAll(modalSel)) {
                            const st = getComputedStyle(m);
                            const r = m.getBoundingClientRect();
                            if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) continue;
                            if (r.width < 80 || r.height < 50) continue;
                            const h = m.querySelector('h1, h2, h3, h4, strong, [class*="title"], [class*="header"]');
                            if (h && !modalHeading) modalHeading = (h.innerText || '').trim().slice(0, 80);
                            modalText += ' ' + (m.innerText || '').trim().slice(0, 500);
                          }
                          const headings = [...document.querySelectorAll('h1, h2, h3, header, [class*="page-title"], [class*="nav-title"], [class*="sub-head"]')]
                            .filter(e => {
                              const st = getComputedStyle(e);
                              return st.display !== 'none' && st.visibility !== 'hidden';
                            })
                            .map(e => (e.innerText || '').trim().replace(/\s+/g, ' '))
                            .filter(Boolean)
                            .slice(0, 8)
                            .join(' | ');
                          return {
                            path: location.pathname + location.search + location.hash,
                            title: document.title || '',
                            modal_heading: modalHeading,
                            modal_text: modalText.trim(),
                            headings: headings.slice(0, 400),
                            added_text: added.slice(0, 800),
                            body_sample: bodyText.replace(/\s+/g, ' ').trim().slice(0, 1800),
                          };
                        }""",
                        before.get("lines") or [],
                    )
                except Exception:
                    continue

                before_path = str(before.get("path") or route)
                after_path = str(after.get("path") or before_path)
                path_changed = after_path != before_path
                modal_heading = str(after.get("modal_heading") or "")
                modal_text = str(after.get("modal_text") or "")
                added_text = str(after.get("added_text") or "")
                headings = str(after.get("headings") or "")
                title = str(after.get("title") or "")
                body_sample = str(after.get("body_sample") or "")

                if not path_changed and not modal_text and not added_text:
                    # Dead/no-op control (handled by engine_closure / dead_cta or self-link)
                    # Skip active sidebar/nav link when already on the matching destination page itself.
                    if item.get("href") and item["href"].split("#")[0] == route:
                        already_on_dest = bool(bucket_dest_map[b_id].search(f"{route} {title} {headings}"))
                        if not already_on_dest:
                            semantic_mismatches.append(
                                {
                                    "route": route,
                                    "bucket": b_id,
                                    "label": re.sub(r"\s+", " ", item["raw_text"])[:32],
                                    "after_path": after_path,
                                    "reason": "self_loop_no_subpage",
                                    "observed": f"Self-looped onto {after_path} with zero subpage or panel change",
                                }
                            )
                    continue

                auth_hay = f"{after_path} {title} {modal_heading}"
                is_auth_gate = bool(AUTH_GATE_DEST_RE.search(auth_hay))
                dest_haystack = (
                    f"{after_path} {title} {headings} {body_sample}"
                    if path_changed
                    else f"{modal_heading} {modal_text} {added_text}"
                )
                expected_re = bucket_dest_map[b_id]
                sem_matched = is_auth_gate or bool(expected_re.search(dest_haystack))

                raw_sig = (modal_heading or modal_text[:180] or added_text[:180]).strip()
                norm_sig = re.sub(r"\s+", " ", raw_sig)[:160]
                outcome = {
                    "route": route,
                    "bucket": b_id,
                    "label": re.sub(r"\s+", " ", item["raw_text"])[:32],
                    "before_path": before_path,
                    "after_path": after_path,
                    "path_changed": path_changed,
                    "panel_sig": norm_sig if not path_changed else "",
                    "semantic_match": sem_matched,
                    "observed_heading": (headings or modal_heading or title)[:120],
                }
                probed.append(outcome)
                route_outcomes.append(outcome)

                if not sem_matched:
                    semantic_mismatches.append(
                        {
                            "route": route,
                            "bucket": b_id,
                            "label": outcome["label"],
                            "after_path": after_path,
                            "reason": "semantic_destination_mismatch",
                            "observed": (
                                f"Navigated to {after_path} ({outcome['observed_heading'] or body_sample[:80]})"
                                if path_changed
                                else f"Opened panel {norm_sig[:100]!r}"
                            ),
                        }
                    )

            # Group 1: In-page shared fake modal/sheet reuse across >=2 distinct semantic buckets
            by_panel: dict[str, list[dict[str, Any]]] = {}
            for oc in route_outcomes:
                if not oc["path_changed"] and oc["panel_sig"]:
                    by_panel.setdefault(oc["panel_sig"], []).append(oc)
            for sig, group in by_panel.items():
                buckets = sorted({g["bucket"] for g in group})
                if len(buckets) >= 2:
                    shared_fake_panels.append(
                        {
                            "route": route,
                            "kind": "in_page_fake_sheet_reuse",
                            "distinct_buckets": buckets,
                            "labels": [g["label"] for g in group],
                            "shared_signature": sig[:120],
                        }
                    )

            # Group 2: Multiple distinct semantic buckets collapsing onto the exact same unrelated fallback URL
            by_dest_url: dict[str, list[dict[str, Any]]] = {}
            for oc in route_outcomes:
                if oc["path_changed"]:
                    by_dest_url.setdefault(oc["after_path"], []).append(oc)
            for dest_url, group in by_dest_url.items():
                buckets = sorted({g["bucket"] for g in group})
                if len(buckets) >= 2 and any(not g["semantic_match"] for g in group):
                    shared_fake_panels.append(
                        {
                            "route": route,
                            "kind": "duplicate_fallback_route",
                            "distinct_buckets": buckets,
                            "labels": [g["label"] for g in group],
                            "shared_destination": dest_url,
                        }
                    )
    finally:
        page.set_viewport_size(orig_vp)

    if reset_route:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            app.test_client().open(reset_route, method=reset_method, follow_redirects=True)

    has_fail = bool(shared_fake_panels or semantic_mismatches)
    return {
        "status": "failed" if has_fail else ("passed" if probed else "not_applicable"),
        "probed_count": len(probed),
        "shared_fake_panels": shared_fake_panels[:10],
        "semantic_destination_mismatches": semantic_mismatches[:12],
        "probed": probed[:20],
    }


def _load_source_corpus(evidence_dir: Path | None) -> str:
    """Collect captured source text so legitimate domain terms on the source are never false-flagged."""
    if not evidence_dir or not evidence_dir.is_dir():
        return ""
    chunks: list[str] = []
    for jp in sorted(evidence_dir.rglob("*.json"))[:20]:
        if jp.name.endswith((".assets.json", ".xhr.json", ".xhr-summary.json")) or "questions" in jp.parts:
            continue
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            for key in ("title", "visible_text", "html"):
                val = data.get(key)
                if isinstance(val, str) and val:
                    chunks.append(val[:200_000])
    return "\n".join(chunks)


def _find_meta_copy_leaks(text: str, source_corpus_lower: str = "") -> list[str]:
    hits: list[str] = []
    seen: set[str] = set()
    for m in META_COPY_LEAK_RE.finditer(text or ""):
        phrase = m.group(0).strip()
        key = phrase.lower()
        if key in seen:
            continue
        # Whitelist subtraction: never flag a phrase that legitimately appears on the official source
        if source_corpus_lower and key in source_corpus_lower:
            continue
        seen.add(key)
        hits.append(phrase)
    return hits


def _build_repair_candidates(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Synthesize schema-valid local_repair entries directly from deterministic browser failures."""
    items: list[dict[str, Any]] = []
    idx = 0

    def add(gate: str, severity: str, route: str, expected: str, observed: str) -> None:
        nonlocal idx
        idx += 1
        items.append(
            {
                "id": f"PB-{idx:02d}-{gate}",
                "gate": gate,
                "severity": severity,
                "routing_action": "local_repair",
                "route": route,
                "expected": expected,
                "observed": observed,
                "evidence_paths": ["preflight-browser.json"],
            }
        )

    routes = report.get("routes") or []
    if routes and (routes[0].get("status") != 200 or routes[0].get("text_len", 0) == 0):
        add(
            "homepage_render",
            "critical",
            "/",
            "HTTP 200 with non-empty rendered homepage body",
            f"HTTP {routes[0].get('status')}, text_len={routes[0].get('text_len')}",
        )
    if report.get("external_requests_blocked"):
        sample = report["external_requests_blocked"][:3]
        add(
            "offline_isolation",
            "critical",
            sample[0].get("route", "/"),
            "Zero external network requests in local offline environment",
            f"{len(report['external_requests_blocked'])} blocked external requests, e.g. "
            + ", ".join(s.get("url", "") for s in sample),
        )
    if report.get("page_errors"):
        sample = report["page_errors"][:3]
        add(
            "js_runtime",
            "critical",
            sample[0].get("route", "/"),
            "Zero uncaught JavaScript pageerror exceptions",
            "; ".join(f"{s.get('route')}: {s.get('text')}" for s in sample),
        )
    if report.get("console_errors"):
        sample = report["console_errors"][:3]
        add(
            "console_errors",
            "major",
            sample[0].get("route", "/"),
            "Zero browser console.error messages",
            "; ".join(f"{s.get('route')}: {s.get('text')}" for s in sample),
        )
    if report.get("total_broken_imgs", 0) > 0:
        broken_routes = [r for r in routes if r.get("broken_imgs")]
        first = broken_routes[0] if broken_routes else {"route": "/", "broken_imgs": []}
        add(
            "broken_images",
            "critical",
            first["route"],
            "Every visible <img> renders locally with naturalWidth > 0",
            f"{report['total_broken_imgs']} broken images, e.g. {first['broken_imgs'][:4]}",
        )
    if report.get("max_overflow_px", 0) > report.get("overflow_tolerance_px", 4):
        ov_routes = [r for r in routes if r.get("overflow_px", 0) > report.get("overflow_tolerance_px", 4)]
        first = ov_routes[0] if ov_routes else {"route": "/", "overflow_px": report["max_overflow_px"]}
        add(
            "desktop_overflow",
            "major",
            first["route"],
            f"Zero horizontal overflow at {report['viewport']['width']}x{report['viewport']['height']}",
            f"scrollWidth exceeds viewport by {first['overflow_px']}px on {first['route']}",
        )
    for rc in report.get("responsive_checks") or []:
        if rc.get("overflow_px", 0) > report.get("overflow_tolerance_px", 4):
            add(
                "responsive_overflow",
                "major",
                rc["route"],
                f"Zero horizontal overflow at compact viewport {rc['width']}x{rc['height']}",
                f"scrollWidth exceeds viewport by {rc['overflow_px']}px at {rc['width']}x{rc['height']}",
            )
            break
    mp = report.get("mutation_probe") or {}
    if mp.get("fake_mutations"):
        fm = mp["fake_mutations"][0]
        add(
            "stateful_mutation",
            "critical",
            fm.get("route", "/"),
            "Interactive write controls persist real mutations in SQLite across reload",
            f"Detected non-persisted/stub action on {fm.get('target')} (db_mutated={fm.get('db_mutated')})",
        )
    if mp.get("unexpected_table_wipes"):
        add(
            "unintended_side_effects",
            "critical",
            "/",
            "User actions do not drop or wipe unrelated database tables (USE = 0)",
            f"Unexpected table wipes detected: {mp['unexpected_table_wipes'][:3]}",
        )
    if mp.get("post_reset_byte_identical") is False:
        add(
            "reset_restoration",
            "critical",
            "/_reset",
            "POST /_reset restores runtime SQLite byte-identically after live browser mutations",
            "Runtime SQLite hash differed from baseline seed after live mutation + /_reset",
        )
    leaks = report.get("meta_copy_leaks") or []
    if leaks:
        first = leaks[0]
        all_terms = sorted({t for item in leaks for t in item.get("matches", [])})
        add(
            "meta_copy_leak",
            "major",
            first.get("route", "/"),
            "Zero implementation/simulation meta copy or non-source engineering badges in visible UI/placeholders",
            f"Leaked implementation copy not present on source: {all_terms[:8]}",
        )
    vh = report.get("visual_hygiene") or {}
    if vh.get("severe_upscaled_images"):
        bad = vh["severe_upscaled_images"][0]
        add(
            "visual_quality",
            "major",
            bad.get("route", "/"),
            "Hero/player/stage images render crisp assets without severe low-res upscaling (ratio <= 3.0x)",
            f"Severely upscaled blurry image {bad.get('src')} ({bad.get('natural')} -> {bad.get('rendered')}, {bad.get('upscale_ratio')}x)",
        )
    if vh.get("synthetic_svg_text_logos"):
        bad = vh["synthetic_svg_text_logos"][0]
        add(
            "visual_fidelity",
            "major",
            bad.get("route", "/"),
            "Use captured official brand logo SVG/PNG from *.svgs.json or assets/ instead of synthetic <svg><text> wordmarks",
            f"Detected synthetic header <svg><text> logo: {bad.get('text')!r}",
        )
    if vh.get("native_selects_in_media"):
        bad = vh["native_selects_in_media"][0]
        add(
            "visual_fidelity",
            "minor",
            bad.get("route", "/"),
            "Use custom floating menus inside media player/overlay toolbars instead of raw browser <select> widgets",
            f"Detected {bad.get('count')} native <select> control(s) inside media player container",
        )
    il = report.get("interaction_and_layout_audit") or {}
    if il.get("dead_ctas"):
        bad = il["dead_ctas"][0]
        add(
            "dead_cta",
            "critical",
            bad.get("route", "/"),
            "Every primary conversion CTA (预订/立即购买/去支付/提交订单/Checkout) triggers navigation, network request, or visible UI feedback",
            f"Unbound/dead CTA {bad.get('label')!r} on {bad.get('route')} (url_changed=false, requests=0, dom_changed=false)",
        )
    if il.get("collapsed_media"):
        bad = il["collapsed_media"][0]
        add(
            "collapsed_media",
            "major",
            bad.get("route", "/"),
            "Loaded card/hero images inside visible containers must render with non-zero width and height",
            f"Collapsed 0px image(s) on {bad.get('route')}: {bad.get('samples', [])[:3]}",
        )
    if il.get("dead_link_storms"):
        bad = il["dead_link_storms"][0]
        add(
            "dead_links",
            "major",
            bad.get("route", "/"),
            "Route must not accumulate massive href-less <a> tags or self-looping product/directory links",
            f"Dead-link storm on {bad.get('route')}: hrefless={bad.get('hrefless_anchors')}/{bad.get('total_anchors')}, "
            f"self_loops={bad.get('self_loop_anchors')}/{bad.get('total_anchors')}",
        )
    if il.get("text_overlaps"):
        bad = il["text_overlaps"][0]
        add(
            "text_overlap",
            "major",
            bad.get("route", "/"),
            "Visible headings/hero copy and input placeholders must not overlap sibling content",
            f"Layout text overlap on {bad.get('route')}: {bad.get('samples', [])[:2]}",
        )
    ec = il.get("engine_closure") or {}
    if ec.get("dead_engine_controls"):
        bad = ec["dead_engine_controls"][0]
        add(
            "dead_engine_control",
            "major",
            bad.get("route", "/"),
            "Every visible filter chip, category/city tab, and interactive sub-control must trigger a real local engine transition (zero zombie captured DOM controls)",
            f"Zombie/dead engine control {bad.get('label')!r} on {bad.get('route')} caused zero URL/network/DOM change",
        )
    if ec.get("duplicate_card_hrefs"):
        bad = ec["duplicate_card_hrefs"][0]
        add(
            "duplicate_card_href",
            "major",
            bad.get("route", "/"),
            "Distinct catalog/recommendation cards must link to their own distinct local entity routes",
            f"{bad.get('distinct_titles')} distinct cards on {bad.get('route')} all point to the same hardcoded href {bad.get('href')!r}",
        )
    if ec.get("mobile_route_escapes"):
        bad = ec["mobile_route_escapes"][0]
        add(
            "mobile_route_escape",
            "major",
            bad.get("route", "/m"),
            "Mobile (/m*) pages must keep users inside the /m/* navigation stack with working back buttons instead of leaking to PC pages",
            f"Mobile page {bad.get('route')} leaks {bad.get('count')} link(s) to PC routes: {bad.get('escapes', [])[:3]}",
        )
    if ec.get("desktop_route_escapes"):
        bad = ec["desktop_route_escapes"][0]
        add(
            "desktop_route_escape",
            "major",
            bad.get("route", "/desktop"),
            "Desktop client (/desktop*) pages must stay inside the /desktop/* native shell instead of leaking to Web routes",
            f"Desktop page {bad.get('route')} leaks {bad.get('count')} link(s) outside /desktop: {bad.get('escapes', [])[:3]}",
        )
    if ec.get("multi_viewport_defects"):
        bad = ec["multi_viewport_defects"][0]
        add(
            "multi_viewport_layout_defect",
            "major",
            bad.get("route", "/"),
            "Media overlays must stay strictly inside the rendered video frame and toolbar inputs/controls must remain unclipped across both standard and narrow split-pane viewports",
            f"Layout/overlay defect on {bad.get('route')} @ {bad.get('viewport')}: {bad.get('issues')}",
        )
    fpa = il.get("fake_panel_audit") or {}
    if fpa.get("shared_fake_panels"):
        bad = fpa["shared_fake_panels"][0]
        target_desc = bad.get("shared_signature") or bad.get("shared_destination")
        add(
            "fake_panel",
            "major",
            bad.get("route", "/"),
            "Distinct L2 feature entries (优惠券/礼品卡/购物车/浏览历史/报销凭证/收藏/钱包) must open dedicated subpages or domain-specific panels rather than sharing one generic fake sheet or fallback route",
            f"Shared fake panel/fallback ({bad.get('kind')}) on {bad.get('route')}: triggers {bad.get('labels')} collapsed onto {target_desc!r}",
        )
    if fpa.get("semantic_destination_mismatches"):
        bad = fpa["semantic_destination_mismatches"][0]
        add(
            "semantic_destination_mismatch",
            "major",
            bad.get("route", "/"),
            "Secondary feature entry must navigate to a destination view matching its domain semantics (with working back navigation)",
            f"Trigger {bad.get('label')!r} (bucket={bad.get('bucket')}) on {bad.get('route')} mismatched: {bad.get('observed')}",
        )
    if il.get("stale_cache_headers"):
        bad = il["stale_cache_headers"][0]
        add(
            "static_cache_hygiene",
            "minor",
            bad.get("route", "/"),
            "Serve mutable local .js/.css assets with Cache-Control: no-store during iterative verification",
            f"Long Cache-Control ({bad.get('cache_control')}) on {bad.get('url')}",
        )
    return items


def run_browser_preflight(
    candidate_root: Path,
    *,
    width: int = 1440,
    height: int = 1000,
    extra_viewports: list[tuple[int, int]] | tuple[tuple[int, int], ...] = ((1280, 800),),
    max_subroutes: int = 5,
    all_routes: bool = False,
    target_routes: list[str] | tuple[str, ...] | None = None,
    overflow_tolerance_px: int = 4,
    probe_mutations: bool = True,
    probe_ctas: bool = True,
    evidence_dir: Path | None = None,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    t0 = time.perf_counter()
    candidate_root = candidate_root.resolve()
    if evidence_dir is not None:
        evidence_dir = evidence_dir.resolve()
    previous = Path.cwd()
    server = None
    server_thread = None
    try:
        os.chdir(candidate_root)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            app = _load_flask_app(candidate_root)

        rules = {r.rule: r for r in app.url_map.iter_rules()}
        reset_route = next((p for p in ["/_reset", "/api/reset", "/reset", "/reset/"] if p in rules), None)
        reset_method = "POST" if (reset_route and "POST" in rules[reset_route].methods) else "GET"

        server = make_server("127.0.0.1", 0, app, threaded=True)
        port = server.server_port
        base_url = f"http://127.0.0.1:{port}"
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        console_errors: list[dict[str, str]] = []
        page_errors: list[dict[str, str]] = []
        external_blocked: list[dict[str, str]] = []
        local_http_errors: list[dict[str, Any]] = []
        route_reports: list[dict[str, Any]] = []
        responsive_checks: list[dict[str, Any]] = []
        meta_copy_leaks: list[dict[str, Any]] = []
        upscaled_images: list[dict[str, Any]] = []
        severe_upscaled_images: list[dict[str, Any]] = []
        synthetic_svg_text_logos: list[dict[str, Any]] = []
        emoji_icon_controls: list[dict[str, Any]] = []
        native_selects_in_media: list[dict[str, Any]] = []
        collapsed_media_routes: list[dict[str, Any]] = []
        dead_link_storms: list[dict[str, Any]] = []
        text_overlap_routes: list[dict[str, Any]] = []
        capture_error_leaks: list[dict[str, Any]] = []
        empty_src_img_routes: list[dict[str, Any]] = []
        hidden_overflow_clips: list[dict[str, Any]] = []
        broken_internal_links: list[dict[str, Any]] = []
        all_discovered_links: list[tuple[str, str]] = []
        stale_cache_headers: list[dict[str, Any]] = []
        seen_stale_cache: set[str] = set()
        source_corpus_lower = _load_source_corpus(evidence_dir).lower()
        mutation_probe: dict[str, Any] = {"status": "disabled"}
        cta_probe: dict[str, Any] = {"status": "disabled", "probed_count": 0, "dead_ctas": [], "probed": []}
        current_route = ["/"]

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
            page = context.new_page()

            def on_console(msg: Any) -> None:
                if msg.type == "error":
                    console_errors.append({"route": current_route[0], "text": str(msg.text)[:500]})

            def on_pageerror(err: Any) -> None:
                page_errors.append({"route": current_route[0], "text": str(err)[:500]})

            def on_response(resp: Any) -> None:
                parsed = urlsplit(resp.url)
                if _is_loopback(parsed.hostname) and resp.status >= 400 and not parsed.path.endswith("/favicon.ico"):
                    local_http_errors.append(
                        {"route": current_route[0], "url": parsed.path, "status": resp.status}
                    )
                if _is_loopback(parsed.hostname) and resp.status == 200 and parsed.path.lower().endswith((".js", ".css")):
                    cc = str(resp.headers.get("cache-control") or "")
                    if cc and "no-store" not in cc.lower() and "no-cache" not in cc.lower():
                        m_age = CACHE_MAX_AGE_RE.search(cc)
                        if m_age and int(m_age.group(1)) > 60 and parsed.path not in seen_stale_cache:
                            seen_stale_cache.add(parsed.path)
                            stale_cache_headers.append(
                                {"route": current_route[0], "url": parsed.path, "cache_control": cc}
                            )

            def on_route(route_obj: Any, req: Any) -> None:
                parsed = urlsplit(req.url)
                if parsed.scheme in {"data", "blob", "about"} or _is_loopback(parsed.hostname):
                    route_obj.continue_()
                else:
                    external_blocked.append(
                        {
                            "route": current_route[0],
                            "method": req.method,
                            "resource_type": req.resource_type,
                            "url": req.url[:200],
                        }
                    )
                    route_obj.abort("blockedbyclient")

            page.on("console", on_console)
            page.on("pageerror", on_pageerror)
            page.on("response", on_response)
            page.route("**/*", on_route)

            def audit_one(path: str) -> dict[str, Any]:
                current_route[0] = path
                resp = page.goto(base_url + path, wait_until="domcontentloaded", timeout=15_000)
                try:
                    page.wait_for_load_state("networkidle", timeout=1_500)
                except Exception:
                    pass
                page.wait_for_timeout(150)
                metrics = page.evaluate(
                    r"""() => {
                      const brokenImgs = [];
                      const upscaled = [];
                      for (const img of document.querySelectorAll('img')) {
                        const style = getComputedStyle(img);
                        if (style.display === 'none' || style.visibility === 'hidden') continue;
                        if (img.complete && img.naturalWidth === 0) {
                          brokenImgs.push(img.getAttribute('src') || '<empty-src>');
                        } else if (img.complete && img.naturalWidth > 0) {
                          const r = img.getBoundingClientRect();
                          if (r.width >= 240 && r.height >= 120) {
                            const ratio = r.width / img.naturalWidth;
                            if (ratio > 2.2) {
                              upscaled.push({
                                src: (img.getAttribute('src') || '').slice(0, 140),
                                natural: [img.naturalWidth, img.naturalHeight],
                                rendered: [Math.round(r.width), Math.round(r.height)],
                                upscale_ratio: Math.round(ratio * 100) / 100,
                              });
                            }
                          }
                        }
                      }
                      const svgTextLogos = [];
                      for (const svg of document.querySelectorAll('header svg, nav svg')) {
                        const style = getComputedStyle(svg);
                        if (style.display === 'none' || style.visibility === 'hidden') continue;
                        const textNodes = [...svg.querySelectorAll('text')];
                        const txt = textNodes.map(t => (t.textContent || '').trim()).filter(Boolean).join(' ');
                        if (txt.length >= 3) {
                          svgTextLogos.push({ text: txt.slice(0, 40) });
                        }
                      }
                      const emojiRe = /[\u{1F300}-\u{1FAFF}\u2600-\u27BF\u25B6\u2605\u2606]/u;
                      const emojiCtrls = [];
                      for (const el of document.querySelectorAll('header a, header button, nav a, nav button, .action-bar button, .toolbar button')) {
                        const r = el.getBoundingClientRect();
                        if (r.width <= 1 || r.height <= 1) continue;
                        const t = (el.innerText || '').trim();
                        if (t && t.length <= 24 && emojiRe.test(t)) {
                          emojiCtrls.push(t);
                        }
                      }
                      const mediaSelects = document.querySelectorAll('[class*="player"] select, [class*="video-stage"] select, [class*="danmaku"] select').length;
                      const overflowPx = Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth));
                      const selector = 'a[href],button,input:not([type=hidden]),select,textarea,[role=button]';
                      let visibleControls = 0;
                      for (const el of document.querySelectorAll(selector)) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 1 && r.height > 1) visibleControls += 1;
                      }
                      const links = [];
                      let totalAnchors = 0;
                      let hreflessAnchors = 0;
                      let selfLoopAnchors = 0;
                      const currentRel = location.pathname + location.search;
                      for (const a of document.querySelectorAll('a')) {
                        const st = getComputedStyle(a);
                        if (st.display === 'none' || st.visibility === 'hidden') continue;
                        totalAnchors += 1;
                        const hasHref = a.hasAttribute('href');
                        const raw = (a.getAttribute('href') || '').trim();
                        if (!hasHref) {
                          const role = (a.getAttribute('role') || '').toLowerCase();
                          if (role !== 'button' && !a.hasAttribute('tabindex')) {
                            hreflessAnchors += 1;
                          }
                          continue;
                        }
                        if (!raw || raw.startsWith('#') || raw.startsWith('javascript:') || raw.startsWith('mailto:')) continue;
                        try {
                          const u = new URL(raw, location.href);
                          if (u.origin === location.origin) {
                            const rel = u.pathname + u.search;
                            links.push(rel);
                            const inNav = !!a.closest('header, nav, [role="navigation"], .pagination, .pager');
                            if (rel === currentRel && !inNav && !a.classList.contains('active') && a.getAttribute('aria-current') !== 'page') {
                              selfLoopAnchors += 1;
                            }
                          }
                        } catch (_) {}
                      }
                      // Collapsed media probe: loaded img (naturalWidth>=40) with 0px rendered box inside a visible card container where NO sibling img is visible
                      const collapsedMedia = [];
                      const checkedContainers = new Set();
                      for (const img of document.querySelectorAll('img')) {
                        if (!img.complete || img.naturalWidth < 40) continue;
                        const st = getComputedStyle(img);
                        if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) continue;
                        const r = img.getBoundingClientRect();
                        if (r.width >= 8 && r.height >= 8) continue;
                        const host = img.closest('.listcard, .hotel-card, .card, [class*="card"], [class*="thumb"], [class*="cover"], article');
                        if (!host || checkedContainers.has(host)) continue;
                        const hst = getComputedStyle(host);
                        if (hst.display === 'none' || hst.visibility === 'hidden') continue;
                        const hr = host.getBoundingClientRect();
                        if (hr.width < 80 || hr.height < 80) continue;
                        const anyVisibleSibling = [...host.querySelectorAll('img')].some(other => {
                          const or = other.getBoundingClientRect();
                          const ost = getComputedStyle(other);
                          return ost.display !== 'none' && ost.visibility !== 'hidden' && or.width >= 16 && or.height >= 16;
                        });
                        if (!anyVisibleSibling) {
                          checkedContainers.add(host);
                          collapsedMedia.push((img.getAttribute('src') || '<img-collapsed>').slice(0, 120));
                        }
                      }
                      // Text & placeholder overlap probe
                      const textOverlaps = [];
                      for (const ph of document.querySelectorAll('[class*="placeholder"]')) {
                        const pst = getComputedStyle(ph);
                        if (pst.display === 'none' || pst.visibility === 'hidden' || Number(pst.opacity) === 0) continue;
                        const pr = ph.getBoundingClientRect();
                        if (pr.width < 12 || pr.height < 8) continue;
                        const parent = ph.parentElement;
                        const inp = parent ? parent.querySelector('input, textarea') : null;
                        if (inp && (inp.value || '').trim().length > 0) {
                          const ir = inp.getBoundingClientRect();
                          const iw = Math.min(pr.right, ir.right) - Math.max(pr.left, ir.left);
                          const ih = Math.min(pr.bottom, ir.bottom) - Math.max(pr.top, ir.top);
                          if (iw >= 10 && ih >= 8) {
                            textOverlaps.push('placeholder_overlap:' + (ph.textContent || '').trim().slice(0, 30));
                          }
                        }
                      }
                      const heroBlocks = [...document.querySelectorAll('[class*="hero"] h1, [class*="hero"] p, [class*="banner"] h1, [class*="banner"] p, main h1, main h2')]
                        .filter(el => {
                          if (el.closest('dialog, [role="dialog"], [role="tooltip"], .carousel, [class*="slide"], [class*="popup"], [class*="dropdown"]')) return false;
                          const st = getComputedStyle(el);
                          if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) < 0.1 || st.position === 'fixed') return false;
                          const r = el.getBoundingClientRect();
                          return r.width >= 30 && r.height >= 14 && (el.innerText || '').trim().length >= 4;
                        })
                        .slice(0, 24);
                      for (let i = 0; i < heroBlocks.length; i++) {
                        const a = heroBlocks[i];
                        const ra = a.getBoundingClientRect();
                        for (let j = i + 1; j < heroBlocks.length; j++) {
                          const b = heroBlocks[j];
                          if (a.contains(b) || b.contains(a)) continue;
                          const rb = b.getBoundingClientRect();
                          const ow = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
                          const oh = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
                          if (ow >= 16 && oh >= 12) {
                            const minArea = Math.max(1, Math.min(ra.width * ra.height, rb.width * rb.height));
                            if ((ow * oh) / minArea >= 0.25) {
                              textOverlaps.push((a.innerText || '').trim().slice(0, 20) + ' <-> ' + (b.innerText || '').trim().slice(0, 20));
                            }
                          }
                        }
                      }
                      const placeholders = [];
                      for (const el of document.querySelectorAll('input[placeholder],textarea[placeholder]')) {
                        const ph = (el.getAttribute('placeholder') || '').trim();
                        if (ph) placeholders.push(ph);
                      }
                      const visibleText = document.body ? document.body.innerText.trim() : '';
                      // Empty-src visible <img> probe
                      let emptySrcImgs = 0;
                      for (const im of document.querySelectorAll('img')) {
                        const rawSrc = (im.getAttribute('src') || '').trim();
                        if (!rawSrc) {
                          const st = getComputedStyle(im);
                          if (st.display !== 'none' && st.visibility !== 'hidden') emptySrcImgs += 1;
                        }
                      }
                      // Hidden-overflow clipping probe: detect overflow-x:hidden masking clipped controls
                      const rootOvX = getComputedStyle(document.documentElement).overflowX;
                      const bodyOvX = document.body ? getComputedStyle(document.body).overflowX : '';
                      let clippedRightPx = 0;
                      if (rootOvX === 'hidden' || bodyOvX === 'hidden') {
                        const vwNow = window.innerWidth || 1440;
                        for (const el of document.querySelectorAll('header, main, nav, form, button, input[type="search"], input[type="text"]')) {
                          const st = getComputedStyle(el);
                          if (st.display === 'none' || st.visibility === 'hidden' || st.position === 'fixed') continue;
                          const r = el.getBoundingClientRect();
                          if (r.width >= 30 && r.height >= 16 && r.right > vwNow + 24) {
                            clippedRightPx = Math.max(clippedRightPx, Math.round(r.right - vwNow));
                          }
                        }
                      }
                      return {
                        title: document.title || '',
                        text_len: visibleText.length,
                        scan_text: (visibleText + '\n' + placeholders.join('\n')).slice(0, 80000),
                        broken_imgs: brokenImgs.slice(0, 20),
                        empty_src_imgs: emptySrcImgs,
                        clipped_right_px: clippedRightPx,
                        upscaled_imgs: upscaled.slice(0, 10),
                        svg_text_logos: svgTextLogos.slice(0, 5),
                        emoji_controls: [...new Set(emojiCtrls)].slice(0, 15),
                        media_selects: mediaSelects,
                        overflow_px: overflowPx,
                        visible_controls: visibleControls,
                        internal_links: [...new Set(links)].slice(0, 60),
                        total_anchors: totalAnchors,
                        hrefless_anchors: hreflessAnchors,
                        self_loop_anchors: selfLoopAnchors,
                        collapsed_media: collapsedMedia.slice(0, 10),
                        text_overlaps: [...new Set(textOverlaps)].slice(0, 10),
                      };
                    }"""
                )
                scan_text = metrics.get("scan_text", "")
                leaked_terms = _find_meta_copy_leaks(scan_text, source_corpus_lower)
                if leaked_terms:
                    meta_copy_leaks.append({"route": path, "matches": leaked_terms})
                cap_err_hits = sorted(
                    set(
                        re.findall(
                            r"(?:对不起[，,]?\s*加载超时|加载超时[，,]?\s*请刷新重试|网络错误[！!]?|请求超时[，,]?\s*请重试|加载失败[，,]?\s*请刷新重试)",
                            scan_text,
                        )
                    )
                )
                if cap_err_hits:
                    capture_error_leaks.append({"route": path, "matches": cap_err_hits})
                if int(metrics.get("empty_src_imgs") or 0) >= 3:
                    empty_src_img_routes.append({"route": path, "count": int(metrics["empty_src_imgs"])})
                if int(metrics.get("clipped_right_px") or 0) > 24:
                    hidden_overflow_clips.append({"route": path, "clipped_right_px": int(metrics["clipped_right_px"])})
                for lk_u in (metrics.get("internal_links") or [])[:25]:
                    all_discovered_links.append((path, lk_u))
                for u_img in metrics.get("upscaled_imgs") or []:
                    entry = {"route": path, **u_img}
                    upscaled_images.append(entry)
                    if u_img["rendered"][0] >= 400 and u_img["upscale_ratio"] > 3.0:
                        severe_upscaled_images.append(entry)
                for logo in metrics.get("svg_text_logos") or []:
                    synthetic_svg_text_logos.append({"route": path, **logo})
                if metrics.get("emoji_controls"):
                    emoji_icon_controls.append({"route": path, "samples": metrics["emoji_controls"]})
                if metrics.get("media_selects", 0) > 0:
                    native_selects_in_media.append({"route": path, "count": int(metrics["media_selects"])})
                if metrics.get("collapsed_media"):
                    collapsed_media_routes.append({"route": path, "samples": metrics["collapsed_media"]})
                if metrics.get("text_overlaps"):
                    text_overlap_routes.append({"route": path, "samples": metrics["text_overlaps"]})
                tot_a = int(metrics.get("total_anchors") or 0)
                hl_a = int(metrics.get("hrefless_anchors") or 0)
                sl_a = int(metrics.get("self_loop_anchors") or 0)
                hl_ratio = round(hl_a / max(1, tot_a), 3)
                sl_ratio = round(sl_a / max(1, tot_a), 3)
                if (hl_a >= 25 and hl_ratio >= 0.40) or (sl_a >= 30 and sl_ratio >= 0.45):
                    dead_link_storms.append(
                        {
                            "route": path,
                            "total_anchors": tot_a,
                            "hrefless_anchors": hl_a,
                            "hrefless_ratio": hl_ratio,
                            "self_loop_anchors": sl_a,
                            "self_loop_ratio": sl_ratio,
                        }
                    )
                return {
                    "route": path,
                    "status": resp.status if resp else 0,
                    "title": metrics["title"][:200],
                    "text_len": metrics["text_len"],
                    "broken_imgs": metrics["broken_imgs"],
                    "overflow_px": metrics["overflow_px"],
                    "visible_controls": metrics["visible_controls"],
                    "total_anchors": tot_a,
                    "hrefless_anchors": hl_a,
                    "self_loop_anchors": sl_a,
                    "collapsed_media_count": len(metrics.get("collapsed_media") or []),
                    "text_overlap_count": len(metrics.get("text_overlaps") or []),
                    "meta_copy_leaks": leaked_terms,
                    "internal_links": metrics["internal_links"],
                }

            home = audit_one("/")
            route_reports.append({k: v for k, v in home.items() if k != "internal_links"})

            visited = {"/", "/_reset", "/api/reset", "/reset", "/reset/", "/_health", "/favicon.ico", "/signout", "/logout"}
            static_flask_gets = [
                r.rule
                for r in sorted(app.url_map.iter_rules(), key=lambda x: x.rule)
                if "GET" in (r.methods or set())
                and "<" not in r.rule
                and not r.rule.startswith(("/static/", "/assets/", "/api/", "/_"))
                and not r.rule.endswith(("/export", "/delete", "/cancel", "/signout", "/logout"))
                and r.rule not in visited
            ]
            if target_routes:
                to_visit = [
                    r if r.startswith("/") else f"/{r}"
                    for r in dict.fromkeys(str(x).strip() for x in target_routes if str(x).strip())
                    if r not in visited
                ]
            elif all_routes or max_subroutes <= 0:
                merged_routes = list(dict.fromkeys(static_flask_gets + list(home["internal_links"])))
                to_visit = [r for r in merged_routes if r not in visited][:120]
            else:
                to_visit = _select_diverse_subroutes(home["internal_links"] + static_flask_gets, visited, max_subroutes)
            for sub in to_visit:
                sub_res = audit_one(sub)
                route_reports.append({k: v for k, v in sub_res.items() if k != "internal_links"})

            # Multi-viewport compact responsive check (P1-5)
            if extra_viewports:
                responsive_targets = [r["route"] for r in route_reports[:2] if r["status"] == 200]
                for ew, eh in extra_viewports:
                    page.set_viewport_size({"width": ew, "height": eh})
                    for rpath in responsive_targets:
                        current_route[0] = rpath
                        page.goto(base_url + rpath, wait_until="domcontentloaded", timeout=10_000)
                        page.wait_for_timeout(100)
                        ov = page.evaluate(
                            "() => Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth))"
                        )
                        responsive_checks.append(
                            {"route": rpath, "width": ew, "height": eh, "overflow_px": int(ov)}
                        )
                page.set_viewport_size({"width": width, "height": height})

            # Restore clean seed before running interactive CTA & stateful mutation probes
            if reset_route:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    app.test_client().open(reset_route, method=reset_method, follow_redirects=True)

            ok_routes = [r["route"] for r in route_reports if r["status"] == 200]
            # Dead CTA click-liveness probe (catches unbound 预订/立即购买/去支付/Checkout buttons)
            if probe_ctas:
                cta_probe = _probe_dead_ctas(
                    page, base_url, ok_routes, app, reset_route, reset_method, max_probes=3
                )

            # Engine Closure probe (filter/tab liveness + duplicate card href + mobile /m/* escape audit)
            engine_closure = _probe_engine_closure(
                page, base_url, ok_routes, app, reset_route, reset_method
            )

            # Anti-Fake-Sheet & Semantic Destination Audit Gate
            fake_panel_audit = (
                _probe_fake_panels_and_semantics(
                    page, base_url, ok_routes, app, reset_route, reset_method
                )
                if probe_ctas
                else {
                    "status": "disabled",
                    "probed_count": 0,
                    "shared_fake_panels": [],
                    "semantic_destination_mismatches": [],
                    "probed": [],
                }
            )

            # Stateful Mutation -> Reload Persistence -> USE -> Reset probe (P1-4)
            if probe_mutations:
                mutation_probe = _probe_stateful_mutation(
                    page, base_url, candidate_root, ok_routes, app, reset_route, reset_method
                )

            context.close()
            browser.close()

        # Final safety reset to guarantee clean seed state
        if reset_route:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                app.test_client().open(reset_route, method=reset_method, follow_redirects=True)

        # In-page internal <a href> HTTP 404/500 link integrity check (read-only GET via Flask test_client)
        seen_check_hrefs: set[str] = set()
        tc = app.test_client()
        for src_r, href_u in all_discovered_links:
            clean_h = str(href_u or "").split("#", 1)[0].strip()
            if not clean_h or not clean_h.startswith("/") or clean_h in seen_check_hrefs:
                continue
            if clean_h.startswith(("/_reset", "/api/", "/signout", "/logout")) or clean_h.endswith(("/delete", "/cancel", "/export")):
                continue
            seen_check_hrefs.add(clean_h)
            if len(seen_check_hrefs) > 400:
                break
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    resp_lk = tc.get(clean_h, follow_redirects=True)
                if resp_lk.status_code >= 400:
                    broken_internal_links.append({"from_route": src_r, "href": clean_h, "status": resp_lk.status_code})
            except Exception as exc:
                broken_internal_links.append({"from_route": src_r, "href": clean_h, "status": 500, "error": str(exc)[:100]})

        total_broken_imgs = sum(len(r["broken_imgs"]) for r in route_reports)
        max_overflow_px = max((r["overflow_px"] for r in route_reports), default=0)
        max_responsive_overflow_px = max((r["overflow_px"] for r in responsive_checks), default=0)

        failures: list[str] = []
        critical_failures: list[str] = []
        if home["status"] != 200 or home["text_len"] == 0:
            msg = f"homepage_failed: HTTP {home['status']}, text_len={home['text_len']}"
            failures.append(msg)
            critical_failures.append(msg)
        if external_blocked:
            msg = f"external_requests_blocked: {len(external_blocked)}"
            failures.append(msg)
            critical_failures.append(msg)
        if page_errors:
            msg = f"js_page_errors: {len(page_errors)}"
            failures.append(msg)
            critical_failures.append(msg)
        if console_errors:
            failures.append(f"console_errors: {len(console_errors)}")
        if total_broken_imgs > 0:
            msg = f"broken_imgs: {total_broken_imgs}"
            failures.append(msg)
            critical_failures.append(msg)
        if max_overflow_px > overflow_tolerance_px:
            failures.append(f"horizontal_overflow_px: {max_overflow_px} > {overflow_tolerance_px}")
        if max_responsive_overflow_px > overflow_tolerance_px:
            failures.append(
                f"responsive_overflow_px: {max_responsive_overflow_px} > {overflow_tolerance_px}"
            )
        if mutation_probe.get("status") == "failed":
            msg = (
                f"mutation_probe_failed: fake={len(mutation_probe.get('fake_mutations', []))}, "
                f"wipes={len(mutation_probe.get('unexpected_table_wipes', []))}, "
                f"post_reset_identical={mutation_probe.get('post_reset_byte_identical')}"
            )
            failures.append(msg)
            critical_failures.append(msg)
        if meta_copy_leaks:
            failures.append(f"meta_copy_leaks: {len(meta_copy_leaks)} route(s)")
        if severe_upscaled_images:
            failures.append(f"severe_upscaled_images: {len(severe_upscaled_images)} hero/player image(s)")
        if cta_probe.get("dead_ctas"):
            msg = f"dead_ctas: {len(cta_probe['dead_ctas'])} unbound conversion CTA(s)"
            failures.append(msg)
            critical_failures.append(msg)
        if collapsed_media_routes:
            failures.append(f"collapsed_media: {len(collapsed_media_routes)} route(s)")
        if dead_link_storms:
            failures.append(f"dead_link_storms: {len(dead_link_storms)} route(s)")
        if text_overlap_routes:
            failures.append(f"text_overlaps: {len(text_overlap_routes)} route(s)")
        if engine_closure.get("dead_engine_controls"):
            failures.append(f"dead_engine_controls: {len(engine_closure['dead_engine_controls'])} zombie filter/tab control(s)")
        if engine_closure.get("duplicate_card_hrefs"):
            failures.append(f"duplicate_card_hrefs: {len(engine_closure['duplicate_card_hrefs'])} collapsed card group(s)")
        if engine_closure.get("mobile_route_escapes"):
            failures.append(f"mobile_route_escapes: {len(engine_closure['mobile_route_escapes'])} mobile route(s) leaking to PC")
        if engine_closure.get("desktop_route_escapes"):
            failures.append(f"desktop_route_escapes: {len(engine_closure['desktop_route_escapes'])} desktop route(s) escaping /desktop shell")
        if engine_closure.get("multi_viewport_defects"):
            failures.append(f"multi_viewport_defects: {len(engine_closure['multi_viewport_defects'])} narrow-viewport/overlay layout failure(s)")
        if fake_panel_audit.get("shared_fake_panels"):
            failures.append(
                f"shared_fake_panels: {len(fake_panel_audit['shared_fake_panels'])} collapsed fake sheet/fallback group(s)"
            )
        if fake_panel_audit.get("semantic_destination_mismatches"):
            failures.append(
                f"semantic_destination_mismatches: {len(fake_panel_audit['semantic_destination_mismatches'])} semantic mismatch(es)"
            )
        if capture_error_leaks:
            failures.append(f"capture_error_leaks: {len(capture_error_leaks)} route(s) with leftover timeout/network-error copy")
        if empty_src_img_routes:
            failures.append(f"empty_src_imgs: {len(empty_src_img_routes)} route(s) with >=3 empty-src <img> tags")
        if hidden_overflow_clips:
            failures.append(f"hidden_overflow_clips: {len(hidden_overflow_clips)} route(s) masking clipped right-edge elements")
        if broken_internal_links:
            failures.append(f"broken_internal_links: {len(broken_internal_links)} internal link(s) returning HTTP >=400")

        visual_hygiene = {
            "status": (
                "failed"
                if severe_upscaled_images
                else ("warning" if (upscaled_images or synthetic_svg_text_logos or emoji_icon_controls or native_selects_in_media) else "passed")
            ),
            "upscaled_images": upscaled_images[:15],
            "severe_upscaled_images": severe_upscaled_images[:10],
            "synthetic_svg_text_logos": synthetic_svg_text_logos[:10],
            "emoji_icon_controls": emoji_icon_controls[:10],
            "native_selects_in_media": native_selects_in_media[:10],
        }
        interaction_and_layout_audit = {
            "status": (
                "failed"
                if (
                    cta_probe.get("dead_ctas")
                    or collapsed_media_routes
                    or dead_link_storms
                    or text_overlap_routes
                    or capture_error_leaks
                    or empty_src_img_routes
                    or hidden_overflow_clips
                    or broken_internal_links
                    or engine_closure.get("status") == "failed"
                    or fake_panel_audit.get("status") == "failed"
                )
                else ("warning" if stale_cache_headers else "passed")
            ),
            "cta_probe": cta_probe,
            "dead_ctas": cta_probe.get("dead_ctas") or [],
            "engine_closure": engine_closure,
            "fake_panel_audit": fake_panel_audit,
            "capture_error_leaks": capture_error_leaks[:10],
            "empty_src_img_routes": empty_src_img_routes[:10],
            "hidden_overflow_clips": hidden_overflow_clips[:10],
            "broken_internal_links": broken_internal_links[:20],
            "collapsed_media": collapsed_media_routes[:10],
            "dead_link_storms": dead_link_storms[:10],
            "text_overlaps": text_overlap_routes[:10],
            "stale_cache_headers": stale_cache_headers[:10],
        }

        registered_static_total = len(static_flask_gets) + 1
        checked_static = len({r["route"].split("?", 1)[0] for r in route_reports if r["route"].split("?", 1)[0] in set(static_flask_gets) | {"/"}})
        report: dict[str, Any] = {
            "schema_version": 2,
            "status": "failed" if failures else "passed",
            "viewport": {"width": width, "height": height},
            "overflow_tolerance_px": overflow_tolerance_px,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "routes_checked": len(route_reports),
            "total_registered_get_routes": registered_static_total,
            "route_coverage_pct": round(checked_static * 100.0 / max(1, registered_static_total), 1),
            "all_routes_mode": bool(all_routes or max_subroutes <= 0),
            "routes": route_reports,
            "responsive_checks": responsive_checks,
            "console_errors": console_errors[:30],
            "page_errors": page_errors[:30],
            "external_requests_blocked": external_blocked[:30],
            "local_http_errors": local_http_errors[:30],
            "total_broken_imgs": total_broken_imgs,
            "max_overflow_px": max_overflow_px,
            "max_responsive_overflow_px": max_responsive_overflow_px,
            "meta_copy_leaks": meta_copy_leaks[:20],
            "visual_hygiene": visual_hygiene,
            "interaction_and_layout_audit": interaction_and_layout_audit,
            "mutation_probe": mutation_probe,
            "failures": failures,
            "critical_failures": critical_failures,
        }
        report["repair_candidates"] = _build_repair_candidates(report)
        return report
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=2)
        os.chdir(previous)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run fast deterministic Chromium preflight audit")
    parser.add_argument("candidate_root", type=Path)
    parser.add_argument("output_json", type=Path)
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=1000)
    parser.add_argument("--extra-viewports", type=str, default="1280x800")
    parser.add_argument("--no-extra-viewports", action="store_true")
    parser.add_argument("--max-subroutes", type=int, default=5, help="Max subroutes to check (0 = all registered routes)")
    parser.add_argument("--all-routes", action="store_true", help="Audit all registered static GET routes + discovered homepage links")
    parser.add_argument("--routes", type=str, default="", help="Optional comma-separated explicit route list for targeted shard audit")
    parser.add_argument("--no-mutation-probe", action="store_true")
    parser.add_argument("--no-cta-probe", action="store_true")
    parser.add_argument("--evidence-dir", type=Path, default=None)
    args = parser.parse_args()

    root = args.candidate_root.resolve()
    out = args.output_json.resolve()
    if out.is_relative_to(root):
        raise ValueError("Preflight browser output must be outside the candidate")
    extra_vps = [] if args.no_extra_viewports else _parse_extra_viewports(args.extra_viewports)
    explicit_routes = [r.strip() for r in (args.routes or "").split(",") if r.strip()]
    try:
        report = run_browser_preflight(
            root,
            width=args.width,
            height=args.height,
            extra_viewports=extra_vps,
            max_subroutes=args.max_subroutes,
            all_routes=bool(args.all_routes),
            target_routes=explicit_routes or None,
            probe_mutations=not args.no_mutation_probe,
            probe_ctas=not args.no_cta_probe,
            evidence_dir=args.evidence_dir.resolve() if args.evidence_dir else None,
        )
    except Exception as exc:
        report = {"schema_version": 2, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if report.get("status") == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
