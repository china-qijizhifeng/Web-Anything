#!/usr/bin/env python3
"""Deterministic Visual + DOM + Asset + Text Diff diagnostic packet for WebAnything Verifier.

Runs before the LLM Verifier (zero extra heavy deps: pure Python + Pillow + Playwright)
to turn qualitative "eyeball screenshots" into coordinate-level diagnostics:
- Global patch SSIM & Pixel Similarity at matched viewport dimensions (default 1440x1000)
- 4x4 grid visual diff localization -> Top-K mismatched bounding boxes + zone labels
- Annotated side-by-side PNG (Source | Candidate with red Top-K mismatch boxes)
- Visible Text Token F1 + top missing source tokens + excessive simulation-copy detector
- Captured official asset utilization ratio (SHA-256 content match against candidate/static/)
- Visible interactive control count delta vs source evidence

Writes preflight-diff.json and annotated PNGs outside the candidate root.
"""

from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import hashlib
from html.parser import HTMLParser
import importlib.util
import io
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat
from werkzeug.serving import make_server

_REPO_ROOT_DIR = Path(__file__).resolve().parents[2]
_SRC_DIR_PATH = _REPO_ROOT_DIR / "src"
if str(_SRC_DIR_PATH) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR_PATH))

from webanything.capture_quality import (  # noqa: E402
    classify_source_snapshot_quality,
    is_local_rich_interactive,
)


TOKEN_RE = re.compile(r"[a-z0-9]{2,}|[\u4e00-\u9fff]", re.IGNORECASE)
BOILERPLATE_RE = re.compile(
    r"(?:\b(?:simulation|simulated|fictional data|mock site|mock backend|not official|"
    r"demo environment|demo[- ]only|local mirror|local reproduction|sim-user|placeholder|"
    r"checkout is not connected|offline playable)\b|"
    r"抽帧播放|抽帧预览|关键帧胶片条|视频关键帧胶片条|零大体积\s*mp4|离线可播放|"
    r"写入本地\s*sqlite|本地\s*sqlite|全本地\s*sqlite|本地复现|模拟环境|演示模式|"
    r"真实抓取视频|真实抽帧|webanything\s+local)",
    re.IGNORECASE,
)
STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "with", "this", "from", "your", "you", "are", "have",
        "was", "were", "will", "can", "not", "all", "our", "out", "about", "more", "into",
        "use", "used", "using", "has", "had", "but", "its", "they", "their", "them", "been",
    }
)


class _VisibleTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript", "template", "svg"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript", "template", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self._chunks.append(text)

    def get_text(self) -> str:
        return " ".join(self._chunks)


def _html_to_text(html: str) -> str:
    parser = _VisibleTextExtractor()
    try:
        parser.feed(html or "")
    except Exception:
        return re.sub(r"<[^>]+>", " ", html or "")
    return parser.get_text()


def _tokenize(text: str) -> list[str]:
    return [tok.lower() for tok in TOKEN_RE.findall(text or "")]


def compute_text_f1(source_text: str, candidate_text: str) -> dict[str, Any]:
    src_counts = Counter(_tokenize(source_text))
    cand_counts = Counter(_tokenize(candidate_text))
    src_total = sum(src_counts.values())
    cand_total = sum(cand_counts.values())
    if src_total == 0 or cand_total == 0:
        return {
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "source_tokens": src_total,
            "candidate_tokens": cand_total,
            "top_missing_tokens": [],
            "top_extra_candidate_tokens": [],
        }
    overlap = sum((src_counts & cand_counts).values())
    prec = overlap / cand_total
    rec = overlap / src_total
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0

    missing = Counter()
    for tok, cnt in src_counts.items():
        if tok in STOPWORDS or len(tok) <= 1 and tok.isascii():
            continue
        delta = cnt - cand_counts.get(tok, 0)
        if delta > 0:
            missing[tok] = delta

    extra = Counter()
    for tok, cnt in cand_counts.items():
        if tok in STOPWORDS or len(tok) <= 1 and tok.isascii():
            continue
        if src_counts.get(tok, 0) == 0:
            extra[tok] = cnt

    return {
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "source_tokens": src_total,
        "candidate_tokens": cand_total,
        "top_missing_tokens": [tok for tok, _ in missing.most_common(20)],
        "top_extra_candidate_tokens": [tok for tok, _ in extra.most_common(20)],
    }


def _patch_ssim_gray(im_a: Image.Image, im_b: Image.Image) -> float:
    """Compute SSIM between two equal-sized grayscale Pillow images."""
    a_bytes = im_a.tobytes()
    b_bytes = im_b.tobytes()
    n = len(a_bytes)
    if n == 0:
        return 1.0
    mu_a = sum(a_bytes) / n
    mu_b = sum(b_bytes) / n
    var_a = 0.0
    var_b = 0.0
    cov = 0.0
    for pa, pb in zip(a_bytes, b_bytes):
        da = pa - mu_a
        db = pb - mu_b
        var_a += da * da
        var_b += db * db
        cov += da * db
    denom_n = max(1, n - 1)
    var_a /= denom_n
    var_b /= denom_n
    cov /= denom_n
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    num = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
    den = (mu_a * mu_a + mu_b * mu_b + c1) * (var_a + var_b + c2)
    return max(0.0, min(1.0, num / den)) if den > 0 else 1.0


def _zone_label(row: int, col: int, rows: int, cols: int) -> str:
    v_label = "top-header" if row == 0 else ("footer" if row == rows - 1 else ("upper-body" if row == 1 else "lower-body"))
    h_label = "left" if col == 0 else ("right" if col == cols - 1 else "center")
    return f"{v_label}-{h_label}"


