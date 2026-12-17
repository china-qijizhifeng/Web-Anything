#!/usr/bin/env python3
"""Deterministic Android APK (Screenshot + uiautomator XML) vs Mobile Web Candidate Diff.

Bridges Android native/CRN APK captures into WebAnything's Coupled Pipeline & Synthetic Visual
Verifier stack so mobile mirrors are audited with the exact same deterministic evidence packet
as Web-to-Web mirrors:
- Reuses `preflight_visual_diff.compare_screenshots` (12x12 patch SSIM, Pixel Similarity, 4x4 grid
  Top-K red-box localization & annotated side-by-side PNGs).
- Parses Android `uiautomator` XML to extract deduplicated visible text, visible interactive
  control count, and viewport-normalized element geometry (`media`/`text`/`control`/`container`).
- Reuses `preflight_visual_diff.compute_text_f1` & `BOILERPLATE_RE` for Text Token F1, missing/extra
  tokens, control delta / bloat detection, and meta-copy leak scanning.
- Reuses `webanything.synthetic_visual.compare_geometry` + `GEOMETRY_SCRIPT` to score 24x24 layout
  geometry, density, columns, spacing, and `source_fidelity` composite gate against Android UI bounds.

Writes schema-compatible `preflight-diff.json` + `preflight-diff-<stem>.png` outside the candidate.
"""

from __future__ import annotations

import argparse
import contextlib
import html as html_lib
import io
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw
from werkzeug.serving import make_server

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from preflight_visual_diff import (
    BOILERPLATE_RE,
    _is_loopback,
    _load_flask_app,
    compare_screenshots,
    compute_text_f1,
)
from surface_lite_crawler import detect_apk_popup_overlay
from webanything.synthetic_visual import GEOMETRY_SCRIPT, compare_geometry, validate_geometry
from webanything.synthetic_visual_verify import SOURCE_FIDELITY_MINIMUMS, SOURCE_FIDELITY_WEIGHTS


BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
PUA_RE = re.compile(r"[\ue000-\uf8ff\U000f0000-\U0010ffff]+")
INTERNAL_DESC_RE = re.compile(
    r"^(?:car_testid_|tab_item_|gs_|pick_|c_car_trace|hotel_inquiery|inquire main|flight way|"
    r"uc_ctriphome|ctriphome|navigation$|image$|头像$|\d{5,}$)",
    re.IGNORECASE,
)


def _parse_bounds(raw: str) -> tuple[int, int, int, int] | None:
    m = BOUNDS_RE.match(raw or "")
    if not m:
        return None
    x0, y0, x1, y1 = map(int, m.groups())
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _clean_text(raw: str, *, is_desc: bool = False) -> str:
    txt = PUA_RE.sub("", raw or "").strip()
    txt = re.sub(r"\s+", " ", txt)
    if not txt:
        return ""
    if is_desc and INTERNAL_DESC_RE.search(txt):
        return ""
    return txt


def _classify_android_node(el: ET.Element, text: str) -> str:
    cls = (el.attrib.get("class") or "").lower()
    clickable = el.attrib.get("clickable") == "true"
    if any(k in cls for k in ("imageview", "imagebutton", "videoview", "surfaceview")):
        return "media"
    if any(k in cls for k in ("edittext", "button", "switch", "checkbox", "radiobutton", "togglebutton", "spinner")):
        return "control"
    if "textview" in cls:
        return "control" if clickable else "text"
    if clickable:
        return "control"
    return "container"


def parse_uiautomator_xml(
    xml_path: Path,
    *,
    img_width: int,
    img_height: int,
    crop_top_px: int,
    crop_bottom_px: int,
) -> dict[str, Any]:
    """Extract visible text, interactive controls, and synthetic_visual geometry from uiautomator XML."""
    root = ET.parse(xml_path).getroot()
    vp_h = max(1, crop_bottom_px - crop_top_px)
    vp_w = max(1, img_width)

    # First collect all leaf/text node texts so parent containers with duplicate content-desc are skipped.
    descendant_texts: dict[int, set[str]] = {}

    def _collect_desc(node: ET.Element) -> set[str]:
        acc: set[str] = set()
        t = _clean_text(node.attrib.get("text") or "")
        if t:
            acc.add(t)
        for child in node:
            acc.update(_collect_desc(child))
        descendant_texts[id(node)] = acc
        return acc

    _collect_desc(root)

    visible_texts: list[str] = []
    seen_text_boxes: list[tuple[str, int, int, int, int]] = []
    clickable_boxes: list[tuple[int, int, int, int]] = []
    geom_elements: list[dict[str, Any]] = []

    for el in root.iter("node"):
        if el.attrib.get("package") == "com.android.systemui":
            continue
        b = _parse_bounds(el.attrib.get("bounds") or "")
        if not b:
            continue
        x0, y0, x1, y1 = b
        # Clip to cropped app viewport
        cy0 = max(crop_top_px, y0)
        cy1 = min(crop_bottom_px, y1)
        cx0 = max(0, x0)
        cx1 = min(vp_w, x1)
        if cx1 - cx0 < 4 or cy1 - cy0 < 4:
            continue

        ry0 = cy0 - crop_top_px
        ry1 = cy1 - crop_top_px
        rw = cx1 - cx0
        rh = ry1 - ry0

        raw_text = _clean_text(el.attrib.get("text") or "")
        raw_desc = _clean_text(el.attrib.get("content-desc") or "", is_desc=True)
        chosen_text = raw_text
        if not chosen_text and raw_desc:
            # Only fall back to content-desc on leaf nodes with no descendant visible text,
            # and filter out non-visible Android QA/telemetry IDs, generic "image" placeholders,
            # numeric view tags, and screen-reader-only icon hints that never render visibly.
            child_texts = descendant_texts.get(id(el), set())
            is_non_visible_meta = (
                "_" in raw_desc
                or raw_desc.isdigit()
                or raw_desc.lower() in {"image", "icon", "img", "avatar"}
                or raw_desc in {"头像", "单程列表页"}
                or raw_desc.startswith(("头部信息:", "第"))
                or raw_desc.endswith(("图标", "按钮", "箭头"))
                or any(k in raw_desc for k in ("列表页", "入口区域", "文案", "容器", "模块"))
            )
            if not child_texts and not is_non_visible_meta:
                chosen_text = raw_desc

        if chosen_text:
            # Deduplicate near-identical text in overlapping spatial cell
            dup = False
            for pt, px0, py0, px1, py1 in seen_text_boxes:
                if pt == chosen_text and abs(px0 - cx0) <= 36 and abs(py0 - ry0) <= 36:
                    dup = True
                    break
            if not dup:
                seen_text_boxes.append((chosen_text, cx0, ry0, cx1, ry1))
                visible_texts.append(chosen_text)

        if el.attrib.get("clickable") == "true" and not (rw >= vp_w * 0.96 and rh >= vp_h * 0.85):
            # Deduplicate nested clickable wrappers sharing nearly the same bounds
            near = False
            for bx0, by0, bx1, by1 in clickable_boxes:
                if abs(bx0 - cx0) <= 18 and abs(by0 - ry0) <= 18 and abs(bx1 - cx1) <= 18 and abs(by1 - ry1) <= 18:
                    near = True
                    break
            if not near:
                clickable_boxes.append((cx0, ry0, cx1, ry1))

        # Exclude full-screen root wrappers from geometry elements
        area_frac = (rw * rh) / float(vp_w * vp_h)
        if area_frac > 0.85:
            continue
        category = _classify_android_node(el, chosen_text)
        # Skip empty non-clickable layout containers to avoid inflating container density
        if category == "container" and len(list(el)) > 0 and area_frac > 0.45:
            continue
        if len(geom_elements) < 350:
            geom_elements.append(
                {
                    "category": category,
                    "x": round(cx0, 1),
                    "y": round(ry0, 1),
                    "width": round(rw, 1),
                    "height": round(rh, 1),
                }
            )

    landmarks: dict[str, dict[str, float]] = {
        "header": {"x": 0.0, "y": 0.0, "width": float(vp_w), "height": round(vp_h * 0.10, 1)},
        "main": {"x": 0.0, "y": round(vp_h * 0.10, 1), "width": float(vp_w), "height": round(vp_h * 0.81, 1)},
    }
    if any(el["y"] >= vp_h * 0.89 and el["category"] in {"control", "text"} for el in geom_elements):
        landmarks["nav"] = {
            "x": 0.0,
            "y": round(vp_h * 0.90, 1),
            "width": float(vp_w),
            "height": round(vp_h * 0.10, 1),
        }

    geometry = {
        "viewport": {"width": vp_w, "height": vp_h},
        "elements": geom_elements,
        "landmarks": landmarks,
    }
    # CRN / React Native --compressed dumps sometimes collapse touchable controls into 2-4 outer frames
    # despite exposing dozens of visible text nodes; mark control count ungrounded rather than reporting false bloat.
    reported_controls: int | None = len(clickable_boxes)
    if len(clickable_boxes) < 6 and len(visible_texts) >= 40:
        reported_controls = None

    return {
        "visible_text": "\n".join(visible_texts),
        "visible_text_items": len(visible_texts),
        "visible_controls": reported_controls,
        "geometry": geometry,
    }


