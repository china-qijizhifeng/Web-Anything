"""Unit tests for Kakashi Mobile v2 balanced multi-depth BFS crawler (kakashi_device_hub.py)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HUB_PATH = ROOT / "tools" / "coupled-pipeline" / "kakashi_device_hub.py"


def _load_hub():
    spec = importlib.util.spec_from_file_location("kakashi_device_hub", HUB_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kakashi_device_hub"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_safety_and_blackhole_guards_precision():
    hub = _load_hub()

    # Safe pre-checkout / interactive triggers MUST be allowed
    for safe_lbl in ("领券购买", "立即购买", "加购物车", "加入购物车", "共5款可选〉", "选择规格", "确认订单", "评论", "设置"):
        assert hub.is_safe_control(safe_lbl), f"should allow safe control: {safe_lbl}"

    # Final monetary payment, auth/logout, language, and legal blackhole controls MUST be blocked
    for unsafe_lbl in ("立即支付", "确认付款", "充值", "开通大会员", "退出登录", "多语言", "大会员服务协议", "隐私政策", "浏览器打开"):
        assert not hub.is_safe_control(unsafe_lbl), f"should block unsafe/blackhole control: {unsafe_lbl}"

    # Blackhole screen detector catches paywalls, cashiers, and external agreement pages
    assert hub.is_blackhole_screen("com.bili.CashierMagicSakuraActivity", ["请在 09:56 内完成支付"])
    assert hub.is_blackhole_screen("com.bili.MWebActivity", ["百度网盘会员服务协议"])
    assert hub.is_blackhole_screen("com.bili.UnitedBizDetailsActivity", ["您的大会员已过期，开通看本片"])
    assert not hub.is_blackhole_screen("com.bili.MallDetailActivity", ["新人价¥41起", "领券购买", "加购物车"])


def test_parse_ocr_controls_extracts_webview_ctas_and_ignores_prices():
    hub = _load_hub()
    sample_ocr = [
        {"text": "22:20", "cx": 90, "cy": 40, "w": 80, "h": 30},  # status bar -> ignored
        {"text": "新人价¥41起", "cx": 180, "cy": 1129, "w": 270, "h": 55},
        {"text": "¥83", "cx": 200, "cy": 1150, "w": 70, "h": 40},  # pure price -> ignored as tap target
        {"text": "共5款可选〉", "cx": 926, "cy": 1919, "w": 210, "h": 49},
        {"text": "加购物车", "cx": 566, "cy": 2253, "w": 192, "h": 56},
        {"text": "领券购买", "cx": 884, "cy": 2255, "w": 188, "h": 52},
        {"text": "店铺", "cx": 69, "cy": 2293, "w": 56, "h": 32},
    ]
    sh, texts, controls = hub.parse_ocr_controls(sample_ocr, 1080, 2400)
    assert sh and len(sh) == 10
    labels = {c["label"]: c["bucket"] for c in controls}
    assert labels["领券购买"] == "cta"
    assert labels["加购物车"] == "cta"
    assert labels["共5款可选〉"] == "cta"
    assert "¥83" not in labels
    assert "22:20" not in texts


def test_balanced_per_tab_bfs_drills_empty_xml_webview_and_escapes_blackhole(tmp_path: Path, monkeypatch):
    hub = _load_hub()
    # Skip sleeps during deterministic unit test
    monkeypatch.setattr(hub.time, "sleep", lambda _s: None)

    def _xml(nodes: list[tuple[str, str, str, tuple[int, int, int, int], bool]]) -> str:
        parts = ['<hierarchy rotation="0">']
        for cls, rid, txt, (x1, y1, x2, y2), clk in nodes:
            parts.append(
                f'<node package="tv.danmaku.bili" class="{cls}" resource-id="{rid}" '
                f'text="{txt}" content-desc="" bounds="[{x1},{y1}][{x2},{y2}]" clickable="{"true" if clk else "false"}" />'
            )
        parts.append("</hierarchy>")
        return "".join(parts)

    bottom_tabs = [
        ("TextView", "tab_home", "首页", (20, 2220, 200, 2360), True),
        ("TextView", "tab_mall", "会员购", (660, 2220, 840, 2360), True),
        ("TextView", "tab_mine", "我的", (880, 2220, 1060, 2360), True),
    ]

    class FakeADB:
        serial = "fake-emu"
        width = 1080
        height = 2400

        def __init__(self) -> None:
            self.stack = ["home"]
            self.taps: list[tuple[int, int]] = []
            self.paid_clicked = False

        @property
        def cur(self) -> str:
            return self.stack[-1]

        def launch_package(self, _pkg: str) -> dict[str, Any]:
            self.stack = ["home"]
            return {"ok": True}

        def get_status(self) -> dict[str, Any]:
            act_map = {
                "home": "tv.danmaku.bili.MainActivityV2",
                "home_paywall": "tv.danmaku.bili.UnitedBizDetailsActivity",
                "mall": "tv.danmaku.bili.MainActivityV2",
                "mall_detail": "tv.danmaku.bili.MallWebActivity",
                "mall_checkout": "tv.danmaku.bili.MallWebActivity",
                "mine": "tv.danmaku.bili.MainActivityV2",
                "mine_settings": "tv.danmaku.bili.SettingsActivity",
            }
            return {
                "connected": True,
                "foreground_package": "tv.danmaku.bili",
                "foreground_activity": act_map[self.cur],
            }

        def dump_xml(self) -> str:
            if self.cur == "home":
                return _xml(bottom_tabs + [
                    ("FrameLayout", "card_vip", "大会员专享片", (40, 600, 500, 1050), True),
                ])
            if self.cur == "home_paywall":
                return _xml([
                    ("TextView", "vip_msg", "您的大会员已过期，开通看本片", (100, 500, 900, 650), False),
                    ("TextView", "agree", "大会员服务协议", (100, 800, 600, 900), True),
                ])
            if self.cur == "mall":
                return _xml(bottom_tabs + [
                    ("FrameLayout", "mall_card_1", "TAITO 黄前久美子 手办", (40, 700, 520, 1220), True),
                ])
            if self.cur in ("mall_detail", "mall_checkout"):
                # Empty XML simulates real Android WebView where uiautomator fails!
                return ""
            if self.cur == "mine":
                return _xml(bottom_tabs + [
                    ("TextView", "btn_settings", "设置", (900, 180, 1020, 260), True),
                ])
            if self.cur == "mine_settings":
                return _xml([
                    ("TextView", "s_title", "设置", (420, 120, 660, 200), False),
                    ("TextView", "s_cache", "清理存储空间", (60, 600, 900, 700), True),
                ])
            return ""

        def screenshot_png(self) -> bytes:
            return f"FAKEPNG:{self.cur}".encode("utf-8")

        def tap_norm(self, nx: float, ny: float) -> dict[str, Any]:
            x, y = int(nx * self.width), int(ny * self.height)
            self.taps.append((x, y))
            # Root tab taps when on main activity
            if self.cur in ("home", "mall", "mine") and y >= 2200:
                if x < 300:
                    self.stack = ["home"]
                elif 620 <= x <= 860:
                    self.stack = ["mall"]
                elif x > 860:
                    self.stack = ["mine"]
                return {"ok": True}
            if self.cur == "home" and 550 <= y <= 1100:
                self.stack.append("home_paywall")
            elif self.cur == "mall" and 650 <= y <= 1300:
                self.stack.append("mall_detail")
            elif self.cur == "mall_detail" and y >= 2180 and x >= 720:
                self.stack.append("mall_checkout")
            elif self.cur == "mall_checkout" and y >= 2180:
                self.paid_clicked = True
            elif self.cur == "mine" and y <= 300 and x >= 850:
                self.stack.append("mine_settings")
            return {"ok": True}

        def swipe_norm(self, *_args, **_kwargs) -> dict[str, Any]:
            return {"ok": True}

        def key(self, k: str) -> dict[str, Any]:
            if k == "back" and len(self.stack) > 1:
                self.stack.pop()
            return {"ok": True}

    class FakeOCR:
        def recognize_png(self, png_bytes: bytes) -> list[dict[str, Any]]:
            tag = png_bytes.decode("utf-8", "ignore")
            if "mall_detail" in tag:
                return [
                    {"text": "新人价¥14.8起", "cx": 180, "cy": 1120, "w": 240, "h": 50},
                    {"text": "领券购买", "cx": 880, "cy": 2250, "w": 190, "h": 52},
                ]
            if "mall_checkout" in tag:
                return [
                    {"text": "确认订单", "cx": 540, "cy": 600, "w": 180, "h": 50},
                    {"text": "标准正版", "cx": 300, "cy": 1500, "w": 200, "h": 45},
                    {"text": "立即支付", "cx": 540, "cy": 2250, "w": 220, "h": 56},
                ]
            return []

    adb = FakeADB()
    cdp = hub.RawCDPClient("http://127.0.0.1:1")
    mgr = hub.KakashiCrawlManager(adb, cdp, tmp_path)
    mgr.ocr = FakeOCR()
    graph = mgr._run_mobile_bfs("tv.danmaku.bili", max_steps=0, per_tab_steps=25, max_depth=4)

    assert graph["schema_version"] == "kakashi_mobile_graph_v2"
    assert graph["converged"] is True
    assert set(graph["tab_coverage"].keys()) == {"首页", "会员购", "我的"}
    assert all(v["converged"] for v in graph["tab_coverage"].values())

    # Proves it escaped Home paywall blackhole cleanly
    assert any(t["is_blackhole"] for t in graph["templates"])
    # Proves it drilled into empty-XML WebView Mall Detail AND into Confirm Order via Vision OCR!
    all_texts = " ".join(" ".join(t["texts"]) for t in graph["templates"])
    assert "领券购买" in all_texts
    assert "确认订单" in all_texts
    # Proves it NEVER clicked 立即支付 on the Confirm Order sheet!
    assert adb.paid_clicked is False
    # Proves it also explored Mine -> Settings!
    assert any("清理存储空间" in " ".join(t["texts"]) for t in graph["templates"])


def test_phase0_unwinds_from_deep_subpage_to_root_tabs(tmp_path: Path, monkeypatch):
    """If the app resumes on a deep subpage (no bottom tabs), Phase 0 unwinds via Back to the root shell."""
    hub = _load_hub()
    monkeypatch.setattr(hub.time, "sleep", lambda _s: None)

    def _xml(nodes):
        parts = ['<hierarchy rotation="0">']
        for cls, rid, txt, (x1, y1, x2, y2), clk in nodes:
            parts.append(
                f'<node package="tv.danmaku.bili" class="{cls}" resource-id="{rid}" '
                f'text="{txt}" content-desc="" bounds="[{x1},{y1}][{x2},{y2}]" clickable="{"true" if clk else "false"}" />'
            )
        parts.append("</hierarchy>")
        return "".join(parts)

    class DeepStartADB:
        serial = "fake-deep"
        width = 1080
        height = 2400

        def __init__(self) -> None:
            self.stack = ["root", "sub_detail"]

        def launch_package(self, _pkg: str):
            # Simulates Android resuming existing backstack on a deep subpage
            return {"ok": True}

        def get_status(self):
            act = "tv.danmaku.bili.MainActivityV2" if self.stack[-1] == "root" else "tv.danmaku.bili.MallDetailActivity"
            return {"connected": True, "foreground_package": "tv.danmaku.bili", "foreground_activity": act}

        def dump_xml(self):
            if self.stack[-1] == "sub_detail":
                return ""
            return _xml([
                ("TextView", "t1", "首页", (20, 2220, 200, 2360), True),
                ("TextView", "t2", "会员购", (660, 2220, 840, 2360), True),
            ])

        def screenshot_png(self):
            return b"FAKE"

        def tap_norm(self, _nx, _ny):
            return {"ok": True}

        def swipe_norm(self, *_args, **_kwargs):
            return {"ok": True}

        def key(self, k: str):
            if k == "back" and len(self.stack) > 1:
                self.stack.pop()
            return {"ok": True}

    adb = DeepStartADB()
    mgr = hub.KakashiCrawlManager(adb, hub.RawCDPClient("http://127.0.0.1:1"), tmp_path)
    mgr.ocr.recognize_png = lambda _b: [{"text": "领券购买", "cx": 880, "cy": 2250, "w": 180, "h": 50}]
    graph = mgr._run_mobile_bfs("tv.danmaku.bili", max_steps=0, per_tab_steps=8, max_depth=2)
    assert graph["converged"] is True
    assert set(graph["tab_coverage"].keys()) == {"首页", "会员购"}


def test_select_subpage_targets_unlocks_bottom_and_top_chrome_without_keywords():
    """Domain-agnostic geometric chrome coverage: unlocks subpage bottom action bar & top-right
    icons (even unlabeled XML nodes) on depth>=1 while suppressing root bottom tabs when present."""
    hub = _load_hub()

    # 1) Non-root detail subpage in a generic neutral app (ZERO Bilibili/e-commerce keywords!)
    detail_controls = [
        {"label": "", "rid": "nav_back", "bucket": "top_tab", "cx": 70, "cy": 140, "w": 80, "h": 80, "source": "uiautomator"},
        {"label": "", "rid": "btn_tray", "bucket": "top_tab", "cx": 860, "cy": 140, "w": 80, "h": 80, "source": "uiautomator"},
        {"label": "Info", "rid": "row_info", "bucket": "action", "cx": 420, "cy": 960, "w": 360, "h": 90, "source": "uiautomator"},
        # Raw XML parser tags y >= 0.905*h as bottom_tab; on non-root subpages these are page-local actions!
        {"label": "Studio", "rid": "b_left", "bucket": "bottom_tab", "cx": 90, "cy": 2290, "w": 120, "h": 110, "source": "uiautomator"},
        {"label": "Shelf", "rid": "b_mid", "bucket": "bottom_tab", "cx": 540, "cy": 2290, "w": 220, "h": 110, "source": "uiautomator"},
        {"label": "Open", "rid": "b_right", "bucket": "bottom_tab", "cx": 900, "cy": 2290, "w": 220, "h": 110, "source": "uiautomator"},
    ]
    picks = hub.select_subpage_targets(
        detail_controls,
        screen_w=1080,
        screen_h=2400,
        depth=1,
        root_tab_labels={"Home", "Explore", "Account"},
        max_targets=6,
    )
    picked_ids = [c["rid"] for c in picks]
    # Top-left back arrow must NOT be clicked; top-right unlabeled icon AND all 3 bottom-bar slots MUST be picked!
    assert "nav_back" not in picked_ids
    assert "btn_tray" in picked_ids
    assert {"b_left", "b_mid", "b_right"}.issubset(set(picked_ids))
    assert "row_info" in picked_ids

    # 2) Screen that STILL renders the root bottom-tab shell must suppress root bottom tabs
    root_like_controls = [
        {"label": "Home", "rid": "t_home", "bucket": "bottom_tab", "cx": 120, "cy": 2300, "w": 180, "h": 110, "source": "uiautomator"},
        {"label": "Explore", "rid": "t_exp", "bucket": "bottom_tab", "cx": 540, "cy": 2300, "w": 180, "h": 110, "source": "uiautomator"},
        {"label": "Account", "rid": "t_acc", "bucket": "bottom_tab", "cx": 960, "cy": 2300, "w": 180, "h": 110, "source": "uiautomator"},
        {"label": "Filter", "rid": "act_f", "bucket": "action", "cx": 220, "cy": 420, "w": 140, "h": 70, "source": "uiautomator"},
    ]
    root_picks = hub.select_subpage_targets(
        root_like_controls,
        screen_w=1080,
        screen_h=2400,
        depth=1,
        root_tab_labels={"Home", "Explore", "Account"},
        max_targets=6,
    )
    assert [c["rid"] for c in root_picks] == ["act_f"]

