"""Shared capture-quality classification for Web-Anything's general pipeline.

Used consistently across:
- Web exploration & recapture (`web_graph_explorer.py`, `web_prescan.py`)
- Deterministic visual diff & fidelity ledger (`preflight_visual_diff.py`, `fidelity_ledger.py`)
- Live side-by-side comparison workbench (`live_diff_workbench.py`)

Distinguishes two recurring real-world web-capture conditions without ever
bypassing anti-bot or access controls:
1. `qr_only_boundary` / `upgraded_from_qr`: Real PC page only renders a
   "scan QR code to open mobile App" boundary, while the local replica builds
   a real interactive transactional page (exclude from PC SSIM penalty).
2. `headless_degraded`: Real site returns an empty or degraded shell under
   headless Chromium (exclude from SSIM penalty and route to user-visible
   headed recapture / visible-browser snapshot).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse


# Site-agnostic multilingual regex matching PC-to-App QR boundary copy
GENERIC_QR_BOUNDARY_RE = re.compile(
    r"(扫码体验|扫一扫|APP\s*扫码|扫码下载|扫码购票|扫码预订|微信扫一扫|"
    r"用.{0,12}APP.{0,8}扫|让旅行更幸福.*扫码|请使用手机.{0,8}扫码|下载\s*APP\s*体验|"
    r"scan\s+(?:the\s+)?qr|open\s+in\s+(?:the\s+)?app|"
    r"download\s+(?:our|the)\s+app\s+to\s+(?:book|continue|view)|"
    r"continue\s+in\s+(?:the\s+)?app|mobile\s+app\s+only)",
    re.I,
)

# Site-agnostic multilingual regex matching anti-bot / CAPTCHA / WAF / rate-limit risk-control challenges
GENERIC_RISK_CONTROL_RE = re.compile(
    r"(人机验证|安全验证|滑块验证|滑动验证|拖动滑块|完成拼图|点选验证|行为验证|极验|geetest|"
    r"访问过于频繁|请求被拦截|异常访问|风控拦截|请完成安全验证|验证您是真人|环境存在风险|"
    r"verify\s+you\s+are\s+(?:a\s+)?human|are\s+you\s+(?:a\s+)?robot|human\s+verification|"
    r"captcha|cloudflare\s+turnstile|attention\s+required!\s*\|\s*cloudflare|"
    r"just\s+a\s+moment\.{3}|checking\s+your\s+browser|unusual\s+traffic\s+from|"
    r"access\s+denied.*(?:security|blocked|firewall)|precondition\s+failed|too\s+many\s+requests)",
    re.I,
)

GENERIC_RISK_URL_RE = re.compile(
    r"(?:/captcha|/sec[_-]?verify|/risk[_-]?verify|/challenge|/waf|/antispider|geetest|turnstile|baxia|punish)",
    re.I,
)

# Site-agnostic regex matching transient SPA / iframe loading placeholders (e.g. HF Spaces
# "Fetching metadata... Refreshing", Overleaf initial compiling spinner, Drive empty spinner).
# Only triggers on sparse shells (len(text) < 500) so normal articles mentioning "loading" never trip.
GENERIC_TRANSIENT_LOADING_RE = re.compile(
    r"(fetching\s+metadata|building\s+(?:this\s+)?space|preparing\s+space|"
    r"starting\s+(?:up|container)|sleeping\s+space|waking\s+up|"
    r"loading\s+(?:workspace|editor|project|preview|app|data)\.{0,3}|"
    r"compiling\.{3}|refreshing\.{0,3}\s*$|正在加载|加载中\.{0,3})",
    re.I,
)

# Optional site-specific known PC QR-only boundary hints (extensible registry)
SITE_QR_BOUNDARY_HINTS: dict[str, dict[str, tuple[Any, ...]]] = {
    "ctrip": {
        "hosts": ("piao.ctrip.com", "bus.ctrip.com", "ship.ctrip.com", "g.ctrip.com"),
        "prefixes": (
            ("car.ctrip.com", "/zuche/landing"),
            ("huodong.ctrip.com", "/things-to-do/list"),
            ("huodong.ctrip.com", "/things-to-do/web-home"),
        ),
    },
}

EXCLUDED_FROM_VISUAL_MEAN_STATUSES = frozenset(
    {"upgraded_from_qr", "headless_degraded", "transient_loading", "risk_blocked", "b2b_out_of_scope", "auth_required", "missing_route", "pending"}
)

_FOOTER_BOILERPLATE_ACTION_RE = re.compile(
    r"^(copyright©?|©|icp\b|沪icp|京icp|粤icp|all\s+rights\s+reserved|"
    r"[a-z0-9-]+(?:\.[a-z0-9-]+)+)$",
    re.I,
)


def is_known_qr_boundary_url(url: str, *, site_id: str | None = None) -> bool:
    """Return True if *url* matches a registered known PC QR-only boundary route."""
    if not url:
        return False
    p = urlparse(url)
    host = (p.hostname or "").lower()
    path = (p.path or "/").lower()
    if not host:
        return False

    hints_to_check = (
        [SITE_QR_BOUNDARY_HINTS[site_id]]
        if site_id and site_id in SITE_QR_BOUNDARY_HINTS
        else list(SITE_QR_BOUNDARY_HINTS.values())
    )
    for hints in hints_to_check:
        if host in (hints.get("hosts") or ()):
            return True
        for h_pre, p_pre in hints.get("prefixes") or ():
            if host == h_pre and path.startswith(p_pre):
                return True
    return False


def _extract_snapshot_text(snap: dict[str, Any]) -> str:
    for key in ("visible_text", "body_text", "text"):
        val = snap.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def classify_source_snapshot_quality(
    snap: dict[str, Any],
    *,
    url: str = "",
    site_id: str | None = None,
    captured_headed: bool = False,
) -> dict[str, Any]:
    """Classify a single source-site capture snapshot or DOM telemetry dict.

    Returns a dict with:
      - `quality`: `"ok" | "auth_wall" | "risk_blocked" | "qr_only_boundary" | "headless_degraded"`
      - `is_qr_boundary`: bool
      - `is_headless_degraded`: bool
      - `is_risk_blocked`: bool
      - `is_auth_wall`: bool
      - `reason`: human-readable explanation
    """
    src_url = url or str(snap.get("source_url") or snap.get("final_url") or snap.get("url") or "")
    headed = bool(captured_headed or snap.get("captured_headed") or snap.get("source_mode") == "visible_browser_snap")

    if snap.get("auth_redirect_detected") or snap.get("auth_blocked"):
        return {
            "quality": "auth_wall",
            "is_qr_boundary": False,
            "is_headless_degraded": False,
            "is_risk_blocked": False,
            "is_auth_wall": True,
            "reason": "Source page redirected to an authentication wall.",
        }

    text = _extract_snapshot_text(snap)
    title = str(snap.get("title") or "").strip()
    raw_status = snap.get("http_status")
    if raw_status is None:
        raw_status = snap.get("status")
    try:
        http_status = int(raw_status) if raw_status is not None else 0
    except (TypeError, ValueError):
        http_status = 0
    counts = snap.get("counts") if isinstance(snap.get("counts"), dict) else None
    has_qr_copy = bool(GENERIC_QR_BOUNDARY_RE.search(text)) or bool(GENERIC_QR_BOUNDARY_RE.search(title))
    known_qr = is_known_qr_boundary_url(src_url, site_id=site_id)

    # 0) Explicit anti-bot / CAPTCHA / WAF / rate-limit risk-control page detection.
    # NEVER classify a challenge/412/CAPTCHA page as "ok" and NEVER let the builder fabricate over it.
    risk_match = GENERIC_RISK_CONTROL_RE.search(title) or (
        GENERIC_RISK_CONTROL_RE.search(text) if len(text) < 2400 else None
    )
    risk_url = bool(GENERIC_RISK_URL_RE.search(src_url))
    if (
        snap.get("capture_quality") == "risk_blocked"
        or snap.get("risk_blocked")
        or http_status in (412, 429)
        or (http_status == 403 and len(text) < 800)
        or risk_url
        or (risk_match is not None and not known_qr)
    ):
        matched_hint = risk_match.group(0) if risk_match else (f"HTTP {http_status}" if http_status in (403, 412, 429) else "challenge_url")
        return {
            "quality": "risk_blocked",
            "is_qr_boundary": False,
            "is_headless_degraded": False,
            "is_risk_blocked": True,
            "is_auth_wall": False,
            "reason": f"Source page hit anti-bot/risk-control challenge ({matched_hint}); stop and recapture via user-visible browser without bypassing controls, and DO NOT fabricate a fake page.",
        }

    # 1) Explicit or content/structural PC QR-only App boundary detection
    if snap.get("capture_quality") == "qr_only_boundary" or snap.get("page_archetype") == "qr_only_boundary":
        return {
            "quality": "qr_only_boundary",
            "is_qr_boundary": True,
            "is_headless_degraded": False,
            "is_risk_blocked": False,
            "is_auth_wall": False,
            "reason": "Source PC page is a QR-code App redirect boundary.",
        }

    if counts is not None:
        headings = int(counts.get("headings") or 0)
        forms = int(counts.get("forms") or 0)
        imgs = int(counts.get("visible_imgs") or 0)
        links = int(counts.get("visible_links") or 0)
        buttons = int(counts.get("buttons") or 0)

        if (known_qr and (has_qr_copy or len(text) < 900 or headings <= 4 or imgs <= 4)) or (
            has_qr_copy and headings <= 4 and forms == 0 and len(text) < 1200
        ):
            return {
                "quality": "qr_only_boundary",
                "is_qr_boundary": True,
                "is_headless_degraded": False,
                "is_risk_blocked": False,
                "is_auth_wall": False,
                "reason": "Source PC page is a QR-code redirect boundary to mobile App.",
            }

        if not headed and (len(text) < 80 or (links < 3 and buttons < 3 and headings < 2)):
            return {
                "quality": "headless_degraded",
                "is_qr_boundary": False,
                "is_headless_degraded": True,
                "is_transient_loading": False,
                "is_risk_blocked": False,
                "is_auth_wall": False,
                "reason": "Headless browser received an empty or degraded shell; recapture with a visible headed browser.",
            }
        if len(text) < 500 and GENERIC_TRANSIENT_LOADING_RE.search(text) and headings <= 2 and forms == 0:
            return {
                "quality": "transient_loading",
                "is_qr_boundary": False,
                "is_headless_degraded": True,
                "is_transient_loading": True,
                "is_risk_blocked": False,
                "is_auth_wall": False,
                "reason": "Source snapshot was captured mid-loading (spinner/fetching metadata placeholder); exclude from SSIM penalty and retry settle recapture.",
            }
    else:
        has_action_info = ("action_count" in snap) or ("visible_action_count" in snap) or ("actions" in snap)
        action_count = (
            int(snap["visible_action_count"])
            if isinstance(snap.get("visible_action_count"), int)
            else int(snap["action_count"])
            if isinstance(snap.get("action_count"), int)
            else len(snap.get("actions") or [])
        )
        if (known_qr and (has_qr_copy or len(text) < 900 or action_count <= 25)) or (
            has_qr_copy and len(text) < 1200 and action_count <= 25
        ):
            return {
                "quality": "qr_only_boundary",
                "is_qr_boundary": True,
                "is_headless_degraded": False,
                "is_risk_blocked": False,
                "is_auth_wall": False,
                "reason": "Source PC page is a QR-code redirect boundary to mobile App.",
            }

        if snap.get("capture_quality") == "headless_degraded" or snap.get("headless_degraded"):
            if not headed:
                return {
                    "quality": "headless_degraded",
                    "is_qr_boundary": False,
                    "is_headless_degraded": True,
                    "is_risk_blocked": False,
                    "is_auth_wall": False,
                    "reason": "Source capture was flagged as headless-degraded; recapture with a visible headed browser.",
                }

        if snap.get("capture_quality") == "transient_loading" or (
            len(text) < 500
            and GENERIC_TRANSIENT_LOADING_RE.search(text)
            and action_count <= 25
        ):
            return {
                "quality": "transient_loading",
                "is_qr_boundary": False,
                "is_headless_degraded": True,
                "is_transient_loading": True,
                "is_risk_blocked": False,
                "is_auth_wall": False,
                "reason": "Source snapshot was captured mid-loading (spinner/fetching metadata placeholder); exclude from SSIM penalty and retry settle recapture.",
            }

        if not headed and has_action_info and len(text) < 12:
            raw_actions = snap.get("actions") if isinstance(snap.get("actions"), list) else []
            substantive_count = (
                sum(
                    1
                    for a in raw_actions
                    if isinstance(a, dict)
                    and not _FOOTER_BOILERPLATE_ACTION_RE.match(
                        str(a.get("label") or a.get("text") or "").strip()
                    )
                )
                if raw_actions
                else action_count
            )
            if action_count == 0 or (raw_actions and substantive_count == 0):
                return {
                    "quality": "headless_degraded",
                    "is_qr_boundary": False,
                    "is_headless_degraded": True,
                    "is_risk_blocked": False,
                    "is_auth_wall": False,
                    "reason": f"Headless source snapshot has near-zero substantive content (text_len={len(text)}, actions={action_count}, substantive={substantive_count}).",
                }

    return {
        "quality": "ok",
        "is_qr_boundary": False,
        "is_headless_degraded": False,
        "is_transient_loading": False,
        "is_risk_blocked": False,
        "is_auth_wall": False,
        "reason": "",
    }


def is_local_rich_interactive(local_t: dict[str, Any] | None) -> bool:
    """Return True if local replica telemetry/DOM shows a rich interactive transactional page."""
    if not isinstance(local_t, dict) or not local_t:
        return False
    lc = local_t.get("counts") if isinstance(local_t.get("counts"), dict) else None
    if lc is not None:
        local_interactive = (
            int(lc.get("buttons") or 0)
            + int(lc.get("inputs") or 0)
            + int(lc.get("filters") or 0)
            + int(lc.get("forms") or 0)
            + int(lc.get("tabs") or 0)
        )
        return (
            local_interactive >= 6
            or (int(local_t.get("scroll_height") or 0) >= 1000 and int(lc.get("headings") or 0) >= 3)
            or (int(lc.get("visible_links") or 0) >= 12 and int(lc.get("headings") or 0) >= 3)
        )
    # Fallback for preflight_visual_diff's lighter cand_dom schema
    vis_ctrl = int(local_t.get("visible_controls") or 0)
    cand_text_len = len(str(local_t.get("text") or "").strip())
    return vis_ctrl >= 6 or (vis_ctrl >= 3 and cand_text_len >= 120)


def evaluate_pair_capture_quality(
    real_url: str,
    real_t: dict[str, Any],
    local_t: dict[str, Any],
    *,
    site_id: str | None = None,
    allow_headless_degraded: bool = True,
) -> tuple[bool, bool, str]:
    """Evaluate a (source, local) pair -> `(is_qr_upgraded, is_headless_degraded, note)`."""
    src_q = classify_source_snapshot_quality(
        real_t,
        url=real_url,
        site_id=site_id,
        captured_headed=not allow_headless_degraded,
    )
    if src_q["is_qr_boundary"] and is_local_rich_interactive(local_t):
        return (
            True,
            False,
            "真站 PC 端仅提供扫码跳转 App 的边界页，本地已升级为完整可订交易页（不计入 PC SSIM 惩罚，视觉基准请参考手机端 App）",
        )
    if allow_headless_degraded and src_q["is_headless_degraded"]:
        return (
            False,
            True,
            "真站在无头浏览器下返回空壳/受限页，已从均值惩罚中剔除；请使用可见浏览器补拍（`web_prescan.py recapture --headed` 或工作台「📸 打开可见窗」）",
        )
    return False, False, ""