def _detect_dimmed_modal_scrim(cropped_apk: Path, cand_png: Path) -> bool:
    """Detect first-open dark-scrim promotional popups over light pages (e.g. opaque WebView modals).

    Only fires when the APK's lower/side chrome is uniformly dimmed (greyish ~50% black scrim,
    luma 80..175) while the candidate's corresponding chrome is clean light UI (luma >= 215,
    delta >= 55) — so intentional dark-theme pages (e.g. audio player / camera) never match.
    """
    try:
        with Image.open(cropped_apk).convert("L") as a_im, Image.open(cand_png).convert("L") as c_im:
            a = a_im.resize((120, 240), Image.Resampling.BILINEAR)
            c = c_im.resize((120, 240), Image.Resampling.BILINEAR)
            ap = list(a.get_flattened_data() if hasattr(a, "get_flattened_data") else a.getdata())
            cp = list(c.get_flattened_data() if hasattr(c, "get_flattened_data") else c.getdata())
            # Sample left/right outer strips (x in 0..7 or 112..119) across lower 65% of screen
            # (avoids intentional dark top headers like Game Center)
            a_edge: list[int] = []
            c_edge: list[int] = []
            for y in range(84, 236):
                off = y * 120
                for x in (*range(0, 7), *range(113, 120)):
                    a_edge.append(ap[off + x])
                    c_edge.append(cp[off + x])
            a_mean = sum(a_edge) / max(1, len(a_edge))
            c_mean = sum(c_edge) / max(1, len(c_edge))
            return (75.0 <= a_mean <= 185.0) and (c_mean >= 215.0) and ((c_mean - a_mean) >= 50.0)
    except Exception:
        return False


def compute_shell_ssim(
    cropped_apk: Path,
    cand_png: Path,
    media_rects: list[list[float]],
    tmp_dir: Path | None = None,
    stem: str = "slot",
) -> dict[str, Any]:
    """Compute Image-Slot Masked SSIM ('Shell-SSIM') to decouple UI shell alignment from content photos.

    Masks candidate content `<img>` slots (>= 44x44px) with identical neutral gray on BOTH the APK
    screenshot and the candidate screenshot. If slots align with the APK's photo slots, only swapped
    Web-catalog content pixels are neutralized (yielding high Shell-SSIM); if slots are misaligned
    or missing, the APK's real photos remain exposed and Shell-SSIM stays low.
    """
    if not media_rects:
        return {
            "shell_ssim": None,
            "shell_pixel_similarity": None,
            "media_slot_coverage": 0.0,
            "media_slot_count": 0,
        }
    import tempfile

    cov_area = 0.0
    for x0, y0, x1, y1 in media_rects:
        cov_area += max(0.0, x1 - x0) * max(0.0, y1 - y0)
    cov_frac = round(min(1.0, cov_area), 4)

    base_tmp = tmp_dir if tmp_dir is not None else Path(tempfile.gettempdir())
    base_tmp.mkdir(parents=True, exist_ok=True)
    m_apk = base_tmp / f".shellmask_{stem}_apk.png"
    m_cand = base_tmp / f".shellmask_{stem}_cand.png"
    fill_rgb = (232, 234, 238)
    try:
        for src, dst in ((cropped_apk, m_apk), (cand_png, m_cand)):
            with Image.open(src).convert("RGB") as im:
                iw, ih = im.size
                draw = ImageDraw.Draw(im)
                for x0, y0, x1, y1 in media_rects:
                    rx0 = max(0, min(iw - 1, int(round(x0 * iw))))
                    ry0 = max(0, min(ih - 1, int(round(y0 * ih))))
                    rx1 = max(rx0 + 1, min(iw, int(round(x1 * iw))))
                    ry1 = max(ry0 + 1, min(ih, int(round(y1 * ih))))
                    draw.rectangle([rx0, ry0, rx1, ry1], fill=fill_rgb)
                im.save(dst)
        masked_vis = compare_screenshots(m_apk, m_cand, annotated_out=None)
        return {
            "shell_ssim": masked_vis.get("ssim"),
            "shell_pixel_similarity": masked_vis.get("pixel_similarity"),
            "media_slot_coverage": cov_frac,
            "media_slot_count": len(media_rects),
        }
    except Exception:
        return {
            "shell_ssim": None,
            "shell_pixel_similarity": None,
            "media_slot_coverage": cov_frac,
            "media_slot_count": len(media_rects),
        }
    finally:
        for p in (m_apk, m_cand):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


def _crop_apk_viewport(
    apk_png: Path,
    out_png: Path,
    *,
    crop_top_frac: float = 0.045,
    crop_bottom_frac: float = 0.025,
) -> tuple[int, int, int, int]:
    with Image.open(apk_png).convert("RGB") as im:
        w, h = im.size
        top = int(round(h * crop_top_frac))
        bottom = int(round(h * (1.0 - crop_bottom_frac)))
        cropped = im.crop((0, top, w, bottom))
        out_png.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(out_png)
        return w, h, top, bottom


