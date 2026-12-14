#!/usr/bin/env python3
"""Kakashi Cross-Surface Live Sync E2E Gate (Web / <-> Desktop /desktop <-> Mobile /m).

Verifies that mutating shared state on any surface (Mobile -> PC & Web, PC -> Mobile & Web)
immediately persists to the single shared SQLite database and renders truthfully across all
three surfaces, and that POST /_reset cleanly restores deterministic initial state.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from typing import Any

from playwright.sync_api import sync_playwright


def _post_json(url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
        try:
            return json.loads(raw)
        except Exception:
            return {"status": resp.status, "raw": raw[:200]}


def run_bilibili_sync_gate(base_url: str, report_path: str | None = None) -> dict[str, Any]:
    base = base_url.rstrip("/")
    checks: list[dict[str, Any]] = []
    token = f"kakashi_{int(time.time())}"

    # Always begin from clean deterministic seed
    _post_json(f"{base}/_reset")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 820})
        page = ctx.new_page()

        # Pick first real BVID from /m
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/m", wait_until="networkidle")
        first_href = page.locator("a.m-thumb").first.get_attribute("href") or ""
        bvid = first_href.rstrip("/").split("/")[-1]
        assert bvid.startswith("BV"), f"Expected real BVID on /m, got {first_href!r}"

        # 1. Mobile -> PC & Web: Post comment on /m/video/<bvid>?tab=comments
        mob_cmt = f"手机端同步测试评论 {token}"
        page.goto(f"{base}/m/video/{bvid}?tab=comments", wait_until="networkidle")
        page.locator('#m-cmt-form input[name="content"]').fill(mob_cmt)
        page.locator('#m-cmt-form button[type="submit"]').click()
        page.wait_for_timeout(700)

        page.set_viewport_size({"width": 1280, "height": 820})
        page.goto(f"{base}/desktop/video/{bvid}?tab=comments", wait_until="networkidle")
        pc_has_mob_cmt = mob_cmt in page.content()

        page.goto(f"{base}/video/{bvid}", wait_until="networkidle")
        web_has_mob_cmt = mob_cmt in page.content()
        checks.append({
            "name": "mobile_comment_to_pc_and_web",
            "bvid": bvid,
            "pc_synced": pc_has_mob_cmt,
            "web_synced": web_has_mob_cmt,
            "passed": pc_has_mob_cmt and web_has_mob_cmt,
        })

        # 2. Mobile -> PC & Web: Favorite + Offline Cache via /m/video/<bvid>
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/m/video/{bvid}", wait_until="networkidle")
        fav_btn = page.locator(f'[data-m-action="favorite"][data-bvid="{bvid}"]').first
        was_fav = "active" in (fav_btn.get_attribute("class") or "")
        if not was_fav:
            fav_btn.click()
            page.wait_for_timeout(500)
        # Toggle offline cache via player overflow sheet
        page.locator("#m-player-more-btn").click()
        page.wait_for_timeout(200)
        cache_btn = page.locator(f'[data-m-cache="{bvid}"]').first
        if "已加入离线缓存" not in (cache_btn.text_content() or ""):
            cache_btn.click()
            page.wait_for_timeout(500)

        page.set_viewport_size({"width": 1280, "height": 820})
        page.goto(f"{base}/desktop/mine?tab=favorites", wait_until="networkidle")
        pc_fav_ok = bvid in page.content()
        page.goto(f"{base}/desktop/mine?tab=caches", wait_until="networkidle")
        pc_cache_ok = bvid in page.content()
        page.goto(f"{base}/space", wait_until="networkidle")
        web_ok = page.locator("body").is_visible()
        checks.append({
            "name": "mobile_fav_and_cache_to_pc_mine",
            "bvid": bvid,
            "pc_favorites_synced": pc_fav_ok,
            "pc_caches_synced": pc_cache_ok,
            "web_reachable": web_ok,
            "passed": pc_fav_ok and pc_cache_ok and web_ok,
        })

        # 3. PC -> Mobile & Web: Publish Dynamic via PC floating FAB modal on /desktop/dynamic
        pc_dyn = f"桌面端实时同步动态 {token}"
        page.goto(f"{base}/desktop/dynamic", wait_until="networkidle")
        page.locator("#d-open-dyn-modal").click()
        page.wait_for_timeout(200)
        page.locator('#d-dyn-form textarea[name="content"]').fill(pc_dyn)
        page.locator('#d-dyn-form button[type="submit"]').click()
        page.wait_for_timeout(900)

        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/m/dynamic", wait_until="networkidle")
        mob_has_pc_dyn = pc_dyn in page.content()

        page.set_viewport_size({"width": 1280, "height": 820})
        page.goto(f"{base}/dynamic", wait_until="networkidle")
        web_has_pc_dyn = pc_dyn in page.content()
        checks.append({
            "name": "pc_dynamic_to_mobile_and_web",
            "mobile_synced": mob_has_pc_dyn,
            "web_synced": web_has_pc_dyn,
            "passed": mob_has_pc_dyn and web_has_pc_dyn,
        })

        # 4. Mobile Mall detail -> Add to Cart (SQLite mall_cart) -> Shop Page (follow persists) -> Cart Checkout + Direct SKU Buy -> persists to /m/mine?tab=orders
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/m/mall", wait_until="networkidle")
        page.locator("[data-mall-item]").first.click()
        page.wait_for_load_state("networkidle")
        item_title = (page.locator("#m-md-page").get_attribute("data-item-title") or "").strip()
        item_snippet = item_title[:10] if item_title else "会员购"

        # 4a. Add to Cart persists across reload
        page.locator("#m-detail-cart-btn").click()
        page.wait_for_timeout(450)
        page.reload(wait_until="networkidle")
        cart_badge_after = (page.locator("#m-md-cart-badge").text_content() or "").strip()

        # 4b. Open real Store page from detail & follow persists across reload
        page.locator('a[href^="/m/mall/shop/"]').first.click()
        page.wait_for_load_state("networkidle")
        shop_url = page.url
        shop_has_bottom_nav = page.locator("nav.m-bottom-nav").count() > 0
        page.locator("#m-shop-follow-btn").click()
        page.wait_for_timeout(400)
        page.reload(wait_until="networkidle")
        shop_followed_persisted = "已关注" in (page.locator("#m-shop-follow-btn").text_content() or "")

        # 4c. Open real Cart page via floating FAB & checkout to SQLite orders
        page.locator(".m-shop-cart-fab").click()
        page.wait_for_load_state("networkidle")
        cart_has_item = item_snippet in page.content()
        page.locator("#m-cart-checkout-btn").click()
        page.wait_for_timeout(1000)
        page.goto(f"{base}/m/mine?tab=orders", wait_until="networkidle")
        mall_order_persisted = item_snippet in page.content()

        checks.append({
            "name": "mobile_mall_cart_shop_and_order_persisted",
            "cart_badge_after_reload": cart_badge_after,
            "shop_url": shop_url,
            "shop_bottom_nav_hidden": not shop_has_bottom_nav,
            "shop_followed_persisted": shop_followed_persisted,
            "cart_has_item": cart_has_item,
            "order_persisted_with_title": mall_order_persisted,
            "passed": (
                cart_badge_after == "1"
                and "/m/mall/shop/" in shop_url
                and not shop_has_bottom_nav
                and shop_followed_persisted
                and cart_has_item
                and mall_order_persisted
            ),
        })

        # 5. PC Live Room -> Mobile Live Room live danmaku sync (shared live_danmaku table)
        page.set_viewport_size({"width": 1280, "height": 820})
        page.goto(f"{base}/desktop/channel/live", wait_until="networkidle")
        first_live_href = page.locator("a.d-thumb").first.get_attribute("href") or ""
        room_id = first_live_href.rstrip("/").split("/")[-1]
        live_msg = f"直播间跨端弹幕 {token}"
        page.goto(f"{base}/desktop/live/{room_id}", wait_until="networkidle")
        page.locator('#d-live-form input[name="content"]').fill(live_msg)
        page.locator('#d-live-form button[type="submit"]').click()
        page.wait_for_timeout(600)
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/m/live/{room_id}", wait_until="networkidle")
        mob_live_synced = live_msg in page.content()
        checks.append({
            "name": "pc_live_danmaku_to_mobile_live",
            "room_id": room_id,
            "mobile_synced": mob_live_synced,
            "passed": mob_live_synced,
        })

        # 6. Shared /_reset restores clean deterministic state across ALL 3 surfaces
        _post_json(f"{base}/_reset")
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/m/dynamic", wait_until="networkidle")
        mob_clean = pc_dyn not in page.content()
        page.set_viewport_size({"width": 1280, "height": 820})
        page.goto(f"{base}/desktop/video/{bvid}?tab=comments", wait_until="networkidle")
        pc_clean = mob_cmt not in page.content()
        page.goto(f"{base}/video/{bvid}", wait_until="networkidle")
        web_clean = mob_cmt not in page.content()
        checks.append({
            "name": "shared_reset_cleans_all_surfaces",
            "mobile_clean": mob_clean,
            "pc_clean": pc_clean,
            "web_clean": web_clean,
            "passed": mob_clean and pc_clean and web_clean,
        })

        # 7. Zero meta-leaks, 200 OK, AND zero surface shell-escapes across ALL PC & Mobile routes!
        meta_phrases = ("实时同步三端", "三端同屏", "切桌面端", "三端实时互通", "同步至桌面", "同步至 Web")
        route_leaks: dict[str, list[str]] = {}
        shell_escapes: dict[str, list[str]] = {}
        all_surface_routes = [
            ("/desktop", (1280, 820), "/desktop"),
            ("/desktop/popular", (1280, 820), "/desktop"),
            ("/desktop/channel/live", (1280, 820), "/desktop"),
            ("/desktop/channel/bangumi", (1280, 820), "/desktop"),
            ("/desktop/channel/cinema", (1280, 820), "/desktop"),
            ("/desktop/selected", (1280, 820), "/desktop"),
            ("/desktop/mine", (1280, 820), "/desktop"),
            ("/desktop/mine?tab=favorites", (1280, 820), "/desktop"),
            ("/desktop/mine?tab=caches", (1280, 820), "/desktop"),
            ("/desktop/settings", (1280, 820), "/desktop"),
            ("/desktop/dynamic", (1280, 820), "/desktop"),
            ("/desktop/space", (1280, 820), "/desktop"),
            ("/desktop/message", (1280, 820), "/desktop"),
            ("/desktop/vip", (1280, 820), "/desktop"),
            ("/desktop/search?q=%E6%9D%8E%E7%99%BD", (1280, 820), "/desktop"),
            (f"/desktop/video/{bvid}", (1280, 820), "/desktop"),
            ("/m", (390, 844), "/m"),
            ("/m/popular", (390, 844), "/m"),
            ("/m/channel/live", (390, 844), "/m"),
            ("/m/channel/anime", (390, 844), "/m"),
            ("/m/channel/cinema", (390, 844), "/m"),
            ("/m/dynamic", (390, 844), "/m"),
            ("/m/mall", (390, 844), "/m"),
            ("/m/mall/item/mg-kumiko", (390, 844), "/m"),
            ("/m/mall/cart", (390, 844), "/m"),
            ("/m/mall/shop/shop_self", (390, 844), "/m"),
            ("/m/mine", (390, 844), "/m"),
            ("/m/settings", (390, 844), "/m"),
            ("/m/space", (390, 844), "/m"),
            ("/m/search?q=%E6%9D%8E%E7%99%BD", (390, 844), "/m"),
            (f"/m/video/{bvid}", (390, 844), "/m"),
        ]
        for route, vp, prefix in all_surface_routes:
            page.set_viewport_size({"width": vp[0], "height": vp[1]})
            resp = page.goto(f"{base}{route}", wait_until="networkidle")
            status = resp.status if resp else 0
            text = page.inner_text("body")
            hits = [ph for ph in meta_phrases if ph in text]
            if status != 200 or hits:
                route_leaks[route] = hits or [f"http_{status}"]
            escapes = page.evaluate("""(pfx) => {
                return [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href') || '')
                  .filter(h => h && !h.startsWith(pfx) && !h.startsWith('#') && !h.startsWith('javascript'));
            }""", prefix)
            if escapes:
                shell_escapes[route] = sorted(set(escapes))[:8]
        checks.append({
            "name": "zero_meta_leaks_and_200_ok",
            "routes_checked": len(all_surface_routes),
            "failures": route_leaks,
            "passed": len(route_leaks) == 0,
        })
        checks.append({
            "name": "zero_surface_shell_escapes",
            "routes_checked": len(all_surface_routes),
            "escapes": shell_escapes,
            "passed": len(shell_escapes) == 0,
        })

        # 8. Multi-Viewport Responsive Layout, Zero Collapsed Controls & Media Overlay Containment
        layout_failures: dict[str, list[str]] = {}
        vp_cases = [
            (f"/desktop/video/{bvid}", (1180, 730), ".d-video-frame", "#d-dm-layer", ".d-stage-controls"),
            (f"/desktop/video/{bvid}", (900, 820), ".d-video-frame", "#d-dm-layer", ".d-stage-controls"),
            (f"/m/video/{bvid}", (390, 844), ".m-player-stage", "#m-dm-layer", ".m-player-ctrl"),
            (f"/m/video/{bvid}", (360, 780), ".m-player-stage", "#m-dm-layer", ".m-player-ctrl"),
        ]
        for route, vp, frame_sel, dm_sel, ctrl_sel in vp_cases:
            page.set_viewport_size({"width": vp[0], "height": vp[1]})
            page.goto(f"{base}{route}", wait_until="networkidle")
            diag = page.evaluate("""([fSel, dSel, cSel]) => {
                const issues = [];
                if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 2) {
                    issues.push(`horizontal_overflow:${document.documentElement.scrollWidth}>${document.documentElement.clientWidth}`);
                }
                const f = document.querySelector(fSel);
                const d = document.querySelector(dSel);
                const c = document.querySelector(cSel);
                if (f && d) {
                    const fr = f.getBoundingClientRect();
                    const dr = d.getBoundingClientRect();
                    if (dr.top < fr.top - 2 || dr.bottom > fr.bottom + 2 || dr.left < fr.left - 2 || dr.right > fr.right + 2) {
                        issues.push(`overlay_outside_media_frame:${Math.round(dr.top)}..${Math.round(dr.bottom)} vs ${Math.round(fr.top)}..${Math.round(fr.bottom)}`);
                    }
                }
                if (c) {
                    const cr = c.getBoundingClientRect();
                    if (cr.bottom > window.innerHeight + 2) {
                        issues.push(`controls_clipped_bottom:${Math.round(cr.bottom)}>${window.innerHeight}`);
                    }
                    c.querySelectorAll('input[type="text"], button[type="submit"]').forEach((el) => {
                        const cs = getComputedStyle(el);
                        if (cs.display === 'none' || cs.visibility === 'hidden') return;
                        const er = el.getBoundingClientRect();
                        if (er.width < 32 || er.height < 18) {
                            issues.push(`collapsed_control:${el.tagName}:${Math.round(er.width)}x${Math.round(er.height)}`);
                        }
                    });
                }
                return issues;
            }""", [frame_sel, dm_sel, ctrl_sel])
            if diag:
                layout_failures[f"{route}@{vp[0]}x{vp[1]}"] = diag
        checks.append({
            "name": "multi_viewport_layout_and_overlay_containment",
            "cases_checked": len(vp_cases),
            "failures": layout_failures,
            "passed": len(layout_failures) == 0,
        })

        browser.close()

    all_passed = all(c["passed"] for c in checks)
    report = {
        "base_url": base,
        "all_passed": all_passed,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "checks": checks,
    }
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="Kakashi Cross-Surface Sync E2E Gate")
    ap.add_argument("--base-url", default="http://127.0.0.1:5198")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    rep = run_bilibili_sync_gate(args.base_url, args.out or None)
    return 0 if rep["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