def compare_screenshots(
    source_png: Path,
    candidate_png: Path,
    *,
    annotated_out: Path | None = None,
    grid_rows: int = 4,
    grid_cols: int = 4,
    top_k: int = 5,
) -> dict[str, Any]:
    """Compare source and candidate PNGs: global SSIM, pixel similarity, grid Top-K mismatch boxes."""
    src_img = Image.open(source_png).convert("RGB")
    cand_img = Image.open(candidate_png).convert("RGB")
    target_size = src_img.size
    if cand_img.size != target_size:
        cand_resized = cand_img.resize(target_size, Image.Resampling.BILINEAR)
    else:
        cand_resized = cand_img

    # Downscale to max 288px wide and compute local 12x12 patch SSIM (approximates standard 11x11 windowed SSIM)
    w, h = target_size
    scale = min(1.0, 288.0 / max(1, w))
    sw, sh = max(24, int(round(w * scale))), max(24, int(round(h * scale)))
    src_small = src_img.resize((sw, sh), Image.Resampling.BILINEAR)
    cand_small = cand_resized.resize((sw, sh), Image.Resampling.BILINEAR)

    diff_rgb = ImageChops.difference(src_small, cand_small)
    mad = sum(ImageStat.Stat(diff_rgb).mean) / 3.0
    pixel_similarity = max(0.0, min(1.0, 1.0 - mad / 255.0))

    src_gray = src_small.convert("L")
    cand_gray = cand_small.convert("L")

    # Anti-pixel-blindness perceptual metrics (pure Pillow, zero heavy deps):
    # 1) Active-ink RGB similarity (excludes neutral white/off-white background present in both images)
    # 2) Active non-white 8x8x8 color palette cosine similarity
    # 3) Dilated (+/-2px) structural edge F1
    # 4) Coarse 12x20 macro layout luminance correlation (resilient to photo swaps)
    src_rgb_bytes = src_small.tobytes()
    cand_rgb_bytes = cand_small.tobytes()
    active_diff_sum = 0
    active_px = 0
    total_px = sw * sh
    hist_s = [0] * 512
    hist_c = [0] * 512
    for i in range(0, len(src_rgb_bytes), 3):
        r1, g1, b1 = src_rgb_bytes[i], src_rgb_bytes[i + 1], src_rgb_bytes[i + 2]
        r2, g2, b2 = cand_rgb_bytes[i], cand_rgb_bytes[i + 1], cand_rgb_bytes[i + 2]
        bg1 = (r1 >= 238 and g1 >= 238 and b1 >= 238)
        bg2 = (r2 >= 238 and g2 >= 238 and b2 >= 238)
        if not bg1:
            hist_s[((r1 >> 5) << 6) | ((g1 >> 5) << 3) | (b1 >> 5)] += 1
        if not bg2:
            hist_c[((r2 >> 5) << 6) | ((g2 >> 5) << 3) | (b2 >> 5)] += 1
        if not (bg1 and bg2):
            active_px += 1
            active_diff_sum += abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)
    active_pixel_similarity = (
        max(0.0, min(1.0, 1.0 - (active_diff_sum / (active_px * 3.0 * 255.0))))
        if active_px > 0
        else 1.0
    )
    active_pixel_ratio = active_px / max(1, total_px)

    dot_h = sum(a * b for a, b in zip(hist_s, hist_c))
    norm_s = math.sqrt(sum(a * a for a in hist_s))
    norm_c = math.sqrt(sum(b * b for b in hist_c))
    active_palette_cosine = (dot_h / (norm_s * norm_c)) if (norm_s > 0 and norm_c > 0) else 1.0

    es_img = src_gray.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 28 else 0)
    ec_img = cand_gray.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 28 else 0)
    es_dil = es_img.filter(ImageFilter.MaxFilter(5)).tobytes()
    ec_dil = ec_img.filter(ImageFilter.MaxFilter(5)).tobytes()
    es_b = es_img.tobytes()
    ec_b = ec_img.tobytes()
    es_cnt = sum(1 for v in es_b if v)
    ec_cnt = sum(1 for v in ec_b if v)
    if es_cnt == 0 and ec_cnt == 0:
        dilated_edge_f1 = 1.0
    elif es_cnt == 0 or ec_cnt == 0:
        dilated_edge_f1 = 0.0
    else:
        e_rec = sum(1 for v, d in zip(es_b, ec_dil) if v and d) / es_cnt
        e_prec = sum(1 for v, d in zip(ec_b, es_dil) if v and d) / ec_cnt
        dilated_edge_f1 = (2.0 * e_prec * e_rec / (e_prec + e_rec)) if (e_prec + e_rec) > 0 else 0.0

    cg_s = src_gray.resize((12, 20), Image.Resampling.BILINEAR).tobytes()
    cg_c = cand_gray.resize((12, 20), Image.Resampling.BILINEAR).tobytes()
    n_cg = len(cg_s)
    ms = sum(cg_s) / n_cg
    mc = sum(cg_c) / n_cg
    vs = sum((x - ms) ** 2 for x in cg_s)
    vc = sum((y - mc) ** 2 for y in cg_c)
    if vs < 1e-6 and vc < 1e-6:
        coarse_layout_corr = 1.0
    elif vs < 1e-6 or vc < 1e-6:
        coarse_layout_corr = 0.0
    else:
        cov_cg = sum((x - ms) * (y - mc) for x, y in zip(cg_s, cg_c))
        coarse_layout_corr = max(0.0, min(1.0, cov_cg / math.sqrt(vs * vc)))

    def mean_window_ssim(box: tuple[int, int, int, int], win: int = 12) -> float:
        x0, y0, x1, y1 = box
        scores: list[float] = []
        for ty in range(y0, y1, win):
            for tx in range(x0, x1, win):
                sub = (tx, ty, min(x1, tx + win), min(y1, ty + win))
                if sub[2] - sub[0] < 3 or sub[3] - sub[1] < 3:
                    continue
                scores.append(_patch_ssim_gray(src_gray.crop(sub), cand_gray.crop(sub)))
        return sum(scores) / len(scores) if scores else 1.0

    global_ssim = mean_window_ssim((0, 0, sw, sh), win=12)

    # Grid-level localization in original coordinate space
    cells: list[dict[str, Any]] = []
    for r in range(grid_rows):
        y0_s = int(round(r * sh / grid_rows))
        y1_s = int(round((r + 1) * sh / grid_rows))
        y0_o = int(round(r * h / grid_rows))
        y1_o = int(round((r + 1) * h / grid_rows))
        for c in range(grid_cols):
            x0_s = int(round(c * sw / grid_cols))
            x1_s = int(round((c + 1) * sw / grid_cols))
            x0_o = int(round(c * w / grid_cols))
            x1_o = int(round((c + 1) * w / grid_cols))
            sbox = (x0_s, y0_s, max(x0_s + 3, x1_s), max(y0_s + 3, y1_s))
            cell_ssim = mean_window_ssim(sbox, win=12)
            cell_mad = sum(ImageStat.Stat(diff_rgb.crop(sbox)).mean) / (3.0 * 255.0)
            diff_score = round(0.65 * (1.0 - cell_ssim) + 0.35 * cell_mad, 4)
            cells.append(
                {
                    "zone": _zone_label(r, c, grid_rows, grid_cols),
                    "bbox": [x0_o, y0_o, x1_o - x0_o, y1_o - y0_o],
                    "cell_ssim": round(cell_ssim, 4),
                    "pixel_diff": round(cell_mad, 4),
                    "diff_score": diff_score,
                }
            )

    cells.sort(key=lambda item: item["diff_score"], reverse=True)
    top_regions = [c for c in cells[:top_k] if c["diff_score"] >= 0.08]

    annotated_path_str = None
    if annotated_out is not None:
        annotated_out.parent.mkdir(parents=True, exist_ok=True)
        # Side-by-side canvas: Source (left) | Candidate + red mismatch boxes (right)
        gap = 12
        header_h = 36
        canvas = Image.new("RGB", (w * 2 + gap, h + header_h), (24, 24, 28))
        canvas.paste(src_img, (0, header_h))
        canvas.paste(cand_resized, (w + gap, header_h))
        draw = ImageDraw.Draw(canvas)
        draw.text((12, 10), f"SOURCE ({w}x{h})", fill=(235, 240, 245))
        draw.text(
            (w + gap + 12, 10),
            f"CANDIDATE  SSIM={global_ssim:.3f}  Pixel={pixel_similarity:.3f}  Top-{len(top_regions)} diffs",
            fill=(255, 210, 120),
        )
        for rank, reg in enumerate(top_regions, 1):
            bx, by, bw, bh = reg["bbox"]
            rx0, ry0 = w + gap + bx, header_h + by
            rx1, ry1 = rx0 + bw, ry0 + bh
            for inset in range(3):
                draw.rectangle([rx0 + inset, ry0 + inset, rx1 - inset, ry1 - inset], outline=(255, 59, 48))
            tag = f"#{rank} {reg['zone']} (diff={reg['diff_score']:.2f})"
            draw.rectangle([rx0, ry0, min(rx1, rx0 + 240), ry0 + 20], fill=(200, 30, 30))
            draw.text((rx0 + 5, ry0 + 4), tag, fill=(255, 255, 255))
        canvas.save(annotated_out, format="PNG", optimize=True)
        annotated_path_str = annotated_out.name

    return {
        "source_size": [w, h],
        "candidate_size": list(cand_img.size),
        "ssim": round(global_ssim, 4),
        "pixel_similarity": round(pixel_similarity, 4),
        "active_pixel_similarity": round(active_pixel_similarity, 4),
        "active_pixel_ratio": round(active_pixel_ratio, 4),
        "active_palette_cosine": round(active_palette_cosine, 4),
        "dilated_edge_f1": round(dilated_edge_f1, 4),
        "coarse_layout_corr": round(coarse_layout_corr, 4),
        "top_mismatch_regions": top_regions,
        "annotated_diff_png": annotated_path_str,
    }