def _xml_token_set(text: str) -> set[str]:
    return set(re.findall(r"[\u4e00-\u9fff]|[a-z0-9]{2,}", (text or "").lower()))


def _detect_stale_xml_cluster(
    entries: list[dict[str, Any]],
    cropped_paths: dict[str, Path],
    parsed_xmls: dict[str, dict[str, Any] | None],
) -> set[str]:
    """Identify stems whose uiautomator XML is a stale dump left behind from a parent hub screen.

    When Android `uiautomator dump` fails or times out on an opaque WebView or media player,
    `/sdcard/window_dump.xml` often remains populated with the previous parent screen (e.g. `/m/mine`).
    Two visually distinct routes (SSIM < 0.65) whose XML token sets have Jaccard >= 0.72 are flagged
    as stale-XML candidates so bogus parent-hub tokens never poison Text F1 or geometry scores.
    """
    token_sets: dict[str, set[str]] = {}
    for item in entries:
        st = str(item["stem"])
        xp = parsed_xmls.get(st)
        if xp and xp.get("visible_text"):
            toks = _xml_token_set(xp["visible_text"])
            if len(toks) >= 15:
                token_sets[st] = toks
    stale_candidates: set[str] = set()
    stems = list(token_sets.keys())
    for i in range(len(stems)):
        for j in range(i + 1, len(stems)):
            s1, s2 = stems[i], stems[j]
            t1, t2 = token_sets[s1], token_sets[s2]
            inter = len(t1 & t2)
            union = max(1, len(t1 | t2))
            if inter < 20 or (inter / union) < 0.55:
                continue
            p1, p2 = cropped_paths.get(s1), cropped_paths.get(s2)
            if p1 and p2 and p1.is_file() and p2.is_file():
                try:
                    pair_vis = compare_screenshots(p1, p2, annotated_out=None)
                    if pair_vis.get("ssim", 1.0) >= 0.65 and pair_vis.get("pixel_similarity", 1.0) >= 0.85:
                        continue
                except Exception:
                    pass
            stale_candidates.add(s1)
            stale_candidates.add(s2)
    return stale_candidates


