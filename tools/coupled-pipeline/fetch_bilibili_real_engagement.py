#!/usr/bin/env python3
"""Fetch real Bilibili comments, nested sub-replies, danmaku XML, and real video stats
for every captured BVID in sites/bilibili/seed_manifest.json.

Produces a deterministic, resumable sites/bilibili/real_engagement.json so the local
Bilibili mirror serves 100% authentic human comments & danmaku instead of synthetic pools.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
URL_RE = re.compile(r"https?://\S+")


def clean_text(text: str, max_len: int = 360) -> str:
    s = html.unescape(str(text or "")).strip()
    s = URL_RE.sub("", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def load_cookie_header(storage_state_path: Path | None) -> str:
    if not storage_state_path or not storage_state_path.exists():
        return ""
    try:
        st = json.loads(storage_state_path.read_text(encoding="utf-8"))
        parts = [
            f"{c['name']}={c['value']}"
            for c in st.get("cookies", [])
            if "bilibili.com" in (c.get("domain") or "") and c.get("name") and c.get("value")
        ]
        return "; ".join(parts)
    except Exception:
        return ""


def http_get_json(url: str, headers: dict[str, str], timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def fetch_danmaku_xml(cid: int, duration: int, timeout: float = 10.0) -> list[dict[str, Any]]:
    url = f"https://comment.bilibili.com/{cid}.xml"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    try:
        xml_bytes = zlib.decompress(raw, -zlib.MAX_WBITS)
    except Exception:
        xml_bytes = raw
    root = ET.fromstring(xml_bytes)
    all_rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    dur = max(30, int(duration or 180))
    for el in root.findall("d"):
        txt = clean_text(el.text or "", max_len=70)
        if not txt or txt in seen:
            continue
        p = (el.attrib.get("p") or "").split(",")
        try:
            t_sec = round(max(0.5, min(float(dur) - 1.0, float(p[0]))), 1)
        except Exception:
            t_sec = 5.0
        try:
            mode_num = int(p[1])
            mode = "top" if mode_num == 5 else ("bottom" if mode_num == 4 else "scroll")
        except Exception:
            mode = "scroll"
        try:
            col_int = int(p[3])
            color = f"#{col_int:06x}" if 0 <= col_int <= 0xFFFFFF else "#ffffff"
        except Exception:
            color = "#ffffff"
        seen.add(txt)
        all_rows.append({"time_sec": t_sec, "text": txt, "color": color, "mode": mode})

    # Prioritize real danmaku inside the first 0..48s window so 45s MP4 clips have frame-accurate danmaku!
    early = [r for r in all_rows if r["time_sec"] <= 48.0]
    later = [r for r in all_rows if r["time_sec"] > 48.0]
    early.sort(key=lambda x: (x["time_sec"], x["text"]))
    later.sort(key=lambda x: (x["time_sec"], x["text"]))

    def _evenly_sample(rows: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
        if len(rows) <= k:
            return rows
        step = len(rows) / k
        return [rows[int(i * step)] for i in range(k)]

    picked = _evenly_sample(early, 26) + _evenly_sample(later, 12)
    if len(picked) < 36 and len(all_rows) > len(picked):
        picked_texts = {r["text"] for r in picked}
        extra = [r for r in all_rows if r["text"] not in picked_texts]
        picked.extend(_evenly_sample(extra, 36 - len(picked)))
    picked.sort(key=lambda x: (x["time_sec"], x["text"]))
    return picked[:38]


def fetch_one_video(bvid: str, cookie_str: str, *, danmaku_only: bool = False) -> dict[str, Any]:
    headers = {
        "User-Agent": UA,
        "Referer": f"https://www.bilibili.com/video/{bvid}",
    }
    if cookie_str:
        headers["Cookie"] = cookie_str

    view_resp: dict[str, Any] = {}
    for attempt in range(2):
        try:
            view_resp = http_get_json(f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}", headers)
            if view_resp.get("code") in (-412, -799):
                time.sleep(1.0)
                continue
            break
        except Exception:
            time.sleep(0.6)
    code = view_resp.get("code")
    if code != 0 or not isinstance(view_resp.get("data"), dict):
        return {"bvid": bvid, "ok": False, "code": code, "error": view_resp.get("message", "view_failed")}

    vdata = view_resp["data"]
    aid = int(vdata.get("aid") or 0)
    cid = int(vdata.get("cid") or 0)
    duration = int(vdata.get("duration") or 180)
    stat = vdata.get("stat") or {}

    comments: list[dict[str, Any]] = []
    seen_rpids: set[int] = set()
    seen_msgs: set[str] = set()
    reply_urls = [] if danmaku_only else [
        f"https://api.bilibili.com/x/v2/reply/main?type=1&oid={aid}&mode=3&ps=20",
        f"https://api.bilibili.com/x/v2/reply?type=1&oid={aid}&sort=2&ps=20",
    ]
    for r_url in reply_urls:
        if not aid or len(comments) >= 12:
            break
        try:
            r_resp = http_get_json(r_url, headers)
            if r_resp.get("code") == 0:
                data_obj = r_resp.get("data") or {}
                top_reps = (data_obj.get("top_replies") or []) + (data_obj.get("replies") or [])
                for rep in top_reps:
                    rpid = int(rep.get("rpid") or 0)
                    msg = clean_text((rep.get("content") or {}).get("message") or "")
                    if not msg or (rpid and rpid in seen_rpids) or msg in seen_msgs:
                        continue
                    seen_rpids.add(rpid)
                    seen_msgs.add(msg)
                    member = rep.get("member") or {}
                    uname = clean_text(member.get("uname") or "哔哩用户", max_len=32) or "哔哩用户"
                    sub_list: list[dict[str, Any]] = []
                    for sub in (rep.get("replies") or [])[:3]:
                        smsg = clean_text((sub.get("content") or {}).get("message") or "")
                        if not smsg:
                            continue
                        smem = sub.get("member") or {}
                        sub_list.append({
                            "author": clean_text(smem.get("uname") or "路过网友", max_len=32) or "路过网友",
                            "content": smsg,
                            "likes": int(sub.get("like") or 0),
                            "ctime": int(sub.get("ctime") or 0),
                        })
                    comments.append({
                        "author": uname,
                        "content": msg,
                        "likes": int(rep.get("like") or 0),
                        "ctime": int(rep.get("ctime") or 0),
                        "replies": sub_list,
                    })
        except Exception:
            break
        time.sleep(0.18)

    danmaku: list[dict[str, Any]] = []
    if cid:
        try:
            danmaku = fetch_danmaku_xml(cid, duration)
        except Exception:
            danmaku = []

    return {
        "bvid": bvid,
        "ok": True,
        "aid": aid,
        "cid": cid,
        "desc": clean_text(vdata.get("desc") or "", max_len=320),
        "tname": str(vdata.get("tname") or vdata.get("tname_v2") or "").strip(),
        "stat": {
            "views": int(stat.get("view") or 0),
            "danmaku": int(stat.get("danmaku") or 0),
            "likes": int(stat.get("like") or 0),
            "coins": int(stat.get("coin") or 0),
            "favorites": int(stat.get("favorite") or 0),
            "shares": int(stat.get("share") or 0),
        },
        "comments": comments,
        "danmaku": danmaku,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--storage-state", default="")
    ap.add_argument("--video-manifest", default="", help="Optional videos/manifest.json to prioritize & refresh early danmaku")
    ap.add_argument("--only-video-manifest", action="store_true", help="Only fetch videos in --video-manifest")
    ap.add_argument("--require-both", action="store_true", help="Re-fetch videos missing either comments or early danmaku")
    ap.add_argument("--danmaku-only", action="store_true", help="Only fetch view + early-window XML danmaku (skip reply API)")
    ap.add_argument("--polite-hot-comments", action="store_true", help="Single-threaded views-DESC hot comment fetch (1 call/video, 1.25s pacing, instant stop on HTTP 412)")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    videos = sorted(manifest.get("videos", []), key=lambda v: int(v.get("views") or 0), reverse=True)
    views_rank = {v["bvid"]: idx for idx, v in enumerate(videos) if v.get("bvid")}
    all_bvids = [v["bvid"] for v in videos if v.get("bvid")]
    priority_bvids: list[str] = []
    if args.video_manifest and Path(args.video_manifest).is_file():
        vm = json.loads(Path(args.video_manifest).read_text(encoding="utf-8"))
        priority_bvids = sorted(vm.keys(), key=lambda b: (0 if b == "BV1c7GA6kEqN" else 1, views_rank.get(b, 999999)))
    if args.only_video_manifest and priority_bvids:
        bvids = priority_bvids
    else:
        seen_b = set(priority_bvids)
        bvids = priority_bvids + [b for b in all_bvids if b not in seen_b]
    if args.limit > 0:
        bvids = bvids[: args.limit]

    out_path = Path(args.out)
    existing: dict[str, Any] = {}
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
            existing = prev.get("videos", {}) if isinstance(prev, dict) else {}
        except Exception:
            existing = {}

    cookie_str = load_cookie_header(Path(args.storage_state) if args.storage_state else None)

    def _is_complete(b: str) -> bool:
        rec = existing.get(b)
        if not isinstance(rec, dict) or not rec.get("ok"):
            return False
        dms = rec.get("danmaku") or []
        has_early = sum(1 for d in dms if float(d.get("time_sec") or 999) <= 48.0) >= 8
        if args.danmaku_only:
            return bool(dms) and has_early
        if args.require_both:
            cmts = rec.get("comments") or []
            return bool(cmts) and bool(dms) and has_early
        return bool(rec.get("comments") or rec.get("danmaku"))

    todo = [b for b in bvids if not _is_complete(b)]
    print(f"Total videos={len(bvids)}, already cached={len(bvids)-len(todo)}, to fetch={len(todo)}", flush=True)

    t0 = time.time()
    fetched = 0
    with_comments = 0
    with_dm = 0
    errors = 0

    def _save() -> None:
        ordered = {k: existing[k] for k in sorted(existing.keys())}
        payload = {
            "schema_version": 1,
            "total": len(ordered),
            "with_comments": sum(1 for v in ordered.values() if v.get("comments")),
            "with_danmaku": sum(1 for v in ordered.values() if v.get("danmaku")),
            "videos": ordered,
        }
        tmp = out_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(out_path)

    if args.polite_hot_comments:
        # Polite single-threaded hot-comment pass sorted by views DESC with immediate HTTP 412 stop
        hot_todo = [b for b in bvids if len((existing.get(b) or {}).get("comments") or []) < 4]
        if args.limit > 0:
            hot_todo = hot_todo[: args.limit]
        print(f"Polite hot-comments mode: {len(hot_todo)} candidates (views DESC, 1.25s pacing, instant 412 stop)", flush=True)
        for idx, b in enumerate(hot_todo, 1):
            hdrs = {"User-Agent": UA, "Referer": f"https://www.bilibili.com/video/{b}"}
            if cookie_str:
                hdrs["Cookie"] = cookie_str
            rec = existing.get(b) if isinstance(existing.get(b), dict) else {"bvid": b, "ok": True, "comments": [], "danmaku": []}
            aid = int(rec.get("aid") or 0)
            try:
                if not aid:
                    v_resp = http_get_json(f"https://api.bilibili.com/x/web-interface/view?bvid={b}", hdrs, timeout=8)
                    if v_resp.get("code") in (-412, -799):
                        print(f"STOP cleanly on view rate-limit ({v_resp.get('code')}) at #{idx} {b}", flush=True)
                        break
                    if v_resp.get("code") != 0 or not isinstance(v_resp.get("data"), dict):
                        continue
                    aid = int(v_resp["data"].get("aid") or 0)
                    rec["aid"] = aid
                    rec["cid"] = int(v_resp["data"].get("cid") or rec.get("cid") or 0)
                    time.sleep(0.35)
                if not aid:
                    continue
                r_resp = http_get_json(f"https://api.bilibili.com/x/v2/reply/main?type=1&oid={aid}&mode=3&ps=20", hdrs, timeout=10)
                if r_resp.get("code") in (-412, -799):
                    print(f"STOP cleanly on reply rate-limit ({r_resp.get('code')}) at #{idx} {b}", flush=True)
                    break
                if r_resp.get("code") == 0:
                    data_obj = r_resp.get("data") or {}
                    top_reps = (data_obj.get("top_replies") or []) + (data_obj.get("replies") or [])
                    cmts, seen_m = [], set()
                    for rep in top_reps:
                        msg = clean_text((rep.get("content") or {}).get("message") or "")
                        if not msg or msg in seen_m:
                            continue
                        seen_m.add(msg)
                        mem = rep.get("member") or {}
                        subs = [
                            {
                                "author": clean_text((s.get("member") or {}).get("uname") or "路过网友", 32) or "路过网友",
                                "content": clean_text((s.get("content") or {}).get("message") or ""),
                                "likes": int(s.get("like") or 0),
                                "ctime": int(s.get("ctime") or 0),
                            }
                            for s in (rep.get("replies") or [])[:3]
                            if (s.get("content") or {}).get("message")
                        ]
                        cmts.append({
                            "author": clean_text(mem.get("uname") or "哔哩用户", 32) or "哔哩用户",
                            "content": msg,
                            "likes": int(rep.get("like") or 0),
                            "ctime": int(rep.get("ctime") or 0),
                            "replies": subs,
                        })
                    if cmts:
                        rec["comments"] = cmts
                        rec["ok"] = True
                        existing[b] = rec
                        fetched += 1
                        with_comments += 1
                if fetched % 10 == 0 and fetched > 0:
                    _save()
                time.sleep(1.25)
            except urllib.error.HTTPError as he:
                if he.code in (412, 429):
                    print(f"STOP cleanly on HTTP {he.code} at #{idx} {b}", flush=True)
                    break
                errors += 1
            except Exception:
                errors += 1
        _save()
        final = json.loads(out_path.read_text(encoding="utf-8"))
        print(f"DONE polite hot-comments: fetched={fetched}, total_with_comments={final['with_comments']}", flush=True)
        return 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = {ex.submit(fetch_one_video, b, cookie_str, danmaku_only=args.danmaku_only): b for b in todo}
        for idx, fut in enumerate(concurrent.futures.as_completed(futs), 1):
            b = futs[fut]
            try:
                res = fut.result()
                if res.get("ok"):
                    prev_rec = existing.get(b) if isinstance(existing.get(b), dict) else {}
                    if not res.get("comments") and prev_rec.get("comments"):
                        res["comments"] = prev_rec["comments"]
                    if not res.get("danmaku") and prev_rec.get("danmaku"):
                        res["danmaku"] = prev_rec["danmaku"]
                    existing[b] = res
                    fetched += 1
                    if res.get("comments"):
                        with_comments += 1
                    if res.get("danmaku"):
                        with_dm += 1
                else:
                    errors += 1
            except Exception as e:
                errors += 1
            if idx % 30 == 0 or idx == len(todo):
                _save()
                print(
                    f"[{idx}/{len(todo)}] elapsed={time.time()-t0:.1f}s ok={fetched} "
                    f"with_comments={with_comments} with_dm={with_dm} err={errors}",
                    flush=True,
                )

    _save()
    final = json.loads(out_path.read_text(encoding="utf-8"))
    print(
        f"DONE in {time.time()-t0:.1f}s: total={final['total']} "
        f"with_comments={final['with_comments']} with_danmaku={final['with_danmaku']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