def _discover_source_captures(evidence_dir: Path) -> list[dict[str, Any]]:
    """Discover captured source route bundles under evidence/."""
    captures: list[dict[str, Any]] = []
    if not evidence_dir.exists():
        return captures
    seen_paths: set[str] = set()

    # Pattern 1: authorized-browser-export/routes/<stem>.json + <stem>.source-visible.png
    for json_path in sorted(evidence_dir.rglob("*.json")):
        name = json_path.name
        if name.endswith((".assets.json", ".xhr.json", ".xhr-summary.json", ".svgs.json", ".styles.json", ".in-page.json")):
            continue
        if "questions" in json_path.parts or "web_graph" in json_path.parts:
            continue
        stem = json_path.stem
        png_candidates = [
            json_path.with_name(f"{stem}.source-visible.png"),
            json_path.with_name(f"{stem}.png"),
            json_path.with_suffix(".png"),
        ]
        png_path = next((p for p in png_candidates if p.is_file()), None)
        if png_path is None:
            continue
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("auth_redirect_detected"):
            continue
        source_url = payload.get("source_url") or payload.get("url") or ""
        if not isinstance(source_url, str) or not source_url.startswith(("http://", "https://")):
            continue
        canonical_route = payload.get("canonical_local_route")
        if isinstance(canonical_route, str) and canonical_route.startswith("/"):
            route_path = canonical_route
        else:
            parsed = urlsplit(source_url)
            route_path = parsed.path or "/"
            if parsed.query:
                route_path = f"{route_path}?{parsed.query}"
        if route_path in seen_paths:
            continue
        seen_paths.add(route_path)

        assets_json = json_path.with_name(f"{stem}.assets.json")
        svgs_json = json_path.with_name(f"{stem}.svgs.json")
        assets_dir = json_path.parent.parent / "assets" / stem
        captures.append(
            {
                "stem": stem,
                "route": route_path,
                "source_url": source_url,
                "json_path": json_path,
                "png_path": png_path,
                "assets_json": assets_json if assets_json.is_file() else None,
                "svgs_json": svgs_json if svgs_json.is_file() else None,
                "assets_dir": assets_dir if assets_dir.is_dir() else None,
            }
        )

    # Prioritize homepage "/" first
    captures.sort(key=lambda c: (0 if c["route"] == "/" else 1, len(c["route"]), c["stem"]))
    return captures


def _discover_auth_gated_routes(evidence_dir: Path | None) -> list[str]:
    """List source captures explicitly marked as auth_redirect_detected."""
    if evidence_dir is None or not evidence_dir.exists():
        return []
    gated: list[str] = []
    for json_path in sorted(evidence_dir.rglob("*.json")):
        if json_path.name.endswith((".assets.json", ".xhr.json", ".xhr-summary.json", ".svgs.json")):
            continue
        if "questions" in json_path.parts:
            continue
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(payload, dict) and payload.get("auth_redirect_detected"):
            route = payload.get("canonical_local_route") or payload.get("source_url") or json_path.stem
            gated.append(str(route))
    return sorted(set(gated))


def _route_family(path: str) -> str:
    clean = urlsplit(path).path.strip("/")
    if not clean:
        return "/"
    return "/" + clean.split("/", 1)[0]


def _audit_inline_svgs(candidate_root: Path, captures: list[dict[str, Any]]) -> dict[str, Any]:
    """Check whether official inline SVGs captured in *.svgs.json were reused in candidate templates/static."""
    captured_svgs: dict[str, list[str]] = {}
    for cap in captures:
        sj = cap.get("svgs_json")
        if not sj or not Path(sj).is_file():
            continue
        try:
            data = json.loads(Path(sj).read_text(encoding="utf-8"))
        except Exception:
            continue
        svg_items = data if isinstance(data, list) else (data.get("svgs") or [] if isinstance(data, dict) else [])
        for item in svg_items:
            if not isinstance(item, dict):
                continue
            svg_id = str(item.get("id") or "")
            prefixes = [str(p) for p in (item.get("path_prefixes") or []) if len(str(p)) >= 8]
            if svg_id and prefixes:
                captured_svgs.setdefault(svg_id, prefixes)

    total = len(captured_svgs)
    if total == 0:
        return {
            "status": "not_applicable",
            "captured_inline_svgs": 0,
            "reused_inline_svgs": 0,
            "utilization_ratio": None,
        }

    cand_corpus_parts: list[str] = []
    for sub in ("templates", "static"):
        d = candidate_root / sub
        if d.is_dir():
            for p in d.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".html", ".jinja", ".jinja2", ".svg", ".js"}:
                    try:
                        cand_corpus_parts.append(p.read_text(encoding="utf-8", errors="ignore"))
                    except Exception:
                        pass
    cand_corpus = "\n".join(cand_corpus_parts)

    reused = 0
    for prefixes in captured_svgs.values():
        if any(pref in cand_corpus for pref in prefixes):
            reused += 1
    ratio = round(reused / total, 4)
    return {
        "status": "warning" if (total >= 5 and reused == 0) else "passed",
        "captured_inline_svgs": total,
        "reused_inline_svgs": reused,
        "utilization_ratio": ratio,
    }


