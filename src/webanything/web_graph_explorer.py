"""0-LLM Deterministic Web Breadth Pre-Scanner, Risk-Gate Classifier, and DSW AppGraph v2 Exporter.

Brings the highest-leverage deterministic engineering patterns from Digital-Society-World's
Stage 1 Explorer into WebAnything's Full mode without breaking the Coupled Explorer+Builder
architecture or fast JIT mode:

1. Step 0 Web Static Prior (entry-page nav route families, sibling subdomains, search forms,
   CSS palette hints, and inline SVG inventory).
2. Content-free DOM structure hashing (G2) + repeating-card folding + bounded sibling-family
   throttling (`max_family_deep`) so large commercial sites never explode into duplicate pages.
3. `sandbox_bold` Web risk-gate classification (`risk_gates.json`) — allows safe exploration
   of cart/VIP/profile/editor views while intercepting irreversible upstream mutations.
4. Resumable `checkpoint.json` + human `login-bridge` workflow (`--resume` automatically
   re-probes previously auth-gated routes after login).
5. 4-class Web coverage audit (`coverage_report.json`) + DSW Inspector Dashboard-compatible
   `graph.json` (schema_version 2.0.0) so WebAnything captures can be inspected natively in
   the DSW 6-Skill Workbench.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .browser_worker import (
    BrowserWorker,
    BrowserWorkerError,
    canonical_local_route,
    is_auth_redirect,
    subdomain_info,
    _same_site,
)
from .capture_quality import classify_source_snapshot_quality
from .route_scope import classify_route_scope

# Parameterized path segment detectors for content-free route-family normalization
_BVID_RE = re.compile(r"^BV[0-9A-Za-z]{6,}$")
_AVID_RE = re.compile(r"^(?:av|ep|ss|cv|au|md)\d+$", re.IGNORECASE)
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_HEX_SLUG_RE = re.compile(r"^[0-9a-f]{12,}$", re.IGNORECASE)
_NUMERIC_RE = re.compile(r"^\d+$")
_PREFIXED_ID_RE = re.compile(r"^[A-Za-z]{1,4}\d{4,}$")
_MIXED_ID_RE = re.compile(r"^(?=.*[0-9])(?=.*[A-Za-z])[A-Za-z0-9_-]{12,}$")

# `sandbox_bold` Web risk-gate rules: ONLY intercept final irreversible upstream mutations.
_RISK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "payment",
        re.compile(
            r"(立即支付|确认支付|去付款|提交订单|确认下单|立即开通并支付|确认充值|立即充值|立即购买并支付"
            r"|(?:\+\s*)?充值(?:\s*[¥￥$]\s*\d+)?|pay\s*now|confirm\s*payment|place\s*order"
            r"|complete\s*purchase|submit\s*order|top\s*up|recharge)",
            re.IGNORECASE,
        ),
    ),
    (
        "logout_or_delete",
        re.compile(
            r"(退出登录|注销账号|永久注销|删除账号|确认删除|清空全部|sign\s*out|log\s*out"
            r"|delete\s*account|deactivate\s*account|confirm\s*delete)",
            re.IGNORECASE,
        ),
    ),
    (
        "public_submit",
        re.compile(
            r"(发布动态|发表评论|发送弹幕|提交投稿|确认发布|立即发布|发送私信|提交评价"
            r"|post\s*comment|publish\s*post|submit\s*post|send\s*message|submit\s*review)",
            re.IGNORECASE,
        ),
    ),
    (
        "account_security",
        re.compile(
            r"(修改密码|重置密码|解绑手机|更换手机号|绑定银行卡|实名认证提交"
            r"|change\s*password|unlink\s*phone|bind\s*card)",
            re.IGNORECASE,
        ),
    ),
)

_FAQ_OR_DOC_TEXT_RE = re.compile(
    r"([？?]|如何|怎么|注意|哪些问题|常见问题|说明|规则|指南|教程|帮助|faq|how\s+to)",
    re.IGNORECASE,
)
_FILTER_RESET_RE = re.compile(r"(筛选|过滤|条件|filter|criteria)", re.IGNORECASE)

# Safe entry/browsing labels that must NEVER be false-flagged under `sandbox_bold`
_SAFE_ENTRY_ALLOW_RE = re.compile(
    r"(购物车|我的订单|大会员|会员中心|钱包|创作中心|消息|动态|收藏|历史|登录|注册|搜索|设置|评论"
    r"|cart|orders|vip|wallet|creator|messages|favorites|history|login|sign\s*in|search|settings|comments)",
    re.IGNORECASE,
)

_SKIP_LINK_SCHEMES = ("javascript:", "mailto:", "tel:", "data:", "blob:", "#")
_STATIC_FILE_EXT_RE = re.compile(
    r"\.(?:png|jpe?g|gif|webp|svg|ico|pdf|zip|tar|gz|apk|dmg|exe|mp4|mp3|m3u8|css|js|woff2?)(?:$|\?)",
    re.IGNORECASE,
)
_LOW_VALUE_SEO_URL_RE = re.compile(
    r"(?:/sitemap(?:\.|/|$|-)|-sitemap\.html?$|(?:^|[/_-])(?:friend[_-]?links?|ctrip_link|hot-city-[a-z-]+-sitemap"
    r"|emailunsubscribe[a-z0-9_-]*|unsubscribe|privacy[-_]?policy|legal[-_]?notice|copyright|icp|beian|license|terms[-_]?of[-_]?service"
    r"|user[-_]?agreement|business[-_]?license)(?:[./?_-]|$))",
    re.IGNORECASE,
)
_LOW_VALUE_SEO_LABEL_RE = re.compile(
    r"^(?:网站地图|友情链接|隐私政策|用户协议|服务协议|法律声明|营业执照|退订邮件|版权声明|sitemap|privacy\s+policy|terms\s+of\s+service)$",
    re.IGNORECASE,
)


def is_low_value_seo_url(url_or_route: str, label: str = "") -> bool:
    """Detect low-value SEO sitemaps, friend-link directories, and legal/unsubscribe footer URLs."""
    text = str(url_or_route or "").strip()
    if text and _LOW_VALUE_SEO_URL_RE.search(text):
        return True
    lbl = str(label or "").strip()
    if lbl and _LOW_VALUE_SEO_LABEL_RE.fullmatch(lbl):
        return True
    return False
_QR_BOUNDARY_RE = re.compile(
    r"(扫码预订|扫码下载|用.{0,8}扫一扫|客户端下载|小程序扫码|下载.{0,8}app|scan\s+qr|download\s+the\s+app)",
    re.IGNORECASE,
)
_TRANSACTIONAL_HINT_RE = re.compile(
    r"(预订|购票|立即购买|下单|去支付|订单|购物车|结账|酒店|机票|火车票|旅游|度假|礼品卡|"
    r"book|checkout|cart|order|hotel|flight|train|vacation|ticket|buy)",
    re.IGNORECASE,
)


def classify_page_archetype(
    snapshot: dict[str, Any],
    *,
    auth_wall: bool = False,
) -> tuple[str, str]:
    """Classify a captured page into a source-grounded archetype and recommended 3-tier depth.

    Returns ``(page_archetype, recommended_depth_tier)`` where:
      - ``page_archetype`` in ``{"auth_wall", "qr_only_boundary", "interactive_app", "editorial"}``
      - ``recommended_depth_tier`` in ``{"boundary_shell", "interactive_read", "stateful_closed_loop"}``
    """
    if auth_wall or bool(snapshot.get("auth_redirect_detected")):
        return "auth_wall", "boundary_shell"

    actions = snapshot.get("actions") or []
    visible_text = str(snapshot.get("visible_text") or snapshot.get("text") or "")
    title = str(snapshot.get("title") or "")
    combined_text = f"{title}\n{visible_text[:4000]}"

    form_controls = 0
    content_buttons = 0
    risk_hits = 0
    for act in actions:
        tag = str(act.get("tag") or "").lower()
        role = str(act.get("role") or "").lower()
        bbox = act.get("bbox")
        region = _infer_web_region(bbox)
        if tag in ("input", "select", "textarea") and region == "content":
            form_controls += 1
        elif (tag == "button" or role == "button") and region == "content":
            content_buttons += 1
        if classify_web_risk_control(act):
            risk_hits += 1

    # Desktop QR-only mobile redirect boundary (e.g. Ctrip huodong/car/bus/ship)
    if _QR_BOUNDARY_RE.search(combined_text) and form_controls == 0 and content_buttons <= 2 and risk_hits == 0:
        return "qr_only_boundary", "boundary_shell"

    if risk_hits > 0 or (form_controls >= 2 and _TRANSACTIONAL_HINT_RE.search(combined_text)):
        return "interactive_app", "stateful_closed_loop"

    if form_controls >= 1 or content_buttons >= 3:
        tier = "stateful_closed_loop" if _TRANSACTIONAL_HINT_RE.search(title) else "interactive_read"
        return "interactive_app", tier

    return "editorial", "interactive_read"


def detect_seo_directory_noise(actions: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Detect bloated SEO footer/directory link dumps (massive href-less or unrouted <a> walls)."""
    total_anchors = 0
    hrefless_anchors = 0
    for act in actions or []:
        if str(act.get("tag") or "").lower() != "a":
            continue
        total_anchors += 1
        href = str(act.get("href") or "").strip()
        if not href:
            hrefless_anchors += 1
    ratio = round(hrefless_anchors / max(1, total_anchors), 3)
    detected = (hrefless_anchors >= 50 and ratio >= 0.35) or total_anchors >= 400
    return {
        "total_anchors": total_anchors,
        "hrefless_anchors": hrefless_anchors,
        "hrefless_ratio": ratio,
        "seo_noise_detected": detected,
        "recommended_pruning": (
            "Prune/collapse dead SEO directory links or map them deterministically to local routes"
            if detected
            else ""
        ),
    }


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _safe_route_id(local_route: str, existing: set[str]) -> str:
    """Create a filesystem-safe, `BrowserWorker`-compatible route_id."""
    path_only = (local_route or "/").split("?", 1)[0].strip("/")
    if not path_only:
        base = "home"
    else:
        slug = re.sub(r"[^A-Za-z0-9]+", "_", path_only).strip("_").lower()
        base = (slug or "page")[:42]
    if not re.match(r"^[A-Za-z0-9]", base):
        base = f"p_{base}"
    cand = base
    seq = 2
    while cand in existing:
        suffix = f"_{seq}"
        cand = f"{base[: max(1, 56 - len(suffix))]}{suffix}"
        seq += 1
    return cand


def normalize_route_family(local_route: str) -> str:
    """Collapse parameterized IDs and query values into a canonical route-family pattern.

    Examples:
      /video/BV1xx411c7mD          -> /video/{bvid}
      /space/532741557/video       -> /space/{id}/video
      /search?keyword=李白&page=2   -> /search?keyword={q}&page={q}
      /v/popular/rank/all          -> /v/popular/rank/all
    """
    raw = str(local_route or "/").strip() or "/"
    parsed = urllib.parse.urlsplit(raw)
    path = parsed.path or "/"
    segments = [seg for seg in path.split("/") if seg]
    norm_segs: list[str] = []
    for seg in segments:
        if _BVID_RE.match(seg):
            norm_segs.append("{bvid}")
        elif _AVID_RE.match(seg):
            norm_segs.append("{media_id}")
        elif _UUID_RE.match(seg):
            norm_segs.append("{uuid}")
        elif _NUMERIC_RE.match(seg) or _PREFIXED_ID_RE.match(seg):
            norm_segs.append("{id}")
        elif _HEX_SLUG_RE.match(seg) or _MIXED_ID_RE.match(seg):
            norm_segs.append("{slug}")
        else:
            norm_segs.append(seg.lower())
    norm_path = "/" + "/".join(norm_segs) if norm_segs else "/"
    if parsed.query:
        keys = sorted({k for k, _ in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True) if k})
        if keys:
            query_sig = "&".join(f"{k}={{q}}" for k in keys[:4])
            return f"{norm_path}?{query_sig}"
    return norm_path


def _infer_web_region(bbox: dict[str, Any] | None, *, viewport_w: int = 1440, viewport_h: int = 1000) -> str:
    if not isinstance(bbox, dict):
        return "content"
    x = float(bbox.get("x") or 0.0)
    y = float(bbox.get("y") or 0.0)
    w = float(bbox.get("width") or 0.0)
    h = float(bbox.get("height") or 0.0)
    if viewport_h > 0 and (y + h) <= viewport_h * 0.14:
        return "top_bar"
    if viewport_h > 0 and y >= viewport_h * 0.88:
        return "bottom_tab"
    if viewport_w > 0 and viewport_h > 0 and x >= viewport_w * 0.84 and y >= viewport_h * 0.72 and w <= viewport_w * 0.14:
        return "fab"
    return "content"