def run_apk_diff_preflight(
    manifest_path: Path,
    output_json: Path,
    *,
    candidate_root: Path | None = None,
    base_url: str | None = None,
    mobile_width: int = 390,
    mobile_height: int = 844,
    auto_match_apk_aspect: bool = True,
    crop_top_frac: float = 0.045,
    crop_bottom_frac: float = 0.025,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    t0 = time.perf_counter()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("routes") if isinstance(manifest, dict) else manifest
    if not isinstance(entries, list) or not entries:
        raise ValueError("manifest must contain a non-empty 'routes' list")

    output_dir = output_json.resolve().parent
    output_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = output_dir / ".apk_viewport_cache"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    server = None
    server_thread = None
    previous = Path.cwd()
    route_diffs: list[dict[str, Any]] = []
    repair_candidates: list[dict[str, Any]] = []

    try:
        if not base_url:
            if candidate_root is None:
                raise ValueError("either --base-url or --candidate-root must be provided")
            os.chdir(candidate_root.resolve())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                app = _load_flask_app(candidate_root.resolve())
            server = make_server("127.0.0.1", 0, app, threaded=True)
            base_url = f"http://127.0.0.1:{server.server_port}"
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
        base_url = base_url.rstrip("/")

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": mobile_width, "height": mobile_height},
                device_scale_factor=2,
                service_workers="block",
            )
            page = context.new_page()

            def on_route(route_obj: Any, req: Any) -> None:
                parsed = urlsplit(req.url)
                if parsed.scheme in {"data", "blob", "about"} or _is_loopback(parsed.hostname):
                    route_obj.continue_()
                else:
                    route_obj.abort("blockedbyclient")

            page.route("**/*", on_route)

            # Pre-crop all APK screenshots and pre-parse XMLs so we can detect stale parent-screen XML dumps
            # and dynamically match each route's candidate viewport to the cropped APK aspect ratio.
            cropped_meta: dict[str, tuple[Path, int, int, int, int]] = {}
            pre_parsed_xml: dict[str, dict[str, Any] | None] = {}
            for item in entries:
                st = str(item["stem"])
                apk_png = Path(item["apk_png"]).expanduser().resolve()
                apk_xml = Path(item["apk_xml"]).expanduser().resolve() if item.get("apk_xml") else None
                cropped_apk = tmp_dir / f"{st}_apk_viewport.png"
                w, h, top_px, bot_px = _crop_apk_viewport(
                    apk_png,
                    cropped_apk,
                    crop_top_frac=float(item.get("crop_top_frac", crop_top_frac)),
                    crop_bottom_frac=float(item.get("crop_bottom_frac", crop_bottom_frac)),
                )
                cropped_meta[st] = (cropped_apk, w, h, top_px, bot_px)
                if apk_xml and apk_xml.is_file():
                    pre_parsed_xml[st] = parse_uiautomator_xml(
                        apk_xml,
                        img_width=w,
                        img_height=h,
                        crop_top_px=top_px,
                        crop_bottom_px=bot_px,
                    )
                else:
                    pre_parsed_xml[st] = None
            stale_xml_candidates = _detect_stale_xml_cluster(
                entries,
                {st: meta[0] for st, meta in cropped_meta.items()},
                pre_parsed_xml,
            )

            for idx, item in enumerate(entries, 1):
                stem = str(item["stem"])
                route_path = str(item["route"])
                apk_png = Path(item["apk_png"]).expanduser().resolve()
                apk_xml = Path(item["apk_xml"]).expanduser().resolve() if item.get("apk_xml") else None

                cropped_apk, w, h, top_px, bot_px = cropped_meta[stem]
                apk_vp_h = max(1, bot_px - top_px)
                route_height = (
                    max(640, min(960, int(round(mobile_width * apk_vp_h / max(1, w)))))
                    if auto_match_apk_aspect
                    else mobile_height
                )
                page.set_viewport_size({"width": mobile_width, "height": route_height})

                console_errors: list[str] = []
                page_errors: list[str] = []
                page.on("console", lambda m, ce=console_errors: ce.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e, pe=page_errors: pe.append(str(e)))

                resp = page.goto(base_url + route_path, wait_until="domcontentloaded", timeout=15_000)
                try:
                    page.wait_for_load_state("networkidle", timeout=2_500)
                except Exception:
                    pass
                page.wait_for_timeout(200)

                status_code = resp.status if resp else 0
                cand_png = tmp_dir / f"{stem}_candidate.png"
                page.screenshot(path=str(cand_png), full_page=False)

                cand_dom = page.evaluate(
                    r"""() => {
                      const vh = window.innerHeight;
                      const vw = window.innerWidth;
                      // Extract viewport-visible text only (apples-to-apples with viewport-cropped APK uiautomator XML)
                      const vpTexts = [];
                      if (document.body) {
                        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                        let node;
                        while ((node = walker.nextNode())) {
                          const s = (node.nodeValue || '').trim();
                          if (!s) continue;
                          const el = node.parentElement;
                          if (!el) continue;
                          const tag = el.tagName;
                          if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'OPTION') continue;
                          const cs = getComputedStyle(el);
                          if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) continue;
                          const r = el.getBoundingClientRect();
                          if (r.width <= 0 || r.height <= 0) continue;
                          if (r.bottom <= 0 || r.top >= vh || r.right <= 0 || r.left >= vw) continue;
                          vpTexts.push(s);
                        }
                      }
                      const text = vpTexts.join('\n');
                      const placeholders = [];
                      for (const el of document.querySelectorAll('input[placeholder],textarea[placeholder],select')) {
                        const r = el.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0 || r.bottom <= 0 || r.top >= vh) continue;
                        if (el.tagName === 'SELECT') {
                          const opt = el.options[el.selectedIndex];
                          if (opt && opt.textContent.trim()) placeholders.push(opt.textContent.trim());
                        } else {
                          const ph = (el.getAttribute('placeholder') || '').trim();
                          if (ph) placeholders.push(ph);
                        }
                      }
                      const selector = 'a[href],button,input:not([type=hidden]),select,textarea,[role=button]';
                      let visibleControls = 0;
                      let inViewportControls = 0;
                      for (const el of document.querySelectorAll(selector)) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 1 && r.height > 1) {
                          visibleControls += 1;
                          if (r.bottom > 0 && r.top < vh) inViewportControls += 1;
                        }
                      }
                      const imgs = [...document.querySelectorAll('img')];
                      const brokenImgs = imgs.filter(i => {
                        const r = i.getBoundingClientRect();
                        const isLazyOffscreen = (i.getAttribute('loading') || '').toLowerCase() === 'lazy' && r.top >= vh * 1.25;
                        if (isLazyOffscreen && !i.complete) return false;
                        return !i.complete || i.naturalWidth === 0;
                      }).map(i => i.src);
                      const upscaledImgs = imgs.filter(i => {
                        if (!i.complete || i.naturalWidth === 0) return false;
                        const r = i.getBoundingClientRect();
                        return (r.width >= 60 || r.height >= 60) && (r.width > i.naturalWidth * 2.2 || r.height > i.naturalHeight * 2.2);
                      }).map(i => i.src);
                      const mediaRects = imgs.map(i => {
                        const r = i.getBoundingClientRect();
                        if (r.width < 44 || r.height < 44 || r.bottom <= 0 || r.top >= vh || r.right <= 0 || r.left >= vw) return null;
                        return [
                          Math.max(0, r.left / vw),
                          Math.max(0, r.top / vh),
                          Math.min(1, r.right / vw),
                          Math.min(1, r.bottom / vh),
                        ];
                      }).filter(Boolean);
                      const svgs = [...document.querySelectorAll('svg')].filter(s => {
                        const r = s.getBoundingClientRect();
                        return r.width > 4 && r.height > 4 && r.bottom > 0 && r.top < vh;
                      });
                      let primitiveSvgs = 0;
                      for (const s of svgs) {
                        const shapes = s.querySelectorAll('path,rect,circle,ellipse,line,polygon,polyline');
                        const paths = [...s.querySelectorAll('path')];
                        const hasRichCurve = paths.some(pt => {
                          const d = pt.getAttribute('d') || '';
                          return (d.match(/[CcQqSsTtAa]/g) || []).length >= 2 || d.length >= 60;
                        });
                        if (shapes.length <= 3 && !hasRichCurve) primitiveSvgs += 1;
                      }
                      const fontSizes = new Set();
                      const fontWeights = new Set();
                      for (const el of document.querySelectorAll('body *')) {
                        if (!el.childNodes || ![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0 || r.bottom <= 0 || r.top >= vh) continue;
                        const cs = getComputedStyle(el);
                        fontSizes.add(Math.round(parseFloat(cs.fontSize) || 0));
                        fontWeights.add(String(cs.fontWeight));
                      }
                      const tabLinks = [...document.querySelectorAll('nav.m-tabbar a[href], footer nav a[href]')].map(a => {
                        try { return new URL(a.getAttribute('href'), location.href).pathname; } catch (_) { return ''; }
                      }).filter(Boolean);
                      const svgText = document.querySelectorAll('svg text').length;
                      const overflowPx = Math.max(0, document.documentElement.scrollWidth - window.innerWidth);
                      return {
                        text,
                        placeholders: placeholders.join('\n'),
                        visible_controls: visibleControls,
                        in_viewport_controls: inViewportControls,
                        broken_images: brokenImgs,
                        upscaled_images: upscaledImgs,
                        media_rects: mediaRects,
                        visible_svg_icons: svgs.length,
                        primitive_svg_icons: primitiveSvgs,
                        distinct_font_sizes: fontSizes.size,
                        distinct_font_weights: fontWeights.size,
                        tabbar_routes: [...new Set(tabLinks)],
                        svg_text_nodes: svgText,
                        overflow_px: overflowPx,
                      };
                    }"""
                )

                cand_geom = None
                try:
                    cand_geom = validate_geometry(page.evaluate(GEOMETRY_SCRIPT))
                except Exception:
                    cand_geom = None

                annotated_png = output_dir / f"preflight-diff-{stem}.png"
                vis = compare_screenshots(cropped_apk, cand_png, annotated_out=annotated_png)
                shell_vis = compute_shell_ssim(
                    cropped_apk,
                    cand_png,
                    cand_dom.get("media_rects") or [],
                    tmp_dir=tmp_dir,
                    stem=stem,
                )
                vis["shell_ssim"] = shell_vis["shell_ssim"] if shell_vis["shell_ssim"] is not None else vis["ssim"]
                vis["shell_pixel_similarity"] = (
                    shell_vis["shell_pixel_similarity"]
                    if shell_vis["shell_pixel_similarity"] is not None
                    else vis["pixel_similarity"]
                )
                vis["media_slot_coverage"] = shell_vis["media_slot_coverage"]
                vis["media_slot_count"] = shell_vis["media_slot_count"]

                xml_parsed = pre_parsed_xml.get(stem)
                xml_stale_parent = False

                manifest_popup = bool(item.get("has_popup_overlay"))
                xml_popup, popup_hits = detect_apk_popup_overlay(
                    apk_xml if (apk_xml and apk_xml.is_file()) else None,
                    item.get("popup_overlay_hits"),
                )
                scrim_popup = False if stem in {"cast", "scan", "listen"} else _detect_dimmed_modal_scrim(cropped_apk, cand_png)
                if scrim_popup and "dimmed_modal_scrim" not in popup_hits:
                    popup_hits = [*popup_hits, "dimmed_modal_scrim"]
                has_popup_overlay = manifest_popup or xml_popup or scrim_popup

                cand_visible_blob = cand_dom["text"] + "\n" + cand_dom.get("placeholders", "")
                if xml_parsed and stem in stale_xml_candidates:
                    probe_f1 = compute_text_f1(xml_parsed["visible_text"], cand_visible_blob)
                    # Only discard when candidate text confirms this is NOT the parent hub screen
                    if probe_f1["f1"] < 0.45:
                        xml_stale_parent = True
                        xml_parsed = None

                src_text = xml_parsed["visible_text"] if xml_parsed else ""
                src_controls = xml_parsed["visible_controls"] if xml_parsed else None
                text_metrics = compute_text_f1(src_text, cand_visible_blob) if src_text else None

                # Geometry comparison (uiautomator bounds vs Playwright DOM bounds)
                geom_scores = None
                composite_score = None
                source_fidelity_gate = None
                if xml_parsed and cand_geom:
                    geom_scores = compare_geometry(xml_parsed["geometry"], cand_geom)
                    full_scores = {"masked_region": vis["pixel_similarity"], **geom_scores}
                    composite_score = round(
                        sum(full_scores[k] * SOURCE_FIDELITY_WEIGHTS[k] for k in SOURCE_FIDELITY_WEIGHTS),
                        4,
                    )
                    source_fidelity_gate = {
                        "masked_region_min": SOURCE_FIDELITY_MINIMUMS["masked_region"],
                        "composite_min": SOURCE_FIDELITY_MINIMUMS["composite"],
                        "masked_region_passed": vis["pixel_similarity"] >= SOURCE_FIDELITY_MINIMUMS["masked_region"],
                        "composite_passed": composite_score >= SOURCE_FIDELITY_MINIMUMS["composite"],
                        "passed": (
                            vis["pixel_similarity"] >= SOURCE_FIDELITY_MINIMUMS["masked_region"]
                            and composite_score >= SOURCE_FIDELITY_MINIMUMS["composite"]
                        ),
                    }
                else:
                    source_fidelity_gate = {
                        "masked_region_min": SOURCE_FIDELITY_MINIMUMS["masked_region"],
                        "composite_min": SOURCE_FIDELITY_MINIMUMS["composite"],
                        "masked_region_passed": vis["pixel_similarity"] >= SOURCE_FIDELITY_MINIMUMS["masked_region"],
                        "composite_passed": None,
                        "passed": False,
                    }

                src_lower = src_text.lower()
                scan_blob = cand_dom["text"] + "\n" + cand_dom.get("placeholders", "")
                raw_leaks = [m.group(0).strip() for m in BOILERPLATE_RE.finditer(scan_blob)]
                meta_leaks = sorted({t for t in raw_leaks if not (src_lower and t.lower() in src_lower)})

                # Compare viewport-visible controls against APK screen controls (uiautomator only sees viewport)
                cand_vp_controls = cand_dom["in_viewport_controls"]
                control_delta = cand_vp_controls - src_controls if src_controls is not None else None
                control_bloat = bool(
                    src_controls is not None
                    and src_controls >= 5
                    and cand_vp_controls > max(int(src_controls * 1.6) + 10, src_controls + 20)
                )

                # Mobile "Light-Shell × Web-Real-Content" gate:
                # Shell/layout fidelity is judged primarily on pixel/palette/edge/geometry composite,
                # since feed thumbnails legitimately come from Web's seed.db rather than static APK photos.
                shell_pixel_ok = vis["pixel_similarity"] >= 0.65
                shell_comp_ok = (composite_score is None) or (composite_score >= 0.62)
                shell_layout_ok = (
                    shell_pixel_ok
                    or (composite_score is not None and composite_score >= 0.68)
                    or (vis["dilated_edge_f1"] >= 0.50 and vis["coarse_layout_corr"] >= 0.55)
                )
                # Detect hard P0 runtime issues (excluding minor svg <text> badge hints)
                hard_hygiene_fail = bool(
                    cand_dom["broken_images"] or cand_dom["overflow_px"] > 0 or console_errors or page_errors
                )
                route_p0: list[dict[str, Any]] = []
                route_p1: list[dict[str, Any]] = []

                entry = {
                    "route": route_path,
                    "stem": stem,
                    "source_label": str(item.get("source_label") or stem),
                    "source_apk_png": str(apk_png),
                    "source_apk_xml": str(apk_xml) if (apk_xml and apk_xml.is_file()) else None,
                    "xml_available": bool(xml_parsed),
                    "xml_stale_parent": xml_stale_parent,
                    "has_popup_overlay": has_popup_overlay,
                    "popup_overlay_hits": popup_hits[:6],
                    "http_status": status_code,
                    "viewport": [mobile_width, route_height],
                    "visual": vis,
                    "text_f1": text_metrics,
                    "apk_geometry": geom_scores,
                    "source_fidelity_composite": composite_score,
                    "source_fidelity_gate": {
                        **source_fidelity_gate,
                        "shell_alignment_passed": True if has_popup_overlay else bool(shell_layout_ok and shell_comp_ok),
                    },
                    "source_visible_controls": src_controls,
                    "candidate_visible_controls": cand_vp_controls,
                    "candidate_total_dom_controls": cand_dom["visible_controls"],
                    "control_delta": control_delta,
                    "control_bloat_detected": control_bloat,
                    "boilerplate_disclaimer_hits": len(raw_leaks),
                    "meta_copy_leaks": meta_leaks,
                    "runtime_hygiene": {
                        "broken_images": cand_dom["broken_images"],
                        "upscaled_images": cand_dom["upscaled_images"],
                        "svg_text_nodes": cand_dom["svg_text_nodes"],
                        "overflow_px": cand_dom["overflow_px"],
                        "console_errors": console_errors,
                        "page_errors": page_errors,
                    },
                    "craft_signals": {
                        "visible_svg_icons": cand_dom["visible_svg_icons"],
                        "primitive_svg_icons": cand_dom["primitive_svg_icons"],
                        "primitive_svg_ratio": round(
                            cand_dom["primitive_svg_icons"] / max(1, cand_dom["visible_svg_icons"]), 4
                        ),
                        "distinct_font_sizes": cand_dom["distinct_font_sizes"],
                        "distinct_font_weights": cand_dom["distinct_font_weights"],
                        "tabbar_routes": cand_dom["tabbar_routes"],
                    },
                }

                # Emit prioritized P0 / P1 repair candidates matching validate_verifier_artifacts.py schema
                ev_files = [p for p in ["preflight-diff.json", vis["annotated_diff_png"]] if p]
                if status_code >= 400:
                    route_p0.append(
                        {
                            "id": f"APK-{idx:02d}-route-http",
                            "priority": "P0",
                            "gate": "route_coverage",
                            "severity": "critical",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": f"Mobile route {route_path} returns HTTP 200",
                            "observed": f"Returned HTTP {status_code}",
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                if hard_hygiene_fail:
                    route_p0.append(
                        {
                            "id": f"APK-{idx:02d}-runtime-hygiene",
                            "priority": "P0",
                            "gate": "runtime_hygiene",
                            "severity": "critical",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": "0 broken images, 0 horizontal overflow, 0 JS console/page errors",
                            "observed": json.dumps(entry["runtime_hygiene"], ensure_ascii=False)[:400],
                            "evidence_paths": ev_files,
                        }
                    )
                if cand_dom["svg_text_nodes"] > 0:
                    route_p1.append(
                        {
                            "id": f"APK-{idx:02d}-svg-text",
                            "priority": "P1",
                            "gate": "craft_svg_hygiene",
                            "severity": "minor",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": "0 <svg><text> nodes (use stroke paths or real HTML text)",
                            "observed": f"svg_text_nodes={cand_dom['svg_text_nodes']}",
                            "evidence_paths": ev_files,
                        }
                    )
                if has_popup_overlay:
                    route_p1.append(
                        {
                            "id": f"APK-{idx:02d}-popup-overlay",
                            "priority": "P1",
                            "gate": "apk_capture_popup",
                            "severity": "minor",
                            "routing_action": "evidence_gap",
                            "route": route_path,
                            "expected": f"Clean unobstructed APK capture for {route_path} (dismiss first-open promo popup)",
                            "observed": f"APK capture contains modal popup tokens {popup_hits[:4]}; underlying layout check relaxed (PixelSim={vis['pixel_similarity']:.3f})",
                            "evidence_paths": ev_files,
                        }
                    )
                else:
                    # P0 visual shell collapse / generic fake-template detection (skip live-camera viewfinder like scan)
                    is_camera_view = stem in {"scan"}
                    if not is_camera_view and not shell_pixel_ok and not shell_comp_ok:
                        zones = ", ".join(f"{r['zone']}({r['diff_score']:.2f})" for r in vis["top_mismatch_regions"][:3])
                        route_p0.append(
                            {
                                "id": f"APK-{idx:02d}-shell-mismatch",
                                "priority": "P0",
                                "gate": "mobile_visual_shell",
                                "severity": "critical",
                                "routing_action": "local_repair",
                                "route": route_path,
                                "expected": f"Mobile shell aligns with real APK capture (PixelSim >= 0.65 or Composite >= 0.62) on {route_path}",
                                "observed": f"PixelSim={vis['pixel_similarity']:.3f}, Composite={composite_score}, SSIM={vis['ssim']:.3f}; worst zones: {zones}",
                                "evidence_paths": ev_files,
                            }
                        )
                    elif vis["ssim"] < 0.45:
                        # On photo-heavy feeds (courses/manga/dressup/promo), swapping real Web-catalog covers
                        # lowers raw pixel SSIM even when the UI shell aligns cleanly. Pass when Shell-SSIM
                        # (image-slot masked) + PixelSim + Layout all pass cleanly.
                        shell_masked_ok = (
                            vis.get("media_slot_coverage", 0.0) >= 0.12
                            and vis.get("shell_ssim", 0.0) >= 0.50
                            and vis["pixel_similarity"] >= 0.78
                            and vis["coarse_layout_corr"] >= 0.58
                        )
                        if not shell_masked_ok:
                            zones = ", ".join(f"{r['zone']}({r['diff_score']:.2f})" for r in vis["top_mismatch_regions"][:3])
                            route_p1.append(
                                {
                                    "id": f"APK-{idx:02d}-visual-ssim",
                                    "priority": "P1",
                                    "gate": "visual_fidelity",
                                    "severity": "minor",
                                    "routing_action": "local_repair",
                                    "route": route_path,
                                    "expected": f"APK visual alignment SSIM >= 0.45 (or Shell-SSIM >= 0.50 on photo feeds) on {route_path} (shell composite passed: {composite_score})",
                                    "observed": f"SSIM={vis['ssim']:.3f}, ShellSSIM={vis.get('shell_ssim', 0):.3f} (PixelSim={vis['pixel_similarity']:.3f}, EdgeF1={vis['dilated_edge_f1']:.3f}); worst zones: {zones}",
                                    "evidence_paths": ev_files,
                                }
                            )
                if not xml_parsed:
                    route_p1.append(
                        {
                            "id": f"APK-{idx:02d}-xml-evidence-gap",
                            "priority": "P1",
                            "gate": "apk_xml_grounding",
                            "severity": "minor",
                            "routing_action": "evidence_gap",
                            "route": route_path,
                            "expected": f"Fresh foreground uiautomator XML dump captured alongside APK screenshot for {route_path}",
                            "observed": (
                                f"Stale parent-hub XML detected for {stem} (uiautomator retained background screen); Text F1 and geometry skipped"
                                if xml_stale_parent
                                else f"Missing uiautomator XML for {stem}; Text F1 and control delta could not be measured"
                            ),
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                elif not has_popup_overlay and text_metrics and text_metrics["source_tokens"] >= 20 and text_metrics["f1"] < 0.30:
                    route_p1.append(
                        {
                            "id": f"APK-{idx:02d}-text-f1",
                            "priority": "P1",
                            "gate": "content_fidelity",
                            "severity": "minor",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": f"APK visible text token F1 >= 0.30 on {route_path}",
                            "observed": (
                                f"Text F1={text_metrics['f1']:.3f} (P={text_metrics['precision']:.3f}, "
                                f"R={text_metrics['recall']:.3f}); top missing: {text_metrics['top_missing_tokens'][:10]}"
                            ),
                            "evidence_paths": ev_files,
                        }
                    )
                if meta_leaks:
                    route_p0.append(
                        {
                            "id": f"APK-{idx:02d}-meta-copy",
                            "priority": "P0",
                            "gate": "meta_copy_leak",
                            "severity": "major",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": "Zero leaked simulation/engineering copy",
                            "observed": f"Leaked tokens: {meta_leaks[:8]}",
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                if control_bloat and not has_popup_overlay:
                    route_p1.append(
                        {
                            "id": f"APK-{idx:02d}-control-bloat",
                            "priority": "P1",
                            "gate": "hallucinated_ui",
                            "severity": "minor",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": f"Viewport interactive controls stay aligned with APK on {route_path}",
                            "observed": (
                                f"Viewport controls={cand_vp_controls} vs APK={src_controls} "
                                f"(delta={control_delta:+d})"
                            ),
                            "evidence_paths": ev_files,
                        }
                    )

                entry["p0_failures"] = route_p0
                entry["p1_warnings"] = route_p1
                entry["verdict"] = "failed" if route_p0 else ("warning" if route_p1 else "passed")
                route_diffs.append(entry)
                repair_candidates.extend(route_p0)
                repair_candidates.extend(route_p1)

            context.close()
            browser.close()

        # Mandatory Primary-Nav Coverage audit (prevents silently skipping main bottom-bar tabs like /m/trips)
        discovered_tabs: list[str] = []
        for r in route_diffs:
            for p_item in (r.get("craft_signals") or {}).get("tabbar_routes") or []:
                if p_item not in discovered_tabs:
                    discovered_tabs.append(p_item)
        covered_paths = {urlsplit(r["route"]).path.rstrip("/") or "/" for r in route_diffs}
        missing_primary_tabs = [
            t for t in discovered_tabs if (t.rstrip("/") or "/") not in covered_paths
        ]
        primary_nav_coverage = {
            "discovered_primary_tabs": discovered_tabs,
            "covered_primary_tabs": [t for t in discovered_tabs if t not in missing_primary_tabs],
            "missing_primary_tabs": missing_primary_tabs,
            "coverage_ratio": round(
                (len(discovered_tabs) - len(missing_primary_tabs)) / max(1, len(discovered_tabs)), 4
            ) if discovered_tabs else 1.0,
            "status": "warning" if missing_primary_tabs else "passed",
        }
        if missing_primary_tabs:
            repair_candidates.append(
                {
                    "id": "APK-NAV-COVERAGE",
                    "priority": "P1",
                    "gate": "primary_nav_coverage",
                    "severity": "minor",
                    "routing_action": "evidence_gap",
                    "route": missing_primary_tabs[0],
                    "expected": "100% of candidate primary bottom-bar tabs are included in APK visual verification",
                    "observed": f"Unverified primary navigation tabs omitted from manifest: {missing_primary_tabs}",
                    "evidence_paths": ["preflight-diff.json"],
                }
            )

        p0_failures = [r for r in repair_candidates if r.get("priority") == "P0"]
        p1_warnings = [r for r in repair_candidates if r.get("priority") != "P0"]

        mean_ssim = round(sum(r["visual"]["ssim"] for r in route_diffs) / max(1, len(route_diffs)), 4)
        mean_shell_ssim = round(
            sum(r["visual"].get("shell_ssim", r["visual"]["ssim"]) for r in route_diffs) / max(1, len(route_diffs)),
            4,
        )
        mean_pixel = round(sum(r["visual"]["pixel_similarity"] for r in route_diffs) / max(1, len(route_diffs)), 4)
        mean_active_pixel = round(
            sum(r["visual"]["active_pixel_similarity"] for r in route_diffs) / max(1, len(route_diffs)), 4
        )
        mean_active_palette = round(
            sum(r["visual"]["active_palette_cosine"] for r in route_diffs) / max(1, len(route_diffs)), 4
        )
        mean_edge_f1 = round(
            sum(r["visual"]["dilated_edge_f1"] for r in route_diffs) / max(1, len(route_diffs)), 4
        )
        mean_coarse_layout = round(
            sum(r["visual"]["coarse_layout_corr"] for r in route_diffs) / max(1, len(route_diffs)), 4
        )
        f1_vals = [
            r["text_f1"]["f1"]
            for r in route_diffs
            if r["text_f1"]
            and r["text_f1"].get("source_tokens", 0) >= 5
            and not r.get("has_popup_overlay")
        ]
        mean_f1 = round(sum(f1_vals) / len(f1_vals), 4) if f1_vals else None
        comp_vals = [r["source_fidelity_composite"] for r in route_diffs if r["source_fidelity_composite"] is not None]
        mean_comp = round(sum(comp_vals) / len(comp_vals), 4) if comp_vals else None
        clean_routes = [r for r in route_diffs if not r.get("has_popup_overlay")]
        clean_comp_vals = [r["source_fidelity_composite"] for r in clean_routes if r["source_fidelity_composite"] is not None]
        clean_summary = {
            "routes": len(clean_routes),
            "mean_ssim": round(sum(r["visual"]["ssim"] for r in clean_routes) / max(1, len(clean_routes)), 4) if clean_routes else None,
            "mean_pixel_similarity": round(sum(r["visual"]["pixel_similarity"] for r in clean_routes) / max(1, len(clean_routes)), 4) if clean_routes else None,
            "mean_dilated_edge_f1": round(sum(r["visual"]["dilated_edge_f1"] for r in clean_routes) / max(1, len(clean_routes)), 4) if clean_routes else None,
            "mean_coarse_layout_corr": round(sum(r["visual"]["coarse_layout_corr"] for r in clean_routes) / max(1, len(clean_routes)), 4) if clean_routes else None,
            "mean_source_fidelity_composite": round(sum(clean_comp_vals) / len(clean_comp_vals), 4) if clean_comp_vals else None,
        }

        html_report_path = output_dir / "mobile-diff-report.html"
        report = {
            "schema_version": 3,
            "mode": "apk_uiautomator_vs_mobile_web",
            "status": "failed" if p0_failures else "passed",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "routes_compared": len(route_diffs),
            "xml_grounded_routes": sum(1 for r in route_diffs if r["xml_available"]),
            "popup_overlay_routes": sum(1 for r in route_diffs if r.get("has_popup_overlay")),
            "p0_failure_count": len(p0_failures),
            "p1_warning_count": len(p1_warnings),
            "primary_nav_coverage": primary_nav_coverage,
            "mean_ssim": mean_ssim,
            "mean_shell_ssim": mean_shell_ssim,
            "mean_pixel_similarity": mean_pixel,
            "mean_active_pixel_similarity": mean_active_pixel,
            "mean_active_palette_cosine": mean_active_palette,
            "mean_dilated_edge_f1": mean_edge_f1,
            "mean_coarse_layout_corr": mean_coarse_layout,
            "mean_text_f1": mean_f1,
            "mean_source_fidelity_composite": mean_comp,
            "clean_routes_summary": clean_summary,
            "html_report": html_report_path.name,
            "routes": route_diffs,
            "p0_failures": p0_failures,
            "p1_warnings": p1_warnings,
            "repair_candidates": repair_candidates,
        }
        output_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        render_mobile_diff_html(report, html_report_path)
        return report
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=2)
        os.chdir(previous)


def render_mobile_diff_html(report: dict[str, Any], out_html: Path) -> Path:
    """Render a self-contained interactive Mobile Visual Diff & Verifier HTML report."""
    esc = html_lib.escape
    status = str(report.get("status") or "unknown").upper()
    status_cls = "ok" if status == "PASSED" else "fail"
    cards_html: list[str] = []
    for r in report.get("routes") or []:
        vis = r.get("visual") or {}
        tf1 = (r.get("text_f1") or {}).get("f1")
        comp = r.get("source_fidelity_composite")
        verdict = str(r.get("verdict") or "passed")
        popup = bool(r.get("has_popup_overlay"))
        diff_img = vis.get("annotated_diff_png") or f"preflight-diff-{r.get('stem','')}.png"
        findings = [
            f"<li class='f-{esc(f.get('priority','P1').lower())}'><strong>[{esc(f.get('priority','P1'))}] {esc(f.get('gate',''))}</strong>: {esc(str(f.get('observed',''))[:180])}</li>"
            for f in (r.get("p0_failures") or []) + (r.get("p1_warnings") or [])
        ]
        badge = "P0 FAILED" if verdict == "failed" else ("POPUP MASKED" if popup else ("P1 WARN" if verdict == "warning" else "PASSED"))
        badge_cls = "fail" if verdict == "failed" else ("warn" if (popup or verdict == "warning") else "ok")
        cards_html.append(
            f"""<article class="card" data-verdict="{esc(verdict)}" data-popup="{'1' if popup else '0'}">
  <div class="card-hd">
    <div>
      <span class="badge {badge_cls}">{badge}</span>
      <strong>{esc(str(r.get('source_label') or r.get('stem') or ''))}</strong>
      <code>{esc(str(r.get('route') or ''))}</code>
    </div>
    <div class="metrics">
      <span>Pixel <b>{vis.get('pixel_similarity', 0):.3f}</b></span>
      <span>Comp <b>{f'{comp:.3f}' if comp is not None else 'N/A'}</b></span>
      <span>SSIM <b>{vis.get('ssim', 0):.3f}</b></span>
      <span>EdgeF1 <b>{vis.get('dilated_edge_f1', 0):.3f}</b></span>
      <span>Layout <b>{vis.get('coarse_layout_corr', 0):.3f}</b></span>
      <span>TextF1 <b>{f'{tf1:.3f}' if tf1 is not None else 'N/A'}</b></span>
    </div>
  </div>
  <a href="{esc(diff_img)}" target="_blank" class="img-wrap"><img src="{esc(diff_img)}" loading="lazy" alt="{esc(str(r.get('route','')))}"></a>
  {('<ul class="findings">' + ''.join(findings) + '</ul>') if findings else '<div class="clean-ok">All P0/P1 visual, XML geometry, and runtime hygiene checks clean.</div>'}
</article>"""
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>WebAnything Mobile Visual Diff &amp; Verifier Report</title>
<style>
body{{margin:0;background:#f5f6f8;color:#18191c;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
.wrap{{max-width:1280px;margin:0 auto;padding:24px 20px 60px}}
.top{{background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:18px 20px;display:flex;flex-wrap:wrap;gap:16px;align-items:center;justify-content:space-between}}
.top h1{{margin:0;font-size:20px;display:flex;align-items:center;gap:10px}}
.kpis{{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin:14px 0}}
.kpi{{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:12px}}
.kpi span{{font-size:12px;color:#6b7280;display:block}}
.kpi strong{{font-size:20px;margin-top:4px;display:block}}
.filters{{display:flex;gap:8px;margin:14px 0}}
.filters button{{border:1px solid #d1d5db;background:#fff;padding:6px 14px;border-radius:999px;font-size:13px;cursor:pointer}}
.filters button.on{{background:#18191c;color:#fff;border-color:#18191c}}
.grid{{display:flex;flex-direction:column;gap:16px}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:12px;overflow:hidden}}
.card-hd{{padding:12px 16px;border-bottom:1px solid #f1f2f3;display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}}
.card-hd code{{background:#f3f4f6;padding:2px 7px;border-radius:6px;font-size:12.5px;margin-left:6px}}
.metrics{{display:flex;flex-wrap:wrap;gap:10px;font-size:12.5px;color:#4b5563}}
.metrics b{{color:#18191c}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;margin-right:6px}}
.badge.ok{{background:#dcfce7;color:#15803d}}
.badge.warn{{background:#fef3c7;color:#b45309}}
.badge.fail{{background:#fee2e2;color:#b91c1c}}
.img-wrap{{display:block;background:#111;text-align:center}}
.img-wrap img{{max-width:100%;height:auto;display:block;margin:0 auto}}
.findings{{margin:0;padding:10px 18px 12px 30px;font-size:12.5px;color:#374151;background:#fafafa;border-top:1px solid #f1f2f3}}
.findings li{{margin:4px 0}}
.findings .f-p0{{color:#b91c1c}}
.clean-ok{{padding:9px 16px;font-size:12.5px;color:#15803d;background:#f0fdf4;border-top:1px solid #dcfce7}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <h1><span class="badge {status_cls}">{status}</span> Mobile Visual Diff &amp; Verifier Report</h1>
    <div style="font-size:13px;color:#6b7280">左：Android 真机实采 (uiautomator + screencap) ｜ 右：Mobile Web 复刻 + Top-5 红框定位</div>
  </div>
  <div class="kpis">
    <div class="kpi"><span>Routes Compared</span><strong>{report.get('routes_compared', 0)}</strong></div>
    <div class="kpi"><span>P0 Blockers / P1 Warns</span><strong>{report.get('p0_failure_count', 0)} / {report.get('p1_warning_count', 0)}</strong></div>
    <div class="kpi"><span>Mean PixelSim</span><strong>{report.get('mean_pixel_similarity', 0):.3f}</strong></div>
    <div class="kpi"><span>Mean Composite</span><strong>{report.get('mean_source_fidelity_composite') or 0:.3f}</strong></div>
    <div class="kpi"><span>Mean Edge F1 / Layout</span><strong>{report.get('mean_dilated_edge_f1', 0):.3f} / {report.get('mean_coarse_layout_corr', 0):.3f}</strong></div>
    <div class="kpi"><span>Mean XML Text F1</span><strong>{report.get('mean_text_f1') or 0:.3f}</strong></div>
  </div>
  <div class="filters">
    <button type="button" class="on" onclick="fCards(this,'all')">全部 ({report.get('routes_compared', 0)})</button>
    <button type="button" onclick="fCards(this,'failed')">仅 P0 失败 ({sum(1 for r in (report.get('routes') or []) if r.get('verdict')=='failed')})</button>
    <button type="button" onclick="fCards(this,'warning')">P1 提示 ({sum(1 for r in (report.get('routes') or []) if r.get('verdict')=='warning')})</button>
    <button type="button" onclick="fCards(this,'passed')">完全通过 ({sum(1 for r in (report.get('routes') or []) if r.get('verdict')=='passed')})</button>
  </div>
  <div class="grid">{''.join(cards_html)}</div>
</div>
<script>
function fCards(btn, mode){{
  document.querySelectorAll('.filters button').forEach(b=>b.classList.remove('on'));
  btn.classList.add('on');
  document.querySelectorAll('.card').forEach(c=>{{
    c.style.display = (mode==='all' || c.dataset.verdict===mode) ? '' : 'none';
  }});
}}
</script>
</body>
</html>"""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(doc, encoding="utf-8")
    return out_html


def main() -> int:
    parser = argparse.ArgumentParser(description="Run WebAnything visual+XML diff preflight for Android APK vs /m")
    parser.add_argument("manifest", type=Path, help="JSON manifest mapping routes to apk_png and optional apk_xml")
    parser.add_argument("output_json", type=Path, help="Output preflight-diff.json path")
    parser.add_argument("--candidate-root", type=Path, default=None)
    parser.add_argument("--base-url", type=str, default=None)
    parser.add_argument("--width", type=int, default=390)
    parser.add_argument("--height", type=int, default=844)
    args = parser.parse_args()

    report = run_apk_diff_preflight(
        args.manifest.resolve(),
        args.output_json.resolve(),
        candidate_root=args.candidate_root.resolve() if args.candidate_root else None,
        base_url=args.base_url,
        mobile_width=args.width,
        mobile_height=args.height,
    )
    print(
        f"APK_PREFLIGHT_DONE status={report['status']} routes={report['routes_compared']} xml={report['xml_grounded_routes']} "
        f"p0={report['p0_failure_count']} p1={report['p1_warning_count']} "
        f"mean_ssim={report['mean_ssim']} mean_pixel={report['mean_pixel_similarity']} "
        f"mean_f1={report['mean_text_f1']} mean_comp={report['mean_source_fidelity_composite']} "
        f"html={report['html_report']}"
    )
    return 0 if report["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
