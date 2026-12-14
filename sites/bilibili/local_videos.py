"""Resolve locally downloaded real MP4 videos under sites/bilibili/static/videos/."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VIDEOS_DIR = Path(__file__).resolve().parent / "static" / "videos"
MANIFEST_PATH = VIDEOS_DIR / "manifest.json"

_CACHE_MTIME: float = -1.0
_CACHE_DATA: dict[str, dict[str, Any]] = {}


def _load_manifest() -> dict[str, dict[str, Any]]:
    global _CACHE_MTIME, _CACHE_DATA
    if not MANIFEST_PATH.exists():
        return {}
    try:
        mtime = MANIFEST_PATH.stat().st_mtime
        if mtime != _CACHE_MTIME:
            _CACHE_DATA = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            _CACHE_MTIME = mtime
    except Exception:
        return _CACHE_DATA
    return _CACHE_DATA


def resolve_local_video(bvid: str) -> dict[str, Any] | None:
    if not bvid:
        return None
    mp4 = VIDEOS_DIR / f"{bvid}.mp4"
    if not mp4.is_file() or mp4.stat().st_size < 40_000:
        return None
    entry = _load_manifest().get(bvid) or {}
    return {
        "src": f"/static/videos/{bvid}.mp4",
        "quality": int(entry.get("quality") or 64),
        "quality_label": str(entry.get("quality_label") or "720P 高清"),
        "duration_sec": float(entry.get("duration_sec") or 0),
        "orig_duration_sec": int(entry.get("orig_duration_sec") or 0),
        "is_clip": bool(entry.get("is_clip", False)),
    }