def _norm_bounds_from_bbox(
    bbox: dict[str, Any] | None,
    *,
    viewport_w: int = 1440,
    viewport_h: int = 1000,
) -> tuple[list[int], list[float]]:
    if not isinstance(bbox, dict):
        return [0, 0, 0, 0], [0.0, 0.0, 0.0, 0.0]
    x1 = max(0, int(round(float(bbox.get("x") or 0.0))))
    y1 = max(0, int(round(float(bbox.get("y") or 0.0))))
    w = max(0, int(round(float(bbox.get("width") or 0.0))))
    h = max(0, int(round(float(bbox.get("height") or 0.0))))
    x2 = x1 + w
    y2 = y1 + h
    vw = max(1, viewport_w)
    vh = max(1, viewport_h)
    norm = [
        round(max(0.0, min(1.0, x1 / vw)), 4),
        round(max(0.0, min(1.0, y1 / vh)), 4),
        round(max(0.0, min(1.0, x2 / vw)), 4),
        round(max(0.0, min(1.0, y2 / vh)), 4),
    ]
    return [x1, y1, x2, y2], norm


def classify_web_risk_control(action: dict[str, Any], *, safety_mode: str = "sandbox_bold") -> str | None:
    """Classify irreversible upstream Web controls under `sandbox_bold` (or `strict`)."""
    text = " ".join(
        str(action.get(k) or "").strip()
        for k in ("label", "text", "aria_label", "name", "title", "placeholder")
        if action.get(k)
    ).strip()
    href = str(action.get("href") or "").strip()
    tag = str(action.get("tag") or "").lower()
    role = str(action.get("role") or "").lower()
    input_type = str(action.get("type") or "").lower()
    if tag in ("textarea", "select") or (tag == "input" and input_type not in ("submit", "button")):
        return None
    combined = f"{text} {href}".strip()
    if not combined:
        return None

    is_doc_or_faq_link = (
        tag == "a"
        and bool(href)
        and not href.startswith(_SKIP_LINK_SCHEMES)
        and (len(text) > 16 or bool(_FAQ_OR_DOC_TEXT_RE.search(text)))
    )

    for category, pattern in _RISK_RULES:
        if category in ("payment", "logout_or_delete") and href and re.search(
            r"/(?:logout|signout|pay/confirm|checkout/confirm|account/delete)(?:$|[/?#])",
            href,
            re.IGNORECASE,
        ):
            return category
        if is_doc_or_faq_link:
            continue
        if pattern.search(text):
            if category == "logout_or_delete" and _FILTER_RESET_RE.search(text):
                continue
            return category

    if safety_mode == "strict":
        if tag == "button" or role == "button":
            if re.search(r"(submit|confirm|pay|delete|post|publish|发送|提交|确认|支付|删除)", text, re.IGNORECASE):
                if not _SAFE_ENTRY_ALLOW_RE.fullmatch(text):
                    return "strict_mutation"
    return None