def _audit_asset_utilization(candidate_root: Path, captures: list[dict[str, Any]]) -> dict[str, Any]:
    """Check how many captured official visual assets (img/svg/font + inline SVGs) were actually used."""
    cand_hashes: set[str] = set()
    cand_names: set[str] = set()
    static_dir = candidate_root / "static"
    if static_dir.is_dir():
        for p in static_dir.rglob("*"):
            if p.is_file():
                cand_names.add(p.name.lower())
                try:
                    cand_hashes.add(hashlib.sha256(p.read_bytes()).hexdigest())
                except Exception:
                    pass

    visual_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".ico", ".woff2", ".woff"}
    captured_files: dict[str, Path] = {}
    for cap in captures:
        adir = cap.get("assets_dir")
        if adir and adir.is_dir():
            for p in adir.rglob("*"):
                if p.is_file() and p.suffix.lower() in visual_exts and p.stat().st_size > 0:
                    h = hashlib.sha256(p.read_bytes()).hexdigest()
                    captured_files.setdefault(h, p)
        ajson = cap.get("assets_json")
        if ajson and ajson.is_file():
            try:
                adoc = json.loads(ajson.read_text(encoding="utf-8"))
                for item in adoc.get("assets") or []:
                    if not isinstance(item, dict):
                        continue
                    p = Path(str(item.get("path") or ""))
                    if p.is_file() and p.suffix.lower() in visual_exts and p.stat().st_size > 0:
                        h = str(item.get("sha256") or "") or hashlib.sha256(p.read_bytes()).hexdigest()
                        captured_files.setdefault(h, p)
            except Exception:
                pass

    inline_svg_audit = _audit_inline_svgs(candidate_root, captures)
    total = len(captured_files)
    if total == 0:
        return {
            "status": inline_svg_audit["status"],
            "captured_assets": 0,
            "reused_assets": 0,
            "utilization_ratio": None,
            "unused_sample": [],
            "inline_svgs": inline_svg_audit,
        }

    reused = 0
    unused_sample: list[str] = []
    for h, p in captured_files.items():
        if h in cand_hashes or p.name.lower() in cand_names:
            reused += 1
        elif len(unused_sample) < 12:
            unused_sample.append(p.name)
    ratio = round(reused / total, 4)
    file_warn = total >= 4 and ratio < 0.25
    return {
        "status": "warning" if (file_warn or inline_svg_audit["status"] == "warning") else "passed",
        "captured_assets": total,
        "reused_assets": reused,
        "utilization_ratio": ratio,
        "unused_sample": unused_sample,
        "inline_svgs": inline_svg_audit,
    }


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
    spec = importlib.util.spec_from_file_location("_webanything_visual_diff_app", candidate_root / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    app = getattr(module, "app", None)
    if app is None or not hasattr(app, "url_map"):
        raise ValueError("app.py must expose a Flask app")
    return app


_COMMON_ROUTE_ALIASES: dict[str, tuple[str, ...]] = {
    "/lipin": ("/gifts", "/gift-cards", "/gift"),
    "/zc": ("/gifts", "/gift-cards"),
    "/ct": ("/corporate", "/corp", "/business"),
    "/kefu": ("/customer-service", "/service", "/support", "/help"),
    "/kefu/index": ("/customer-service", "/service", "/support", "/help"),
    "/myinfo/home": ("/my/home", "/my", "/account"),
    "/myorder/all": ("/orders", "/my/orders"),
    "/favorite/myfav": ("/my/favorites", "/favorites"),
    "/home/passenger/passengerlist": ("/my/passengers", "/passengers"),
    "/myinfo/passenger": ("/my/passengers", "/passengers"),
    "/sinfo/myinfo/accountcenter/userinfoupdate": ("/my/profile", "/profile"),
    "/messagelist/message/message/messagelist": ("/my/messages", "/messages"),
    "/you/travels": ("/guides/community", "/guides", "/community"),
    "/you/asks": ("/guides/community", "/community", "/guides"),
    "/you/members": ("/guides/community", "/community"),
}


def load_route_map(candidate_root: Path, explicit_path: Path | None = None) -> dict[str, str]:
    """Load explicit source-route -> candidate-local-route mapping (`route_map.json`)."""
    candidates = [p for p in (explicit_path, candidate_root / "route_map.json") if p is not None and p.is_file()]
    mapping: dict[str, str] = {}
    for p in candidates:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(raw, dict):
            entries = raw.get("routes") if isinstance(raw.get("routes"), dict) else raw
            if isinstance(entries, dict):
                for k, v in entries.items():
                    if isinstance(k, str) and isinstance(v, str) and v.startswith("/"):
                        mapping[k.strip()] = v.strip()
                    elif isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("local_route"), str):
                        mapping[k.strip()] = str(v["local_route"]).strip()
            elif isinstance(raw.get("routes"), list):
                for item in raw["routes"]:
                    if isinstance(item, dict) and item.get("source_route") and item.get("local_route"):
                        mapping[str(item["source_route"]).strip()] = str(item["local_route"]).strip()
        break
    return mapping


def resolve_candidate_route(
    source_route: str,
    *,
    stem: str,
    registered_rules: set[str],
    route_map: dict[str, str],
) -> tuple[str, str]:
    """Resolve a source canonical route to the candidate's actual local route.

    Returns ``(resolved_route, resolution_method)`` where method is one of:
    ``exact``, ``route_map``, ``normalized_alias``, ``semantic_alias``, or ``unmapped``.
    """
    src = (source_route or "/").split("?", 1)[0].strip() or "/"
    if not src.startswith("/"):
        src = "/" + src
    src_norm = src.rstrip("/") or "/"

    # 1. Explicit route_map.json (by exact route, normalized route, or stem)
    for key in (source_route, src, src_norm, stem):
        if key in route_map:
            return route_map[key], "route_map"

    # 2. Exact match in Flask url_map
    if src in registered_rules:
        return src, "exact"
    if src_norm in registered_rules:
        return src_norm, "exact"

    # 3. Strip .html/.htm/.aspx and trailing /index
    stripped = re.sub(r"\.(?:html?|aspx?)$", "", src_norm, flags=re.IGNORECASE)
    stripped = re.sub(r"/index$", "", stripped, flags=re.IGNORECASE) or "/"
    if stripped in registered_rules:
        return stripped, "normalized_alias"

    # 4. Semantic alias table (only accepts routes actually registered on this candidate)
    for key in (src_norm.lower(), stripped.lower()):
        for cand in _COMMON_ROUTE_ALIASES.get(key, ()):
            if cand in registered_rules:
                return cand, "semantic_alias"

    return source_route or "/", "unmapped"


