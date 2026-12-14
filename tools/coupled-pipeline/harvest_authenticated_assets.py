#!/usr/bin/env python3
"""Harvest real authenticated DOM images (avatars, bot icons, app icons, product badges,
UI illustrations) from a live web app using Playwright storage_state — scanning ALL frames
and intercepting live image responses — and save them locally with semantic metadata.

Generic reusable tool for Web-Anything Stage 1 / Visual Fidelity upgrades.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from playwright.sync_api import sync_playwright


EXTRACT_JS = r"""() => {
  const results = [];
  const seen = new Set();

  function nearestLabel(el) {
    for (const attr of ['alt', 'title', 'aria-label']) {
      const v = (el.getAttribute && el.getAttribute(attr) || '').trim();
      if (v && v.length <= 60) return v;
    }
    let cur = el.parentElement;
    for (let d = 0; d < 6 && cur; d++, cur = cur.parentElement) {
      const txt = (cur.innerText || '').trim().replace(/\s+/g, ' ');
      if (txt && txt.length >= 1 && txt.length <= 80) {
        return txt;
      }
    }
    return '';
  }

  function addItem(url, kind, el) {
    if (!url || url.startsWith('data:image/gif;base64,R0lGOD')) return;
    const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : {width: 0, height: 0};
    const key = url + '|' + Math.round(rect.width) + 'x' + Math.round(rect.height);
    if (seen.has(key)) return;
    seen.add(key);
    results.push({
      url,
      kind,
      label: nearestLabel(el),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      naturalWidth: el.naturalWidth || 0,
      naturalHeight: el.naturalHeight || 0,
      classes: (el.className && typeof el.className === 'string') ? el.className.slice(0, 120) : '',
      tag: el.tagName ? el.tagName.toLowerCase() : '',
    });
  }

  for (const img of document.querySelectorAll('img')) {
    const src = img.currentSrc || img.src || img.getAttribute('data-src') || '';
    if (src) addItem(src, 'img', img);
  }

  for (const el of document.querySelectorAll('*')) {
    const st = getComputedStyle(el);
    const bg = st.backgroundImage || '';
    if (bg && bg.includes('url(')) {
      const m = bg.match(/url\(["']?([^"')]+)["']?\)/g) || [];
      for (const hit of m) {
        const u = hit.replace(/^url\(["']?/, '').replace(/["']?\)$/, '');
        if (u && !u.startsWith('data:image/svg+xml;charset=utf-8,%3Csvg')) {
          addItem(u, 'bg', el);
        }
      }
    }
  }

  return results;
}"""


def _guess_ext(content_type: str, url: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    mapping = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
        "image/svg+xml": ".svg",
        "image/gif": ".gif",
        "image/x-icon": ".ico",
        "image/avif": ".avif",
    }
    if ct in mapping:
        return mapping[ct]
    path = urlparse(url).path.lower()
    for ext in (".png", ".webp", ".jpg", ".jpeg", ".svg", ".gif", ".ico", ".avif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".png"


def _slugify(text: str) -> str:
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", text.strip())
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:32] or "asset"


def harvest(
    urls: list[str],
    storage_state: Path | None,
    out_dir: Path,
    wait_ms: int = 6500,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files_dir = out_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    url_to_file: dict[str, dict[str, Any]] = {}
    intercepted_blobs: dict[str, tuple[bytes, str]] = {}
    pages_report: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx_kwargs: dict[str, Any] = {
            "viewport": {"width": 1440, "height": 900},
            "device_scale_factor": 2,
        }
        if storage_state and storage_state.exists():
            ctx_kwargs["storage_state"] = str(storage_state)
        context = browser.new_context(**ctx_kwargs)
        page = context.new_page()

        def _on_response(resp):
            try:
                ct = (resp.headers.get("content-type") or "").lower()
                if not ct.startswith("image/"):
                    return
                if resp.status >= 400:
                    return
                body = resp.body()
                if len(body) >= 120:
                    intercepted_blobs[resp.url] = (body, ct)
            except Exception:
                pass

        page.on("response", _on_response)

        for target_url in urls:
            print(f"[harvest] visiting {target_url}")
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=40000)
                page.wait_for_timeout(wait_ms)
                # Scroll both main document and scrollable containers to trigger lazy images
                for frame in page.frames:
                    try:
                        frame.evaluate("window.scrollTo(0, 500)")
                    except Exception:
                        pass
                page.wait_for_timeout(1200)
                for frame in page.frames:
                    try:
                        frame.evaluate("window.scrollTo(0, 0)")
                    except Exception:
                        pass
                page.wait_for_timeout(600)
            except Exception as exc:
                print(f"[harvest] WARN goto {target_url}: {exc}")
                pages_report.append({"url": target_url, "error": str(exc), "items": []})
                continue

            raw_items: list[dict[str, Any]] = []
            for frame in page.frames:
                try:
                    f_items = frame.evaluate(EXTRACT_JS)
                    for it in f_items:
                        it["frame_url"] = frame.url[:160]
                        raw_items.append(it)
                except Exception:
                    pass

            print(
                f"[harvest]   found {len(raw_items)} DOM media refs across {len(page.frames)} frame(s) "
                f"(+ {len(intercepted_blobs)} total intercepted image responses)"
            )
            page_saved: list[dict[str, Any]] = []

            for item in raw_items:
                asset_url = item["url"]
                if not asset_url:
                    continue
                if item["naturalWidth"] and item["naturalWidth"] <= 2 and item["naturalHeight"] <= 2:
                    continue
                if asset_url in url_to_file:
                    rec = dict(url_to_file[asset_url])
                    rec["label"] = item["label"] or rec["label"]
                    page_saved.append(rec)
                    continue

                data: bytes | None = None
                ct = ""

                if asset_url in intercepted_blobs:
                    data, ct = intercepted_blobs[asset_url]
                elif asset_url.startswith("data:"):
                    m = re.match(r"^data:([^;,]+)(;base64)?,(.*)$", asset_url, re.S)
                    if m and m.group(1).startswith("image/"):
                        ct = m.group(1)
                        data = base64.b64decode(m.group(3)) if m.group(2) else unquote(m.group(3)).encode("utf-8")
                elif asset_url.startswith("blob:"):
                    # Fetch blob inside its frame via canvas/fetch -> base64
                    for frame in page.frames:
                        try:
                            b64_res = frame.evaluate(
                                """async (u) => {
                                    const r = await fetch(u);
                                    const b = await r.blob();
                                    return await new Promise((res) => {
                                        const fr = new FileReader();
                                        fr.onloadend = () => res({type: b.type, dataUrl: fr.result});
                                        fr.readAsDataURL(b);
                                    });
                                }""",
                                asset_url,
                            )
                            if b64_res and isinstance(b64_res.get("dataUrl"), str):
                                m = re.match(r"^data:([^;,]+);base64,(.*)$", b64_res["dataUrl"], re.S)
                                if m:
                                    ct = m.group(1)
                                    data = base64.b64decode(m.group(2))
                                    break
                        except Exception:
                            pass
                else:
                    try:
                        resp = context.request.get(asset_url, timeout=15000)
                        if resp.ok:
                            ct = resp.headers.get("content-type", "")
                            if not any(bad in ct.lower() for bad in ("html", "json", "javascript")):
                                data = resp.body()
                    except Exception:
                        pass

                if not data or len(data) < 80:
                    continue

                ext = _guess_ext(ct, asset_url)
                digest = hashlib.sha1(data).hexdigest()[:12]
                slug = _slugify(item["label"])
                fname = f"{digest}_{slug}{ext}"
                fpath = files_dir / fname
                if not fpath.exists():
                    fpath.write_bytes(data)

                rec = {
                    "file": f"files/{fname}",
                    "sha1": digest,
                    "bytes": len(data),
                    "ext": ext,
                    "url": asset_url[:240],
                    "label": item["label"],
                    "kind": item["kind"],
                    "width": item["width"],
                    "height": item["height"],
                    "naturalWidth": item["naturalWidth"],
                    "naturalHeight": item["naturalHeight"],
                    "source_page": target_url,
                }
                url_to_file[asset_url] = rec
                page_saved.append(rec)

            pages_report.append({
                "url": target_url,
                "final_url": page.url,
                "count": len(page_saved),
                "items": page_saved,
            })

        # Also save any intercepted image responses that weren't matched by DOM src (e.g. canvas/sprites)
        extra_count = 0
        for resp_url, (data, ct) in intercepted_blobs.items():
            if resp_url in url_to_file or len(data) < 200:
                continue
            ext = _guess_ext(ct, resp_url)
            digest = hashlib.sha1(data).hexdigest()[:12]
            fname = f"{digest}_net{ext}"
            fpath = files_dir / fname
            if not fpath.exists():
                fpath.write_bytes(data)
            url_to_file[resp_url] = {
                "file": f"files/{fname}",
                "sha1": digest,
                "bytes": len(data),
                "ext": ext,
                "url": resp_url[:240],
                "label": "",
                "kind": "network",
                "width": 0,
                "height": 0,
                "naturalWidth": 0,
                "naturalHeight": 0,
                "source_page": "network",
            }
            extra_count += 1

        browser.close()

    by_sha1: dict[str, dict[str, Any]] = {}
    for rec in url_to_file.values():
        s = rec["sha1"]
        if s not in by_sha1:
            by_sha1[s] = dict(rec)
            by_sha1[s]["labels"] = [rec["label"]] if rec["label"] else []
        else:
            if rec["label"] and rec["label"] not in by_sha1[s]["labels"]:
                by_sha1[s]["labels"].append(rec["label"])

    manifest = {
        "unique_assets": len(by_sha1),
        "network_only_assets": extra_count,
        "pages": pages_report,
        "assets": list(by_sha1.values()),
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"[harvest] DONE: {len(by_sha1)} unique assets (+{extra_count} network-only) saved to {out_dir}")
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description="Harvest authenticated DOM avatars & icons across all frames.")
    ap.add_argument("--storage-state", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--wait-ms", type=int, default=6500)
    ap.add_argument("urls", nargs="+")
    args = ap.parse_args()
    harvest(args.urls, args.storage_state, args.out_dir, wait_ms=args.wait_ms)


if __name__ == "__main__":
    main()
