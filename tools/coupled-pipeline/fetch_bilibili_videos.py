#!/usr/bin/env python3
"""Download real progressive MP4 clips for sites/bilibili within a strict total size budget.

Priority order:
  Tier 1 (720p HD, qn=64, full if <=60s else 45s clip):
    - User active tables (watch_history, favorite_items, offline_caches, user_video_actions, dynamics, opus_posts)
    - Top 36 Home/Popular videos by views DESC
    - Top 12 Selected Theater videos by likes DESC
  Tier 2 (360p/480p progressive MP4, qn=16, full if <=50s else 35s clip):
    - Next 60 Popular / Danmaku / Likes videos
    - Top 10 videos per channel across all 15 channels
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def load_cookies(storage_state_path: Path | None) -> str:
    if not storage_state_path or not storage_state_path.exists():
        return ""
    data = json.loads(storage_state_path.read_text(encoding="utf-8"))
    pairs = [
        f"{c['name']}={c['value']}"
        for c in data.get("cookies", [])
        if "bilibili" in str(c.get("domain", ""))
    ]
    return "; ".join(pairs)


def build_priority_queue(db_path: Path, extra_tier1: list[str]) -> list[tuple[str, int, int, int]]:
    """Return list of (bvid, tier, db_duration, cid_hint)."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    meta: dict[str, tuple[int, int]] = {}
    for r in cur.execute("SELECT bvid, duration, cid FROM videos"):
        meta[r["bvid"]] = (int(r["duration"] or 60), int(r["cid"] or 0))

    seen: set[str] = set()
    queue: list[tuple[str, int, int, int]] = []

    def push(bvids: list[str], tier: int) -> None:
        for bv in bvids:
            if not bv or bv in seen or bv not in meta:
                continue
            if not (bv.startswith("BV1") and len(bv) == 12):
                continue
            seen.add(bv)
            dur, cid = meta[bv]
            queue.append((bv, tier, dur, cid))

    # Tier 1: explicit targets + user tables + Home top 36 + Selected top 12
    push(extra_tier1, 1)
    for tbl in (
        "watch_history",
        "favorite_items",
        "offline_caches",
        "user_video_actions",
        "dynamics",
        "opus_posts",
    ):
        try:
            rows = [r[0] for r in cur.execute(f"SELECT DISTINCT bvid FROM {tbl} WHERE bvid IS NOT NULL")]
            push(rows, 1)
        except sqlite3.OperationalError:
            pass

    push([r[0] for r in cur.execute("SELECT bvid FROM videos ORDER BY views DESC, pubdate DESC LIMIT 36")], 1)
    push([r[0] for r in cur.execute("SELECT bvid FROM videos ORDER BY likes DESC, views DESC LIMIT 12")], 1)

    # Tier 2: Popular, danmaku-heavy, and top 10 of every channel
    push([r[0] for r in cur.execute("SELECT bvid FROM videos ORDER BY views DESC, pubdate DESC LIMIT 120")], 2)
    push([r[0] for r in cur.execute("SELECT bvid FROM videos ORDER BY danmaku_count DESC LIMIT 40")], 2)
    channels = [r[0] for r in cur.execute("SELECT DISTINCT channel FROM videos WHERE channel IS NOT NULL")]
    for ch in channels:
        push(
            [
                r[0]
                for r in cur.execute(
                    "SELECT bvid FROM videos WHERE channel = ? ORDER BY views DESC LIMIT 12",
                    (ch,),
                )
            ],
            2,
        )
    # Fill remainder by views just in case budget still has room
    push([r[0] for r in cur.execute("SELECT bvid FROM videos ORDER BY views DESC LIMIT 350")], 2)
    conn.close()
    return queue


