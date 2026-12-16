#!/usr/bin/env python3
"""Lightweight 0-LLM Full-Traversal Screenshot & Nav-Graph Crawler for Mobile & PC.

Implements the hybrid "Lightweight Real-Client Shell Traversal × Web Content Base" design:
- Borrows ONLY the high-leverage front-half traversal primitives (G2 structure hashing +
  dHash, repeating sibling card folding, Hub-Grid 1-hop full tile sweeping, overlay
  dismissal, and bounded multi-tab convergence).
- Drops ALL heavy reverse-engineering overhead (no DEX/schema guessing, no blurry
  screenshot asset cropping, no offline VLM annotation swarms) because real content,
  comments, high-res media, and SQLite tables come from WebAnything's Web base
  (`web_contract.json` + `seed.db`).

Emits ONLY two compact artifacts under `--out`:
  1. `screenshots/<screen_id>.png` — real client appearance for every discovered screen
     and every 1-hop Hub-Grid tile destination (e.g. all 12+ tiles on a '我的/服务' page).
  2. `nav_graph.json` — minimal `from -> label -> to` transition graph consumed directly
     by Mobile (`/m`) / Desktop (`/desktop`) Builders and semantic-misroute verifiers.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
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
            pixels = list(gray.getdata())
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
    # Many Android grid tiles put clickable=true on a wrapper ViewGroup and text on a child TextView.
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
    """Parse Android uiautomator XML with G2 structure hashing & repeating sibling card folding.

    Collapses >=3 sibling feed/list cards sharing `(class, resource-id)` into a single
    structural token so infinite-scroll feeds never explode into duplicate templates.
    """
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

    # Fold repeating sibling structures per parent container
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
    """Detect service/profile Hub-Grid icon tiles (e.g. '我的服务' 12-tile grids, '创作中心').

    Returns all safe, deduplicated compact grid tiles sorted top-to-bottom, left-to-right
    whenever the screen contains >= `min_tiles` compact tiles spanning >= 2 horizontal rows
    (or >= 4 tiles in a dense 4-column shortcut row plus additional service tiles).
    """
    candidates: list[dict[str, Any]] = []
    seen_pos: set[tuple[str, int, int]] = set()
    min_y = int(screen_h * 0.10)
    max_y = int(screen_h * 0.89)
    max_w = int(screen_w * 0.36)
    max_h = int(screen_h * 0.18)

    for c in controls:
        if c.get("bucket") == "bottom_tab":
            continue
        label = str(c.get("label") or "").strip()
        if not label or len(label) > 16:
            continue
        if not is_safe_tile_label(label) or DISMISS_OVERLAY_RE.match(label):
            continue
        cx, cy = int(c.get("cx") or 0), int(c.get("cy") or 0)
        w, h = int(c.get("w") or 0), int(c.get("h") or 0)
        if not (min_y <= cy <= max_y and 24 <= w <= max_w and 24 <= h <= max_h):
            continue
        key = (label, cx // 40, cy // 40)
        if key in seen_pos:
            continue
        seen_pos.add(key)
        candidates.append(c)

    if len(candidates) < min_tiles:
        return []

    # Cluster into horizontal rows (within 6% of screen height) and verify grid density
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

    grid_rows = [sorted(r, key=lambda c: int(c["cx"])) for r in rows if len(r) >= 3]
    flattened = [tile for row in grid_rows for tile in row]
    if len(flattened) < min_tiles:
        return []
    return flattened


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
    # Deduplicate edges cleanly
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
            "activity_or_route": str(n.get("activity") or n.get("route") or ""),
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
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def run_mobile_lite_sweep(
    *,
    package: str,
    out_dir: Path,
    serial: str | None = None,
    per_tab_steps: int = 42,
    max_depth: int = 3,
    sweep_hub_grids: bool = True,
) -> dict[str, Any]:
    """Run lightweight 0-LLM Mobile full-screenshot + Hub-Grid 1-hop sweep via Kakashi ADB bridge."""
    import kakashi_device_hub as kh

    adb = kh.HeadlessAdbBridge(serial=serial)
    ocr = kh.MacVisionOCR()
    shots_dir = out_dir / "screenshots"
    shots_dir.mkdir(parents=True, exist_ok=True)

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    hub_grids_swept = 0
    grid_tiles_captured = 0

    def observe(via: str, from_id: str | None, root_tab: str, depth: int, *, grid_tile: bool = False) -> dict[str, Any]:
        xml_str = adb.dump_xml()
        png_bytes = adb.screenshot_png()
        st = adb.get_status()
        act = st.get("foreground_activity") or "unknown"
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
            nodes[tid] = {
                "id": tid,
                "label": " / ".join(visible_labels[:3]) or act.split(".")[-1],
                "activity": act,
                "root_tab": root_tab,
                "depth": depth,
                "is_hub_grid": bool(grid_tiles),
                "screenshot": f"screenshots/{tid}.png",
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
        tlabel = tab.get("label") or f"tab@{tab['cx']}"
        adb.tap_norm(tab["cx"] / adb.width, tab["cy"] / adb.height)
        time.sleep(1.5)
        tab_obs = observe(f"tab:{tlabel}", root_obs["tid"], tlabel, 0)
        steps_used = 0

        # Hub-Grid 1-hop full tile sweep (e.g. '我的' / '我的服务' 12-tile walls)
        if sweep_hub_grids:
            swept_labels: set[str] = set()
            for scroll_round in range(2):
                tiles = [t for t in tab_obs["grid_tiles"] if t["label"] not in swept_labels]
                if tiles:
                    hub_grids_swept += 1
                    for tile in tiles:
                        if steps_used >= per_tab_steps:
                            break
                        swept_labels.add(tile["label"])
                        adb.tap_norm(tile["cx"] / adb.width, tile["cy"] / adb.height)
                        time.sleep(1.6)
                        steps_used += 1
                        child = observe(tile["label"], tab_obs["tid"], tlabel, 1, grid_tile=True)
                        if child["tid"] != tab_obs["tid"]:
                            grid_tiles_captured += 1
                            adb.key("back")
                            time.sleep(1.2)
                if scroll_round == 0 and steps_used < per_tab_steps:
                    adb.swipe_norm(0.5, 0.74, 0.5, 0.26, duration_ms=420)
                    time.sleep(1.2)
                    tab_obs = observe(f"scroll:{tlabel}", tab_obs["tid"], tlabel, 0)

    nav_path = export_lite_nav_graph(
        out_dir,
        surface="mobile",
        target=package,
        nodes=nodes,
        edges=edges,
        hub_grids_swept=hub_grids_swept,
        grid_tiles_captured=grid_tiles_captured,
    )
    return json.loads(nav_path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lightweight 0-LLM Mobile/PC Screenshot + Nav-Graph Crawler")
    sub = parser.add_subparsers(dest="surface", required=True)

    p_mob = sub.add_parser("mobile", help="Run lightweight Android full-screenshot + Hub-Grid 1-hop sweep")
    p_mob.add_argument("--package", required=True, help="Android package name (e.g. tv.danmaku.bili)")
    p_mob.add_argument("--out", required=True, help="Output directory for screenshots/ and nav_graph.json")
    p_mob.add_argument("--serial", default=None, help="Optional ADB serial")
    p_mob.add_argument("--per-tab-steps", type=int, default=42)
    p_mob.add_argument("--max-depth", type=int, default=3)

    args = parser.parse_args(argv)
    if args.surface == "mobile":
        res = run_mobile_lite_sweep(
            package=args.package,
            out_dir=Path(args.out).resolve(),
            serial=args.serial,
            per_tab_steps=args.per_tab_steps,
            max_depth=args.max_depth,
        )
        print(json.dumps(res["stats"], ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