def compute_dom_structure_hash(snapshot: dict[str, Any], *, seed_url: str) -> str:
    """Compute a content-free G2 structural hash for a captured Web DOM snapshot."""
    source_url = str(snapshot.get("source_url") or snapshot.get("url") or seed_url)
    local_route = str(snapshot.get("canonical_local_route") or canonical_local_route(source_url, seed_url=seed_url))
    route_family = normalize_route_family(local_route)
    sub = subdomain_info(source_url, seed_url=seed_url)

    viewport = snapshot.get("viewport") or {}
    vw = int(viewport.get("width") or 1440)
    vh = int(viewport.get("height") or 1000)

    actions = snapshot.get("actions") or []
    region_counts: dict[str, int] = {"top_bar": 0, "content": 0, "bottom_tab": 0, "fab": 0}
    tag_buckets: dict[str, int] = {}
    link_families: set[str] = set()
    editable_count = 0

    for act in actions:
        if not isinstance(act, dict):
            continue
        reg = _infer_web_region(act.get("bbox"), viewport_w=vw, viewport_h=vh)
        region_counts[reg] = region_counts.get(reg, 0) + 1
        tag = str(act.get("tag") or act.get("role") or "node").lower()
        tag_buckets[tag] = tag_buckets.get(tag, 0) + 1
        if tag in ("input", "textarea", "select") or act.get("role") in ("textbox", "searchbox", "combobox"):
            editable_count += 1
        href = str(act.get("href") or "").strip()
        if href and href.startswith(("http://", "https://", "/")):
            abs_href = urllib.parse.urljoin(source_url, href)
            if _same_site(abs_href, seed_url):
                link_families.add(normalize_route_family(canonical_local_route(abs_href, seed_url=seed_url)))

    # Bucket counts coarsely (0, 1-3, 4-10, 11-30, 31+) so item-count variance doesn't split families
    def _bucket(n: int) -> str:
        if n <= 0:
            return "0"
        if n <= 3:
            return "1-3"
        if n <= 10:
            return "4-10"
        if n <= 30:
            return "11-30"
        return "31+"

    sig_payload = {
        "route_family": route_family,
        "subdomain": sub.get("subdomain_label") or "",
        "auth_wall": bool(snapshot.get("auth_redirect_detected")),
        "regions": {k: _bucket(v) for k, v in sorted(region_counts.items())},
        "tags": {k: _bucket(v) for k, v in sorted(tag_buckets.items())[:12]},
        "editable_bucket": _bucket(editable_count),
        "top_link_families": sorted(link_families)[:10],
    }
    raw = json.dumps(sig_payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _slug_parent_prefix(local_route: str) -> tuple[str, int]:
    """Return ``(parent_prefix, segment_count)`` for path-level slug-family detection.

    Example: ``/flights/airports/hgh`` -> ``('/flights/airports', 3)``.
    Returns ``('', 0)`` for root or 1-segment paths.
    """
    path_only = str(local_route or "/").split("?", 1)[0].strip("/")
    segs = [s for s in path_only.split("/") if s]
    if len(segs) < 2:
        return "", len(segs)
    return "/" + "/".join(segs[:-1]), len(segs)


def compute_prefix_layout_signature(snapshot: dict[str, Any], *, parent_prefix: str) -> str:
    """Compute a route-slug-independent structural layout signature for dynamic slug folding."""
    viewport = snapshot.get("viewport") or {}
    vw = int(viewport.get("width") or 1440)
    vh = int(viewport.get("height") or 1000)
    region_counts: dict[str, int] = {"top_bar": 0, "content": 0, "bottom_tab": 0, "fab": 0}
    tag_buckets: dict[str, int] = {}
    editable_count = 0
    for act in snapshot.get("actions") or []:
        if not isinstance(act, dict):
            continue
        reg = _infer_web_region(act.get("bbox") or act.get("rect"), viewport_w=vw, viewport_h=vh)
        region_counts[reg] = region_counts.get(reg, 0) + 1
        tag = str(act.get("tag") or act.get("role") or "node").lower()
        tag_buckets[tag] = tag_buckets.get(tag, 0) + 1
        if tag in ("input", "textarea", "select") or act.get("role") in ("textbox", "searchbox", "combobox"):
            editable_count += 1

    def _bucket(n: int) -> str:
        if n <= 0:
            return "0"
        if n <= 3:
            return "1-3"
        if n <= 10:
            return "4-10"
        if n <= 30:
            return "11-30"
        return "31+"

    sig_payload = {
        "parent_prefix": parent_prefix,
        "regions": {k: _bucket(v) for k, v in sorted(region_counts.items())},
        "tags": {k: _bucket(v) for k, v in sorted(tag_buckets.items())[:8]},
        "editable_bucket": _bucket(editable_count),
    }
    return hashlib.sha256(json.dumps(sig_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def fold_repeating_cards(
    actions: list[dict[str, Any]],
    *,
    source_url: str,
    seed_url: str,
    viewport_w: int = 1440,
    viewport_h: int = 1000,
) -> tuple[list[dict[str, Any]], int]:
    """Fold repeated content-region cards sharing the same parameterized target route family.

    Keeps the first card in each repeating group as the representative (`folded=False`) and
    marks subsequent sibling cards `folded=True` with `group_representative_id`, matching
    DSW Stage 1's repeating-group compression.
    """
    annotated: list[dict[str, Any]] = []
    group_rep: dict[tuple[str, str, str], str] = {}
    folded_count = 0

    for idx, act in enumerate(actions):
        if not isinstance(act, dict):
            continue
        item = dict(act)
        eid = str(item.get("node_id") or item.get("element_id") or f"el_{idx + 1:03d}")
        item["element_id"] = eid
        region = _infer_web_region(item.get("bbox"), viewport_w=viewport_w, viewport_h=viewport_h)
        item["region"] = region
        href = str(item.get("href") or "").strip()
        target_family = ""
        if href and not href.startswith(_SKIP_LINK_SCHEMES):
            abs_href = urllib.parse.urljoin(source_url, href)
            if abs_href.startswith(("http://", "https://")) and _same_site(abs_href, seed_url):
                target_family = normalize_route_family(canonical_local_route(abs_href, seed_url=seed_url))
        item["target_route_family"] = target_family

        # Only fold content-area links targeting parameterized families (containing `{...}`)
        is_parameterized = "{" in target_family
        if region == "content" and is_parameterized:
            key = (region, str(item.get("tag") or "a").lower(), target_family)
            if key in group_rep:
                item["folded"] = True
                item["group_representative_id"] = group_rep[key]
                folded_count += 1
            else:
                group_rep[key] = eid
                item["folded"] = False
                item["group_representative_id"] = None
        else:
            item["folded"] = False
            item["group_representative_id"] = None

        item["safety_tag"] = classify_web_risk_control(item)
        annotated.append(item)

    return annotated, folded_count


def _candidate_internal_links(
    snapshot: dict[str, Any],
    *,
    source_url: str,
    seed_url: str,
    extra_allowed_hosts: Sequence[str] = (),
) -> list[dict[str, Any]]:
    viewport = snapshot.get("viewport") or {}
    vw = int(viewport.get("width") or 1440)
    vh = int(viewport.get("height") or 1000)

    seen_urls: set[str] = set()
    candidates: list[dict[str, Any]] = []
    actions = snapshot.get("actions") or []
    for idx, act in enumerate(actions):
        if not isinstance(act, dict):
            continue
        href = str(act.get("href") or "").strip()
        if not href or href.startswith(_SKIP_LINK_SCHEMES) or _STATIC_FILE_EXT_RE.search(href):
            continue
        abs_url = urllib.parse.urljoin(source_url, href)
        parsed = urllib.parse.urlsplit(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        # Strip fragment
        clean_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))
        if not _same_site(clean_url, seed_url, extra_allowed_hosts=extra_allowed_hosts):
            continue
        if clean_url in seen_urls:
            continue
        seen_urls.add(clean_url)

        local_route = canonical_local_route(clean_url, seed_url=seed_url)
        family = normalize_route_family(local_route)
        sub = subdomain_info(clean_url, seed_url=seed_url)
        region = _infer_web_region(act.get("bbox"), viewport_w=vw, viewport_h=vh)
        bbox = act.get("bbox") or {}
        if region == "content" and float(bbox.get("x") or 9999) < 260 and float(bbox.get("width") or 9999) <= 260:
            region = "sidebar"
        label = str(act.get("label") or act.get("text") or act.get("aria_label") or "").strip()[:48]
        safety_tag = classify_web_risk_control(act)
        seo_noise = is_low_value_seo_url(clean_url, label) or is_low_value_seo_url(local_route, label)
        candidates.append(
            {
                "element_id": str(act.get("node_id") or act.get("element_id") or f"el_{idx + 1:03d}"),
                "label": label or local_route,
                "url": clean_url,
                "canonical_local_route": local_route,
                "route_family": family,
                "subdomain_label": sub.get("subdomain_label") or "",
                "is_subdomain": bool(sub.get("is_subdomain")),
                "region": region,
                "safety_tag": safety_tag,
                "is_parameterized": "{" in family,
                "is_seo_noise": seo_noise,
            }
        )
    return candidates


def extract_web_static_prior(
    root_snapshot: dict[str, Any],
    *,
    seed_url: str,
    extra_allowed_hosts: Sequence[str] = (),
    inline_svgs: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Step 0 Web Static Prior extracted from the entry DOM & SVG bundle (0-LLM)."""
    source_url = str(root_snapshot.get("source_url") or root_snapshot.get("url") or seed_url)
    links = _candidate_internal_links(
        root_snapshot,
        source_url=source_url,
        seed_url=seed_url,
        extra_allowed_hosts=extra_allowed_hosts,
    )

    nav_families: dict[str, dict[str, Any]] = {}
    all_families: dict[str, dict[str, Any]] = {}
    subdomains: set[str] = set()

    for link in links:
        if link.get("is_seo_noise"):
            continue
        fam = link["route_family"]
        if link["subdomain_label"]:
            subdomains.add(link["subdomain_label"])
        if fam not in all_families:
            all_families[fam] = link
        # Treat top_bar/sidebar/bottom_tab links and non-parameterized top-level routes as primary nav families
        is_primary_nav = link["region"] in ("top_bar", "sidebar", "bottom_tab") or (
            not link["is_parameterized"] and link["canonical_local_route"].count("/") <= 2
        )
        if is_primary_nav and fam not in nav_families and fam != "/":
            nav_families[fam] = link

    search_forms: list[dict[str, Any]] = []
    for idx, act in enumerate(root_snapshot.get("actions") or []):
        if not isinstance(act, dict):
            continue
        tag = str(act.get("tag") or "").lower()
        role = str(act.get("role") or "").lower()
        label = str(act.get("label") or act.get("placeholder") or act.get("aria_label") or "").strip()
        if tag in ("input", "textarea") or role in ("searchbox", "textbox"):
            search_forms.append(
                {
                    "element_id": str(act.get("node_id") or f"el_{idx + 1:03d}"),
                    "tag": tag,
                    "label": label[:64],
                }
            )

    # Extract observed palette colors from snapshot style summary if present
    palette: list[str] = []
    style_summary = root_snapshot.get("style_summary") or root_snapshot.get("computed_styles") or {}
    if isinstance(style_summary, dict):
        raw_blob = json.dumps(style_summary, ensure_ascii=False)
        palette = sorted(set(re.findall(r"#[0-9a-fA-F]{3,8}\b|rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)", raw_blob)))[:24]

    return {
        "schema_version": 1,
        "seed_url": seed_url,
        "source_url": source_url,
        "title": str(root_snapshot.get("title") or ""),
        "nav_route_families": list(nav_families.values()),
        "all_entry_route_families_count": len(all_families),
        "discovered_subdomains": sorted(subdomains),
        "search_forms": search_forms[:8],
        "inline_svg_count": len(inline_svgs or []),
        "palette_colors": palette,
    }


def _tab_partition_for_route(local_route: str, subdomain_label: str) -> str:
    if subdomain_label:
        return subdomain_label
    cleaned = (local_route or "/").split("?", 1)[0].strip("/")
    if not cleaned:
        return "home"
    first = cleaned.split("/", 1)[0]
    return first or "home"


def _snapshot_to_dsw_elements(snapshot: dict[str, Any], *, source_url: str, seed_url: str) -> tuple[list[dict[str, Any]], int]:
    viewport = snapshot.get("viewport") or {}
    vw = int(viewport.get("width") or 1440)
    vh = int(viewport.get("height") or 1000)
    folded_actions, folded_count = fold_repeating_cards(
        list(snapshot.get("actions") or []),
        source_url=source_url,
        seed_url=seed_url,
        viewport_w=vw,
        viewport_h=vh,
    )
    elements: list[dict[str, Any]] = []
    for idx, act in enumerate(folded_actions):
        bounds, norm_bounds = _norm_bounds_from_bbox(act.get("bbox"), viewport_w=vw, viewport_h=vh)
        tag = str(act.get("tag") or "div").lower()
        role = str(act.get("role") or "")
        label = str(act.get("label") or act.get("text") or act.get("aria_label") or "").strip()
        view_key = f"{act['region']}|{tag}|{role}|{act.get('target_route_family') or ''}|{label[:24]}"
        view_str = hashlib.md5(view_key.encode("utf-8")).hexdigest()[:12]
        elements.append(
            {
                "element_id": act["element_id"],
                "view_str": view_str,
                "class_name": f"web.{tag}",
                "resource_id": str(act.get("href") or act.get("name") or "")[:160],
                "text": label[:120],
                "content_desc": str(act.get("aria_label") or act.get("title") or "")[:120],
                "bounds": bounds,
                "norm_bounds": norm_bounds,
                "region": act["region"],
                "clickable": tag in ("a", "button", "summary") or role in ("button", "link", "tab", "menuitem") or bool(act.get("href")),
                "editable": tag in ("input", "textarea", "select") or role in ("textbox", "searchbox", "combobox"),
                "scrollable": False,
                "scroll_axis": "none",
                "selected": bool(act.get("selected") or act.get("aria_current")),
                "folded": bool(act.get("folded")),
                "group_representative_id": act.get("group_representative_id"),
                "safety_tag": act.get("safety_tag"),
            }
        )
    return elements, folded_count


def _build_risk_gates_manifest(
    *,
    site_id: str,
    seed_url: str,
    templates: Sequence[dict[str, Any]],
    safety_blocked_events: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    gates: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for tpl in templates:
        tpl_id = str(tpl.get("template_id") or "")
        route = str(tpl.get("activity") or "/")
        for el in tpl.get("elements") or []:
            tag = el.get("safety_tag")
            if not tag:
                continue
            label = str(el.get("text") or el.get("content_desc") or el.get("element_id") or "")
            key = (tpl_id, str(tag), label)
            if key in seen:
                continue
            seen.add(key)
            gates.append(
                {
                    "gate_id": f"rg_{len(gates) + 1:03d}",
                    "template_id": tpl_id,
                    "route": route,
                    "element_id": el.get("element_id"),
                    "label": label,
                    "category": tag,
                    "policy": "sandbox_bold",
                    "required_local_behavior": "Implement as deterministic local SQLite state mutation (reversible via /_reset); block external upstream mutation.",
                }
            )
    for ev in safety_blocked_events:
        key = (str(ev.get("from_template_id") or ""), str(ev.get("safety_tag") or ""), str(ev.get("element_label") or ""))
        if key in seen:
            continue
        seen.add(key)
        gates.append(
            {
                "gate_id": f"rg_{len(gates) + 1:03d}",
                "template_id": ev.get("from_template_id") or "",
                "route": ev.get("route") or "/",
                "element_id": ev.get("element_id") or "",
                "label": ev.get("element_label") or "",
                "category": ev.get("safety_tag") or "mutation",
                "policy": "sandbox_bold",
                "required_local_behavior": "Implement as deterministic local SQLite state mutation (reversible via /_reset); block external upstream mutation.",
            }
        )
    return {
        "schema_version": 1,
        "site_id": site_id,
        "seed_url": seed_url,
        "safety_mode": "sandbox_bold",
        "risk_gate_count": len(gates),
        "risk_gates": gates,
    }


def select_in_page_probe_candidates(
    snapshot: dict[str, Any],
    *,
    max_probes: int = 4,
    max_per_cluster: int = 2,
    seen_chrome_labels: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Select safe, non-link interactive controls for L1 -> L2 in-page state probing.

    Filters out controls with normal HTTP hrefs (already covered by URL BFS), any
    `sandbox_bold` risk-gated controls (protecting logged-in sessions from logout and
    preventing irreversible upstream mutations), and global chrome controls that were
    already probed on an earlier page (`seen_chrome_labels`). Content-area controls are
    always prioritized ahead of global chrome menus.
    """
    if max_probes <= 0:
        return []
    viewport = snapshot.get("viewport") or {}
    vw = int(viewport.get("width") or 1440)
    vh = int(viewport.get("height") or 1000)
    actions = snapshot.get("actions") or []

    scored: list[tuple[int, int, dict[str, Any]]] = []
    cluster_counts: dict[str, int] = {}
    seen_selectors: set[str] = set()
    seen_labels: set[str] = set()

    for idx, act in enumerate(actions):
        if not isinstance(act, dict):
            continue
        selector = str(act.get("selector") or "").strip()
        if not selector or selector in seen_selectors:
            continue
        tag = str(act.get("tag") or "").lower()
        role = str(act.get("role") or "").lower()
        href = str(act.get("href") or "").strip()
        label = str(act.get("label") or act.get("text") or act.get("aria_label") or "").strip()
        if not label or len(label) < 1:
            continue

        # Skip normal cross-page links (URL BFS already explores them), but keep same-page hash/JS anchors
        if tag == "a" and href and not href.startswith(_SKIP_LINK_SCHEMES):
            parsed = urllib.parse.urlsplit(href)
            if parsed.scheme in ("http", "https") and not href.endswith("#"):
                cur_url = str(snapshot.get("url") or snapshot.get("source_url") or "")
                cur_parsed = urllib.parse.urlsplit(cur_url) if cur_url else None
                same_page_hash = bool(
                    parsed.fragment
                    and cur_parsed is not None
                    and parsed.netloc == cur_parsed.netloc
                    and parsed.path == cur_parsed.path
                    and parsed.query == cur_parsed.query
                )
                if not same_page_hash:
                    continue

        # Skip form inputs (handled separately) and risk-gated controls (logout/pay/submit)
        if tag in ("input", "textarea", "select"):
            continue
        if classify_web_risk_control(act) is not None:
            continue

        clickable = (
            tag in ("button", "summary", "a")
            or role in ("button", "tab", "menuitem", "link")
            or tag in ("div", "li", "span", "article")
        )
        if not clickable:
            continue

        bbox = act.get("bbox") or act.get("rect") or {}
        region = _infer_web_region(bbox, viewport_w=vw, viewport_h=vh)
        is_chrome = (
            region in ("top_bar", "bottom_tab")
            or any(k in label for k in ("导航栏", "打开菜单", "回到顶部", "返回顶部", "无障碍", "联系客服", "活动横幅"))
        )

        norm_lbl = label.lower()[:40]
        if is_chrome and seen_chrome_labels is not None and norm_lbl in seen_chrome_labels:
            continue

        w_bucket = int(float(bbox.get("width") or 0) // 48)
        h_bucket = int(float(bbox.get("height") or 0) // 24)
        cluster_key = f"{region}|{int(is_chrome)}|{tag}|{role}|{w_bucket}x{h_bucket}"
        if cluster_counts.get(cluster_key, 0) >= max_per_cluster:
            continue

        if norm_lbl in seen_labels:
            continue

        # Priority: 0 = content tabs/filters/L1->L2 detail triggers, 1 = other content controls, 2 = unseen global chrome
        if is_chrome:
            prio = 2
        elif role == "tab" or any(
            k in label
            for k in (
                "全部", "筛选", "排序", "广场", "关注", "推荐", "详情", "房型", "套票", "更多",
                "查看", "预订", "选座", "展开", "全文", "攻略", "求助", "评论", "约伴", "找搭子",
            )
        ):
            prio = 0
        else:
            prio = 1

        cluster_counts[cluster_key] = cluster_counts.get(cluster_key, 0) + 1
        seen_selectors.add(selector)
        seen_labels.add(norm_lbl)
        scored.append(
            (
                prio,
                idx,
                {
                    "selector": selector,
                    "label": label[:80],
                    "tag": tag,
                    "role": role,
                    "region": region,
                    "cluster_key": cluster_key,
                    "is_chrome": is_chrome,
                },
            )
        )

    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored[:max_probes]]


def audit_web_coverage(
    graph: dict[str, Any],
    static_prior: dict[str, Any],
    *,
    captured_records: Sequence[dict[str, Any]],
    convergence_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """0-LLM 4-class Web coverage audit modeled after DSW Stage 1 `coverage_report.json`."""
    captured_families: set[str] = set()
    auth_gated_routes: list[dict[str, Any]] = []
    blank_or_error_routes: list[dict[str, Any]] = []
    headless_degraded_routes: list[dict[str, Any]] = []
    qr_record_boundaries: list[dict[str, Any]] = []

    for rec in captured_records:
        fam = str(rec.get("route_family") or normalize_route_family(rec.get("canonical_local_route") or "/"))
        if rec.get("auth_redirect_detected"):
            auth_gated_routes.append(
                {
                    "requested_url": rec.get("requested_url") or rec.get("source_url") or "",
                    "landed_url": rec.get("source_url") or "",
                    "canonical_local_route": rec.get("canonical_local_route") or "/",
                    "route_family": fam,
                }
            )
            continue
        cap_q = str(rec.get("capture_quality") or "")
        if cap_q == "qr_only_boundary" or rec.get("qr_only_boundary"):
            qr_record_boundaries.append(
                {
                    "route_id": rec.get("route_id") or "",
                    "route": rec.get("canonical_local_route") or "/",
                    "source_url": rec.get("source_url") or rec.get("requested_url") or "",
                }
            )
            captured_families.add(fam)
            continue
        if cap_q == "headless_degraded" or rec.get("headless_degraded"):
            headless_degraded_routes.append(
                {
                    "route_id": rec.get("route_id") or "",
                    "canonical_local_route": rec.get("canonical_local_route") or "/",
                    "source_url": rec.get("source_url") or rec.get("requested_url") or "",
                    "reason": rec.get("quality_reason") or "headless_degraded",
                }
            )
            continue
        if rec.get("status") == "error" or rec.get("is_blank"):
            blank_or_error_routes.append(
                {
                    "route_id": rec.get("route_id") or "",
                    "canonical_local_route": rec.get("canonical_local_route") or "/",
                    "source_url": rec.get("source_url") or rec.get("requested_url") or "",
                    "reason": rec.get("error") or "low_content_or_blank",
                }
            )
            continue
        captured_families.add(fam)

    nav_prior = static_prior.get("nav_route_families") or []
    uncaptured_nav: list[dict[str, Any]] = []
    auth_fam_set = {r["route_family"] for r in auth_gated_routes}
    for nav in nav_prior:
        fam = str(nav.get("route_family") or "")
        if not fam or fam == "/":
            continue
        if fam not in captured_families and fam not in auth_fam_set:
            uncaptured_nav.append(
                {
                    "label": nav.get("label") or fam,
                    "url": nav.get("url") or "",
                    "canonical_local_route": nav.get("canonical_local_route") or fam,
                    "route_family": fam,
                }
            )

    nav_total = max(1, len([n for n in nav_prior if n.get("route_family") not in ("", "/")]))
    nav_covered = sum(
        1
        for n in nav_prior
        if n.get("route_family") not in ("", "/")
        and (n.get("route_family") in captured_families or n.get("route_family") in auth_fam_set)
    )

    suggested_recapture: list[dict[str, Any]] = []
    seen_recap_urls: set[str] = set()
    for item in auth_gated_routes[:12]:
        u = str(item.get("requested_url") or "")
        if u and u not in seen_recap_urls:
            seen_recap_urls.add(u)
            suggested_recapture.append(
                {
                    "kind": "auth_gated_after_login",
                    "url": u,
                    "route_family": item["route_family"],
                    "action": "Run `web_prescan.py login-bridge` then `web_prescan.py scan --resume`.",
                }
            )
    for item in uncaptured_nav[:12]:
        u = str(item.get("url") or "")
        if u and u not in seen_recap_urls:
            seen_recap_urls.add(u)
            suggested_recapture.append(
                {
                    "kind": "uncaptured_nav_family",
                    "url": u,
                    "route_family": item["route_family"],
                    "action": "Expand scan budget or run targeted recapture.",
                }
            )
    visible_recapture_requests: list[dict[str, Any]] = []
    for item in headless_degraded_routes[:16]:
        u = str(item.get("source_url") or item.get("requested_url") or "")
        if u and u not in seen_recap_urls and not is_low_value_seo_url(u):
            seen_recap_urls.add(u)
            rec_item = {
                "kind": "headless_degraded_visible_recapture",
                "url": u,
                "route_family": normalize_route_family(item.get("canonical_local_route") or "/"),
                "requires_headed": True,
                "action": "Run `web_prescan.py recapture --headed --requests ...` or capture via visible browser.",
            }
            suggested_recapture.append(rec_item)
            visible_recapture_requests.append(rec_item)
    for item in blank_or_error_routes[:8]:
        u = str(item.get("source_url") or item.get("requested_url") or "")
        if u and u not in seen_recap_urls and not is_low_value_seo_url(u):
            seen_recap_urls.add(u)
            suggested_recapture.append(
                {
                    "kind": "blank_or_error_route",
                    "url": u,
                    "route_family": normalize_route_family(item.get("canonical_local_route") or "/"),
                    "action": "Re-capture blank or error route with longer settle or authenticated session.",
                }
            )

    templates = graph.get("templates") or []
    edges = graph.get("edges") or []
    safety_events = graph.get("safety_blocked_events") or []
    qr_boundaries = [
        {"template_id": t.get("template_id"), "route": t.get("activity"), "title_hint": t.get("title_hint", "")}
        for t in templates
        if t.get("page_archetype") == "qr_only_boundary"
    ]
    seen_qr_routes = {q.get("route") for q in qr_boundaries}
    for qb in qr_record_boundaries:
        if qb.get("route") not in seen_qr_routes:
            qr_boundaries.append(qb)
            seen_qr_routes.add(qb.get("route"))
    seo_noise_routes = [
        {
            "template_id": t.get("template_id"),
            "route": t.get("activity"),
            "hrefless_anchors": (t.get("seo_noise") or {}).get("hrefless_anchors", 0),
            "total_anchors": (t.get("seo_noise") or {}).get("total_anchors", 0),
        }
        for t in templates
        if (t.get("seo_noise") or {}).get("seo_noise_detected")
    ]

    in_page_states_total = sum(len(t.get("in_page_states") or []) for t in templates)
    in_page_screenshots_total = sum(
        1
        for t in templates
        for st in (t.get("in_page_states") or [])
        if isinstance(st, dict) and st.get("screenshot")
    )
    conv = dict(convergence_meta or {})
    stop_reason = str(conv.get("stop_reason") or "offline_export")
    remaining_frontier = int(conv.get("remaining_frontier_count") or 0)
    js_discovered_routes = int(conv.get("js_discovered_routes_total") or 0)
    if stop_reason == "budget_cap_hit":
        for fu in (conv.get("remaining_frontier_sample") or [])[:12]:
            u = str(fu or "").strip()
            if u and u not in seen_recap_urls and not is_low_value_seo_url(u):
                seen_recap_urls.add(u)
                suggested_recapture.append(
                    {
                        "kind": "frontier_high_priority",
                        "url": u,
                        "route_family": normalize_route_family(canonical_local_route(u, seed_url=static_prior.get("seed_url") or u)),
                        "action": "Continue incremental capture via `web_prescan.py recapture --converge`.",
                    }
                )

    ok_recs = [r for r in captured_records if r.get("status") != "error" and not r.get("auth_redirect_detected")]
    ok_denom = max(1, len(ok_recs))
    full_shot_count = sum(1 for r in ok_recs if r.get("has_full_screenshot"))
    dom_snap_count = sum(1 for r in ok_recs if r.get("has_dom_snapshot"))
    is_exploration_complete = (
        stop_reason in {"frontier_exhausted", "zero_gain_converged"}
        and len(uncaptured_nav) == 0
        and len(auth_gated_routes) == 0
    )

    return {
        "schema_version": 1,
        "templates_total": len(templates),
        "edges_total": len(edges),
        "in_page_states_total": in_page_states_total,
        "in_page_screenshots_total": in_page_screenshots_total,
        "js_discovered_routes_total": js_discovered_routes,
        "stop_reason": stop_reason,
        "remaining_frontier_count": remaining_frontier,
        "is_exploration_complete": is_exploration_complete,
        "nav_family_total": len([n for n in nav_prior if n.get("route_family") not in ("", "/")]),
        "nav_family_coverage_pct": round(nav_covered * 100.0 / nav_total, 1),
        "uncaptured_nav_families_count": len(uncaptured_nav),
        "uncaptured_nav_families": uncaptured_nav,
        "auth_gated_routes_count": len(auth_gated_routes),
        "auth_gated_routes": auth_gated_routes,
        "qr_only_boundaries_count": len(qr_boundaries),
        "qr_only_boundaries": qr_boundaries,
        "headless_degraded_routes_count": len(headless_degraded_routes),
        "headless_degraded_routes": headless_degraded_routes,
        "visible_recapture_requests": visible_recapture_requests,
        "seo_noise_routes_count": len(seo_noise_routes),
        "seo_noise_routes": seo_noise_routes,
        "blank_or_error_routes_count": len(blank_or_error_routes),
        "blank_or_error_routes": blank_or_error_routes,
        "risk_intercepts_count": len(safety_events),
        "full_screenshot_coverage_pct": round(full_shot_count * 100.0 / ok_denom, 1),
        "dom_snapshot_coverage_pct": round(dom_snap_count * 100.0 / ok_denom, 1),
        "suggested_recapture_count": len(suggested_recapture),
        "suggested_recapture": suggested_recapture,
    }


def export_evidence_dir_to_dsw_graph(
    evidence_dir: Path,
    out_dir: Path,
    *,
    site_id: str,
    display_name: str,
    seed_url: str,
    convergence_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Offline converter: transform any existing WebAnything `evidence/` directory into a
    DSW-Inspector-compatible AppGraph v2 bundle (`graph.json`, `risk_gates.json`,
    `coverage_report.json`, `static_prior.json`, `screenshots/`).
    """
    routes_dir = evidence_dir / "authorized-browser-export" / "routes"
    if not routes_dir.is_dir():
        raise FileNotFoundError(f"No routes directory found under {routes_dir}")

    out_dir.mkdir(parents=True, exist_ok=True)
    screenshots_out = out_dir / "screenshots"
    screenshots_out.mkdir(parents=True, exist_ok=True)

    route_jsons = sorted(
        p for p in routes_dir.glob("*.json")
        if not any(
            p.name.endswith(suf)
            for suf in (".assets.json", ".svgs.json", ".xhr.json", ".xhr-summary.json", ".styles.json", ".in-page.json")
        )
    )

    templates: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    safety_blocked_events: list[dict[str, Any]] = []
    captured_records: list[dict[str, Any]] = []
    hash_to_tpl: dict[str, dict[str, Any]] = {}
    family_to_tpl_id: dict[str, str] = {}
    root_snapshot: dict[str, Any] | None = None
    root_svgs: list[dict[str, Any]] = []
    total_folded = 0

    for rpath in route_jsons:
        route_id = rpath.stem
        snap = json.loads(rpath.read_text(encoding="utf-8"))
        src_url = str(snap.get("source_url") or snap.get("url") or seed_url)
        local_route = str(snap.get("canonical_local_route") or canonical_local_route(src_url, seed_url=seed_url))
        fam = normalize_route_family(local_route)
        sub = subdomain_info(src_url, seed_url=seed_url)
        auth_wall = (
            bool(snap.get("auth_redirect_detected"))
            if "auth_redirect_detected" in snap
            else is_auth_redirect(src_url)
        )
        struct_hash = compute_dom_structure_hash(snap, seed_url=seed_url)

        svg_path = routes_dir / f"{route_id}.svgs.json"
        svgs = []
        if svg_path.exists():
            try:
                svgs = json.loads(svg_path.read_text(encoding="utf-8")).get("svgs") or []
            except Exception:
                svgs = []

        if root_snapshot is None and (local_route == "/" or route_id in ("home", "index", "root")):
            root_snapshot = snap
            root_svgs = svgs

        src_png = routes_dir / f"{route_id}.source-visible.png"
        rel_png = ""
        if src_png.exists():
            dst_png = screenshots_out / f"{route_id}.png"
            if not dst_png.exists() or dst_png.stat().st_mtime < src_png.stat().st_mtime:
                shutil.copy2(src_png, dst_png)
            rel_png = f"screenshots/{route_id}.png"

        cq = classify_source_snapshot_quality(snap, url=src_url, site_id=site_id)
        text_len = len(str(snap.get("visible_text") or snap.get("text") or ""))
        action_count = len(snap.get("actions") or [])
        is_blank = (not cq["is_qr_boundary"]) and (text_len < 12 and action_count == 0)
        has_full_shot = (routes_dir / f"{route_id}.source-full.png").is_file()
        has_dom_snap = (routes_dir / f"{route_id}.dom.html").is_file()

        captured_records.append(
            {
                "route_id": route_id,
                "source_url": src_url,
                "requested_url": src_url,
                "canonical_local_route": local_route,
                "route_family": fam,
                "auth_redirect_detected": auth_wall,
                "capture_quality": cq["quality"],
                "qr_only_boundary": cq["is_qr_boundary"],
                "headless_degraded": cq["is_headless_degraded"],
                "quality_reason": cq["reason"],
                "is_blank": is_blank,
                "has_full_screenshot": has_full_shot,
                "has_dom_snapshot": has_dom_snap,
                "status": "ok",
            }
        )

        elements, folded_count = _snapshot_to_dsw_elements(snap, source_url=src_url, seed_url=seed_url)
        total_folded += folded_count

        if struct_hash in hash_to_tpl:
            tpl = hash_to_tpl[struct_hash]
            tpl["instance_count"] = int(tpl.get("instance_count") or 1) + 1
            tpl["sample_variants"].append(
                {
                    "route_id": route_id,
                    "canonical_local_route": local_route,
                    "title_hint": str(snap.get("title") or route_id)[:60],
                    "screenshot": rel_png,
                }
            )
            continue

        tpl_id = f"tpl_{len(templates) + 1:03d}"
        depth = 0 if local_route == "/" else (1 if local_route.count("/") <= 2 else 2)
        tab_part = _tab_partition_for_route(local_route, sub.get("subdomain_label") or "")
        archetype, rec_depth_tier = classify_page_archetype(snap, auth_wall=auth_wall)
        seo_noise = detect_seo_directory_noise(snap.get("actions") or [])
        raw_in_page_states = list(snap.get("in_page_states") or [])
        in_page_states: list[dict[str, Any]] = []
        for raw_st in raw_in_page_states:
            if not isinstance(raw_st, dict):
                continue
            st_copy = dict(raw_st)
            st_id = str(st_copy.get("state_id") or "").strip()
            src_st_png = routes_dir / f"{st_id}.in-page.png" if st_id else None
            if (src_st_png is None or not src_st_png.is_file()) and st_copy.get("screenshot_path"):
                cand_png = Path(str(st_copy["screenshot_path"]))
                if cand_png.is_file():
                    src_st_png = cand_png
            if src_st_png is not None and src_st_png.is_file() and st_id:
                dst_st_png = screenshots_out / f"{st_id}.png"
                if not dst_st_png.exists() or dst_st_png.stat().st_mtime < src_st_png.stat().st_mtime:
                    shutil.copy2(src_st_png, dst_st_png)
                st_copy["screenshot"] = f"screenshots/{st_id}.png"
            in_page_states.append(st_copy)
        scope_info = classify_route_scope(local_route, str(snap.get("source_url") or ""))
        tpl = {
            "template_id": tpl_id,
            "structure_hash": struct_hash,
            "activity": local_route,
            "title_hint": str(snap.get("title") or route_id)[:40],
            "tab_partition": tab_part,
            "depth": depth,
            "sample_screenshot": rel_png,
            "ui_tree_path": str(rpath),
            "instance_count": 1,
            "page_archetype": archetype,
            "recommended_depth_tier": rec_depth_tier,
            "scope_tier": scope_info["tier"],
            "scope_category": scope_info["category"],
            "gate_priority": scope_info["gate_priority"],
            "seo_noise": seo_noise,
            "card_fields": [],
            "family_kind": "parameterized_channel" if "{" in fam else "unique_feature",
            "canonical_family_name": fam,
            "tier": "core" if depth <= 1 else "secondary",
            "interactive_mechanics": [str(st.get("trigger_label") or "")[:40] for st in in_page_states if st.get("trigger_label")],
            "in_page_states": in_page_states,
            "fragment_stack": [sub.get("source_host") or ""],
            "scroll_exhausted": True,
            "sample_variants": [],
            "elements": elements,
            "inline_svg_count": len(svgs),
            "auth_redirect_detected": auth_wall,
        }
        templates.append(tpl)
        hash_to_tpl[struct_hash] = tpl
        family_to_tpl_id.setdefault(fam, tpl_id)

        for st in in_page_states:
            edges.append(
                {
                    "edge_id": f"edge_{len(edges) + 1:04d}",
                    "from_template_id": tpl_id,
                    "to_template_id": tpl_id,
                    "element_id": str(st.get("state_id") or "in_page"),
                    "element_label": str(st.get("trigger_label") or "in_page_click")[:48],
                    "action_type": "tap",
                    "result_type": "in_page_update",
                    "safety_tag": None,
                    "transition_frames": [st["screenshot"]] if st.get("screenshot") else [],
                    "edge_kind": "in_page_state",
                    "after_structure_hash": st.get("structure_hash") or "",
                    "after_screenshot": st.get("screenshot") or "",
                }
            )

        for el in elements:
            if el.get("safety_tag"):
                ev = {
                    "from_template_id": tpl_id,
                    "route": local_route,
                    "element_id": el["element_id"],
                    "element_label": el["text"] or el["element_id"],
                    "safety_tag": el["safety_tag"],
                }
                safety_blocked_events.append(ev)
                edges.append(
                    {
                        "edge_id": f"edge_{len(edges) + 1:04d}",
                        "from_template_id": tpl_id,
                        "to_template_id": None,
                        "element_id": el["element_id"],
                        "element_label": el["text"] or el["element_id"],
                        "action_type": "tap",
                        "result_type": "safety_blocked",
                        "safety_tag": el["safety_tag"],
                        "transition_frames": [],
                        "edge_kind": "safety_blocked",
                    }
                )

    # Synthesize navigation edges between captured templates using observed links
    seen_edges: set[tuple[str, str]] = set()
    for tpl in templates:
        from_id = tpl["template_id"]
        src_route = tpl["activity"]
        for el in tpl["elements"]:
            href = str(el.get("resource_id") or "")
            if not href or href.startswith(_SKIP_LINK_SCHEMES):
                continue
            abs_href = urllib.parse.urljoin(seed_url, href)
            if not _same_site(abs_href, seed_url):
                continue
            target_fam = normalize_route_family(canonical_local_route(abs_href, seed_url=seed_url))
            to_id = family_to_tpl_id.get(target_fam)
            if to_id and to_id != from_id and (from_id, to_id) not in seen_edges:
                seen_edges.add((from_id, to_id))
                edges.append(
                    {
                        "edge_id": f"edge_{len(edges) + 1:04d}",
                        "from_template_id": from_id,
                        "to_template_id": to_id,
                        "element_id": el["element_id"],
                        "element_label": (el.get("text") or target_fam)[:48],
                        "action_type": "tap",
                        "result_type": "existing_template",
                        "safety_tag": None,
                        "transition_frames": [],
                        "edge_kind": "tab_switch" if el.get("region") in ("top_bar", "bottom_tab") else "tap",
                    }
                )

    if root_snapshot is None and route_jsons:
        root_snapshot = json.loads(route_jsons[0].read_text(encoding="utf-8"))

    static_prior = (
        extract_web_static_prior(root_snapshot, seed_url=seed_url, inline_svgs=root_svgs)
        if root_snapshot is not None
        else {"schema_version": 1, "seed_url": seed_url, "nav_route_families": [], "discovered_subdomains": []}
    )
    # Preserve previously discovered nav_route_families across incremental recaptures & aggregate non-SEO nav families
    prior_path = out_dir / "static_prior.json"
    merged_nav: dict[str, dict[str, Any]] = {
        str(n.get("route_family")): n
        for n in (static_prior.get("nav_route_families") or [])
        if n.get("route_family") and not is_low_value_seo_url(str(n.get("url") or n.get("route_family")), str(n.get("label") or ""))
    }
    if prior_path.is_file():
        try:
            old_prior = json.loads(prior_path.read_text(encoding="utf-8"))
            for n in old_prior.get("nav_route_families") or []:
                fam = str(n.get("route_family") or "")
                if fam and fam != "/" and fam not in merged_nav and not is_low_value_seo_url(str(n.get("url") or fam), str(n.get("label") or "")):
                    merged_nav[fam] = n
        except Exception:
            pass
    if len(merged_nav) < 3:
        for tpl in templates:
            r_act = str(tpl.get("activity") or "/")
            r_fam = normalize_route_family(r_act)
            if r_fam in ("", "/") or r_fam in merged_nav or is_low_value_seo_url(r_act, str(tpl.get("title_hint") or "")):
                continue
            if "{" not in r_fam and r_fam.count("/") <= 2:
                merged_nav[r_fam] = {
                    "label": str(tpl.get("title_hint") or r_fam)[:48],
                    "url": str(tpl.get("source_url") or urllib.parse.urljoin(seed_url, r_act)),
                    "canonical_local_route": r_act,
                    "route_family": r_fam,
                }
    static_prior["nav_route_families"] = list(merged_nav.values())
    bottom_tabs = [
        {"label": part, "tab_partition": part}
        for part in dict.fromkeys(t["tab_partition"] for t in templates)
    ]
    parsed_seed = urllib.parse.urlsplit(seed_url)
    graph = {
        "schema_version": "2.0.0",
        "app_id": site_id,
        "display_name": display_name,
        "package_name": parsed_seed.hostname or site_id,
        "platform": "web",
        "capture_id": f"{site_id}_web_v1",
        "root_template_id": templates[0]["template_id"] if templates else None,
        "bottom_tabs": bottom_tabs,
        "templates": templates,
        "edges": edges,
        "assets": [],
        "safety_blocked_events": safety_blocked_events,
        "stats": {
            "raw_states_observed": len(captured_records),
            "unique_templates": len(templates),
            "edges_total": len(edges),
            "folded_repeating_items": total_folded,
            "safety_blocked": len(safety_blocked_events),
        },
    }
    risk_gates = _build_risk_gates_manifest(
        site_id=site_id,
        seed_url=seed_url,
        templates=templates,
        safety_blocked_events=safety_blocked_events,
    )
    coverage = audit_web_coverage(
        graph,
        static_prior,
        captured_records=captured_records,
        convergence_meta=convergence_meta,
    )
    graph["stats"]["in_page_states_total"] = coverage["in_page_states_total"]
    graph["stats"]["in_page_screenshots_total"] = coverage["in_page_screenshots_total"]
    graph["stats"]["stop_reason"] = coverage["stop_reason"]
    graph["stats"]["is_exploration_complete"] = coverage["is_exploration_complete"]

    pool_dir = evidence_dir / "authorized-browser-export" / "assets" / "_shared_pool"
    if pool_dir.is_dir():
        pool_files = [p for p in pool_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
        graph["stats"]["asset_pool_unique_files"] = len(pool_files)
        graph["stats"]["asset_pool_total_bytes"] = sum(p.stat().st_size for p in pool_files)

    _atomic_write_json(out_dir / "static_prior.json", static_prior)
    _atomic_write_json(out_dir / "graph.json", graph)
    _atomic_write_json(out_dir / "risk_gates.json", risk_gates)
    _atomic_write_json(out_dir / "coverage_report.json", coverage)
    return {
        "out_dir": str(out_dir),
        "templates_total": len(templates),
        "edges_total": len(edges),
        "risk_gate_count": risk_gates["risk_gate_count"],
        "coverage": coverage,
    }


@dataclass
class WebPrescanConfig:
    site_id: str
    display_name: str
    seed_url: str
    evidence_dir: Path
    storage_state_path: Path | None = None
    extra_allowed_hosts: tuple[str, ...] = ()
    max_pages: int = 16
    max_depth: int = 2
    max_family_deep: int = 2
    viewport_width: int = 1440
    viewport_height: int = 1000
    resume: bool = False
    dsw_graph_out: Path | None = None
    safety_mode: str = "sandbox_bold"
    converge: bool = False
    probe_in_page: bool = False
    max_in_page_probes_per_page: int = 4
    probe_l2_depth: int = 2
    probe_hover_menus: bool = True
    max_zero_gain_streak: int = 8
    headless: bool = True
    cdp_url: str = ""
    recapture_urls: tuple[str, ...] = ()
    recapture_action_paths: tuple[dict[str, Any], ...] = ()


class WebGraphExplorer:
    """0-LLM deterministic Playwright breadth pre-scanner backed by WebAnything's BrowserWorker."""

    def __init__(self, config: WebPrescanConfig) -> None:
        self.cfg = config
        self.graph_dir = config.evidence_dir / "web_graph"
        self.checkpoint_path = self.graph_dir / "checkpoint.json"
        self.screenshots_dir = self.graph_dir / "screenshots"

    def _load_checkpoint(self) -> dict[str, Any]:
        if not self.cfg.resume or not self.checkpoint_path.exists():
            return {
                "visited_urls": [],
                "family_counts": {},
                "captured_records": [],
                "auth_gated_urls": [],
                "seen_dom_hashes": [],
            }
        try:
            return json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
        except Exception:
            return {
                "visited_urls": [],
                "family_counts": {},
                "captured_records": [],
                "auth_gated_urls": [],
                "seen_dom_hashes": [],
            }

    def _probe_in_page_interactions(
        self,
        worker: BrowserWorker,
        session_id: str,
        *,
        landed_url: str,
        route_id: str,
        max_probes: int,
        seen_chrome_labels: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Safely click top representative non-link controls (tabs, filters, JS cards/modals)
        to uncover L1 -> L2 in-page states and JS-routed URLs without triggering risk controls.
        """
        if max_probes <= 0:
            return [], []
        try:
            live_snap = worker.snapshot(session_id, max_actions=260)
        except Exception:
            return [], []

        candidates = select_in_page_probe_candidates(
            live_snap,
            max_probes=max_probes,
            seen_chrome_labels=seen_chrome_labels,
        )
        if not candidates:
            return [], []

        before_url_base = urllib.parse.urldefrag(landed_url).url
        before_hash = compute_dom_structure_hash(live_snap, seed_url=self.cfg.seed_url)
        before_labels = {
            str(a.get("label") or "").strip()
            for a in (live_snap.get("actions") or [])
            if str(a.get("label") or "").strip()
        }
        before_text_sig = hashlib.sha1(
            str(live_snap.get("body_text") or "")[:4000].encode("utf-8")
        ).hexdigest()[:12]

        in_page_states: list[dict[str, Any]] = []
        discovered_links: list[dict[str, Any]] = []
        seen_state_sigs: set[tuple[str, str, str]] = set()
        seen_disc_urls: set[str] = set()
        need_re_snapshot = False

        def _resolve_selector(cand: dict[str, Any]) -> str | None:
            nonlocal need_re_snapshot
            if not need_re_snapshot:
                return cand["selector"]
            try:
                refreshed = worker.snapshot(session_id, max_actions=260)
            except Exception:
                return None
            need_re_snapshot = False
            want_label = cand["label"].strip().lower()
            want_tag = cand["tag"]
            for act in refreshed.get("actions") or []:
                lbl = str(act.get("label") or "").strip().lower()[:80]
                if lbl == want_label and str(act.get("tag") or "").lower() == want_tag:
                    if classify_web_risk_control(act) is not None:
                        return None
                    return str(act.get("selector") or "") or None
            return None

        for idx, cand in enumerate(candidates):
            if cand.get("is_chrome") and seen_chrome_labels is not None:
                seen_chrome_labels.add(cand["label"].strip().lower()[:40])
            selector = _resolve_selector(cand)
            if not selector:
                continue
            try:
                state = worker.action(session_id, action="click", selector=selector, timeout_ms=3_000)
            except Exception:
                # Previous probe or hover menu may have obscured the control; reload and retry once
                try:
                    worker.goto(session_id, landed_url)
                    need_re_snapshot = True
                    selector = _resolve_selector(cand)
                    if not selector:
                        continue
                    state = worker.action(session_id, action="click", selector=selector, timeout_ms=3_000)
                except Exception:
                    continue

            after_url = str(state.get("url") or landed_url)
            after_url_base = urllib.parse.urldefrag(after_url).url
            opened_new_tab = bool(state.get("opened_new_tab"))

            try:
                after_snap = worker.snapshot(
                    session_id,
                    max_actions=320,
                    include_offscreen=bool(cand.get("is_chrome")),
                )
            except Exception:
                after_snap = {"url": after_url, "actions": [], "body_text": ""}

            after_hash = compute_dom_structure_hash(after_snap, seed_url=self.cfg.seed_url)
            after_labels = {
                str(a.get("label") or "").strip()
                for a in (after_snap.get("actions") or [])
                if str(a.get("label") or "").strip()
            }
            new_labels = sorted(after_labels - before_labels)
            after_text_sig = hashlib.sha1(
                str(after_snap.get("body_text") or "")[:4000].encode("utf-8")
            ).hexdigest()[:12]

            if after_url_base != before_url_base:
                same_site = _same_site(
                    after_url,
                    self.cfg.seed_url,
                    extra_allowed_hosts=self.cfg.extra_allowed_hosts,
                )
                auth_wall = is_auth_redirect(after_url, requested_url=landed_url)
                local_target = canonical_local_route(after_url, seed_url=self.cfg.seed_url) if same_site else after_url
                fam_target = normalize_route_family(local_target) if same_site else ""
                sig = ("js_navigation", local_target, after_hash)
                if sig not in seen_state_sigs:
                    seen_state_sigs.add(sig)
                    in_page_states.append(
                        {
                            "state_id": f"{route_id}_probe_{idx + 1}",
                            "trigger_label": cand["label"],
                            "trigger_selector": cand["selector"],
                            "region": cand["region"],
                            "transition_kind": "js_navigation",
                            "target_url": after_url,
                            "target_local_route": local_target,
                            "structure_hash": after_hash,
                            "action_count": len(after_snap.get("actions") or []),
                            "new_labels_sample": new_labels[:6],
                        }
                    )
                if same_site and not auth_wall and after_url_base not in seen_disc_urls:
                    seen_disc_urls.add(after_url_base)
                    discovered_links.append(
                        {
                            "url": after_url_base,
                            "label": cand["label"],
                            "route_family": fam_target,
                            "region": cand["region"],
                            "is_parameterized": "{" in fam_target,
                            "safety_tag": None,
                            "source": "in_page_js_click",
                        }
                    )
                # Restore back to landed_url so subsequent probes run cleanly
                try:
                    if opened_new_tab:
                        worker.close_tab(session_id)
                    else:
                        worker.goto(session_id, landed_url)
                        need_re_snapshot = True
                except Exception:
                    break
            else:
                changed = (
                    after_hash != before_hash
                    or after_text_sig != before_text_sig
                    or len(new_labels) >= 1
                )
                if changed:
                    sig = ("in_page_update", after_hash, after_text_sig)
                    if sig not in seen_state_sigs:
                        seen_state_sigs.add(sig)
                        state_id = f"{route_id[:44]}_p{idx + 1}"
                        shot_meta: dict[str, Any] | None = None
                        if not cand.get("is_chrome"):
                            try:
                                shot_meta = worker.capture_in_page_screenshot(
                                    session_id,
                                    state_id=state_id,
                                )
                            except Exception:
                                shot_meta = None
                        state_entry: dict[str, Any] = {
                            "state_id": state_id,
                            "trigger_label": cand["label"],
                            "trigger_selector": cand["selector"],
                            "region": cand["region"],
                            "transition_kind": "in_page_update",
                            "target_url": landed_url,
                            "target_local_route": canonical_local_route(landed_url, seed_url=self.cfg.seed_url),
                            "structure_hash": after_hash,
                            "action_count": len(after_snap.get("actions") or []),
                            "new_labels_sample": new_labels[:6],
                        }
                        if shot_meta is not None:
                            state_entry["screenshot_path"] = shot_meta["path"]
                            state_entry["screenshot_bytes"] = shot_meta["bytes"]
                            try:
                                routes_dir = self.cfg.evidence_dir / "authorized-browser-export" / "routes"
                                _atomic_write_json(
                                    routes_dir / f"{state_id}.in-page.json",
                                    {
                                        "schema_version": 1,
                                        "state_id": state_id,
                                        "parent_route_id": route_id,
                                        "url": landed_url,
                                        "trigger_label": cand["label"],
                                        "trigger_selector": cand["selector"],
                                        "new_labels": new_labels[:30],
                                        "action_count": len(after_snap.get("actions") or []),
                                        "text_preview": str(after_snap.get("body_text") or "")[:3000],
                                    },
                                )
                            except Exception:
                                pass
                        in_page_states.append(state_entry)

                        # Recursive L2 -> L3 probe inside newly revealed modals/drawers/tabs
                        if self.cfg.probe_l2_depth >= 2 and not cand.get("is_chrome") and len(new_labels) >= 2:
                            new_label_set = set(new_labels)
                            l2_cands: list[dict[str, Any]] = []
                            for a2 in after_snap.get("actions") or []:
                                if not isinstance(a2, dict):
                                    continue
                                lbl2 = str(a2.get("label") or a2.get("text") or "").strip()
                                sel2 = str(a2.get("selector") or "").strip()
                                if not lbl2 or not sel2 or lbl2 not in new_label_set:
                                    continue
                                if classify_web_risk_control(a2) is not None:
                                    continue
                                tag2 = str(a2.get("tag") or "").lower()
                                role2 = str(a2.get("role") or "").lower()
                                if tag2 in ("input", "textarea", "select"):
                                    continue
                                if tag2 in ("button", "a", "li", "div", "span") or role2 in ("tab", "button", "menuitem"):
                                    l2_cands.append({"selector": sel2, "label": lbl2[:60], "region": cand["region"]})
                                if len(l2_cands) >= 2:
                                    break
                            for l2_idx, l2c in enumerate(l2_cands):
                                try:
                                    l2_state = worker.action(session_id, action="click", selector=l2c["selector"], timeout_ms=2_000)
                                    l2_url = str(l2_state.get("url") or landed_url)
                                    l2_snap = worker.snapshot(session_id, max_actions=200)
                                    l2_hash = compute_dom_structure_hash(l2_snap, seed_url=self.cfg.seed_url)
                                    l2_text_sig = hashlib.sha1(str(l2_snap.get("body_text") or "")[:3000].encode("utf-8")).hexdigest()[:12]
                                    l2_sig = ("in_page_l3", l2_hash, l2_text_sig)
                                    if l2_hash != after_hash and l2_sig not in seen_state_sigs:
                                        seen_state_sigs.add(l2_sig)
                                        l3_id = f"{state_id[:38]}_l3_{l2_idx + 1}"
                                        l3_shot = worker.capture_in_page_screenshot(session_id, state_id=l3_id)
                                        in_page_states.append(
                                            {
                                                "state_id": l3_id,
                                                "parent_state_id": state_id,
                                                "depth": 3,
                                                "trigger_label": f"{cand['label']} -> {l2c['label']}",
                                                "trigger_selector": l2c["selector"],
                                                "action_path": [
                                                    {"action": "click", "selector": cand["selector"], "label": cand["label"]},
                                                    {"action": "click", "selector": l2c["selector"], "label": l2c["label"]},
                                                ],
                                                "region": l2c["region"],
                                                "transition_kind": "in_page_l3_update",
                                                "target_url": l2_url,
                                                "target_local_route": canonical_local_route(l2_url, seed_url=self.cfg.seed_url),
                                                "structure_hash": l2_hash,
                                                "action_count": len(l2_snap.get("actions") or []),
                                                "screenshot_path": l3_shot["path"],
                                                "screenshot_bytes": l3_shot["bytes"],
                                            }
                                        )
                                    if bool(l2_state.get("opened_new_tab")):
                                        worker.close_tab(session_id)
                                    elif urllib.parse.urldefrag(l2_url).url != before_url_base:
                                        worker.goto(session_id, landed_url)
                                        need_re_snapshot = True
                                        break
                                except Exception:
                                    continue
                    # Harvest any links revealed inside the opened tab/modal/drawer
                    for lk in _candidate_internal_links(
                        after_snap,
                        source_url=landed_url,
                        seed_url=self.cfg.seed_url,
                        extra_allowed_hosts=self.cfg.extra_allowed_hosts,
                    ):
                        if lk["safety_tag"] or lk.get("is_seo_noise"):
                            continue
                        if lk["url"] not in seen_disc_urls:
                            seen_disc_urls.add(lk["url"])
                            lk_copy = dict(lk)
                            lk_copy["source"] = "in_page_dom_reveal"
                            discovered_links.append(lk_copy)
                if opened_new_tab:
                    try:
                        worker.close_tab(session_id)
                    except Exception:
                        break

        # Safe hover-menu discovery on top_bar / sidebar nav triggers (reveals hidden dropdown links)
        if self.cfg.probe_hover_menus:
            hover_cands: list[dict[str, Any]] = []
            for act in live_snap.get("actions") or []:
                if not isinstance(act, dict):
                    continue
                sel = str(act.get("selector") or "").strip()
                lbl = str(act.get("label") or act.get("text") or "").strip()
                if not sel or not lbl:
                    continue
                if classify_web_risk_control(act) is not None:
                    continue
                reg = _infer_web_region(act.get("bbox"), viewport_w=self.cfg.viewport_width, viewport_h=self.cfg.viewport_height)
                if reg in ("top_bar", "sidebar") and (seen_chrome_labels is None or f"hover:{lbl.lower()[:32]}" not in seen_chrome_labels):
                    hover_cands.append({"selector": sel, "label": lbl[:48], "region": reg})
                if len(hover_cands) >= 2:
                    break
            for hc in hover_cands:
                if seen_chrome_labels is not None:
                    seen_chrome_labels.add(f"hover:{hc['label'].lower()[:32]}")
                try:
                    worker.action(session_id, action="hover", selector=hc["selector"], timeout_ms=1_500)
                    h_snap = worker.snapshot(session_id, max_actions=240)
                    for lk in _candidate_internal_links(
                        h_snap,
                        source_url=landed_url,
                        seed_url=self.cfg.seed_url,
                        extra_allowed_hosts=self.cfg.extra_allowed_hosts,
                    ):
                        if lk["safety_tag"] or lk.get("is_seo_noise"):
                            continue
                        if lk["url"] not in seen_disc_urls:
                            seen_disc_urls.add(lk["url"])
                            lk_copy = dict(lk)
                            lk_copy["source"] = "hover_menu_reveal"
                            discovered_links.append(lk_copy)
                except Exception:
                    continue

        return in_page_states, discovered_links

    def _execute_action_path_recaptures(
        self,
        worker: BrowserWorker,
        session_id: str,
    ) -> list[dict[str, Any]]:
        """Replay explicit `{url, state_id, steps: [{action, selector, label, value}]}` action paths
        to recapture non-URL modals, drawers, hover menus, tabs, or filtered views deterministically.
        """
        results: list[dict[str, Any]] = []
        if not self.cfg.recapture_action_paths:
            return results
        routes_dir = self.cfg.evidence_dir / "authorized-browser-export" / "routes"
        routes_dir.mkdir(parents=True, exist_ok=True)
        for idx, spec in enumerate(self.cfg.recapture_action_paths):
            if not isinstance(spec, dict):
                continue
            target_url = str(spec.get("url") or "").strip()
            steps = list(spec.get("steps") or [])
            if not target_url or not steps:
                continue
            state_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(spec.get("state_id") or f"actpath_{idx + 1}"))[:56]
            try:
                worker.goto(session_id, target_url)
                executed: list[dict[str, Any]] = []
                for step in steps[:8]:
                    if not isinstance(step, dict):
                        continue
                    act_kind = str(step.get("action") or "click").strip().lower()
                    if act_kind not in ("click", "hover", "fill", "press", "scroll", "select"):
                        continue
                    sel = str(step.get("selector") or "").strip()
                    want_lbl = str(step.get("label") or "").strip()
                    if want_lbl and classify_web_risk_control({"label": want_lbl}) is not None:
                        raise BrowserWorkerError(f"blocked risk-gated action_path step: {want_lbl}")
                    if not sel and want_lbl:
                        snap = worker.snapshot(session_id, max_actions=300)
                        for a in snap.get("actions") or []:
                            albl = str(a.get("label") or a.get("text") or "").strip()
                            if albl and (albl == want_lbl or want_lbl in albl):
                                if classify_web_risk_control(a) is None:
                                    sel = str(a.get("selector") or "").strip()
                                    break
                    if act_kind == "scroll":
                        worker.action(session_id, action="scroll", value=str(step.get("value") or "600"), timeout_ms=2_500)
                    elif sel:
                        val = str(step.get("value") or "")
                        worker.action(session_id, action=act_kind, selector=sel, value=val, timeout_ms=3_000)
                    else:
                        continue
                    executed.append({"action": act_kind, "selector": sel, "label": want_lbl})
                after_snap = worker.snapshot(session_id, max_actions=260)
                shot_meta = worker.capture_in_page_screenshot(session_id, state_id=state_id)
                rec = {
                    "state_id": state_id,
                    "url": str(after_snap.get("url") or target_url),
                    "requested_url": target_url,
                    "canonical_local_route": canonical_local_route(target_url, seed_url=self.cfg.seed_url),
                    "executed_steps": executed,
                    "action_count": len(after_snap.get("actions") or []),
                    "screenshot_path": shot_meta["path"],
                    "screenshot_bytes": shot_meta["bytes"],
                    "status": "ok",
                }
                _atomic_write_json(routes_dir / f"{state_id}.in-page.json", rec)
                results.append(rec)
            except Exception as exc:
                results.append({"state_id": state_id, "requested_url": target_url, "status": "error", "error": str(exc)[:200]})
        return results

    def scan(self) -> dict[str, Any]:
        t0 = time.monotonic()
        self.cfg.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.graph_dir.mkdir(parents=True, exist_ok=True)
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)

        ckpt = self._load_checkpoint()
        visited_urls: set[str] = set(ckpt.get("visited_urls") or [])
        family_counts: dict[str, int] = {str(k): int(v) for k, v in (ckpt.get("family_counts") or {}).items()}
        captured_records: list[dict[str, Any]] = list(ckpt.get("captured_records") or [])
        used_route_ids: set[str] = {str(r.get("route_id") or "") for r in captured_records if r.get("route_id")}
        seen_dom_hashes: set[str] = set(ckpt.get("seen_dom_hashes") or [])
        seen_families: set[str] = set(family_counts.keys())

        # On --resume, re-queue previously auth-gated URLs so newly logged-in sessions unlock them!
        prior_auth_urls = list(ckpt.get("auth_gated_urls") or [])
        for u in prior_auth_urls:
            visited_urls.discard(u)

        recapture_urls = [u.strip() for u in self.cfg.recapture_urls if str(u).strip()]
        recapture_set = set(recapture_urls)
        for u in recapture_urls:
            visited_urls.discard(u)

        # Queue items: (priority, depth, url, parent_route_id, label)
        # Lower priority number runs first: 0=root, 1=recapture/auth_resume, 2=primary nav/JS discovery, 3=content representative
        queue: list[tuple[int, int, str, str | None, str]] = []
        queued_urls: set[str] = set()
        if self.cfg.seed_url not in visited_urls:
            queue.append((0, 0, self.cfg.seed_url, None, "Home"))
            queued_urls.add(self.cfg.seed_url)
        for u in recapture_urls:
            if u not in queued_urls:
                queue.append((1, 1, u, "home", "targeted_recapture"))
                queued_urls.add(u)
        for u in prior_auth_urls:
            if u not in queued_urls:
                queue.append((1, 1, u, "home", "auth_resume"))
                queued_urls.add(u)
        if self.cfg.resume and not recapture_urls:
            for item in ckpt.get("pending_frontier") or []:
                if isinstance(item, (list, tuple)) and len(item) >= 3:
                    p_val, d_val, u_val = int(item[0]), int(item[1]), str(item[2])
                    pr_val = str(item[3]) if len(item) > 3 and item[3] is not None else None
                    lbl_val = str(item[4]) if len(item) > 4 else "resume_frontier"
                    if u_val and u_val not in visited_urls and u_val not in queued_urls:
                        queue.append((p_val, d_val, u_val, pr_val, lbl_val))
                        queued_urls.add(u_val)

        storage_path = self.cfg.storage_state_path
        if storage_path is None or not storage_path.is_file():
            storage_path = self.graph_dir / ".anonymous-storage-state.json"
            if not storage_path.exists():
                _atomic_write_json(storage_path, {"cookies": [], "origins": []})

        worker = BrowserWorker(
            source_url=self.cfg.seed_url,
            storage_state=storage_path,
            artifact_root=self.cfg.evidence_dir,
            extra_allowed_hosts=self.cfg.extra_allowed_hosts,
            headless=self.cfg.headless,
            cdp_url=self.cfg.cdp_url or None,
        )
        pages_scanned_this_run = 0
        auth_gated_now: list[str] = []
        session_id: str | None = None
        do_in_page = bool(self.cfg.probe_in_page or self.cfg.converge)
        zero_gain_streak = 0
        js_discovered_routes_total = int(ckpt.get("js_discovered_routes_total") or 0) if self.cfg.resume else 0
        stop_reason = ""
        probed_chrome_labels: set[str] = set(ckpt.get("probed_chrome_labels") or []) if self.cfg.resume else set()
        failed_family_counts: dict[str, int] = {}
        path_query_counts: dict[str, int] = {}
        folded_slug_prefixes: set[str] = set(ckpt.get("folded_slug_prefixes") or [])
        prefix_layout_counts: dict[tuple[str, str], int] = {}
        for fam_k, fam_cnt in family_counts.items():
            if "?" in fam_k:
                base_p = fam_k.split("?", 1)[0]
                path_query_counts[base_p] = path_query_counts.get(base_p, 0) + fam_cnt
        ok_captured_count = sum(1 for r in captured_records if r.get("status") == "ok")
        max_query_variants_per_path = max(2, self.cfg.max_family_deep)

        def _is_family_capped(fam: str, *, depth_val: int, url_val: str) -> bool:
            if depth_val <= 0 or url_val in recapture_set:
                return False
            scope = classify_route_scope(fam, url_val)
            if scope["category"] == "external_auth":
                return True
            cap_limit = 1 if scope["tier"] == "boundary" else self.cfg.max_family_deep
            if family_counts.get(fam, 0) >= cap_limit:
                return True
            if failed_family_counts.get(fam, 0) >= cap_limit:
                return True
            if "?" in fam:
                base_p = fam.split("?", 1)[0]
                if path_query_counts.get(base_p, 0) >= max_query_variants_per_path:
                    return True
            parent_pref, _seg_cnt = _slug_parent_prefix(fam)
            if parent_pref and parent_pref in folded_slug_prefixes:
                return True
            return False

        try:
            opened = worker.open_session(
                kind="source",
                url=self.cfg.seed_url,
                width=self.cfg.viewport_width,
                height=self.cfg.viewport_height,
            )
            session_id = opened["session_id"]

            while queue and ok_captured_count < self.cfg.max_pages:
                queue.sort(key=lambda x: (x[0], x[1]))
                prio, depth, target_url, parent_rid, label = queue.pop(0)
                if target_url in visited_urls:
                    continue

                est_local = canonical_local_route(target_url, seed_url=self.cfg.seed_url)
                est_family = normalize_route_family(est_local)
                if _is_family_capped(est_family, depth_val=depth, url_val=target_url):
                    continue

                visited_urls.add(target_url)
                existing_idx: int | None = None
                if target_url in recapture_set:
                    for _i, _rec in enumerate(captured_records):
                        if (
                            str(_rec.get("canonical_local_route") or "") == est_local
                            and str(_rec.get("route_id") or "")
                        ):
                            existing_idx = _i
                            break
                if existing_idx is not None:
                    route_id = str(captured_records[existing_idx]["route_id"])
                else:
                    route_id = _safe_route_id(est_local, used_route_ids)
                used_route_ids.add(route_id)

                try:
                    if pages_scanned_this_run > 0 or target_url != self.cfg.seed_url:
                        worker.goto(session_id, target_url)
                    cap = worker.capture(
                        session_id,
                        route_id=route_id,
                        max_actions=400 if depth <= 1 else 260,
                        max_assets=180 if depth <= 1 else 120,
                        scroll_lazy=(depth <= 1),
                    )
                except Exception as exc:
                    failed_family_counts[est_family] = failed_family_counts.get(est_family, 0) + 1
                    captured_records.append(
                        {
                            "route_id": route_id,
                            "requested_url": target_url,
                            "source_url": target_url,
                            "canonical_local_route": est_local,
                            "route_family": est_family,
                            "depth": depth,
                            "parent_route_id": parent_rid,
                            "label": label,
                            "auth_redirect_detected": False,
                            "is_blank": False,
                            "status": "error",
                            "error": str(exc),
                        }
                    )
                    continue

                pages_scanned_this_run += 1
                ok_captured_count += 1
                landed_url = str(cap.get("source_url") or target_url)
                landed_local = str(cap.get("canonical_local_route") or est_local)
                landed_family = normalize_route_family(landed_local)
                req_path = urllib.parse.urlsplit(target_url).path.rstrip("/") or "/"
                land_path = urllib.parse.urlsplit(landed_url).path.rstrip("/") or "/"
                explicit_auth_page = (req_path == land_path) and is_auth_redirect(target_url)
                auth_wall = (
                    False
                    if explicit_auth_page
                    else (
                        bool(cap.get("auth_redirect_detected"))
                        or is_auth_redirect(landed_url, requested_url=target_url)
                    )
                )
                is_new_family = False
                if auth_wall:
                    auth_gated_now.append(target_url)
                else:
                    is_new_family = landed_family not in seen_families
                    seen_families.add(landed_family)
                    family_counts[landed_family] = family_counts.get(landed_family, 0) + 1
                    if est_family != landed_family:
                        family_counts[est_family] = family_counts.get(est_family, 0) + 1
                    if "?" in landed_family:
                        base_p = landed_family.split("?", 1)[0]
                        path_query_counts[base_p] = path_query_counts.get(base_p, 0) + 1
                    elif "?" in est_family:
                        base_p = est_family.split("?", 1)[0]
                        path_query_counts[base_p] = path_query_counts.get(base_p, 0) + 1

                snap = json.loads(Path(cap["snapshot_path"]).read_text(encoding="utf-8"))
                # Transient loading settle retry: if the first snapshot caught a spinner / "Fetching metadata..."
                # placeholder, wait briefly and re-capture once so we archive settled content instead of white loading frames.
                initial_cq = classify_source_snapshot_quality(
                    snap,
                    url=landed_url,
                    site_id=self.cfg.site_id,
                    captured_headed=not self.cfg.headless,
                )
                if initial_cq.get("is_transient_loading") and not auth_wall:
                    try:
                        time.sleep(2.5)
                        cap_retry = worker.capture(
                            session_id,
                            route_id=route_id,
                            max_actions=400 if depth <= 1 else 260,
                            max_assets=180 if depth <= 1 else 120,
                            scroll_lazy=(depth <= 1),
                        )
                        snap_retry = json.loads(Path(cap_retry["snapshot_path"]).read_text(encoding="utf-8"))
                        cap = cap_retry
                        snap = snap_retry
                    except Exception:
                        pass
                snap["requested_url"] = target_url
                snap["auth_redirect_detected"] = auth_wall
                dom_hash = compute_dom_structure_hash(snap, seed_url=self.cfg.seed_url)
                is_new_dom_hash = (not auth_wall) and (dom_hash not in seen_dom_hashes)
                if not auth_wall:
                    seen_dom_hashes.add(dom_hash)
                    # Dynamic DOM-guided slug-prefix folding:
                    # When sibling slug paths under the same parent prefix share an identical
                    # DOM layout signature (e.g. /flights/airports/pek & /flights/airports/sha,
                    # /guides/community/beijing & /guides/community/shanghai), fold the prefix
                    # automatically so human-readable slug collections converge without regex hacks.
                    parent_pref, seg_cnt = _slug_parent_prefix(landed_local)
                    if parent_pref and depth >= 1 and "?" not in landed_local:
                        layout_sig = compute_prefix_layout_signature(snap, parent_prefix=parent_pref)
                        pkey = (parent_pref, layout_sig)
                        prefix_layout_counts[pkey] = prefix_layout_counts.get(pkey, 0) + 1
                        fold_threshold = (
                            self.cfg.max_family_deep
                            if seg_cnt >= 3
                            else max(4, self.cfg.max_family_deep * 2)
                        )
                        if prefix_layout_counts[pkey] >= fold_threshold:
                            folded_slug_prefixes.add(parent_pref)

                in_page_states: list[dict[str, Any]] = []
                in_page_links: list[dict[str, Any]] = []
                landed_scope_pre = classify_route_scope(landed_local, landed_url)
                if do_in_page and not auth_wall and self.cfg.max_in_page_probes_per_page > 0:
                    if depth == 0:
                        page_probe_budget = max(self.cfg.max_in_page_probes_per_page, 6)
                    elif depth == 1 and landed_scope_pre["tier"] == "core":
                        # 1-hop safe UI expansion (tabs/dropdowns/modals) on representative P0 core pages
                        page_probe_budget = max(self.cfg.max_in_page_probes_per_page, 4)
                    elif landed_scope_pre["tier"] == "boundary":
                        page_probe_budget = 0
                    else:
                        page_probe_budget = self.cfg.max_in_page_probes_per_page
                    if page_probe_budget > 0:
                        in_page_states, in_page_links = self._probe_in_page_interactions(
                            worker,
                            session_id,
                            landed_url=landed_url,
                            route_id=route_id,
                            max_probes=page_probe_budget,
                            seen_chrome_labels=probed_chrome_labels,
                        )
                if in_page_states:
                    snap["in_page_states"] = in_page_states
                cq = classify_source_snapshot_quality(
                    snap,
                    url=landed_url,
                    site_id=self.cfg.site_id,
                    captured_headed=not self.cfg.headless,
                )
                snap["capture_quality"] = cq["quality"]
                snap["captured_headed"] = not self.cfg.headless
                if cq["reason"]:
                    snap["capture_quality_reason"] = cq["reason"]
                _atomic_write_json(Path(cap["snapshot_path"]), snap)

                landed_scope = classify_route_scope(landed_local, landed_url)
                is_boundary_page = depth >= 1 and landed_scope["tier"] == "boundary"
                new_record = {
                    "route_id": route_id,
                    "requested_url": target_url,
                    "source_url": landed_url,
                    "canonical_local_route": landed_local,
                    "route_family": landed_family,
                    "scope_tier": landed_scope["tier"],
                    "scope_category": landed_scope["category"],
                    "gate_priority": landed_scope["gate_priority"],
                    "depth": depth,
                    "parent_route_id": parent_rid,
                    "label": label,
                    "auth_redirect_detected": auth_wall,
                    "capture_quality": cq["quality"],
                    "qr_only_boundary": cq["is_qr_boundary"],
                    "headless_degraded": cq["is_headless_degraded"],
                    "quality_reason": cq["reason"],
                    "captured_headed": not self.cfg.headless,
                    "inline_svg_count": int(cap.get("inline_svg_count") or 0),
                    "asset_count": int(cap.get("asset_count") or 0),
                    "action_count": int(cap.get("action_count") or 0),
                    "in_page_states_count": len(in_page_states),
                    "is_blank": (not cq["is_qr_boundary"]) and int(cap.get("action_count") or 0) == 0 and len(str(snap.get("title") or "")) == 0,
                    "status": "ok",
                }
                if existing_idx is not None and 0 <= existing_idx < len(captured_records):
                    captured_records[existing_idx] = new_record
                else:
                    captured_records.append(new_record)

                js_added_this_page = 0
                # Enqueue newly discovered same-site links (respecting depth, boundary scope & family caps).
                # Never recursively expand children of P1 boundary pages (marketing/legal/help/OAuth) at depth >= 1
                # so crawl budgets stay focused on the core product workspace.
                if not auth_wall and not is_boundary_page and depth < self.cfg.max_depth:
                    links = _candidate_internal_links(
                        snap,
                        source_url=landed_url,
                        seed_url=self.cfg.seed_url,
                        extra_allowed_hosts=self.cfg.extra_allowed_hosts,
                    )
                    for lk in links:
                        if lk["safety_tag"]:
                            # Never navigate irreversible risk controls
                            continue
                        if lk.get("is_seo_noise") and lk["url"] not in recapture_set:
                            # Never burn crawl budget on SEO sitemaps / friend-link directories / legal footers
                            continue
                        if lk["url"] in visited_urls or lk["url"] in queued_urls:
                            continue
                        if _is_family_capped(lk["route_family"], depth_val=depth + 1, url_val=lk["url"]):
                            continue
                        lk_scope = classify_route_scope(lk["route_family"], lk["url"])
                        if lk_scope["tier"] == "boundary":
                            next_prio = 5
                        else:
                            next_prio = 2 if lk["region"] in ("top_bar", "sidebar", "bottom_tab") or not lk["is_parameterized"] else 3
                        queue.append((next_prio, depth + 1, lk["url"], route_id, lk["label"]))
                        queued_urls.add(lk["url"])

                    for jlk in in_page_links:
                        if jlk.get("safety_tag") or jlk.get("is_seo_noise"):
                            continue
                        jurl = str(jlk.get("url") or "")
                        if not jurl or jurl in visited_urls or jurl in queued_urls:
                            continue
                        jfam = str(jlk.get("route_family") or "")
                        if jfam and _is_family_capped(jfam, depth_val=depth + 1, url_val=jurl):
                            continue
                        queue.append((2, depth + 1, jurl, route_id, str(jlk.get("label") or "js_route")))
                        queued_urls.add(jurl)
                        js_added_this_page += 1
                        js_discovered_routes_total += 1

                # Track information gain for natural convergence
                has_gain = is_new_family or is_new_dom_hash or bool(in_page_states) or js_added_this_page > 0
                if has_gain:
                    zero_gain_streak = 0
                else:
                    zero_gain_streak += 1

                # Persist live checkpoint after every page (including uncapped pending frontier for seamless --resume)
                live_pending: list[list[Any]] = []
                seen_pend: set[str] = set()
                for qp, qd, qu, qpr, qlbl in queue:
                    if qu in visited_urls or qu in seen_pend:
                        continue
                    qfam = normalize_route_family(canonical_local_route(qu, seed_url=self.cfg.seed_url))
                    if _is_family_capped(qfam, depth_val=qd, url_val=qu):
                        continue
                    seen_pend.add(qu)
                    live_pending.append([qp, qd, qu, qpr, qlbl])
                _atomic_write_json(
                    self.checkpoint_path,
                    {
                        "schema_version": 1,
                        "site_id": self.cfg.site_id,
                        "seed_url": self.cfg.seed_url,
                        "updated_at_epoch": time.time(),
                        "visited_urls": sorted(visited_urls),
                        "family_counts": family_counts,
                        "folded_slug_prefixes": sorted(folded_slug_prefixes),
                        "probed_chrome_labels": sorted(probed_chrome_labels),
                        "js_discovered_routes_total": js_discovered_routes_total,
                        "pending_frontier": live_pending,
                        "seen_dom_hashes": sorted(seen_dom_hashes),
                        "auth_gated_urls": sorted(set(auth_gated_now)),
                        "captured_records": captured_records,
                    },
                )

                if self.cfg.converge and zero_gain_streak >= self.cfg.max_zero_gain_streak:
                    has_pending_high_prio = any(
                        p <= 2
                        and u not in visited_urls
                        and not _is_family_capped(
                            normalize_route_family(canonical_local_route(u, seed_url=self.cfg.seed_url)),
                            depth_val=d,
                            url_val=u,
                        )
                        for p, d, u, _pr, _lbl in queue
                    )
                    if not has_pending_high_prio:
                        stop_reason = "zero_gain_converged"
                        break
            action_path_results = self._execute_action_path_recaptures(worker, session_id)
        finally:
            if session_id:
                try:
                    worker.close_session(session_id)
                except Exception:
                    pass
            worker.close()

        remaining_frontier: list[str] = []
        seen_rem: set[str] = set()
        for _p, d, u, _pr, _lbl in queue:
            if u in visited_urls or u in seen_rem:
                continue
            fam = normalize_route_family(canonical_local_route(u, seed_url=self.cfg.seed_url))
            if _is_family_capped(fam, depth_val=d, url_val=u):
                continue
            seen_rem.add(u)
            remaining_frontier.append(u)

        if not stop_reason:
            stop_reason = "frontier_exhausted" if not remaining_frontier else "budget_cap_hit"

        convergence_meta = {
            "stop_reason": stop_reason,
            "remaining_frontier_count": len(remaining_frontier),
            "remaining_frontier_sample": remaining_frontier[:12],
            "folded_slug_prefixes": sorted(folded_slug_prefixes),
            "js_discovered_routes_total": js_discovered_routes_total,
            "converge_mode": bool(self.cfg.converge),
            "in_page_probing_enabled": do_in_page,
            "zero_gain_streak_at_stop": zero_gain_streak,
        }

        summary = export_evidence_dir_to_dsw_graph(
            self.cfg.evidence_dir,
            self.graph_dir,
            site_id=self.cfg.site_id,
            display_name=self.cfg.display_name,
            seed_url=self.cfg.seed_url,
            convergence_meta=convergence_meta,
        )
        if self.cfg.dsw_graph_out is not None and self.cfg.dsw_graph_out.resolve() != self.graph_dir.resolve():
            export_evidence_dir_to_dsw_graph(
                self.cfg.evidence_dir,
                self.cfg.dsw_graph_out,
                site_id=self.cfg.site_id,
                display_name=self.cfg.display_name,
                seed_url=self.cfg.seed_url,
                convergence_meta=convergence_meta,
            )

        summary["elapsed_seconds"] = round(time.monotonic() - t0, 2)
        summary["pages_scanned_this_run"] = pages_scanned_this_run
        summary["auth_gated_urls"] = sorted(set(auth_gated_now))
        summary["checkpoint_path"] = str(self.checkpoint_path)
        summary["convergence"] = convergence_meta
        summary["action_path_recaptures"] = locals().get("action_path_results") or []
        return summary


def run_login_bridge(
    *,
    url: str,
    storage_state_path: Path,
    viewport_width: int = 1440,
    viewport_height: int = 1000,
) -> dict[str, Any]:
    """Open a headed Chromium login window so the user can authenticate manually,
    continuously auto-saving Playwright storage_state every 2.5s (without printing
    any cookies or secrets) until the window is closed or terminated.
    """
    import sys as _sys
    from playwright.sync_api import sync_playwright

    storage_state_path.parent.mkdir(parents=True, exist_ok=True)
    final_url = url
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        ctx_kwargs: dict[str, Any] = {"viewport": {"width": viewport_width, "height": viewport_height}}
        if storage_state_path.exists():
            ctx_kwargs["storage_state"] = str(storage_state_path)
        context = browser.new_context(**ctx_kwargs)
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        print(
            f"[login-bridge] Headed Chromium opened at {url}.\n"
            f"[login-bridge] Auto-saving authenticated session to {storage_state_path} every 2.5s.\n"
            f"[login-bridge] Sign in directly in the window (you may leave it open or close it when done).",
            flush=True,
        )
        if _sys.stdin is not None and _sys.stdin.isatty():
            try:
                input()
            except EOFError:
                pass
            try:
                context.storage_state(path=str(storage_state_path))
                final_url = page.url
            except Exception:
                pass
        else:
            # Daemon / non-TTY mode: keep window open and continuously sync storage_state
            while browser.is_connected() and len(context.pages) > 0:
                try:
                    active_page = context.pages[-1]
                    final_url = active_page.url or final_url
                    context.storage_state(path=str(storage_state_path))
                    active_page.wait_for_timeout(2_500)
                except Exception:
                    break
        try:
            browser.close()
        except Exception:
            pass
    return {
        "ok": True,
        "saved_to": str(storage_state_path),
        "final_url_origin": urllib.parse.urlsplit(final_url).netloc,
        "secrets_printed": False,
    }