def api_json(url: str, referer: str, cookie: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Referer": referer,
            "Cookie": cookie,
            "Accept": "application/json, text/plain, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def probe_duration(ffmpeg_bin: str, mp4_path: Path) -> float:
    proc = subprocess.run(
        [ffmpeg_bin, "-i", str(mp4_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    for line in proc.stderr.splitlines():
        if "Duration:" in line:
            part = line.split("Duration:", 1)[1].split(",", 1)[0].strip()
            parts = part.split(":")
            if len(parts) == 3:
                try:
                    return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
                except ValueError:
                    pass
    return 0.0


def download_clip(
    ffmpeg_bin: str,
    url: str,
    bvid: str,
    out_path: Path,
    max_sec: int,
) -> bool:
    tmp_path = out_path.with_suffix(".tmp.mp4")
    hdrs = f"Referer: https://www.bilibili.com/video/{bvid}/\r\nUser-Agent: {UA}\r\n"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-headers",
        hdrs,
        "-i",
        url,
        "-t",
        str(max_sec),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(tmp_path),
    ]
    try:
        subprocess.run(cmd, check=True, timeout=55)
        if tmp_path.exists() and tmp_path.stat().st_size >= 40_000:
            os.replace(tmp_path, out_path)
            return True
    except Exception:
        pass
    if tmp_path.exists():
        tmp_path.unlink(missing_ok=True)
    return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--ffmpeg", required=True)
    ap.add_argument("--storage-state", default="")
    ap.add_argument("--max-total-mb", type=float, default=750.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--extra-tier1", nargs="*", default=["BV1c7GA6kEqN"])
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest: dict[str, dict] = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    cookie = load_cookies(Path(args.storage_state) if args.storage_state else None)
    queue = build_priority_queue(Path(args.db), args.extra_tier1)
    max_bytes = int(args.max_total_mb * 1024 * 1024)

    lock = threading.Lock()
    stop_event = threading.Event()

    def current_total_bytes() -> int:
        return sum(p.stat().st_size for p in out_dir.glob("*.mp4") if p.is_file())

    def save_manifest() -> None:
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    stats = {"ok": 0, "skipped": 0, "failed": 0}
    t_start = time.time()
    print(
        f"Queue ready: {len(queue)} candidates "
        f"(Tier1={sum(1 for x in queue if x[1] == 1)}, Tier2={sum(1 for x in queue if x[1] == 2)}), "
        f"budget={args.max_total_mb:.0f} MB, existing={current_total_bytes() / 1024 / 1024:.1f} MB",
        flush=True,
    )

    def process_one(item: tuple[str, int, int, int]) -> None:
        bvid, tier, db_dur, cid_hint = item
        if stop_event.is_set():
            return
        out_path = out_dir / f"{bvid}.mp4"
        if out_path.exists() and out_path.stat().st_size >= 40_000 and bvid in manifest:
            with lock:
                stats["skipped"] += 1
            return

        with lock:
            if current_total_bytes() >= max_bytes:
                stop_event.set()
                return

        try:
            v_resp = api_json(
                f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
                "https://www.bilibili.com/",
                cookie,
            )
            if v_resp.get("code") != 0 or not v_resp.get("data"):
                with lock:
                    stats["failed"] += 1
                return
            v_data = v_resp["data"]
            cid = int(v_data.get("cid") or 0)
            real_dur = int(v_data.get("duration") or db_dur or 60)
            if not cid:
                with lock:
                    stats["failed"] += 1
                return

            qn = 64 if tier == 1 else 16
            max_sec = 60 if (tier == 1 and real_dur <= 65) else (45 if tier == 1 else (50 if real_dur <= 55 else 35))

            p_resp = api_json(
                f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}&qn={qn}&fnval=1&platform=html5&high_quality=1",
                f"https://www.bilibili.com/video/{bvid}/",
                cookie,
            )
            durl = ((p_resp.get("data") or {}).get("durl")) or []
            got_q = int((p_resp.get("data") or {}).get("quality") or qn)
            if not durl:
                with lock:
                    stats["failed"] += 1
                return
            stream_urls = [durl[0]["url"]] + list(durl[0].get("backup_url") or [])

            # If Tier 1 720p stream bitrate is extreme (>12 MB for clip), fall back to qn=16
            est_size = int(durl[0].get("size") or 0)
            est_ms = max(1000, int(durl[0].get("length") or real_dur * 1000))
            est_clip_mb = (est_size * min(max_sec * 1000, est_ms) / est_ms) / 1024 / 1024
            if tier == 1 and est_clip_mb > 11.5:
                p_resp2 = api_json(
                    f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}&qn=16&fnval=1&platform=html5&high_quality=1",
                    f"https://www.bilibili.com/video/{bvid}/",
                    cookie,
                )
                durl2 = ((p_resp2.get("data") or {}).get("durl")) or []
                if durl2:
                    stream_urls = [durl2[0]["url"]] + list(durl2[0].get("backup_url") or [])
                    got_q = int((p_resp2.get("data") or {}).get("quality") or 16)
            elif tier == 2 and est_clip_mb > 4.8:
                max_sec = 25

            if stop_event.is_set():
                return

            ok = False
            for candidate_url in stream_urls[:3]:
                if download_clip(args.ffmpeg, candidate_url, bvid, out_path, max_sec):
                    ok = True
                    break
            if not ok and tier == 1:
                # Fallback to qn=16 if 720p CDN node failed
                p_fb = api_json(
                    f"https://api.bilibili.com/x/player/playurl?bvid={bvid}&cid={cid}&qn=16&fnval=1&platform=html5&high_quality=1",
                    f"https://www.bilibili.com/video/{bvid}/",
                    cookie,
                )
                durl_fb = ((p_fb.get("data") or {}).get("durl")) or []
                if durl_fb:
                    got_q = int((p_fb.get("data") or {}).get("quality") or 16)
                    for candidate_url in ([durl_fb[0]["url"]] + list(durl_fb[0].get("backup_url") or []))[:2]:
                        if download_clip(args.ffmpeg, candidate_url, bvid, out_path, max_sec):
                            ok = True
                            break
            if not ok:
                with lock:
                    stats["failed"] += 1
                return

            sz = out_path.stat().st_size
            clip_dur = round(probe_duration(args.ffmpeg, out_path), 1)
            q_label = "720P 高清" if got_q >= 64 else ("480P 清晰" if got_q >= 32 else "360P 流畅")
            with lock:
                tot = current_total_bytes()
                if tot > max_bytes + 12 * 1024 * 1024:
                    # Exceeded budget cap; drop this file and stop
                    out_path.unlink(missing_ok=True)
                    stop_event.set()
                    return
                manifest[bvid] = {
                    "src": f"/static/videos/{bvid}.mp4",
                    "quality": got_q,
                    "quality_label": q_label,
                    "size_bytes": sz,
                    "duration_sec": clip_dur or min(real_dur, max_sec),
                    "orig_duration_sec": real_dur,
                    "is_clip": bool(real_dur > (clip_dur + 3)),
                    "tier": tier,
                }
                stats["ok"] += 1
                if stats["ok"] % 10 == 0 or stats["ok"] <= 5:
                    save_manifest()
                    print(
                        f"[{stats['ok']} ok / {stats['failed']} fail] {bvid} T{tier} q={got_q} "
                        f"{sz/1024/1024:.2f}MB ({clip_dur:.0f}s/{real_dur}s) | total={tot/1024/1024:.1f}MB "
                        f"({time.time()-t_start:.0f}s)",
                        flush=True,
                    )
                if tot >= max_bytes:
                    stop_event.set()
        except Exception as exc:
            with lock:
                stats["failed"] += 1
                if stats["failed"] <= 5:
                    print(f"ERR {bvid}: {exc}", flush=True)

    # First run Tier 1 strictly before Tier 2 so hero videos ALWAYS get 720p budget first!
    tier1 = [x for x in queue if x[1] == 1]
    tier2 = [x for x in queue if x[1] == 2]
    for label, batch in (("Tier1-720p", tier1), ("Tier2-360p", tier2)):
        if stop_event.is_set():
            break
        print(f"--- Starting {label} ({len(batch)} videos) ---", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(process_one, it) for it in batch]
            for f in concurrent.futures.as_completed(futs):
                f.result()
        save_manifest()

    final_mb = current_total_bytes() / 1024 / 1024
    print(
        f"DONE in {time.time()-t_start:.1f}s: {len(manifest)} videos in manifest "
        f"(new={stats['ok']}, skipped={stats['skipped']}, failed={stats['failed']}), "
        f"videos_dir={final_mb:.1f} MB",
        flush=True,
    )


if __name__ == "__main__":
    main()