def compare_full_page_screenshots(
    source_full_png: Path,
    candidate_full_png: Path,
    *,
    band_height: int = 1000,
    max_bands: int = 10,
) -> dict[str, Any]:
    """Compare full-page screenshots in vertical bands so below-the-fold fidelity is measured."""
    with Image.open(source_full_png) as s_im, Image.open(candidate_full_png) as c_im:
        src_rgb = s_im.convert("RGB")
        cand_rgb = c_im.convert("RGB")
        sw, sh = src_rgb.size
        cw, ch = cand_rgb.size
        if cw != sw:
            new_ch = max(1, int(round(ch * (sw / max(1, cw)))))
            cand_rgb = cand_rgb.resize((sw, new_ch), Image.Resampling.LANCZOS)
            cw, ch = cand_rgb.size

        height_ratio = round(ch / max(1, sh), 4)
        compare_h = min(sh, ch, band_height * max_bands)
        bands: list[dict[str, Any]] = []
        y = 0
        idx = 0
        while y < compare_h and idx < max_bands:
            y2 = min(compare_h, y + band_height)
            if y2 - y < 80:
                break
            sb = src_rgb.crop((0, y, sw, y2))
            cb = cand_rgb.crop((0, y, sw, y2))
            # Windowed grid patch SSIM (avoids global covariance collapse on uniform white footers)
            bh = max(48, int(240 * (y2 - y) / max(1, sw)))
            sb_g = sb.convert("L").resize((240, bh), Image.Resampling.LANCZOS)
            cb_g = cb.convert("L").resize((240, bh), Image.Resampling.LANCZOS)
            cols = 6
            rows = max(2, min(6, bh // 32))
            cw_p = max(1, 240 // cols)
            ch_p = max(1, bh // rows)
            patch_scores: list[float] = []
            for r_i in range(rows):
                for c_i in range(cols):
                    box = (c_i * cw_p, r_i * ch_p, min(240, (c_i + 1) * cw_p), min(bh, (r_i + 1) * ch_p))
                    patch_scores.append(_patch_ssim_gray(sb_g.crop(box), cb_g.crop(box)))
            ssim = round(sum(patch_scores) / max(1, len(patch_scores)), 4)
            diff_im = ImageChops.difference(sb, cb)
            mean_diff = sum(ImageStat.Stat(diff_im).mean) / (3.0 * 255.0)
            px_sim = round(max(0.0, 1.0 - mean_diff), 4)
            bands.append(
                {
                    "band": idx,
                    "y_range": [y, y2],
                    "height": y2 - y,
                    "ssim": ssim,
                    "pixel_similarity": px_sim,
                }
            )
            y = y2
            idx += 1

        if not bands:
            return {"bands_compared": 0, "height_ratio": height_ratio}
        total_w = sum(b["height"] for b in bands)
        mean_ssim = round(sum(b["ssim"] * b["height"] for b in bands) / max(1, total_w), 4)
        below = [b for b in bands[1:] if b["height"] >= 200] or bands[1:]
        below_w = sum(b["height"] for b in below)
        below_mean = round(sum(b["ssim"] * b["height"] for b in below) / max(1, below_w), 4) if below else mean_ssim
        worst = min(bands, key=lambda b: b["ssim"])
        return {
            "source_full_size": [sw, sh],
            "candidate_full_size": [cw, ch],
            "height_ratio": height_ratio,
            "bands_compared": len(bands),
            "mean_band_ssim": mean_ssim,
            "below_fold_mean_ssim": below_mean,
            "worst_band": worst,
            "bands": bands,
        }


def _audit_official_grounding(candidate_root: Path, captures: list[dict[str, Any]]) -> dict[str, Any]:
    """Check whether the candidate reuses official stylesheets/fonts/assets when source evidence exists."""
    css_count = 0
    font_count = 0
    raster_count = 0
    for sub in ("static", "assets"):
        d = candidate_root / sub
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext == ".css":
                css_count += 1
            elif ext in {".woff", ".woff2", ".ttf", ".otf", ".eot"}:
                font_count += 1
            elif ext in {".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif"}:
                raster_count += 1

    captured_stylesheets = 0
    captured_fonts = 0
    for cap in captures:
        jp = cap.get("json_path")
        if jp is None:
            continue
        sp = jp.with_name(f"{cap['stem']}.styles.json")
        if sp.is_file():
            try:
                sd = json.loads(sp.read_text(encoding="utf-8"))
                captured_stylesheets += int(sd.get("stylesheet_downloaded_count") or len(sd.get("stylesheet_urls") or []))
                captured_fonts += int(sd.get("font_downloaded_count") or len(sd.get("font_face_urls") or []))
            except Exception:
                pass
    warnings: list[str] = []
    if captured_fonts > 0 and font_count == 0:
        warnings.append(f"0 local webfont files despite {captured_fonts} captured source fonts")
    if captured_stylesheets >= 4 and css_count <= 1:
        warnings.append(f"Only {css_count} local CSS file despite {captured_stylesheets} captured source stylesheets")
    return {
        "status": "warning" if warnings else "passed",
        "candidate_css_files": css_count,
        "candidate_font_files": font_count,
        "candidate_raster_images": raster_count,
        "captured_source_stylesheets": captured_stylesheets,
        "captured_source_fonts": captured_fonts,
        "warnings": warnings,
    }


def run_visual_diff_preflight(
    candidate_root: Path,
    evidence_dir: Path | None,
    output_dir: Path,
    *,
    source_screenshot: Path | None = None,
    source_route: str = "/",
    width: int = 1440,
    height: int = 1000,
    max_routes: int = 8,
    jit_mode: bool = False,
    route_map_path: Path | None = None,
    full_page_diff: bool = True,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    t0 = time.perf_counter()
    candidate_root = candidate_root.resolve()
    output_dir = output_dir.resolve()
    if evidence_dir is not None:
        evidence_dir = evidence_dir.resolve()
    if source_screenshot is not None:
        source_screenshot = source_screenshot.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    captures: list[dict[str, Any]] = []
    if source_screenshot is not None and source_screenshot.is_file():
        captures.append(
            {
                "stem": "custom",
                "route": source_route,
                "source_url": source_route,
                "json_path": None,
                "png_path": source_screenshot,
                "assets_json": None,
                "assets_dir": None,
            }
        )
    elif evidence_dir is not None:
        all_caps = _discover_source_captures(evidence_dir)
        captures = all_caps if max_routes <= 0 else all_caps[:max_routes]

    if not captures:
        return {
            "schema_version": 1,
            "status": "skipped",
            "reason": "no source capture screenshots discovered in evidence directory",
            "routes_compared": 0,
            "routes": [],
            "asset_utilization": {"status": "not_applicable", "captured_assets": 0, "reused_assets": 0, "utilization_ratio": None, "unused_sample": []},
            "official_grounding": {"status": "not_applicable"},
            "repair_candidates": [],
        }

    asset_util = _audit_asset_utilization(candidate_root, captures)
    official_grounding = _audit_official_grounding(candidate_root, captures)
    explicit_route_map = load_route_map(candidate_root, route_map_path)
    previous = Path.cwd()
    server = None
    server_thread = None
    route_diffs: list[dict[str, Any]] = []
    repair_candidates: list[dict[str, Any]] = []

    try:
        os.chdir(candidate_root)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            app = _load_flask_app(candidate_root)

        rules = {r.rule: r for r in app.url_map.iter_rules()}
        registered_static_rules = {
            r.rule
            for r in app.url_map.iter_rules()
            if "GET" in (r.methods or set()) and "<" not in r.rule
        }
        reset_route = next((p for p in ["/_reset", "/api/reset", "/reset", "/reset/"] if p in rules), None)
        reset_method = "POST" if (reset_route and "POST" in rules[reset_route].methods) else "GET"

        server = make_server("127.0.0.1", 0, app, threaded=True)
        base_url = f"http://127.0.0.1:{server.server_port}"
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        if evidence_dir is not None:
            auth_gated_routes = _discover_auth_gated_routes(evidence_dir)
        else:
            auth_gated_routes = []
        subpage_coverage: dict[str, Any] = {
            "status": "not_applicable",
            "candidate_nav_families": [],
            "captured_route_families": sorted({_route_family(c["route"]) for c in captures}),
            "auth_gated_source_routes": auth_gated_routes,
            "uncaptured_nav_families": [],
        }

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
            page = context.new_page()

            def on_route(route_obj: Any, req: Any) -> None:
                parsed = urlsplit(req.url)
                if parsed.scheme in {"data", "blob", "about"} or _is_loopback(parsed.hostname):
                    route_obj.continue_()
                else:
                    route_obj.abort("blockedbyclient")

            page.route("**/*", on_route)

            # Audit primary nav subpage visual coverage in Full mode only (skip in JIT task-focused mode)
            if evidence_dir is not None and jit_mode:
                subpage_coverage["status"] = "skipped_jit_mode"
            elif evidence_dir is not None:
                try:
                    page.goto(base_url + "/", wait_until="domcontentloaded", timeout=10_000)
                    nav_paths = page.evaluate(
                        r"""() => {
                          const out = [];
                          for (const a of document.querySelectorAll('header a[href], nav a[href]')) {
                            const raw = (a.getAttribute('href') || '').trim();
                            if (!raw || raw.startsWith('#') || raw.startsWith('javascript:') || raw.startsWith('mailto:')) continue;
                            try {
                              const u = new URL(raw, location.href);
                              if (u.origin === location.origin) out.push(u.pathname);
                            } catch (_) {}
                          }
                          return [...new Set(out)];
                        }"""
                    )
                    nav_fams = sorted(
                        {
                            _route_family(p_item)
                            for p_item in (nav_paths or [])
                            if _route_family(p_item) not in {"/", "/_reset", "/api", "/static"}
                        }
                    )
                    captured_fams = set(subpage_coverage["captured_route_families"])
                    gated_fams = {_route_family(r) for r in auth_gated_routes}
                    uncaptured = [f for f in nav_fams if f not in captured_fams and f not in gated_fams]
                    subpage_coverage["candidate_nav_families"] = nav_fams
                    subpage_coverage["uncaptured_nav_families"] = uncaptured
                    subpage_coverage["status"] = "warning" if uncaptured else "passed"
                except Exception:
                    pass

            for idx, cap in enumerate(captures, 1):
                src_png: Path = cap["png_path"]
                with Image.open(src_png) as im:
                    vw, vh = im.size
                vw = max(320, min(2560, vw))
                vh = max(320, min(2000, vh))
                page.set_viewport_size({"width": vw, "height": vh})

                src_route_path = cap["route"]
                route_path, route_resolution = resolve_candidate_route(
                    src_route_path,
                    stem=cap["stem"],
                    registered_rules=registered_static_rules,
                    route_map=explicit_route_map,
                )
                resp = page.goto(base_url + route_path, wait_until="domcontentloaded", timeout=15_000)
                try:
                    page.wait_for_load_state("networkidle", timeout=1_500)
                except Exception:
                    pass
                page.wait_for_timeout(150)

                status_code = resp.status if resp else 0
                slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", cap["stem"])[:40] or f"route_{idx}"
                cand_png = output_dir / f".tmp-cand-{slug}.png"
                page.screenshot(path=str(cand_png), full_page=False)

                full_page_vis: dict[str, Any] | None = None
                src_full_png = src_png.with_name(f"{cap['stem']}.source-full.png")
                if full_page_diff and status_code == 200 and src_full_png.is_file():
                    cand_full_png = output_dir / f".tmp-cand-full-{slug}.png"
                    try:
                        page.screenshot(path=str(cand_full_png), full_page=True)
                        full_page_vis = compare_full_page_screenshots(src_full_png, cand_full_png)
                    except Exception:
                        full_page_vis = None
                    finally:
                        cand_full_png.unlink(missing_ok=True)

                cand_dom = page.evaluate(
                    r"""() => {
                      const text = document.body ? document.body.innerText : '';
                      const placeholders = [];
                      for (const el of document.querySelectorAll('input[placeholder],textarea[placeholder]')) {
                        const ph = (el.getAttribute('placeholder') || '').trim();
                        if (ph) placeholders.push(ph);
                      }
                      const selector = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],[role=menuitem],[contenteditable=true],[tabindex]:not([tabindex="-1"])';
                      let visibleControls = 0;
                      let fullPageControls = 0;
                      for (const el of document.querySelectorAll(selector)) {
                        const style = getComputedStyle(el);
                        if (style.display === 'none' || style.visibility === 'hidden' || Number.parseFloat(style.opacity || '1') <= 0.01) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width <= 1 || r.height <= 1) continue;
                        fullPageControls += 1;
                        if (r.bottom > 0 && r.right > 0 && r.top < window.innerHeight && r.left < window.innerWidth) {
                          visibleControls += 1;
                        }
                      }
                      return {
                        text,
                        placeholders: placeholders.join('\n'),
                        visible_controls: visibleControls,
                        full_page_controls: fullPageControls,
                      };
                    }"""
                )

                annotated_png = output_dir / f"preflight-diff-{slug}.png"
                vis = compare_screenshots(src_png, cand_png, annotated_out=annotated_png)
                cand_png.unlink(missing_ok=True)

                src_text = ""
                src_controls = None
                jdata: dict[str, Any] = {}
                if cap["json_path"]:
                    try:
                        jdata = json.loads(cap["json_path"].read_text(encoding="utf-8"))
                        src_text = jdata.get("visible_text") or _html_to_text(jdata.get("html", ""))
                        if isinstance(jdata.get("visible_action_count"), int):
                            src_controls = jdata["visible_action_count"]
                    except Exception:
                        pass

                src_quality = (
                    classify_source_snapshot_quality(
                        jdata,
                        url=str(jdata.get("source_url") or jdata.get("url") or ""),
                    )
                    if jdata
                    else {"quality": "ok", "is_qr_boundary": False, "is_headless_degraded": False, "is_auth_wall": False, "reason": ""}
                )
                is_qr_upgraded = bool(
                    src_quality["is_qr_boundary"]
                    and status_code == 200
                    and is_local_rich_interactive(cand_dom)
                )
                is_headless_degraded = bool(src_quality["is_headless_degraded"] and not is_qr_upgraded)

                text_metrics = compute_text_f1(src_text, cand_dom["text"]) if src_text else None
                src_lower = src_text.lower()
                scan_blob = cand_dom["text"] + "\n" + cand_dom.get("placeholders", "")
                raw_leaks = [m.group(0).strip() for m in BOILERPLATE_RE.finditer(scan_blob)]
                # Source whitelist subtraction: only flag engineering/simulation copy NOT present on source
                meta_leaks = sorted({t for t in raw_leaks if not (src_lower and t.lower() in src_lower)})
                control_delta = (
                    cand_dom["visible_controls"] - src_controls if src_controls is not None else None
                )
                control_bloat = bool(
                    not is_qr_upgraded
                    and not is_headless_degraded
                    and src_controls is not None
                    and src_controls >= 5
                    and cand_dom["visible_controls"] > max(int(src_controls * 1.6) + 10, src_controls + 20)
                )

                entry = {
                    "route": route_path,
                    "source_route": src_route_path,
                    "route_resolution": route_resolution,
                    "stem": cap["stem"],
                    "http_status": status_code,
                    "viewport": [vw, vh],
                    "source_capture_quality": src_quality["quality"],
                    "qr_boundary_upgraded": is_qr_upgraded,
                    "headless_degraded": is_headless_degraded,
                    "visual": vis,
                    "full_page_visual": full_page_vis,
                    "text_f1": text_metrics,
                    "source_visible_controls": src_controls,
                    "candidate_visible_controls": cand_dom["visible_controls"],
                    "candidate_full_page_controls": cand_dom.get("full_page_controls"),
                    "control_delta": control_delta,
                    "control_bloat_detected": control_bloat,
                    "boilerplate_disclaimer_hits": len(raw_leaks),
                    "meta_copy_leaks": meta_leaks,
                }
                route_diffs.append(entry)

                # Emit prioritized repair leads
                if status_code >= 400:
                    repair_candidates.append(
                        {
                            "id": f"VD-{idx:02d}-route-http",
                            "gate": "route_coverage",
                            "severity": "critical",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "source_route": src_route_path,
                            "expected": f"Source-captured route {src_route_path} renders HTTP 200 locally (or maps via route_map.json)",
                            "observed": f"Candidate returned HTTP {status_code} for {route_path} (source {src_route_path}, resolution={route_resolution})",
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                elif is_headless_degraded:
                    repair_candidates.append(
                        {
                            "id": f"VD-{idx:02d}-headless-degraded",
                            "gate": "source_evidence_quality",
                            "severity": "major",
                            "routing_action": "evidence_gap",
                            "route": route_path,
                            "source_route": src_route_path,
                            "expected": f"Source capture on {src_route_path} contains full rendered content (not a headless-degraded shell)",
                            "observed": f"Headless source evidence on {src_route_path} is degraded ({src_quality['reason']}); recapture via `web_prescan.py recapture --headed`",
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                elif not is_qr_upgraded and vis["ssim"] < 0.45:
                    zones = ", ".join(r["zone"] for r in vis["top_mismatch_regions"][:3]) or "full viewport"
                    repair_candidates.append(
                        {
                            "id": f"VD-{idx:02d}-visual-ssim",
                            "gate": "visual_fidelity",
                            "severity": "major",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": f"Visual layout matches source screenshot (SSIM >= 0.45) on {route_path}",
                            "observed": f"Low visual SSIM={vis['ssim']:.3f} (pixel={vis['pixel_similarity']:.3f}); worst zones: {zones}",
                            "evidence_paths": [p for p in ["preflight-diff.json", vis["annotated_diff_png"]] if p],
                        }
                    )
                if not is_qr_upgraded and not is_headless_degraded and full_page_vis and full_page_vis.get("bands_compared", 0) >= 2:
                    bf_ssim = float(full_page_vis.get("below_fold_mean_ssim") or 0.0)
                    h_ratio = float(full_page_vis.get("height_ratio") or 1.0)
                    if bf_ssim < 0.42 or h_ratio < 0.45:
                        repair_candidates.append(
                            {
                                "id": f"VD-{idx:02d}-below-fold",
                                "gate": "full_page_visual_fidelity",
                                "severity": "major",
                                "routing_action": "local_repair",
                                "route": route_path,
                                "expected": f"Below-the-fold sections match source full-page screenshot (below_fold_ssim >= 0.42, height_ratio >= 0.45) on {route_path}",
                                "observed": f"below_fold_mean_ssim={bf_ssim:.3f}, height_ratio={h_ratio:.2f} across {full_page_vis['bands_compared']} bands",
                                "evidence_paths": ["preflight-diff.json"],
                            }
                        )
                if not is_qr_upgraded and not is_headless_degraded and text_metrics and text_metrics["source_tokens"] >= 30 and text_metrics["f1"] < 0.30:
                    repair_candidates.append(
                        {
                            "id": f"VD-{idx:02d}-text-f1",
                            "gate": "content_fidelity",
                            "severity": "major",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": f"Rendered content reflects captured source copy on {route_path} (Text F1 >= 0.30)",
                            "observed": f"Low Text F1={text_metrics['f1']:.3f}; top missing source tokens: {text_metrics['top_missing_tokens'][:10]}",
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                if meta_leaks:
                    repair_candidates.append(
                        {
                            "id": f"VD-{idx:02d}-meta-copy",
                            "gate": "meta_copy_leak",
                            "severity": "major",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": "Zero leaked implementation/simulation/engineering copy not present on the source",
                            "observed": f"Leaked non-source copy on {route_path}: {meta_leaks[:8]}",
                            "evidence_paths": ["preflight-diff.json"],
                        }
                    )
                if not is_qr_upgraded and not is_headless_degraded and (
                    control_bloat
                    or (
                        text_metrics
                        and text_metrics["source_tokens"] >= 40
                        and text_metrics["candidate_tokens"] > int(text_metrics["source_tokens"] * 1.4)
                        and text_metrics["precision"] < 0.45
                    )
                ):
                    extra_toks = (text_metrics or {}).get("top_extra_candidate_tokens", [])[:10]
                    repair_candidates.append(
                        {
                            "id": f"VD-{idx:02d}-extra-ui",
                            "gate": "hallucinated_ui",
                            "severity": "major",
                            "routing_action": "local_repair",
                            "route": route_path,
                            "expected": f"Do not invent extra non-source strips, panels, or controls on {route_path}",
                            "observed": (
                                f"Possible hallucinated UI bloat on {route_path}: controls "
                                f"{cand_dom['visible_controls']} vs source {src_controls}; "
                                f"extra candidate-only tokens: {extra_toks}"
                            ),
                            "evidence_paths": [p for p in ["preflight-diff.json", vis["annotated_diff_png"]] if p],
                        }
                    )

            context.close()
            browser.close()

        if reset_route:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                app.test_client().open(reset_route, method=reset_method, follow_redirects=True)

        if asset_util.get("status") == "warning":
            inline_info = asset_util.get("inline_svgs") or {}
            if inline_info.get("status") == "warning":
                repair_candidates.append(
                    {
                        "id": "VD-inline-svgs-unused",
                        "gate": "asset_utilization",
                        "severity": "major",
                        "routing_action": "local_repair",
                        "route": "/",
                        "expected": "Reuse captured official inline <svg> logos/icons from *.svgs.json instead of emojis or hand-drawn placeholders",
                        "observed": (
                            f"0/{inline_info['captured_inline_svgs']} captured official inline SVGs "
                            "were reused in candidate templates"
                        ),
                        "evidence_paths": ["preflight-diff.json"],
                    }
                )
            if asset_util.get("captured_assets", 0) >= 4 and (asset_util.get("utilization_ratio") or 0) < 0.25:
                repair_candidates.append(
                    {
                        "id": "VD-assets-unused",
                        "gate": "asset_utilization",
                        "severity": "major",
                        "routing_action": "local_repair",
                        "route": "/",
                        "expected": "Candidate uses captured official visual assets instead of placeholders",
                        "observed": (
                            f"Only {asset_util['reused_assets']}/{asset_util['captured_assets']} "
                            f"({asset_util['utilization_ratio']:.0%}) captured visual assets appear in static/"
                        ),
                        "evidence_paths": ["preflight-diff.json"],
                    }
                )
        if subpage_coverage.get("status") == "warning":
            uncap = subpage_coverage["uncaptured_nav_families"]
            repair_candidates.append(
                {
                    "id": "VD-subpage-coverage",
                    "gate": "subpage_visual_coverage",
                    "severity": "major",
                    "routing_action": "evidence_gap",
                    "route": uncap[0],
                    "expected": "Every public primary-navigation subpage family is backed by a live source capture before template construction",
                    "observed": f"Uncaptured candidate nav subpage families lacking source screenshots: {uncap[:10]}",
                    "evidence_paths": ["preflight-diff.json"],
                }
            )

        if official_grounding.get("status") == "warning":
            repair_candidates.append(
                {
                    "id": "VD-official-grounding",
                    "gate": "official_css_font_grounding",
                    "severity": "major",
                    "routing_action": "local_repair",
                    "route": "/",
                    "expected": "Reuse captured official stylesheets and webfonts from evidence/ instead of hand-writing simplified CSS",
                    "observed": "; ".join(official_grounding.get("warnings") or []),
                    "evidence_paths": ["preflight-diff.json"],
                }
            )

        ok_diffs = [r for r in route_diffs if r.get("http_status") == 200]
        comparable_diffs = [
            r for r in ok_diffs if not r.get("qr_boundary_upgraded") and not r.get("headless_degraded")
        ]
        qr_upgraded_count = sum(1 for r in route_diffs if r.get("qr_boundary_upgraded"))
        headless_degraded_count = sum(1 for r in route_diffs if r.get("headless_degraded"))
        mean_ssim = round(
            sum(r["visual"]["ssim"] for r in comparable_diffs) / max(1, len(comparable_diffs)), 4
        ) if comparable_diffs else 0.0
        f1_vals = [r["text_f1"]["f1"] for r in comparable_diffs if r["text_f1"]]
        mean_f1 = round(sum(f1_vals) / len(f1_vals), 4) if f1_vals else None

        return {
            "schema_version": 2,
            "status": "warning" if repair_candidates else "passed",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "routes_compared": len(route_diffs),
            "routes_matched_http_200": len(ok_diffs),
            "routes_comparable": len(comparable_diffs),
            "upgraded_from_qr_count": qr_upgraded_count,
            "headless_degraded_count": headless_degraded_count,
            "mean_ssim": mean_ssim,
            "mean_text_f1": mean_f1,
            "routes": route_diffs,
            "subpage_coverage": subpage_coverage,
            "asset_utilization": asset_util,
            "official_grounding": official_grounding,
            "repair_candidates": repair_candidates,
        }
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=2)
        os.chdir(previous)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic visual + DOM + asset diff preflight")
    parser.add_argument("candidate_root", type=Path)
    parser.add_argument("output_json", type=Path)
    parser.add_argument("--evidence-dir", type=Path, default=None)
    parser.add_argument("--source-screenshot", type=Path, default=None)
    parser.add_argument("--route", type=str, default="/")
    parser.add_argument("--route-map", type=Path, default=None, help="Optional explicit route_map.json path")
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=1000)
    parser.add_argument("--max-routes", type=int, default=8, help="Max source routes to compare (0 = all)")
    parser.add_argument("--no-full-page", action="store_true", help="Disable below-the-fold tiled full-page diff")
    parser.add_argument("--jit-mode", action="store_true", help="Skip whole-site nav subpage coverage audit for task-focused JIT runs")
    args = parser.parse_args()

    root = args.candidate_root.resolve()
    out = args.output_json.resolve()
    if out.is_relative_to(root):
        raise ValueError("Visual diff output must be outside the candidate")
    try:
        report = run_visual_diff_preflight(
            root,
            args.evidence_dir.resolve() if args.evidence_dir else None,
            out.parent,
            source_screenshot=args.source_screenshot.resolve() if args.source_screenshot else None,
            source_route=args.route,
            width=args.width,
            height=args.height,
            max_routes=args.max_routes,
            jit_mode=bool(args.jit_mode),
            route_map_path=args.route_map.resolve() if args.route_map else None,
            full_page_diff=not args.no_full_page,
        )
    except Exception as exc:
        report = {"schema_version": 1, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
