#!/usr/bin/env python3
"""Lightweight 0-LLM Full-Traversal Screenshot, Resume & Auto-Recapture Crawler for Mobile & PC.

Implements the zero-human-in-the-loop "Lightweight Real-Client Shell Traversal × Web Content Base":
- Borrows ONLY the high-leverage front-half traversal primitives (G2 structure hashing +
  dHash, repeating sibling card folding, Hub-Grid 1-hop full tile sweeping, checkpoint
  resume, and fully automated gap-driven targeted recapture).
- Drops ALL heavy reverse-engineering overhead (no DEX/schema guessing, no blurry
  screenshot asset cropping, no offline VLM annotation swarms) because real content,
  comments, high-res media, and SQLite tables come from WebAnything's Web base
  (`web_contract.json` + `seed.db`).

Zero-Human Recapture & Resume Parity with Web (`web_prescan.py`):
  1. `mobile --resume`: Loads `checkpoint.json` (or auto-imports legacy `graph.json` with
     G2 dedup), skips already-completed tabs & clicked controls, and checkpoints atomically
     after every captured screen.
  2. `auto-gaps`: Deterministically scans captured `ui_trees/*.xml`, `nav_graph.json`, and
     optional `preflight-browser.json` (`semantic_destination_mismatches`) to synthesize a
     prioritized `mobile_recapture_requests.json` with ZERO manual labeling.
  3. `recapture`: Automatically navigates to each gap's `root_tab`, scrolls up to 3 screens
     to locate missing tiles/labels via XML + Vision OCR, taps 1-hop (or multi-step `path`),
     merges new screenshots/nodes/edges in-place into `nav_graph.json`, and records
     `attempted_targets` so unreachable entries never loop.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import time
from typing import Any
import xml.etree.ElementTree as ET

from PIL import Image

BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

UNSAFE_CONTROL_RE = re.compile(
    r"(退出登录|注销账号|删除账号|确认支付|立即付款|免密支付|解绑|清除全部|"
    r"log\s*out|sign\s*out|delete\s*account|pay\s*now|confirm\s*payment)",
    re.IGNORECASE,
)

DISMISS_OVERLAY_RE = re.compile(
    r"^(?:关闭|取消|暂不|以后再说|稍后再说|跳过|我知道了|知道了|不再提示|拒绝|暂不允许|"
    r"close|cancel|skip|not\s*now|later|dismiss|deny)$",
    re.IGNORECASE,
)

NOISE_GAP_LABEL_RE = re.compile(
    r"^(?:\d[\d,.万亿%+]*|\d+月\d+日.*|\d+小时前|\d+天前|回复|点赞(?:[,，].*)?|踩|不喜欢|转发|"
    r"评论(?:\s*\d+)?|投币(?:[,，].*)?|收藏(?:[,，].*)?|分享(?:[,，].*)?|关注(?:up主)?|按热度|按时间|"
    r"发布|投稿|返回|更多|收起|展开|搜索|切换|刷新|确定|取消|"
    r"直播|推荐|热门|动画|影视|新征程|分区|全部|视频|最常访问|综合)$",
    re.IGNORECASE,
)

A11Y_SUFFIX_RE = re.compile(r"[,，](?:\d+之\d+[,，]标签|按钮|标签|\d+)$")


def is_safe_tile_label(label: str) -> bool:
    clean = (label or "").strip()
    if not clean:
        return True
    return not bool(UNSAFE_CONTROL_RE.search(clean))


def compute_image_dhash(png_bytes: bytes, hash_size: int = 8) -> str:
    """Fast 64-bit perceptual difference hash (dHash) via Pillow."""
    if not png_bytes:
        return "0" * 16
    try:
        with Image.open(io.BytesIO(png_bytes)) as im:
            gray = im.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
            pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
        bits = 0
        for row in range(hash_size):
            offset = row * (hash_size + 1)
            for col in range(hash_size):
                bits = (bits << 1) | (1 if pixels[offset + col] < pixels[offset + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return "0" * 16


def _extract_node_label(node: ET.Element) -> str:
    own = (node.attrib.get("text") or node.attrib.get("content-desc") or "").strip()
    if own:
        return own
    child_texts: list[str] = []
    for sub in node.iter("node"):
        if sub is node:
            continue
        t = (sub.attrib.get("text") or sub.attrib.get("content-desc") or "").strip()
        if t and len(t) <= 24 and t not in child_texts:
            child_texts.append(t)
        if len(child_texts) >= 2:
            break
    return " ".join(child_texts).strip()


def fold_repeating_xml_nodes(
    xml_str: str,
    *,
    package: str = "",
    screen_w: int = 1080,
    screen_h: int = 2400,
    png_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Parse Android uiautomator XML with G2 structure hashing & repeating sibling card folding."""
    if not (xml_str or "").strip():
        return {
            "g2_hash": f"empty_{compute_image_dhash(png_bytes or b'')[:8]}",
            "folded_groups": 0,
            "visible_labels": [],
            "controls": [],
        }
    try:
        root = ET.fromstring(xml_str)
    except Exception:
        return {
            "g2_hash": f"badxml_{compute_image_dhash(png_bytes or b'')[:8]}",
            "folded_groups": 0,
            "visible_labels": [],
            "controls": [],
        }

    w_scr = max(1, int(screen_w))
    h_scr = max(1, int(screen_h))
    controls: list[dict[str, Any]] = []
    visible_labels: list[str] = []
    seen_sigs: set[str] = set()
    struct_tokens: list[str] = []
    folded_groups = 0

    for parent in root.iter("node"):
        children = [c for c in list(parent) if c.tag == "node"]
        if len(children) >= 3:
            key_counts = Counter(
                (
                    (c.attrib.get("class") or "").split(".")[-1],
                    (c.attrib.get("resource-id") or "").split("/")[-1],
                )
                for c in children
            )
            for (cls_name, rid_name), cnt in key_counts.items():
                if cnt >= 3 and (cls_name or rid_name):
                    folded_groups += 1
                    struct_tokens.append(f"FOLD:{cls_name}:{rid_name}")

    for node in root.iter("node"):
        pkg = node.attrib.get("package", "")
        if package and pkg and pkg not in (package, "android", "com.android.systemui"):
            continue
        m = BOUNDS_RE.match(node.attrib.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        w, h = x2 - x1, y2 - y1
        if w < 20 or h < 20:
            continue

        rid = (node.attrib.get("resource-id") or "").split("/")[-1]
        cls = (node.attrib.get("class") or "").split(".")[-1]
        raw_txt = (node.attrib.get("text") or node.attrib.get("content-desc") or "").strip()
        if raw_txt and len(raw_txt) <= 28 and raw_txt not in visible_labels:
            visible_labels.append(raw_txt)

        in_top = y2 <= int(h_scr * 0.16)
        in_bottom = y1 >= int(h_scr * 0.88)
        if in_top or in_bottom or rid:
            zone = "T" if in_top else ("B" if in_bottom else "M")
            anchor = raw_txt[:10] if (in_top or in_bottom) else ""
            tok = f"{zone}:{cls}:{rid}:{anchor}"
            if tok not in struct_tokens:
                struct_tokens.append(tok)

        if node.attrib.get("clickable") == "true" and w < int(w_scr * 0.95) and h < int(h_scr * 0.55):
            label = _extract_node_label(node)[:32]
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            if y1 >= int(h_scr * 0.90):
                bucket = "bottom_tab"
            elif y2 <= int(h_scr * 0.17):
                bucket = "top_tab"
            elif w <= int(w_scr * 0.34) and h <= int(h_scr * 0.17) and int(h_scr * 0.16) < cy < int(h_scr * 0.89):
                bucket = "grid_tile"
            elif h >= int(h_scr * 0.12) and w >= int(w_scr * 0.34):
                bucket = "card"
            else:
                bucket = "action"
            sig = f"{bucket}:{label}:{cx // 36}:{cy // 36}"
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                controls.append(
                    {
                        "label": label,
                        "rid": rid,
                        "bucket": bucket,
                        "cx": cx,
                        "cy": cy,
                        "w": w,
                        "h": h,
                        "bounds": [x1, y1, x2, y2],
                        "source": "uiautomator",
                    }
                )

    struct_digest = hashlib.sha1("|".join(struct_tokens[:120]).encode("utf-8")).hexdigest()[:10]
    dhash_prefix = compute_image_dhash(png_bytes)[:4] if png_bytes else "0000"
    g2_hash = f"g2_{struct_digest}_{dhash_prefix}"
    return {
        "g2_hash": g2_hash,
        "folded_groups": folded_groups,
        "visible_labels": visible_labels[:24],
        "controls": controls,
    }


def detect_hub_grid_tiles(
    controls: list[dict[str, Any]],
    *,
    screen_w: int = 1080,
    screen_h: int = 2400,
    min_tiles: int = 6,
) -> list[dict[str, Any]]:
    """Detect service/profile Hub-Grid icon tiles (e.g. '我的服务' 12-tile grids, '创作中心')."""
    candidates: list[dict[str, Any]] = []
    seen_pos: set[tuple[str, int, int]] = set()
    min_y = int(screen_h * 0.18)
    max_y = int(screen_h * 0.89)
    max_w = int(screen_w * 0.36)
    max_h = int(screen_h * 0.18)

    for c in controls:
        if c.get("bucket") in ("bottom_tab", "top_tab"):
            continue
        label = A11Y_SUFFIX_RE.sub("", str(c.get("label") or "").strip()).strip()
        if not label or len(label) < 2 or len(label) > 10:
            continue
        if not is_safe_tile_label(label) or DISMISS_OVERLAY_RE.match(label) or NOISE_GAP_LABEL_RE.match(label):
            continue
        cx, cy = int(c.get("cx") or 0), int(c.get("cy") or 0)
        w, h = int(c.get("w") or 0), int(c.get("h") or 0)
        if not (min_y <= cy <= max_y and 24 <= w <= max_w and 24 <= h <= max_h):
            continue
        key = (label, cx // 40, cy // 40)
        if key in seen_pos:
            continue
        seen_pos.add(key)
        candidates.append({**c, "label": label})

    if len(candidates) < min_tiles:
        return []

    row_tol = max(48, int(screen_h * 0.055))
    candidates.sort(key=lambda c: (int(c["cy"]), int(c["cx"])))
    rows: list[list[dict[str, Any]]] = []
    for c in candidates:
        placed = False
        for row in rows:
            if abs(int(c["cy"]) - int(row[0]["cy"])) <= row_tol:
                row.append(c)
                placed = True
                break
        if not placed:
            rows.append([c])

    if not rows or max(len(r) for r in rows) < 3:
        return []
    grid_rows = [sorted(r, key=lambda c: int(c["cx"])) for r in rows if len(r) >= 2]
    flattened = [tile for row in grid_rows for tile in row]
    if len(flattened) < min_tiles:
        return []
    return flattened


# ---------------------------------------------------------------------------
# Checkpoint Load / Save & Legacy Graph Import (Web-Parity Resume Engine)
# ---------------------------------------------------------------------------

def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_or_init_checkpoint(
    out_dir: Path,
    *,
    surface: str,
    target: str,
    resume: bool = True,
) -> dict[str, Any]:
    """Load existing `checkpoint.json` (or auto-import `nav_graph.json` / legacy `graph.json`).

    When `resume=False`, returns a fresh empty checkpoint state.
    """
    state: dict[str, Any] = {
        "schema": "webanything-surface-checkpoint-v1",
        "surface": surface,
        "target": target,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "nodes": {},
        "edges": [],
        "completed_tabs": [],
        "clicked_sigs": [],
        "attempted_targets": [],
        "hub_grids_swept": 0,
        "grid_tiles_captured": 0,
    }
    if not resume:
        return state

    ckpt_path = out_dir / "checkpoint.json"
    if ckpt_path.is_file():
        try:
            loaded = json.loads(ckpt_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update(loaded)
                if isinstance(state.get("nodes"), list):
                    state["nodes"] = {n["id"]: n for n in state["nodes"] if isinstance(n, dict) and n.get("id")}
                return state
        except Exception:
            pass

    # Fallback 1: import existing nav_graph.json
    nav_path = out_dir / "nav_graph.json"
    if nav_path.is_file():
        try:
            nav = json.loads(nav_path.read_text(encoding="utf-8"))
            for n in nav.get("nodes") or []:
                if isinstance(n, dict) and n.get("id"):
                    state["nodes"][n["id"]] = n
            state["edges"] = list(nav.get("edges") or [])
            stats = nav.get("stats") or {}
            state["hub_grids_swept"] = int(stats.get("hub_grids_swept") or 0)
            state["grid_tiles_captured"] = int(stats.get("grid_tiles_captured") or 0)
            for e in state["edges"]:
                lbl = str(e.get("label") or "").strip()
                if lbl:
                    state["clicked_sigs"].append(f"{e.get('from', '')}:{lbl}")
            return state
        except Exception:
            pass

    # Fallback 2: auto-import legacy Kakashi `graph.json` with G2 dedup metadata
    legacy_path = out_dir / "graph.json"
    if legacy_path.is_file():
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
            tpls = legacy.get("templates") or []
            if isinstance(tpls, dict):
                tpls = list(tpls.values())
            for t in tpls:
                if not isinstance(t, dict) or not t.get("id"):
                    continue
                state["nodes"][t["id"]] = {
                    "id": t["id"],
                    "label": str(t.get("label") or t["id"]),
                    "activity_or_route": str(t.get("activity") or t.get("route") or ""),
                    "root_tab": str(t.get("root_tab") or ""),
                    "depth": int(t.get("depth") or 0),
                    "is_hub_grid": bool(t.get("is_hub_grid", False)),
                    "screenshot": str(t.get("screenshot") or f"screenshots/{t['id']}.png"),
                    "xml": str(t.get("xml") or ""),
                    "visible_labels": list(t.get("texts") or [])[:16],
                }
            for e in legacy.get("edges") or []:
                if not isinstance(e, dict):
                    continue
                act_raw = str(e.get("action") or "")
                lbl = act_raw.split(":", 1)[-1].strip() if ":" in act_raw else act_raw.strip()
                kind = act_raw.split(":", 1)[0].strip() if ":" in act_raw else "tap"
                state["edges"].append(
                    {
                        "from": str(e.get("from") or ""),
                        "to": str(e.get("to") or ""),
                        "label": lbl,
                        "action_kind": kind,
                        "grid_tile": kind == "grid",
                    }
                )
                if lbl:
                    state["clicked_sigs"].append(f"{e.get('from', '')}:{lbl}")
        except Exception:
            pass
    return state


def save_checkpoint_and_graph(out_dir: Path, state: dict[str, Any]) -> tuple[Path, Path]:
    """Atomically persist BOTH `checkpoint.json` and deduplicated `nav_graph.json`."""
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["completed_tabs"] = list(dict.fromkeys(state.get("completed_tabs") or []))
    state["clicked_sigs"] = list(dict.fromkeys(state.get("clicked_sigs") or []))
    state["attempted_targets"] = list(dict.fromkeys(state.get("attempted_targets") or []))
    ckpt_path = out_dir / "checkpoint.json"
    _atomic_write_json(ckpt_path, state)
    nav_path = export_lite_nav_graph(
        out_dir,
        surface=str(state.get("surface") or "mobile"),
        target=str(state.get("target") or ""),
        nodes=state.get("nodes") or {},
        edges=state.get("edges") or [],
        hub_grids_swept=int(state.get("hub_grids_swept") or 0),
        grid_tiles_captured=int(state.get("grid_tiles_captured") or 0),
    )
    return ckpt_path, nav_path


def export_lite_nav_graph(
    out_dir: Path,
    *,
    surface: str,
    target: str,
    nodes: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    hub_grids_swept: int = 0,
    grid_tiles_captured: int = 0,
) -> Path:
    """Write the minimal `nav_graph.json` artifact alongside `screenshots/*.png`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    seen_e: set[tuple[str, str, str]] = set()
    clean_edges: list[dict[str, Any]] = []
    for e in edges:
        key = (str(e.get("from", "")), str(e.get("label", "")), str(e.get("to", "")))
        if key in seen_e or not key[0] or not key[2]:
            continue
        seen_e.add(key)
        clean_edges.append(
            {
                "from": key[0],
                "to": key[2],
                "label": key[1],
                "action_kind": str(e.get("action_kind") or "tap"),
                "grid_tile": bool(e.get("grid_tile", False)),
            }
        )

    clean_nodes = [
        {
            "id": nid,
            "label": str(n.get("label") or nid),
            "activity_or_route": str(n.get("activity_or_route") or n.get("activity") or n.get("route") or ""),
            "root_tab": str(n.get("root_tab") or ""),
            "depth": int(n.get("depth") or 0),
            "is_hub_grid": bool(n.get("is_hub_grid", False)),
            "screenshot": str(n.get("screenshot") or f"screenshots/{nid}.png"),
            "visible_labels": list(n.get("visible_labels") or n.get("texts") or [])[:16],
        }
        for nid, n in nodes.items()
    ]

    payload = {
        "schema": "webanything-surface-nav-graph-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "surface": surface,
        "target": target,
        "stats": {
            "screens": len(clean_nodes),
            "edges": len(clean_edges),
            "hub_grids_swept": int(hub_grids_swept),
            "grid_tiles_captured": int(grid_tiles_captured),
        },
        "nodes": clean_nodes,
        "edges": clean_edges,
    }
    out_path = out_dir / "nav_graph.json"
    _atomic_write_json(out_path, payload)
    return out_path


# ---------------------------------------------------------------------------
# Zero-Human Automatic Gap Discovery (XML + nav_graph + preflight-browser)
# ---------------------------------------------------------------------------

def _normalize_tab_hint(raw_tab: str) -> str:
    txt = str(raw_tab or "").strip()
    if "," in txt:
        txt = txt.split(",", 1)[0].strip()
    return txt


def discover_auto_recapture_gaps(
    capture_dir: Path,
    *,
    package: str = "",
    preflight_browser_path: Path | None = None,
    max_requests: int = 36,
) -> dict[str, Any]:
    """Zero-human deterministic gap generator combining 2 automated sources:
    1. Preflight `semantic_destination_mismatches` (highest priority P0 misrouted hub tiles).
    2. Unclicked clickable Hub-Grid / service tiles found in captured `ui_trees/*.xml`
       that have zero outgoing edge in `nav_graph.json` and are not in `attempted_targets`.
    """
    state = load_or_init_checkpoint(capture_dir, surface="mobile", target=package, resume=True)
    nodes: dict[str, dict[str, Any]] = state.get("nodes") or {}
    edges: list[dict[str, Any]] = state.get("edges") or []
    attempted = {str(x).strip().lower() for x in (state.get("attempted_targets") or []) if str(x).strip()}

    captured_labels: set[str] = set()
    for e in edges:
        lbl = str(e.get("label") or "").strip()
        if lbl:
            captured_labels.add(lbl.lower())
    for n in nodes.values():
        for lbl in (n.get("visible_labels") or [])[:2]:
            # Only treat exact page title matches as captured when reached at depth >= 1
            if int(n.get("depth") or 0) >= 1 and isinstance(lbl, str) and len(lbl.strip()) >= 2:
                captured_labels.add(lbl.strip().lower())

    requests: list[dict[str, Any]] = []
    seen_req: set[tuple[str, str]] = set()

    def _add_request(root_tab: str, target_label: str, *, source: str, priority: str, parent_id: str = "") -> None:
        lbl = re.sub(r"\s+", " ", (target_label or "").strip())
        if len(lbl) < 2 or len(lbl) > 16:
            return
        if not is_safe_tile_label(lbl) or DISMISS_OVERLAY_RE.match(lbl) or NOISE_GAP_LABEL_RE.match(lbl):
            return
        tab_norm = _normalize_tab_hint(root_tab) or "我的"
        key = (tab_norm.lower(), lbl.lower())
        attempt_key = f"{tab_norm.lower()}::{lbl.lower()}"
        if key in seen_req or attempt_key in attempted:
            return
        seen_req.add(key)
        requests.append(
            {
                "root_tab": tab_norm,
                "target_label": lbl,
                "source": source,
                "priority": priority,
                "parent_node_id": parent_id,
            }
        )

    # Source 1 (P0): Automated semantic_misroute findings from preflight-browser.json
    if preflight_browser_path and preflight_browser_path.is_file():
        try:
            pb = json.loads(preflight_browser_path.read_text(encoding="utf-8"))
            audit = (
                pb.get("fake_panel_and_semantic_audit")
                or pb.get("interaction_and_layout_audit", {}).get("fake_panel_and_semantic_audit")
                or {}
            )
            for item in audit.get("semantic_destination_mismatches") or []:
                lbl = str(item.get("label") or "").strip()
                route = str(item.get("route") or "")
                tab_hint = "我的" if any(k in route.lower() for k in ("mine", "/my", "/me", "profile")) else "首页"
                if lbl:
                    _add_request(tab_hint, lbl, source="preflight_semantic_misroute", priority="P0")
        except Exception:
            pass

    # Source 2 (P1): Unclicked Hub-Grid & service tiles present in captured ui_trees/*.xml
    # Prioritize profile/service/mall hub tabs ahead of generic feed tabs.
    xml_dir = capture_dir / "ui_trees"
    if xml_dir.is_dir():
        def _tab_rank(item: tuple[str, dict[str, Any]]) -> int:
            t = _normalize_tab_hint(item[1].get("root_tab") or "")
            if any(k in t for k in ("我的", "我", "服务", "会员购", "商城", "发现", "更多")):
                return 0
            if t in ("", "root"):
                return 2
            return 1

        for nid, node in sorted(nodes.items(), key=_tab_rank):
            # Only scan root/hub screens (depth == 0) so detail-page action rows (like/coin/share) never pollute gaps
            if int(node.get("depth") or 0) > 0:
                continue
            xml_rel = str(node.get("xml") or f"ui_trees/{nid}.xml")
            xml_path = capture_dir / xml_rel
            if not xml_path.is_file():
                continue
            try:
                xml_str = xml_path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            parsed = fold_repeating_xml_nodes(xml_str, package=package)
            hub_tiles = detect_hub_grid_tiles(parsed["controls"], min_tiles=6)
            tab_name = _normalize_tab_hint(node.get("root_tab") or "")
            if tab_name == "root":
                tab_name = "首页"
            for tile in hub_tiles:
                lbl = A11Y_SUFFIX_RE.sub("", str(tile.get("label") or "").strip()).strip()
                if not lbl or lbl.lower() in captured_labels:
                    continue
                _add_request(tab_name or "我的", lbl, source="xml_unclicked_hub_tile", priority="P1", parent_id=nid)

    requests = requests[:max_requests]
    out_payload = {
        "schema": "webanything-mobile-recapture-requests-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "capture_dir": str(capture_dir),
        "total_requests": len(requests),
        "requests": requests,
    }
    _atomic_write_json(capture_dir / "mobile_recapture_requests.json", out_payload)
    return out_payload


# ---------------------------------------------------------------------------
# Automated Mobile Resume & Targeted Recapture Runners (Zero Human Needed)
# ---------------------------------------------------------------------------

def _match_control_by_label(
    controls: list[dict[str, Any]], target_label: str, *, exclude_bottom_tabs: bool = False
) -> dict[str, Any] | None:
    tgt = re.sub(r"\s+", "", (target_label or "").strip()).lower()
    if not tgt:
        return None
    pool = [c for c in controls if not (exclude_bottom_tabs and c.get("bucket") == "bottom_tab")]
    # Pass 1: exact normalized match
    for c in pool:
        lbl = re.sub(r"\s+", "", str(c.get("label") or "").strip()).lower()
        if lbl == tgt:
            return c
    # Pass 2: forward containment only (e.g. target "我的课程" matches "我的课程 3节", never short tab "我的")
    for c in pool:
        lbl = re.sub(r"\s+", "", str(c.get("label") or "").strip()).lower()
        if lbl and tgt in lbl:
            return c
    return None


def compute_outer_edge_luma(png_bytes: bytes) -> float:
    """Estimate outer-strip brightness (0..255) on lower 60% of a mobile screenshot to detect dark scrim modals."""
    if not png_bytes:
        return 255.0
    try:
        from PIL import Image
        import io as _io

        with Image.open(_io.BytesIO(png_bytes)).convert("L") as im:
            small = im.resize((120, 240), Image.Resampling.BILINEAR)
            px = list(small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata())
            vals = [px[y * 120 + x] for y in range(90, 224) for x in (*range(0, 7), *range(113, 120))]
            return sum(vals) / max(1, len(vals))
    except Exception:
        return 255.0


def dismiss_first_open_popup_if_present(
    adb: Any,
    xml_str: str,
    png_bytes: bytes,
    controls: list[dict[str, Any]],
    *,
    depth: int = 1,
) -> tuple[str, bytes, bool]:
    """Automatically dismiss first-open promotional modals/scrims during Mobile capture.

    Triggers when either `POPUP_OVERLAY_TEXT_RE` matches XML text or a depth>=1 subpage shows a
    uniformly dimmed scrim (`72 <= edge_luma <= 178`). Tries explicit close controls first, then
    standard center-bottom `×` and outer scrim fallback taps, keeping the cleaned capture only when
    edge brightness recovers (>= +20 luma or >= 205) or modal tokens clear.
    """
    if not png_bytes:
        return xml_str, png_bytes, False
    has_text_modal = bool(POPUP_OVERLAY_TEXT_RE.search(xml_str or ""))
    luma0 = compute_outer_edge_luma(png_bytes)
    has_scrim = depth >= 1 and (72.0 <= luma0 <= 178.0)
    if not (has_text_modal or has_scrim):
        return xml_str, png_bytes, False

    tap_points: list[tuple[float, float]] = []
    for c in controls:
        lbl = str(c.get("label") or "").strip()
        if lbl and DISMISS_OVERLAY_RE.match(lbl):
            tap_points.append((float(c["cx"]) / max(1, adb.width), float(c["cy"]) / max(1, adb.height)))
    tap_points.extend([(0.50, 0.79), (0.50, 0.72), (0.91, 0.48)])

    for nx, ny in tap_points[:4]:
        try:
            adb.tap_norm(nx, ny)
            time.sleep(1.1)
            new_png = adb.screenshot_png()
            new_xml = adb.dump_xml()
            new_luma = compute_outer_edge_luma(new_png)
            still_modal = bool(POPUP_OVERLAY_TEXT_RE.search(new_xml or ""))
            if (new_luma >= luma0 + 20.0 or new_luma >= 205.0) and not still_modal:
                return new_xml, new_png, True
            if has_text_modal and not still_modal and new_luma >= luma0 - 5.0:
                return new_xml, new_png, True
        except Exception:
            break
    return xml_str, png_bytes, False


def _make_observer(adb: Any, ocr: Any, package: str, out_dir: Path, state: dict[str, Any]):
    shots_dir = out_dir / "screenshots"
    xml_dir = out_dir / "ui_trees"
    shots_dir.mkdir(parents=True, exist_ok=True)
    xml_dir.mkdir(parents=True, exist_ok=True)
    nodes: dict[str, dict[str, Any]] = state["nodes"]
    edges: list[dict[str, Any]] = state["edges"]

    def observe(via: str, from_id: str | None, root_tab: str, depth: int, *, grid_tile: bool = False) -> dict[str, Any]:
        import kakashi_device_hub as kh

        xml_str = adb.dump_xml()
        png_bytes = adb.screenshot_png()
        st = adb.get_status()
        act = st.get("foreground_activity") or "unknown"
        folded = fold_repeating_xml_nodes(
            xml_str, package=package, screen_w=adb.width, screen_h=adb.height, png_bytes=png_bytes
        )
        controls = folded["controls"]
        # Auto-dismiss first-open promotional modal overlays so captured ground truth is unobstructed
        xml_str, png_bytes, dismissed = dismiss_first_open_popup_if_present(
            adb, xml_str, png_bytes, controls, depth=depth
        )
        if dismissed:
            folded = fold_repeating_xml_nodes(
                xml_str, package=package, screen_w=adb.width, screen_h=adb.height, png_bytes=png_bytes
            )
            controls = folded["controls"]
        visible_labels = folded["visible_labels"]
        g2 = folded["g2_hash"]

        if len(controls) < 2 and png_bytes:
            ocr_items = ocr.recognize_png(png_bytes)
            if ocr_items:
                ocr_sh, ocr_txts, ocr_ctrls = kh.parse_ocr_controls(ocr_items, adb.width, adb.height)
                g2 = f"ocr_{ocr_sh}"
                visible_labels = list(dict.fromkeys(ocr_txts + visible_labels))[:20]
                controls = ocr_ctrls + controls

        grid_tiles = detect_hub_grid_tiles(controls, screen_w=adb.width, screen_h=adb.height)
        tid = "mob_" + hashlib.sha1(f"{act}|{g2}".encode("utf-8")).hexdigest()[:10]
        if tid not in nodes:
            (shots_dir / f"{tid}.png").write_bytes(png_bytes)
            if xml_str.strip():
                (xml_dir / f"{tid}.xml").write_text(xml_str, encoding="utf-8")
            nodes[tid] = {
                "id": tid,
                "label": " / ".join(visible_labels[:3]) or act.split(".")[-1],
                "activity_or_route": act,
                "root_tab": root_tab,
                "depth": depth,
                "is_hub_grid": bool(grid_tiles),
                "screenshot": f"screenshots/{tid}.png",
                "xml": f"ui_trees/{tid}.xml" if xml_str.strip() else "",
                "visible_labels": visible_labels,
            }
        if from_id and from_id != tid:
            edges.append(
                {
                    "from": from_id,
                    "to": tid,
                    "label": via,
                    "action_kind": "grid_1hop" if grid_tile else "tap",
                    "grid_tile": grid_tile,
                }
            )
        return {
            "tid": tid,
            "activity": act,
            "controls": controls,
            "grid_tiles": grid_tiles,
            "visible_labels": visible_labels,
        }

    return observe


def run_mobile_lite_sweep(
    *,
    package: str,
    out_dir: Path,
    serial: str | None = None,
    per_tab_steps: int = 42,
    max_depth: int = 3,
    sweep_hub_grids: bool = True,
    resume: bool = True,
    only_tab: str = "",
) -> dict[str, Any]:
    """Run 0-LLM Mobile full-screenshot + Hub-Grid 1-hop sweep with automatic checkpoint resume."""
    import kakashi_device_hub as kh

    adb = kh.HeadlessAdbBridge(serial=serial)
    ocr = kh.MacVisionOCR()
    state = load_or_init_checkpoint(out_dir, surface="mobile", target=package, resume=resume)
    completed_tabs = set(state.get("completed_tabs") or [])
    clicked_sigs = set(state.get("clicked_sigs") or [])
    observe = _make_observer(adb, ocr, package, out_dir, state)

    adb.launch_package(package)
    time.sleep(2.4)
    root_obs = observe("init", None, "root", 0)
    bottom_tabs = sorted(
        [c for c in root_obs["controls"] if c["bucket"] == "bottom_tab" and is_safe_tile_label(c["label"])],
        key=lambda c: c["cx"],
    )
    if not bottom_tabs:
        bottom_tabs = [{"label": "首页", "cx": int(adb.width * 0.12), "cy": int(adb.height * 0.94)}]

    for tab in bottom_tabs:
        tlabel = _normalize_tab_hint(tab.get("label") or f"tab@{tab['cx']}")
        if only_tab and only_tab not in tlabel:
            continue
        if resume and tlabel in completed_tabs and not only_tab:
            continue

        adb.tap_norm(tab["cx"] / adb.width, tab["cy"] / adb.height)
        time.sleep(1.5)
        tab_obs = observe(f"tab:{tlabel}", root_obs["tid"], tlabel, 0)
        steps_used = 0

        if sweep_hub_grids:
            for scroll_round in range(3):
                tiles = [
                    t
                    for t in tab_obs["grid_tiles"]
                    if f"{tlabel}:{t['label']}" not in clicked_sigs
                ]
                if tiles:
                    state["hub_grids_swept"] = int(state.get("hub_grids_swept") or 0) + 1
                    for tile in tiles:
                        if steps_used >= per_tab_steps:
                            break
                        sig = f"{tlabel}:{tile['label']}"
                        clicked_sigs.add(sig)
                        state["clicked_sigs"].append(sig)
                        adb.tap_norm(tile["cx"] / adb.width, tile["cy"] / adb.height)
                        time.sleep(1.6)
                        steps_used += 1
                        child = observe(tile["label"], tab_obs["tid"], tlabel, 1, grid_tile=True)
                        if child["tid"] != tab_obs["tid"]:
                            state["grid_tiles_captured"] = int(state.get("grid_tiles_captured") or 0) + 1
                            adb.key("back")
                            time.sleep(1.2)
                        save_checkpoint_and_graph(out_dir, state)
                if scroll_round < 2 and steps_used < per_tab_steps:
                    adb.swipe_norm(0.5, 0.74, 0.5, 0.26, duration_ms=420)
                    time.sleep(1.2)
                    tab_obs = observe(f"scroll:{tlabel}:{scroll_round + 1}", tab_obs["tid"], tlabel, 0)

        completed_tabs.add(tlabel)
        state["completed_tabs"] = sorted(completed_tabs)
        save_checkpoint_and_graph(out_dir, state)

    _, nav_path = save_checkpoint_and_graph(out_dir, state)
    return json.loads(nav_path.read_text(encoding="utf-8"))


def run_mobile_auto_recapture(
    *,
    package: str,
    out_dir: Path,
    serial: str | None = None,
    requests_path: Path | None = None,
    preflight_browser_path: Path | None = None,
    explicit_targets: list[str] | None = None,
    default_tab: str = "我的",
    max_scrolls_to_find: int = 3,
    max_targets: int = 24,
) -> dict[str, Any]:
    """Zero-human targeted incremental recapture merged in-place into `nav_graph.json`.

    Mirrors Web's `web_prescan.py recapture`:
    - Loads existing `checkpoint.json` / `nav_graph.json` (never wipes prior screenshots).
    - Reads gaps from `--requests`, `--preflight-browser`, `--target`, or `--auto-gaps`.
    - Navigates automatically to each gap's `root_tab`, scrolls up to `max_scrolls_to_find`
      screens to locate the target control via XML + Vision OCR, captures 1-hop landing
      screen, merges into `nav_graph.json`, and persists `attempted_targets` atomically.
    """
    import kakashi_device_hub as kh

    state = load_or_init_checkpoint(out_dir, surface="mobile", target=package, resume=True)
    attempted = set(state.get("attempted_targets") or [])

    items: list[dict[str, Any]] = []
    for t in explicit_targets or []:
        if str(t).strip():
            items.append({"root_tab": default_tab, "target_label": str(t).strip(), "source": "cli_target"})
    if requests_path and requests_path.is_file():
        raw = json.loads(requests_path.read_text(encoding="utf-8"))
        req_list = raw.get("requests", raw) if isinstance(raw, dict) else raw
        if isinstance(req_list, list):
            items.extend(x for x in req_list if isinstance(x, dict))
    if not items:
        auto = discover_auto_recapture_gaps(
            out_dir, package=package, preflight_browser_path=preflight_browser_path, max_requests=max_targets
        )
        items.extend(auto.get("requests") or [])

    # Filter out already attempted items
    pending: list[dict[str, Any]] = []
    for it in items:
        tab = _normalize_tab_hint(it.get("root_tab") or default_tab) or default_tab
        lbl = str(it.get("target_label") or "").strip()
        if not lbl:
            continue
        akey = f"{tab.lower()}::{lbl.lower()}"
        if akey in attempted:
            continue
        pending.append({"root_tab": tab, "target_label": lbl, "attempt_key": akey, "path": it.get("path") or []})
        if len(pending) >= max_targets:
            break

    if not pending:
        _, nav_path = save_checkpoint_and_graph(out_dir, state)
        return {"captured": 0, "skipped_or_empty": True, "nav_graph": str(nav_path)}

    adb = kh.HeadlessAdbBridge(serial=serial)
    ocr = kh.MacVisionOCR()
    observe = _make_observer(adb, ocr, package, out_dir, state)

    adb.launch_package(package)
    time.sleep(2.4)
    root_obs = observe("recapture_init", None, "root", 0)
    bottom_tabs = [c for c in root_obs["controls"] if c["bucket"] == "bottom_tab"]

    def _goto_tab(tab_name: str) -> dict[str, Any]:
        for _ in range(4):
            cur = observe("unwind", None, tab_name, 0)
            bt = _match_control_by_label([c for c in cur["controls"] if c["bucket"] == "bottom_tab"], tab_name)
            if bt:
                adb.tap_norm(bt["cx"] / adb.width, bt["cy"] / adb.height)
                time.sleep(1.4)
                return observe(f"tab:{tab_name}", cur["tid"], tab_name, 0)
            adb.key("back")
            time.sleep(1.1)
        bt = _match_control_by_label(bottom_tabs, tab_name)
        if bt:
            adb.tap_norm(bt["cx"] / adb.width, bt["cy"] / adb.height)
            time.sleep(1.4)
        return observe(f"tab:{tab_name}", root_obs["tid"], tab_name, 0)

    captured = 0
    not_found: list[str] = []
    for req in pending:
        tab_name = req["root_tab"]
        lbl = req["target_label"]
        attempted.add(req["attempt_key"])
        state["attempted_targets"] = sorted(attempted)

        tab_obs = _goto_tab(tab_name)
        target_ctrl = _match_control_by_label(tab_obs["controls"], lbl, exclude_bottom_tabs=True)
        for s_idx in range(max_scrolls_to_find):
            if target_ctrl:
                break
            adb.swipe_norm(0.5, 0.74, 0.5, 0.28, duration_ms=420)
            time.sleep(1.2)
            tab_obs = observe(f"recap_scroll:{tab_name}:{s_idx + 1}", tab_obs["tid"], tab_name, 0)
            target_ctrl = _match_control_by_label(tab_obs["controls"], lbl, exclude_bottom_tabs=True)

        if not target_ctrl:
            not_found.append(f"{tab_name}:{lbl}")
            save_checkpoint_and_graph(out_dir, state)
            continue

        adb.tap_norm(target_ctrl["cx"] / adb.width, target_ctrl["cy"] / adb.height)
        time.sleep(1.8)
        child = observe(lbl, tab_obs["tid"], tab_name, 1, grid_tile=True)
        if child["tid"] != tab_obs["tid"]:
            captured += 1
            state["grid_tiles_captured"] = int(state.get("grid_tiles_captured") or 0) + 1
            # Optional multi-step path drill (e.g. ["进店铺", "加入购物车"])
            cur_step = child
            for sub_lbl in req.get("path") or []:
                sub_ctrl = _match_control_by_label(cur_step["controls"], str(sub_lbl))
                if not sub_ctrl:
                    break
                adb.tap_norm(sub_ctrl["cx"] / adb.width, sub_ctrl["cy"] / adb.height)
                time.sleep(1.7)
                nxt = observe(str(sub_lbl), cur_step["tid"], tab_name, 2, grid_tile=False)
                if nxt["tid"] != cur_step["tid"]:
                    captured += 1
                    cur_step = nxt
            adb.key("back")
            time.sleep(1.2)
        save_checkpoint_and_graph(out_dir, state)

    _, nav_path = save_checkpoint_and_graph(out_dir, state)
    return {
        "captured": captured,
        "attempted_total": len(pending),
        "not_found": not_found,
        "nav_graph": str(nav_path),
    }


# ---------------------------------------------------------------------------
# Auto-Manifest Builder for Mobile Visual Diff (`preflight_apk_diff.py`)
# ---------------------------------------------------------------------------

POPUP_OVERLAY_TEXT_RE = re.compile(
    r"(限时优惠砸中啦|立刻收下|收下并使用|获得\s*\d+\s*张优惠券|惊喜大福利|"
    r"去看看我的公益成就|不再提醒|进入未成年人模式)",
    re.IGNORECASE,
)

# Deterministic mapping from Android capture labels / slugs -> candidate /m/* routes.
MOBILE_LABEL_ROUTE_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"^(?:wallet|我的钱包|钱包)$", re.I), "wallet", "/m/wallet"),
    (re.compile(r"^(?:creator_home|创作中心)$", re.I), "creator_home", "/m/creator?tab=home"),
    (re.compile(r"^(?:creator_works|稿件管理)$", re.I), "creator_works", "/m/creator?tab=works"),
    (re.compile(r"^(?:creator_data|数据中心)$", re.I), "creator_data", "/m/creator?tab=data"),
    (re.compile(r"^(?:courses|我的课程|课堂)$", re.I), "courses", "/m/courses"),
    (re.compile(r"^(?:game|游戏中心)$", re.I), "game", "/m/game"),
    (re.compile(r"^(?:manga|漫画|哔哩哔哩漫画)$", re.I), "manga", "/m/manga"),
    (re.compile(r"^(?:charity|哔哩哔哩公益|公益)$", re.I), "charity", "/m/charity"),
    (re.compile(r"^(?:community|社区中心)$", re.I), "community", "/m/community"),
    (re.compile(r"^(?:activity|有奖活动)$", re.I), "activity", "/m/activity"),
    (re.compile(r"^(?:vip|大会员中心|会员中心)$", re.I), "vip", "/m/vip"),
    (re.compile(r"^(?:my_live|我的直播)$", re.I), "my_live", "/m/my-live"),
    (re.compile(r"^(?:support|联系客服|客服中心)$", re.I), "support", "/m/support"),
    (re.compile(r"^(?:cast|投屏|哔哩必连)$", re.I), "cast", "/m/cast"),
    (re.compile(r"^(?:scan|扫一扫|扫描二维码)$", re.I), "scan", "/m/scan"),
    (re.compile(r"^(?:dressup|个性装扮|装扮商城|主题)$", re.I), "dressup", "/m/dressup"),
    (re.compile(r"^(?:mini|在用小程序|最近使用的小程序)$", re.I), "mini", "/m/mini"),
    (re.compile(r"^(?:free_data|免流量服务|免流服务)$", re.I), "free_data", "/m/free-data"),
    (re.compile(r"^(?:promo|必火推广)$", re.I), "promo", "/m/promo"),
    (re.compile(r"^(?:listen|听视频)$", re.I), "listen", "/m/listen"),
    (re.compile(r"^(?:mine|我的|我的主页)$", re.I), "mine", "/m/mine"),
    (re.compile(r"^(?:settings|设置)$", re.I), "settings", "/m/settings"),
    (re.compile(r"^(?:mall|会员购)$", re.I), "mall", "/m/mall"),
    (re.compile(r"^(?:mall_orders|会员购订单|全部订单|订单)$", re.I), "mall_orders", "/m/mall/orders"),
    (re.compile(r"^(?:cart|购物车)$", re.I), "cart", "/m/mall/cart"),
    (re.compile(r"^(?:dynamic|动态|关注)$", re.I), "dynamic", "/m/dynamic"),
    (re.compile(r"^(?:popular|热门)$", re.I), "popular", "/m/popular"),
    (re.compile(r"^(?:home|首页|推荐)$", re.I), "home", "/m"),
    (re.compile(r"^(?:search|搜索)$", re.I), "search", "/m/search"),
    (re.compile(r"^(?:space|空间|个人空间)$", re.I), "space", "/m/space"),
    (re.compile(r"^(?:messages|消息)$", re.I), "messages", "/m/messages"),
    (re.compile(r"^(?:workbench|工作台)$", re.I), "workbench", "/m/workbench"),
    (re.compile(r"^(?:docs|云文档)$", re.I), "docs", "/m/docs"),
    (re.compile(r"^(?:calendar|日历)$", re.I), "calendar", "/m/calendar"),
)


def detect_apk_popup_overlay(xml_path: Path | None, sample_texts: list[str] | None = None) -> tuple[bool, list[str]]:
    """Detect whether an Android capture was partially obscured by a first-open promo/dialog overlay."""
    blob_parts: list[str] = list(sample_texts or [])
    if xml_path and xml_path.is_file():
        try:
            root = ET.fromstring(xml_path.read_text(encoding="utf-8", errors="ignore"))
            for n in root.iter("node"):
                t = (n.attrib.get("text") or "").strip()
                d = (n.attrib.get("content-desc") or "").strip()
                if t:
                    blob_parts.append(t)
                if d:
                    blob_parts.append(d)
        except Exception:
            pass
    blob = "\n".join(blob_parts)
    hits = sorted({m.group(0).strip() for m in POPUP_OVERLAY_TEXT_RE.finditer(blob)})
    return bool(hits), hits


def _resolve_mobile_route(
    candidates: list[str],
    available_routes: set[str] | None = None,
) -> tuple[str, str] | None:
    """Resolve a captured screen's label/slug candidates onto (stem, route)."""
    for raw in candidates:
        tok = A11Y_SUFFIX_RE.sub("", str(raw or "").strip()).strip()
        if not tok:
            continue
        for pat, stem, route in MOBILE_LABEL_ROUTE_RULES:
            if pat.search(tok):
                base_route = route.split("?", 1)[0].rstrip("/") or "/"
                if available_routes is None or base_route in available_routes:
                    return stem, route
    return None


def build_apk_diff_manifest(
    capture_dir: Path,
    *,
    out_path: Path | None = None,
    available_routes: set[str] | None = None,
    explicit_route_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Automatically build an `apk_manifest.json` for `preflight_apk_diff.py` from a Mobile capture dir.

    Supports three capture layouts automatically:
      1) `nav_graph.json` (produced by `surface_lite_crawler.py mobile` / `recapture`)
      2) `manifest.json` / `pages/manifest.json` (targeted recapture manifest)
      3) Flat directory of `<slug>.png` + optional `<slug>.xml` files
    """
    capture_dir = capture_dir.resolve()
    route_map = dict(explicit_route_map or {})
    routes_out: list[dict[str, Any]] = []
    seen_stems: set[str] = set()
    unmatched: list[dict[str, Any]] = []

    def _add_entry(
        stem: str,
        route: str,
        png_path: Path,
        xml_path: Path | None,
        sample_texts: list[str] | None = None,
        source_label: str = "",
    ) -> None:
        if not png_path.is_file() or stem in seen_stems:
            return
        seen_stems.add(stem)
        has_popup, popup_hits = detect_apk_popup_overlay(xml_path, sample_texts)
        routes_out.append({
            "stem": stem,
            "route": route,
            "apk_png": str(png_path.resolve()),
            "apk_xml": str(xml_path.resolve()) if (xml_path and xml_path.is_file()) else None,
            "source_label": source_label or stem,
            "has_popup_overlay": has_popup,
            "popup_overlay_hits": popup_hits[:6],
        })

    # Mode 1: nav_graph.json
    nav_path = capture_dir / "nav_graph.json"
    if nav_path.is_file():
        try:
            nav = json.loads(nav_path.read_text(encoding="utf-8"))
        except Exception:
            nav = {}
        nodes = nav.get("nodes") or []
        edges = nav.get("edges") or []
        edge_labels_by_dst: dict[str, list[str]] = {}
        for e in edges:
            dst = str(e.get("to") or e.get("dst") or "")
            lbl = str(e.get("label") or "").strip()
            if dst and lbl:
                edge_labels_by_dst.setdefault(dst, []).append(lbl)
        for n in nodes:
            tid = str(n.get("id") or n.get("template_id") or "")
            png_rel = str(n.get("screenshot") or "").strip()
            xml_rel = str(n.get("xml") or "").strip()
            if not png_rel:
                continue
            png_p = (capture_dir / png_rel) if not Path(png_rel).is_absolute() else Path(png_rel)
            xml_p = ((capture_dir / xml_rel) if not Path(xml_rel).is_absolute() else Path(xml_rel)) if xml_rel else None
            cands = (
                edge_labels_by_dst.get(tid, [])
                + [str(n.get("trigger_label") or ""), str(n.get("tab") or ""), png_p.stem]
            )
            if tid in route_map:
                _add_entry(png_p.stem, route_map[tid], png_p, xml_p, n.get("visible_labels"), source_label=cands[0] if cands else tid)
                continue
            resolved = _resolve_mobile_route(cands, available_routes)
            if resolved:
                stem, rt = resolved
                _add_entry(stem, rt, png_p, xml_p, n.get("visible_labels"), source_label=cands[0] if cands else stem)
            else:
                unmatched.append({"id": tid, "candidates": [c for c in cands if c][:4], "png": str(png_p)})

    # Mode 2: pages/manifest.json or manifest.json (list of {slug, png, texts})
    for m_cand in (capture_dir / "pages" / "manifest.json", capture_dir / "manifest.json"):
        if not m_cand.is_file():
            continue
        try:
            raw_m = json.loads(m_cand.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = raw_m if isinstance(raw_m, list) else (raw_m.get("routes") or [])
        for it in items:
            if not isinstance(it, dict):
                continue
            slug = str(it.get("slug") or it.get("stem") or "").strip()
            png_raw = str(it.get("png") or it.get("apk_png") or "").strip()
            if not png_raw:
                continue
            png_p = Path(png_raw) if Path(png_raw).is_absolute() else (m_cand.parent / png_raw)
            xml_raw = str(it.get("xml") or it.get("apk_xml") or "").strip()
            xml_p = (Path(xml_raw) if Path(xml_raw).is_absolute() else (m_cand.parent / xml_raw)) if xml_raw else png_p.with_suffix(".xml")
            explicit_rt = str(it.get("route") or route_map.get(slug) or "").strip()
            if explicit_rt:
                _add_entry(slug or png_p.stem, explicit_rt, png_p, xml_p if xml_p.is_file() else None, it.get("texts"), source_label=slug)
                continue
            resolved = _resolve_mobile_route([slug, *(it.get("texts") or [])[:3]], available_routes)
            if resolved:
                stem, rt = resolved
                _add_entry(stem, rt, png_p, xml_p if xml_p.is_file() else None, it.get("texts"), source_label=slug)
            else:
                unmatched.append({"slug": slug, "png": str(png_p)})

    # Mode 3: flat PNG + XML directory fallback (e.g. pages/*.png or screenshots/*.png)
    if not routes_out:
        for scan_dir in (capture_dir / "pages", capture_dir / "screenshots", capture_dir):
            if not scan_dir.is_dir():
                continue
            for png_p in sorted(scan_dir.glob("*.png")):
                slug = png_p.stem
                xml_p = png_p.with_suffix(".xml")
                if not xml_p.is_file():
                    alt_xml = capture_dir / "ui_trees" / f"{slug}.xml"
                    xml_p = alt_xml if alt_xml.is_file() else None
                explicit_rt = route_map.get(slug, "")
                if explicit_rt:
                    _add_entry(slug, explicit_rt, png_p, xml_p, source_label=slug)
                    continue
                resolved = _resolve_mobile_route([slug], available_routes)
                if resolved:
                    stem, rt = resolved
                    _add_entry(stem, rt, png_p, xml_p, source_label=slug)

    manifest = {
        "schema_version": 1,
        "capture_dir": str(capture_dir),
        "routes_matched": len(routes_out),
        "unmatched_screens": unmatched[:20],
        "routes": routes_out,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-Human Lightweight Mobile/PC Screenshot, Resume & Recapture CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_mob = sub.add_parser("mobile", help="Run lightweight Android full-screenshot + Hub-Grid sweep (supports --resume)")
    p_mob.add_argument("--package", required=True, help="Android package name (e.g. tv.danmaku.bili)")
    p_mob.add_argument("--out", required=True, help="Output directory for screenshots/, checkpoint.json & nav_graph.json")
    p_mob.add_argument("--serial", default=None, help="Optional ADB serial")
    p_mob.add_argument("--per-tab-steps", type=int, default=42)
    p_mob.add_argument("--max-depth", type=int, default=3)
    p_mob.add_argument("--resume", action="store_true", help="Resume from checkpoint.json / nav_graph.json / legacy graph.json")
    p_mob.add_argument("--only-tab", default="", help="Optional single root tab filter (e.g. 我的)")

    p_gaps = sub.add_parser("auto-gaps", help="Deterministically compute missing Mobile recapture requests with zero human input")
    p_gaps.add_argument("--capture-dir", required=True, help="Existing capture directory containing ui_trees/ and graph.json or nav_graph.json")
    p_gaps.add_argument("--package", default="", help="Optional Android package filter")
    p_gaps.add_argument("--preflight-browser", default="", help="Optional preflight-browser.json to pull P0 semantic_misroute gaps")
    p_gaps.add_argument("--max-requests", type=int, default=36)

    p_rec = sub.add_parser("recapture", help="Zero-human targeted incremental recapture merged in-place into nav_graph.json")
    p_rec.add_argument("--package", required=True, help="Android package name")
    p_rec.add_argument("--out", required=True, help="Existing capture directory to update in-place")
    p_rec.add_argument("--serial", default=None)
    p_rec.add_argument("--requests", default="", help="Optional mobile_recapture_requests.json path")
    p_rec.add_argument("--preflight-browser", default="", help="Optional preflight-browser.json to auto-pull P0 semantic_misroute items")
    p_rec.add_argument("--target", action="append", default=[], help="Optional explicit target label (repeatable)")
    p_rec.add_argument("--tab", default="我的", help="Default root tab for --target items")
    p_rec.add_argument("--max-targets", type=int, default=24)

    p_man = sub.add_parser("build-manifest", help="Auto-generate apk_manifest.json for preflight_apk_diff.py from captured Mobile screens")
    p_man.add_argument("--capture-dir", required=True, help="Capture directory with nav_graph.json or pages/")
    p_man.add_argument("--out", required=True, help="Output apk_manifest.json path")

    args = parser.parse_args(argv)
    if args.cmd == "mobile":
        res = run_mobile_lite_sweep(
            package=args.package,
            out_dir=Path(args.out).resolve(),
            serial=args.serial,
            per_tab_steps=args.per_tab_steps,
            max_depth=args.max_depth,
            resume=args.resume,
            only_tab=args.only_tab,
        )
        print(json.dumps(res["stats"], ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "auto-gaps":
        res = discover_auto_recapture_gaps(
            Path(args.capture_dir).resolve(),
            package=args.package,
            preflight_browser_path=Path(args.preflight_browser).resolve() if args.preflight_browser else None,
            max_requests=args.max_requests,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "recapture":
        res = run_mobile_auto_recapture(
            package=args.package,
            out_dir=Path(args.out).resolve(),
            serial=args.serial,
            requests_path=Path(args.requests).resolve() if args.requests else None,
            preflight_browser_path=Path(args.preflight_browser).resolve() if args.preflight_browser else None,
            explicit_targets=args.target,
            default_tab=args.tab,
            max_targets=args.max_targets,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "build-manifest":
        res = build_apk_diff_manifest(Path(args.capture_dir).resolve(), out_path=Path(args.out).resolve())
        print(json.dumps({"routes_matched": res["routes_matched"], "unmatched": len(res["unmatched_screens"]), "out": args.out}, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
