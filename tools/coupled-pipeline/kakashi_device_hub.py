#!/usr/bin/env python3
"""Kakashi Headless Dual-Device Console & Convergence Explorer Hub (:5205).

Zero-interference web workbench (DSW-Inspector-style) hosting BOTH:
  1. Headless Android Emulator (`-no-window` via ADB + uiautomator XML)
  2. Background PC Desktop Electron Client (via raw WebSocket CDP — works on Electron 10..35+)

Users interact with, log into, and monitor live Mobile + PC deep BFS convergence crawls
directly inside their browser — ZERO desktop popups, ZERO mouse/keyboard focus hijacking!
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request, send_file
from PIL import Image
from surface_lite_crawler import (
    detect_hub_grid_tiles,
    export_lite_nav_graph,
    load_or_init_checkpoint,
    save_checkpoint_and_graph,
)


# ---------------------------------------------------------------------------
# 1. Zero-Dependency Raw RFC-6455 WebSocket CDP Client (Electron 10..35+)
# ---------------------------------------------------------------------------

class RawCDPClient:
    """Lightweight thread-safe raw WebSocket CDP client targeting a page target."""

    def __init__(self, cdp_http_url: str = "http://127.0.0.1:9333") -> None:
        self.cdp_http_url = cdp_http_url.rstrip("/")
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._ws_url: str = ""
        self._msg_id = 0
        self._page_title = ""
        self._page_url = ""
        self._vw = 1180
        self._vh = 730

    def _discover_main_target(self) -> dict[str, Any] | None:
        try:
            with urllib.request.urlopen(f"{self.cdp_http_url}/json/list", timeout=2.5) as r:
                targets = json.loads(r.read().decode("utf-8"))
        except Exception:
            return None
        pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        if not pages:
            return None
        # Prefer main index window over auxiliary player windows
        for pref in ("index.html", "#/page/", "home", "messenger"):
            for t in pages:
                if pref in (t.get("url") or ""):
                    return t
        return pages[0]

    def _close_unlocked(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
        self._sock = None
        self._ws_url = ""

    def _ensure_connected_unlocked(self) -> bool:
        if self._sock is not None:
            return True
        target = self._discover_main_target()
        if not target:
            return False
        ws_url = target["webSocketDebuggerUrl"]
        self._page_title = target.get("title") or ""
        self._page_url = target.get("url") or ""
        u = urlparse(ws_url)
        try:
            sock = socket.create_connection((u.hostname, u.port), timeout=8.0)
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET {u.path} HTTP/1.1\r\n"
                f"Host: {u.hostname}:{u.port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(req.encode("ascii"))
            hdr = b""
            while b"\r\n\r\n" not in hdr:
                chunk = sock.recv(4096)
                if not chunk:
                    sock.close()
                    return False
                hdr += chunk
            if b"101" not in hdr.split(b"\r\n", 1)[0]:
                sock.close()
                return False
            self._sock = sock
            self._ws_url = ws_url
            return True
        except Exception:
            self._close_unlocked()
            return False

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("CDP websocket closed")
            buf.extend(chunk)
        return bytes(buf)

    def _send_text(self, payload_bytes: bytes) -> None:
        assert self._sock is not None
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload_bytes)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload_bytes))
        self._sock.sendall(bytes(header) + mask + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        b1, b2 = self._recv_exact(2)
        op = b1 & 0x0F
        masked = bool(b2 & 0x80)
        ln = b2 & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", self._recv_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", self._recv_exact(8))[0]
        m = self._recv_exact(4) if masked else b""
        data = self._recv_exact(ln)
        if masked:
            data = bytes(b ^ m[i % 4] for i, b in enumerate(data))
        return op, data

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 8.0) -> dict[str, Any]:
        with self._lock:
            for attempt in range(2):
                if not self._ensure_connected_unlocked():
                    raise RuntimeError(f"PC CDP endpoint {self.cdp_http_url} not reachable")
                assert self._sock is not None
                self._sock.settimeout(timeout)
                self._msg_id += 1
                mid = self._msg_id
                try:
                    self._send_text(json.dumps({"id": mid, "method": method, "params": params or {}}).encode("utf-8"))
                    deadline = time.time() + timeout
                    while time.time() < deadline:
                        op, data = self._recv_frame()
                        if op == 8:
                            raise EOFError("CDP close frame")
                        if op == 9:
                            # Pong
                            continue
                        if op != 1:
                            continue
                        msg = json.loads(data.decode("utf-8"))
                        if msg.get("id") == mid:
                            if "error" in msg:
                                raise RuntimeError(str(msg["error"]))
                            return msg.get("result", {})
                    raise TimeoutError(f"CDP {method} timed out")
                except Exception:
                    self._close_unlocked()
                    if attempt == 1:
                        raise
            raise RuntimeError("CDP call failed")

    def eval_js(self, expr: str) -> Any:
        res = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        return res.get("result", {}).get("value")

    def get_status(self) -> dict[str, Any]:
        try:
            info = self.eval_js(
                "JSON.stringify({w: window.innerWidth, h: window.innerHeight, url: location.href, title: document.title})"
            )
            parsed = json.loads(info) if isinstance(info, str) else {}
            self._vw = int(parsed.get("w") or self._vw)
            self._vh = int(parsed.get("h") or self._vh)
            self._page_url = parsed.get("url") or self._page_url
            self._page_title = parsed.get("title") or self._page_title
            return {
                "connected": True,
                "cdp_url": self.cdp_http_url,
                "width": self._vw,
                "height": self._vh,
                "url": self._page_url,
                "title": self._page_title,
                "error": None,
            }
        except Exception as exc:
            return {
                "connected": False,
                "cdp_url": self.cdp_http_url,
                "width": self._vw,
                "height": self._vh,
                "url": "",
                "title": "",
                "error": str(exc),
            }

    def screenshot_jpeg(self, quality: int = 80) -> bytes:
        res = self.call("Page.captureScreenshot", {"format": "jpeg", "quality": quality}, timeout=10.0)
        return base64.b64decode(res["data"])

    def screenshot_png(self) -> bytes:
        res = self.call("Page.captureScreenshot", {"format": "png"}, timeout=10.0)
        return base64.b64decode(res["data"])

    def click_norm(self, nx: float, ny: float) -> dict[str, Any]:
        x = max(1, min(self._vw - 1, int(round(nx * self._vw))))
        y = max(1, min(self._vh - 1, int(round(ny * self._vh))))
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
        return {"ok": True, "x": x, "y": y}

    def wheel_norm(self, nx: float, ny: float, delta_y: float) -> dict[str, Any]:
        x = max(1, min(self._vw - 1, int(round(nx * self._vw))))
        y = max(1, min(self._vh - 1, int(round(ny * self._vh))))
        self.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": delta_y})
        return {"ok": True, "delta_y": delta_y}

    def insert_text(self, text: str) -> dict[str, Any]:
        self.call("Input.insertText", {"text": text})
        return {"ok": True, "text": text}

    def send_key(self, key: str) -> dict[str, Any]:
        key_map = {
            "Enter": ("Enter", 13),
            "Escape": ("Escape", 27),
            "Backspace": ("Backspace", 8),
        }
        if key == "Back":
            self.eval_js("history.back()")
            return {"ok": True, "action": "history.back()"}
        if key == "Reload":
            self.eval_js("location.reload()")
            return {"ok": True, "action": "reload"}
        kname, kcode = key_map.get(key, (key, 0))
        self.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": kname, "windowsVirtualKeyCode": kcode})
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": kname, "windowsVirtualKeyCode": kcode})
        return {"ok": True, "key": kname}


# ---------------------------------------------------------------------------
# 2. Headless Android ADB Bridge (DSW-Compatible)
# ---------------------------------------------------------------------------

class HeadlessAdbBridge:
    def __init__(self, serial: str | None = None) -> None:
        self.adb = self._find_adb()
        self.serial = serial or self._discover_first() or "emulator-5554"
        self.width = 1080
        self.height = 2400
        self._lock = threading.Lock()
        self._last_jpg: bytes | None = None
        self._last_ts = 0.0

    @staticmethod
    def _find_adb() -> str:
        found = shutil.which("adb")
        if found:
            return found
        mac_adb = Path.home() / "Library/Android/sdk/platform-tools/adb"
        if mac_adb.is_file():
            return str(mac_adb)
        return "adb"

    def _discover_first(self) -> str | None:
        try:
            r = subprocess.run([self.adb, "devices"], capture_output=True, text=True, timeout=3.0)
            for line in r.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "device":
                    return parts[0]
        except Exception:
            pass
        return None

    def _run(self, args: list[str], *, binary: bool = False, timeout: float = 8.0) -> subprocess.CompletedProcess:
        cmd = [self.adb, "-s", self.serial, *args]
        return subprocess.run(cmd, capture_output=True, text=not binary, timeout=timeout, check=False)

    def get_status(self) -> dict[str, Any]:
        try:
            r = subprocess.run([self.adb, "devices"], capture_output=True, text=True, timeout=3.0)
            online = any(
                len(line.split()) >= 2 and line.split()[0] == self.serial and line.split()[1] == "device"
                for line in r.stdout.splitlines()[1:]
            )
            if not online:
                return {"connected": False, "serial": self.serial, "error": "emulator offline"}
            sz = self._run(["shell", "wm", "size"], timeout=3.0).stdout
            m = re.search(r"(\d+)x(\d+)", sz)
            if m:
                self.width, self.height = int(m.group(1)), int(m.group(2))
            foc = self._run(["shell", "dumpsys", "activity", "activities"], timeout=4.0).stdout
            fm = re.search(r"(?:topResumedActivity|mResumedActivity)[=:]\s*ActivityRecord\{[^\s]+\s+\S+\s+([a-zA-Z0-9_.]+)/([a-zA-Z0-9_.$]+)", foc)
            if not fm:
                fm = re.search(r"mResumedActivity:.*?\s([a-zA-Z0-9_.]+)/([a-zA-Z0-9_.$]+)", foc)
            pkg, act = (fm.group(1), fm.group(2)) if fm else ("", "")
            return {
                "connected": True,
                "serial": self.serial,
                "width": self.width,
                "height": self.height,
                "foreground_package": pkg,
                "foreground_activity": act,
                "error": None,
            }
        except Exception as exc:
            return {"connected": False, "serial": self.serial, "error": str(exc)}

    def screenshot_jpeg(self, *, force: bool = False, quality: int = 78) -> bytes:
        with self._lock:
            now = time.time()
            if not force and self._last_jpg and (now - self._last_ts) < 0.45:
                return self._last_jpg
            r = self._run(["exec-out", "screencap", "-p"], binary=True, timeout=8.0)
            if r.returncode != 0 or not r.stdout:
                raise RuntimeError("adb screencap failed")
            im = Image.open(io.BytesIO(r.stdout)).convert("RGB")
            if im.width > 540:
                im = im.resize((540, int(round(im.height * 540 / im.width))), Image.Resampling.BILINEAR)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=quality)
            self._last_jpg = buf.getvalue()
            self._last_ts = now
            return self._last_jpg

    def screenshot_png(self) -> bytes:
        with self._lock:
            r = self._run(["exec-out", "screencap", "-p"], binary=True, timeout=10.0)
            if r.returncode != 0 or not r.stdout:
                raise RuntimeError("adb screencap failed")
            return r.stdout

    def dump_xml(self) -> str:
        with self._lock:
            try:
                self._run(["shell", "rm", "-f", "/sdcard/kakashi_ui.xml"], timeout=4.0)
                d = self._run(["shell", "uiautomator", "dump", "--compressed", "/sdcard/kakashi_ui.xml"], timeout=12.0)
                out_msg = (d.stdout or "") + " " + (d.stderr or "")
                if d.returncode != 0 or ("dumped to" not in out_msg and "ERROR" in out_msg):
                    return ""
                r = self._run(["shell", "cat", "/sdcard/kakashi_ui.xml"], timeout=6.0)
                txt = (r.stdout or "").strip()
                return txt if txt.startswith("<") else ""
            except subprocess.TimeoutExpired:
                return ""
            except Exception:
                return ""

    def tap_norm(self, nx: float, ny: float) -> dict[str, Any]:
        x = max(1, min(self.width - 1, int(round(nx * self.width))))
        y = max(1, min(self.height - 1, int(round(ny * self.height))))
        self._run(["shell", "input", "tap", str(x), str(y)], timeout=4.0)
        return {"ok": True, "x": x, "y": y}

    def swipe_norm(self, nx1: float, ny1: float, nx2: float, ny2: float, duration_ms: int = 280) -> dict[str, Any]:
        x1, y1 = int(round(nx1 * self.width)), int(round(ny1 * self.height))
        x2, y2 = int(round(nx2 * self.width)), int(round(ny2 * self.height))
        self._run(["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)], timeout=5.0)
        return {"ok": True}

    def key(self, name: str) -> dict[str, Any]:
        kmap = {"back": "4", "home": "3", "enter": "66", "del": "67", "recent": "187"}
        code = kmap.get(name.lower(), name)
        self._run(["shell", "input", "keyevent", str(code)], timeout=4.0)
        return {"ok": True, "key": name}

    def input_text(self, text: str) -> dict[str, Any]:
        safe = text.replace(" ", "%s")
        self._run(["shell", "input", "text", safe], timeout=5.0)
        return {"ok": True}

    def launch_package(self, pkg: str) -> dict[str, Any]:
        self._run(["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"], timeout=8.0)
        return {"ok": True, "package": pkg}


# ---------------------------------------------------------------------------
# 3. Kakashi PC Electron Deep BFS Convergence Crawler (CDP-based, 0 focus steal)
# ---------------------------------------------------------------------------

PC_EXTRACT_DOM_JS = r"""() => {
  const vw = window.innerWidth || 1180;
  const vh = window.innerHeight || 730;
  const seen = new Set();
  const controls = [];
  const structTokens = [];

  function isVisible(el) {
    const r = el.getBoundingClientRect();
    if (r.width < 12 || r.height < 12) return false;
    if (r.bottom < 0 || r.top > vh + 80 || r.right < 0 || r.left > vw + 40) return false;
    const st = getComputedStyle(el);
    return st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0.05;
  }

  function roleBucket(el) {
    const cls = (typeof el.className === 'string' ? el.className : '').toLowerCase();
    const tag = el.tagName.toLowerCase();
    if (cls.includes('sidebar') || cls.includes('nav') || cls.includes('menu') || cls.includes('tab')) return 'nav';
    if (tag === 'a' || tag === 'button' || el.getAttribute('role') === 'button' || el.getAttribute('role') === 'tab') return 'action';
    if (cls.includes('card') || cls.includes('video') || cls.includes('item')) return 'card';
    return 'other';
  }

  const sel = 'a, button, svg, [role="tab"], [role="button"], [role="menuitem"], [class*="nav"] li, [class*="tab"], [class*="sidebar"] div, [class*="menu"] div, [class*="card"], [class*="item"]';
  for (const el of document.querySelectorAll(sel)) {
    if (!isVisible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width > vw * 0.85 && r.height > vh * 0.65) continue;
    const isLeftRailIcon = (r.left < 76 && r.top > 50 && r.width <= 72 && r.height <= 72);
    if (el.tagName.toLowerCase() === 'svg' && !isLeftRailIcon) continue;
    const txt = (el.innerText || el.getAttribute('title') || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    const cls = (typeof el.className === 'string' ? el.className : '').trim().split(/\s+/).slice(0, 3).join('.');
    const sig = `${Math.round(r.left/16)}:${Math.round(r.top/16)}:${txt.slice(0,24)}`;
    if (seen.has(sig)) continue;
    seen.add(sig);
    const bucket = isLeftRailIcon ? 'nav' : roleBucket(el);
    structTokens.push(`${el.tagName}:${bucket}:${Math.round(r.left/80)}:${Math.round(r.top/80)}`);
    if ((txt && txt.length <= 42) || isLeftRailIcon || (bucket === 'nav' && r.width <= 90 && r.height <= 90)) {
      controls.push({
        text: txt.slice(0, 48),
        tag: el.tagName.toLowerCase(),
        cls: cls.slice(0, 80),
        bucket,
        cx: Math.round(r.left + r.width / 2),
        cy: Math.round(r.top + r.height / 2),
        w: Math.round(r.width),
        h: Math.round(r.height),
        href: el.getAttribute('href') || '',
      });
    }
  }

  // Extract headings / page labels
  const headings = [...document.querySelectorAll('h1,h2,h3,[class*="active"],[aria-selected="true"]')]
    .filter(isVisible)
    .map(e => (e.innerText || '').trim().replace(/\s+/g, ' '))
    .filter(t => t && t.length <= 36)
    .slice(0, 12);

  // Extract real CDN icons/images for Kakashi asset cross-check
  const imgs = [...document.querySelectorAll('img')]
    .filter(isVisible)
    .map(i => ({src: (i.currentSrc || i.src || '').slice(0, 180), w: Math.round(i.getBoundingClientRect().width), h: Math.round(i.getBoundingClientRect().height)}))
    .slice(0, 30);

  return JSON.stringify({
    url: location.href,
    hash: location.hash,
    title: document.title,
    vw, vh,
    headings: [...new Set(headings)],
    controls: controls.slice(0, 90),
    structSig: structTokens.slice(0, 160).join('|'),
    imgCount: imgs.length,
    imgs,
  });
}"""

# Precision safety guard: block final monetary payment, auth/logout, language switch, and destructive actions.
# Intentionally ALLOWS safe pre-checkout UI triggers (领券购买 / 立即购买 / 加入购物车 / 选择规格 / 共N款可选)
# so the crawler captures SKU sheets and Confirm-Order screens and stops strictly BEFORE final payment (立即支付).
SAFETY_BLOCK_RE = re.compile(
    r"(退出登录|注销|删除账号|立即支付|确认支付|确认付款|去付款|免密支付|确认支付|充值|开通大会员|立即开通|"
    r"解绑|清除全部|清空全部|关闭账号|logout|sign out|多语言|语言设置|^语言$|^Language$|切换账号|青少年模式|"
    r"开启拍摄权限|允许访问|授权登录|立即充值|微信支付|支付宝支付)",
    re.I,
)

# Low-value external legal/policy links that trap crawlers inside endless WebView document trees.
BLACKHOLE_CONTROL_RE = re.compile(
    r"(服务协议|隐私政策|用户协议|免责声明|活动规则|资质规则|营业执照|浏览器打开|下载App|去App Store|"
    r"客服协议|权限说明|举报|投诉|个人信息保护|儿童隐私|备案号)",
    re.I,
)

# Screens that are terminal boundaries (cashier/paywall/legal/permission prompts): archive ONCE, immediately back out.
BLACKHOLE_SCREEN_RE = re.compile(
    r"(服务协议|隐私政策|用户协议|确认放弃支付|内完成支付|开启悬浮窗|开启拍摄权限|浏览器打开|"
    r"活动规则|金山办公个人订阅|百度网盘会员|您的大会员已过期|B省联萌)",
    re.I,
)
BLACKHOLE_ACTIVITY_RE = re.compile(r"(Cashier|PayActivity|Alipay|WeChatPay|LoginActivity|GrantPermissions)", re.I)

# Transient splash / tutorial / promo overlays that should be dismissed cleanly before crawling.
DISMISS_POPUP_RE = re.compile(r"(^跳过$|^知道了$|^我知道了$|^暂不开启$|^残忍拒绝$|^以后再说$|^关闭$|秒后关闭)", re.I)

# High-value interactive CTAs on detail/WebView screens (for OCR fallback & subpage deep drill).
DETAIL_CTA_RE = re.compile(
    r"(领券购买|立即购买|立即预定|立即抢购|加入购物车|加购物车|选择规格|款可选|规格|确认订单|"
    r"评论|晒图评论|详情|进店逛逛|查看全部|全部订单|离线缓存|历史记录|我的收藏|稍后再看|设置|消息|搜索)",
    re.I,
)

_VISION_OCR_SWIFT = r"""
import Foundation
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count > 1 else { exit(1) }
let url = URL(fileURLWithPath: args[1])
guard let img = NSImage(contentsOf: url),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(2) }
let w = Double(cg.width), h = Double(cg.height)
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = ["zh-Hans", "en-US"]
req.usesLanguageCorrection = false
let handler = VNImageRequestHandler(cgImage: cg, options: [:])
try handler.perform([req])
var out: [[String: Any]] = []
for obs in req.results ?? [] {
    guard let top = obs.topCandidates(1).first else { continue }
    let b = obs.boundingBox
    let x1 = Int(b.origin.x * w)
    let y1 = Int((1.0 - b.origin.y - b.size.height) * h)
    let x2 = Int((b.origin.x + b.size.width) * w)
    let y2 = Int((1.0 - b.origin.y) * h)
    out.append([
        "text": top.string,
        "x1": x1, "y1": y1, "x2": x2, "y2": y2,
        "cx": (x1 + x2) / 2, "cy": (y1 + y2) / 2,
        "w": x2 - x1, "h": y2 - y1,
    ])
}
let data = try JSONSerialization.data(withJSONObject: out, options: [])
print(String(data: data, encoding: .utf8)!)
"""


class MacVisionOCR:
    """Zero-cost offline macOS Vision.framework OCR for empty-XML WebView / Flutter / Canvas screens."""

    def __init__(self) -> None:
        self._bin_path = Path.home() / ".cache" / "kakashi" / "vision_ocr"
        self._src_path = Path.home() / ".cache" / "kakashi" / "vision_ocr.swift"
        self._lock = threading.Lock()
        self._unavailable = False

    def _ensure_binary(self) -> Path | None:
        if self._unavailable:
            return None
        with self._lock:
            if self._bin_path.is_file() and os.access(self._bin_path, os.X_OK):
                return self._bin_path
            swiftc = shutil.which("swiftc")
            if not swiftc:
                self._unavailable = True
                return None
            try:
                self._bin_path.parent.mkdir(parents=True, exist_ok=True)
                self._src_path.write_text(_VISION_OCR_SWIFT, encoding="utf-8")
                r = subprocess.run(
                    [swiftc, "-O", str(self._src_path), "-o", str(self._bin_path)],
                    capture_output=True, text=True, timeout=45.0, check=False,
                )
                if r.returncode == 0 and self._bin_path.is_file():
                    return self._bin_path
            except Exception:
                pass
            self._unavailable = True
            return None

    def recognize_png(self, png_bytes: bytes) -> list[dict[str, Any]]:
        bin_path = self._ensure_binary()
        if not bin_path or not png_bytes:
            return []
        tmp = self._bin_path.parent / f"ocr_{threading.get_ident()}.png"
        try:
            tmp.write_bytes(png_bytes)
            r = subprocess.run([str(bin_path), str(tmp)], capture_output=True, text=True, timeout=8.0, check=False)
            if r.returncode != 0 or not r.stdout.strip():
                return []
            data = json.loads(r.stdout)
            return data if isinstance(data, list) else []
        except Exception:
            return []
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass


def is_blackhole_screen(activity: str, texts: list[str]) -> bool:
    if BLACKHOLE_ACTIVITY_RE.search(activity or ""):
        return True
    joined = " ".join(texts or [])
    if BLACKHOLE_SCREEN_RE.search(joined):
        return True
    return False


def is_safe_control(label: str) -> bool:
    if not label:
        return True
    if SAFETY_BLOCK_RE.search(label):
        return False
    if BLACKHOLE_CONTROL_RE.search(label):
        return False
    return True


def parse_ocr_controls(
    ocr_items: list[dict[str, Any]],
    width: int = 1080,
    height: int = 2400,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Convert raw Vision OCR boxes on empty-XML WebView/Canvas screens into structured clickable controls."""
    texts: list[str] = []
    controls: list[dict[str, Any]] = []
    sig_parts: list[str] = []
    seen: set[str] = set()
    w = max(1, int(width))
    h = max(1, int(height))

    for item in ocr_items:
        raw = str(item.get("text") or "").strip()
        if not raw:
            continue
        cx = int(item.get("cx") or 0)
        cy = int(item.get("cy") or 0)
        bw = int(item.get("w") or 0)
        bh = int(item.get("h") or 0)
        # Ignore status bar clock/battery noise at very top
        if cy < int(h * 0.045):
            continue
        if len(raw) <= 28:
            texts.append(raw)
        # Skip pure prices/counts/ratios as tap targets unless paired with CTA words
        is_pure_num = bool(re.fullmatch(r"[\d¥￥.,:/+\-—\s万千亿元折起抽%]+", raw))
        # Structural band signature ignores dynamic product names & numbers
        y_band = int((cy / h) * 12)
        if DETAIL_CTA_RE.search(raw):
            sig_parts.append(f"cta:{y_band}:{raw[:8]}")
        elif not is_pure_num and len(raw) <= 10:
            sig_parts.append(f"lbl:{y_band}:{raw[:6]}")
        else:
            sig_parts.append(f"blk:{y_band}")

        if is_pure_num:
            continue
        if bw < 28 or bh < 18 or bw > int(w * 0.85):
            continue

        bucket = ""
        if DETAIL_CTA_RE.search(raw):
            bucket = "cta"
        elif cy <= int(h * 0.18) and len(raw) <= 10:
            bucket = "top_tab"
        elif cy >= int(h * 0.88) and len(raw) <= 8:
            # OCR footer items on WebViews (e.g. 店铺/客服/收藏) are detail-page actions, NOT native root bottom tabs
            bucket = "action"
        elif (raw.endswith((">", "›", "〉")) or len(raw) <= 10) and cy >= int(h * 0.2):
            bucket = "action"

        if not bucket:
            continue
        key = f"{bucket}:{raw[:18]}:{cx // 60}:{cy // 60}"
        if key not in seen:
            seen.add(key)
            controls.append({
                "label": raw[:32],
                "rid": "ocr",
                "bucket": bucket,
                "cx": cx,
                "cy": cy,
                "w": bw,
                "h": bh,
                "source": "vision_ocr",
            })

    sh = hashlib.sha1("|".join(sorted(set(sig_parts))[:60]).encode("utf-8")).hexdigest()[:10]
    return sh, list(dict.fromkeys(texts))[:16], controls


def _has_root_tab_bar(
    controls: list[dict[str, Any]],
    root_tab_labels: set[str] | None,
    screen_h: int,
) -> bool:
    """Detect whether a screen still renders the app's root bottom-tab navigation bar."""
    h = max(1, int(screen_h))
    bottom_native = [
        c for c in controls
        if c.get("source") == "uiautomator" and int(c.get("cy") or 0) >= int(h * 0.90)
    ]
    if len(bottom_native) < 2:
        return False
    if not root_tab_labels:
        return len(bottom_native) >= 3
    matched = sum(1 for c in bottom_native if (c.get("label") or "").strip() in root_tab_labels)
    return matched >= 2


def select_subpage_targets(
    controls: list[dict[str, Any]],
    *,
    screen_w: int = 1080,
    screen_h: int = 2400,
    depth: int = 1,
    root_tab_labels: set[str] | None = None,
    max_targets: int = 6,
) -> list[dict[str, Any]]:
    """Domain-agnostic geometric target selector for non-root subpages.

    Purely structural (zero app/feature keyword requirements):
    - On screens WITHOUT the root bottom-tab shell, reclassifies bottom-bar controls
      (cy >= 86% height) as `subpage_bottom_action` instead of discarding them as root tabs.
    - Classifies top-right header controls (cy <= 14% height, cx >= 48% width, excluding
      top-left back buttons) as `subpage_top_action` (including icon-only clickable nodes).
    - Round-robins across structural zones (bottom action bar -> top-right actions ->
      explicit CTAs/actions -> top tabs -> cards) with horizontal slot deduplication so
      every distinct action slot on a detail page is systematically explored.
    """
    w = max(1, int(screen_w))
    h = max(1, int(screen_h))
    has_root_tabs = _has_root_tab_bar(controls, root_tab_labels, h)
    root_lbls = root_tab_labels or set()

    zone_order = (
        "subpage_bottom_action",
        "subpage_top_action",
        "cta",
        "top_tab",
        "action",
        "card",
    )
    buckets: dict[str, list[dict[str, Any]]] = {z: [] for z in zone_order}
    seen_slots: set[tuple[str, int, int]] = set()

    for raw in controls:
        lbl = str(raw.get("label") or "").strip()
        if not is_safe_control(lbl) or DISMISS_POPUP_RE.search(lbl):
            continue
        cx = int(raw.get("cx") or 0)
        cy = int(raw.get("cy") or 0)
        bw = int(raw.get("w") or 0)
        bh = int(raw.get("h") or 0)
        orig_bucket = str(raw.get("bucket") or "action")

        # Skip top-left back arrow / close X on subpages (cx < 20% width, cy < 13% height)
        if depth >= 1 and cy <= int(h * 0.13) and cx <= int(w * 0.20):
            continue

        # Never tap root navigation tabs while drilling a subpage
        if has_root_tabs and orig_bucket == "bottom_tab":
            continue
        if has_root_tabs and cy >= int(h * 0.90) and lbl in root_lbls:
            continue

        # Structural zone assignment by screen chrome geometry
        if depth >= 1 and (not has_root_tabs) and cy >= int(h * 0.86) and bh < int(h * 0.16):
            zone = "subpage_bottom_action"
        elif depth >= 1 and cy <= int(h * 0.14) and cx >= int(w * 0.48) and bw < int(w * 0.45):
            zone = "subpage_top_action"
        elif orig_bucket == "bottom_tab":
            # Fallback if depth == 0
            continue
        elif orig_bucket in buckets:
            zone = orig_bucket
        else:
            zone = "action"

        # Deduplicate by structural zone + coarse spatial slot
        x_slot = cx // max(1, int(w * 0.14))
        y_slot = 0 if zone in ("subpage_bottom_action", "subpage_top_action") else (cy // max(1, int(h * 0.10)))
        slot_key = (zone, x_slot, y_slot)
        if slot_key in seen_slots:
            continue
        seen_slots.add(slot_key)
        item = dict(raw)
        item["zone"] = zone
        buckets[zone].append(item)

    # Sort horizontally inside chrome bars (left -> right) and top-down inside content
    buckets["subpage_bottom_action"].sort(key=lambda c: c["cx"])
    buckets["subpage_top_action"].sort(key=lambda c: c["cx"])
    for z in ("cta", "top_tab", "action", "card"):
        buckets[z].sort(key=lambda c: (c["cy"], c["cx"]))

    # Allocate all distinct bottom-bar & top-right chrome slots first (round-robin), then mid-page zones
    selected: list[dict[str, Any]] = []
    # Phase 1: Interleave bottom action bar and top-right header icons so chrome is never starved
    chrome_zones = ["subpage_bottom_action", "subpage_top_action"]
    while len(selected) < max_targets and any(buckets[z] for z in chrome_zones):
        for z in chrome_zones:
            if buckets[z] and len(selected) < max_targets:
                selected.append(buckets[z].pop(0))
    # Phase 2: Round-robin remaining zones for mid-page controls / tabs / cards
    rest_zones = ["cta", "top_tab", "action", "card"]
    while len(selected) < max_targets and any(buckets[z] for z in rest_zones):
        for z in rest_zones:
            if buckets[z] and len(selected) < max_targets:
                selected.append(buckets[z].pop(0))
    return selected


class KakashiCrawlManager:
    def __init__(self, adb: HeadlessAdbBridge, cdp: RawCDPClient, out_root: Path) -> None:
        self.adb = adb
        self.cdp = cdp
        self.out_root = out_root
        self.out_root.mkdir(parents=True, exist_ok=True)
        self.pc_state: dict[str, Any] = {
            "running": False, "stop": False, "templates": 0, "edges": 0,
            "steps": 0, "converged": False, "log": [], "out_dir": str(out_root / "pc_graph"),
            "gallery": [],
        }
        self.mobile_state: dict[str, Any] = {
            "running": False, "stop": False, "templates": 0, "edges": 0,
            "steps": 0, "converged": False, "log": [], "out_dir": str(out_root / "mobile_graph"),
            "gallery": [], "tab_coverage": {},
        }
        self.ocr = MacVisionOCR()
        self._load_existing_graphs()

    def _load_existing_graphs(self) -> None:
        # Hydrate persisted PC graph + extra direct shots with clean deduplicated Chinese labels
        pc_dir = self.out_root / "pc_graph"
        pc_gfile = pc_dir / "graph.json"
        pc_gallery: list[dict[str, Any]] = []
        seen_labels: set[str] = set()
        seen_shots: set[str] = set()
        pc_clean_map = {
            "pc_5e0ad76b72.jpg": "首页·推荐",
            "pc_c344ec321e.jpg": "首页·直播",
            "pc_9e5310d8ac.jpg": "首页·热门",
            "pc_b4b4c50b21.jpg": "首页·追番",
            "pc_e210c54e5f.jpg": "首页·影视",
            "pc_3dbdfc5be3.jpg": "精选剧场",
            "pc_4ed1101b9e.jpg": "动态·综合",
            "pc_mine.jpg": "我的·历史记录",
            "pc_mine_我的收藏.jpg": "我的·我的收藏",
            "pc_mine_离线缓存.jpg": "我的·离线缓存",
            "pc_mine_稍后再看.jpg": "我的·稍后再看",
            "pc_space_profile.jpg": "个人空间",
            "pc_message.jpg": "消息中心",
            "pc_settings.jpg": "设置",
            "pc_search_results.jpg": "搜索结果",
            "pc_player_window.jpg": "独立播放窗",
        }
        if pc_gfile.exists():
            try:
                g = json.loads(pc_gfile.read_text(encoding="utf-8"))
                self.pc_state["edges"] = len(g.get("edges") or [])
                self.pc_state["steps"] = int(g.get("steps") or 40)
                self.pc_state["converged"] = bool(g.get("converged", True))
            except Exception:
                pass
        sdir = pc_dir / "screenshots"
        if sdir.exists():
            for fname, lbl in pc_clean_map.items():
                if (sdir / fname).exists() and lbl not in seen_labels:
                    rel = f"screenshots/{fname}"
                    seen_labels.add(lbl)
                    seen_shots.add(rel)
                    pc_gallery.append({"label": lbl, "screenshot": rel})
        if pc_gallery:
            self.pc_state["templates"] = len(pc_gallery)
            self.pc_state["gallery"] = pc_gallery
            self.pc_state["log"] = [f"[已加载] 已收敛归档 {len(pc_gallery)} 个去重 PC 客户端模板（推荐/直播/热门/追番/影视/精选/动态/我的/空间/消息/设置/搜索/独立播放窗）"]

        # Hydrate persisted Mobile graph + canonical Chinese tabs (clean & deduplicated)
        mob_dir = self.out_root / "mobile_graph"
        mob_gfile = mob_dir / "graph.json"
        mob_gallery: list[dict[str, Any]] = []
        seen_m: set[str] = set()
        seen_m_lbl: set[str] = set()
        canon_labels = {
            "mob_tab_home.png": "首页·推荐",
            "mob_tab_popular.png": "首页·热门",
            "mob_tab_dynamic.png": "动态·关注",
            "mob_tab_mall.png": "会员购",
            "mob_tab_mine.png": "我的",
            "mob_tab_mine_scrolled.png": "我的·更多服务",
            "mob_tab_settings.png": "设置",
        }
        cdir = mob_dir / "canonical"
        if cdir.exists():
            for fname, lbl in canon_labels.items():
                if (cdir / fname).exists():
                    rel = f"canonical/{fname}"
                    seen_m.add(rel)
                    seen_m_lbl.add(lbl)
                    mob_gallery.append({"label": lbl, "screenshot": rel})
        mob_noise = ("全屏模式", "拍摄权限", "放弃支付", "订单支付", "智能成片", "草稿箱", "收银台", "Cashier")
        total_bfs_nodes = 0
        if mob_gfile.exists():
            try:
                g = json.loads(mob_gfile.read_text(encoding="utf-8"))
                tpls = g.get("templates") or list((g.get("nodes") or {}).values())
                total_bfs_nodes = len(tpls)
                for t in tpls:
                    s = t.get("screenshot") or ""
                    raw_lbl = str(t.get("label") or t.get("id") or s)
                    if any(nk in raw_lbl for nk in mob_noise):
                        continue
                    clean_lbl = re.sub(r"[，,]\s*按钮", "", raw_lbl).replace("个人主页 / 搜索栏 / ", "首页·").strip()[:20]
                    if not clean_lbl or clean_lbl in seen_m_lbl:
                        continue
                    if s and s not in seen_m and (mob_dir / s).exists():
                        seen_m.add(s)
                        seen_m_lbl.add(clean_lbl)
                        mob_gallery.append({"label": clean_lbl, "screenshot": s})
                self.mobile_state["edges"] = len(g.get("edges") or [])
                self.mobile_state["steps"] = int(g.get("steps") or total_bfs_nodes)
                self.mobile_state["converged"] = bool(g.get("converged", False))
            except Exception:
                pass
        if mob_gallery:
            self.mobile_state["templates"] = len(mob_gallery)
            self.mobile_state["gallery"] = mob_gallery[:24]
            self.mobile_state["log"] = [f"[已加载] Android 简体中文采集完成：7 核心 Canonical PNG+XML + BFS {total_bfs_nodes} 节点（去重展示 {len(mob_gallery)} 个有效模板）"]

    def _log(self, st: dict[str, Any], msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        st["log"] = (st["log"] + [line])[-60:]
        print(f"[kakashi] {line}", flush=True)

    # ---- PC Electron Deep BFS until Convergence ----
    def start_pc_bfs(self, max_steps: int = 80, settle_s: float = 1.4) -> dict[str, Any]:
        if self.pc_state["running"]:
            return {"started": False, "reason": "already running"}
        self.pc_state.update({"running": True, "stop": False, "converged": False, "steps": 0, "log": [], "gallery": []})
        t = threading.Thread(target=self._run_pc_bfs, args=(max_steps, settle_s), daemon=True)
        t.start()
        return {"started": True}

    def stop_pc_bfs(self) -> dict[str, Any]:
        self.pc_state["stop"] = True
        return {"stopping": True}

    def _normalize_pc_route(self, url: str) -> str:
        # Collapse dynamic IDs (BV..., av..., mid, room id) into template families
        s = re.sub(r"BV[0-9A-Za-z]{8,14}", "BV{id}", url)
        s = re.sub(r"/\d{5,}", "/{num}", s)
        s = re.sub(r"([?&](?:aid|cid|bvid|mid|room_id|id)=)[^&]+", r"\1{id}", s)
        return s

    def _run_pc_bfs(self, max_steps: int, settle_s: float) -> None:
        st = self.pc_state
        gdir = self.out_root / "pc_graph"
        shots_dir = gdir / "screenshots"
        doms_dir = gdir / "dom_trees"
        shots_dir.mkdir(parents=True, exist_ok=True)
        doms_dir.mkdir(parents=True, exist_ok=True)

        templates: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        clicked_per_tpl: dict[str, set[str]] = {}
        card_clicks_per_tpl: dict[str, int] = {}
        route_family_hits: dict[str, int] = {}
        no_new_streak = 0

        try:
            self._log(st, "开始 PC 客户端（Electron CDP）模板级重遍历 BFS（后台 0 干扰）...")
            def eval_dom() -> dict[str, Any]:
                raw = self.cdp.eval_js(f"({PC_EXTRACT_DOM_JS})()")
                if isinstance(raw, str):
                    return json.loads(raw)
                return raw if isinstance(raw, dict) else {"url": "", "headings": [], "controls": [], "structSig": "", "vw": 1180, "vh": 730, "imgCount": 0, "imgs": []}

            root_obs = eval_dom()
            root_url = root_obs["url"]

            def register_obs(obs: dict[str, Any], via_action: str, from_tpl: str | None) -> tuple[str, bool]:
                norm_url = self._normalize_pc_route(obs.get("url", ""))
                # Structural hash = normalized route + headings + coarse DOM buckets
                h_src = norm_url + "||" + ",".join(obs.get("headings", [])[:5]) + "||" + obs.get("structSig", "")[:320]
                tid = "pc_" + hashlib.sha1(h_src.encode("utf-8")).hexdigest()[:10]
                is_new = tid not in templates
                if is_new:
                    shot_path = shots_dir / f"{tid}.jpg"
                    dom_path = doms_dir / f"{tid}.json"
                    shot_path.write_bytes(self.cdp.screenshot_jpeg(quality=84))
                    dom_path.write_text(json.dumps(obs, indent=2, ensure_ascii=False), encoding="utf-8")
                    label = " / ".join(obs.get("headings", [])[:2]) or norm_url.split("#")[-1] or "首页"
                    templates[tid] = {
                        "id": tid,
                        "label": label[:48],
                        "url": obs.get("url", ""),
                        "norm_url": norm_url,
                        "headings": obs.get("headings", []),
                        "screenshot": f"screenshots/{tid}.jpg",
                        "dom_tree": f"dom_trees/{tid}.json",
                        "control_count": len(obs.get("controls", [])),
                        "img_count": obs.get("imgCount", 0),
                    }
                    clicked_per_tpl[tid] = set()
                    st["templates"] = len(templates)
                    st["gallery"] = list(templates.values())[-40:]
                    self._log(st, f"发现新 PC 模板 #{len(templates)}: {tid} [{label[:36]}] ({norm_url.split('#')[-1][:40]})")
                if from_tpl and from_tpl != tid:
                    edges.append({"from": from_tpl, "to": tid, "action": via_action})
                    st["edges"] = len(edges)
                return tid, is_new

            cur_tid, _ = register_obs(root_obs, "init", None)
            queue: deque[tuple[str, str]] = deque([(cur_tid, root_url)])
            visited_queue_tids: set[str] = {cur_tid}

            while queue and st["steps"] < max_steps and not st["stop"]:
                target_tid, target_url = queue.popleft()
                # Navigate back to target_url if needed
                cur_url = self.cdp.eval_js("location.href") or ""
                if cur_url != target_url:
                    self.cdp.eval_js(f"location.href = {json.dumps(target_url)}")
                    time.sleep(settle_s)

                obs = eval_dom()
                # Prioritize nav/tabs/actions first, fold repeating cards to at most 2 probes per template
                controls = obs.get("controls", [])
                prio = {"nav": 0, "action": 1, "other": 2, "card": 3}
                controls.sort(key=lambda c: (prio.get(c["bucket"], 9), c["cy"], c["cx"]))

                expanded_here = 0
                for ctrl in controls:
                    if st["stop"] or st["steps"] >= max_steps:
                        break
                    txt = ctrl.get("text", "")
                    if SAFETY_BLOCK_RE.search(txt):
                        continue
                    coord_fallback = f"{ctrl['cx']},{ctrl['cy']}"
                    key = f"{ctrl['bucket']}:{txt or coord_fallback}"
                    if key in clicked_per_tpl.setdefault(target_tid, set()):
                        continue
                    if ctrl["bucket"] == "card":
                        if card_clicks_per_tpl.get(target_tid, 0) >= 2:
                            continue
                        card_clicks_per_tpl[target_tid] = card_clicks_per_tpl.get(target_tid, 0) + 1

                    clicked_per_tpl[target_tid].add(key)
                    st["steps"] += 1
                    expanded_here += 1

                    self.cdp.click_norm(ctrl["cx"] / max(1, obs["vw"]), ctrl["cy"] / max(1, obs["vh"]))
                    time.sleep(settle_s)

                    next_obs = eval_dom()
                    norm_next = self._normalize_pc_route(next_obs.get("url", ""))
                    next_tid, is_new = register_obs(next_obs, f"click:{txt or ctrl['cls'][:20]}", target_tid)

                    if is_new:
                        no_new_streak = 0
                        route_family_hits[norm_next] = route_family_hits.get(norm_next, 0) + 1
                        if next_tid not in visited_queue_tids and route_family_hits[norm_next] <= 3:
                            visited_queue_tids.add(next_tid)
                            queue.append((next_tid, next_obs["url"]))
                    else:
                        no_new_streak += 1

                    # Return to target_url if click navigated away
                    if next_obs.get("url") != target_url:
                        self.cdp.eval_js(f"location.href = {json.dumps(target_url)}")
                        time.sleep(max(0.9, settle_s * 0.7))

                    if expanded_here >= 14 or no_new_streak >= 16:
                        break

                if no_new_streak >= 16 and not queue:
                    st["converged"] = True
                    break

            if not st["stop"] and not queue:
                st["converged"] = True

            # Return cleanly to home recommends
            try:
                self.cdp.eval_js(f"location.href = {json.dumps(root_url)}")
            except Exception:
                pass

            graph = {
                "schema_version": "kakashi_pc_graph_v1",
                "platform": "pc_electron",
                "templates": list(templates.values()),
                "edges": edges,
                "steps": st["steps"],
                "converged": st["converged"],
            }
            (gdir / "graph.json").write_text(json.dumps(graph, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            export_lite_nav_graph(
                gdir,
                surface="mobile",
                target=package,
                nodes=templates,
                edges=[
                    {
                        "from": e.get("from", ""),
                        "to": e.get("to", ""),
                        "label": str(e.get("action") or "").split(":", 1)[-1],
                        "action_kind": str(e.get("action") or "tap").split(":", 1)[0],
                        "grid_tile": str(e.get("action") or "").startswith("grid:"),
                    }
                    for e in edges
                ],
            )
            self._log(st, f"PC BFS 结束：共收敛 {len(templates)} 个唯一模板、{len(edges)} 条转移边（steps={st['steps']}, converged={st['converged']}）")
        except Exception as exc:
            self._log(st, f"PC BFS 异常: {exc}")
        finally:
            st["running"] = False

    # ---- Mobile Android Deep Balanced Convergence BFS (v2: Per-Tab Balanced + Vision OCR WebView Fallback + Blackhole Guard) ----
    def start_mobile_bfs(
        self,
        package: str = "tv.danmaku.bili",
        max_steps: int = 0,
        per_tab_steps: int = 38,
        max_depth: int = 4,
        resume: bool = True,
    ) -> dict[str, Any]:
        if self.mobile_state["running"]:
            return {"started": False, "reason": "already running"}
        self.mobile_state.update({
            "running": True, "stop": False, "converged": False, "steps": 0,
            "log": [], "gallery": [], "tab_coverage": {},
        })
        t = threading.Thread(
            target=self._run_mobile_bfs,
            args=(package, max_steps, per_tab_steps, max_depth, resume),
            daemon=True,
        )
        t.start()
        return {"started": True}

    def stop_mobile_bfs(self) -> dict[str, Any]:
        self.mobile_state["stop"] = True
        return {"stopping": True}

    def _parse_android_clickable(self, xml_str: str, package: str = "tv.danmaku.bili") -> tuple[str, list[str], list[dict[str, Any]]]:
        if not xml_str.strip():
            return "empty", [], []
        try:
            root = ET.fromstring(xml_str)
        except Exception:
            return "bad_xml", [], []
        controls = []
        texts = []
        struct_parts = []
        seen = set()
        w_scr = max(1, int(self.adb.width or 1080))
        h_scr = max(1, int(self.adb.height or 2400))
        for node in root.iter("node"):
            pkg = node.attrib.get("package", "")
            if pkg and pkg not in (package, "android", "com.android.systemui"):
                continue
            txt = (node.attrib.get("text") or "").strip()
            desc = (node.attrib.get("content-desc") or "").strip()
            rid = (node.attrib.get("resource-id") or "").split("/")[-1]
            cls = (node.attrib.get("class") or "").split(".")[-1]
            b = node.attrib.get("bounds", "")
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            w, h = x2 - x1, y2 - y1
            if w < 24 or h < 24:
                continue
            label = txt or desc
            if label and len(label) <= 28:
                texts.append(label)
            # Stable structural signature: ignore vertical scroll jitter of feed items; anchor on (cls, rid) + top/bottom nav labels
            if rid or y1 < int(h_scr * 0.20) or y1 >= int(h_scr * 0.86):
                struct_parts.append(f"{cls}:{rid}:{label[:8] if (y1 < int(h_scr * 0.20) or y1 >= int(h_scr * 0.86)) else ''}")
            clickable = node.attrib.get("clickable") == "true"
            if clickable and w < int(w_scr * 0.92) and h < int(h_scr * 0.52):
                cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                if y1 >= int(h_scr * 0.905):
                    bucket = "bottom_tab"
                elif y2 <= int(h_scr * 0.19):
                    bucket = "top_tab"
                elif DETAIL_CTA_RE.search(label):
                    bucket = "cta"
                elif h >= int(h_scr * 0.12) and w >= int(w_scr * 0.34):
                    bucket = "card"
                else:
                    bucket = "action"
                sig = f"{bucket}:{label[:20]}:{cx // 45}:{cy // 45}"
                if sig not in seen:
                    seen.add(sig)
                    controls.append({
                        "label": label[:32], "rid": rid, "bucket": bucket,
                        "cx": cx, "cy": cy, "w": w, "h": h, "source": "uiautomator",
                    })
        # Deduplicate repeated list-item structure tokens so identical feeds don't hash differently
        sh = hashlib.sha1("|".join(dict.fromkeys(struct_parts[:140])).encode("utf-8")).hexdigest()[:10]
        return sh, list(dict.fromkeys(texts))[:14], controls

    def _run_mobile_bfs(
        self,
        package: str,
        max_steps: int = 0,
        per_tab_steps: int = 38,
        max_depth: int = 4,
        resume: bool = True,
    ) -> dict[str, Any]:
        """True per-root-tab balanced multi-depth BFS with checkpoint resume, Vision OCR WebView fallback,
        Hub-Grid 1-hop sweep, and blackhole circuit-breaker.

        `max_steps <= 0` runs until all discovered root tabs converge (bounded by a generous 240-step safety ceiling).
        """
        st = self.mobile_state
        gdir = self.out_root / "mobile_graph"
        shots_dir = gdir / "screenshots"
        xml_dir = gdir / "ui_trees"
        shots_dir.mkdir(parents=True, exist_ok=True)
        xml_dir.mkdir(parents=True, exist_ok=True)

        ckpt = load_or_init_checkpoint(gdir, surface="mobile", target=package, resume=resume)
        global_cap = max_steps if max_steps > 0 else 240
        max_templates_per_aux_act = 5
        templates: dict[str, dict[str, Any]] = dict(ckpt.get("nodes") or {})
        edges: list[dict[str, Any]] = list(ckpt.get("edges") or [])
        prior_clicked_sigs: set[str] = set(ckpt.get("clicked_sigs") or [])
        completed_tabs_set: set[str] = set(ckpt.get("completed_tabs") or [])
        activity_tpl_counts: dict[str, int] = {}
        for _t in templates.values():
            _act = str(_t.get("activity") or _t.get("activity_or_route") or "")
            if _act:
                activity_tpl_counts[_act] = activity_tpl_counts.get(_act, 0) + 1
        tab_coverage: dict[str, dict[str, Any]] = {}
        main_activity = ""
        if resume and templates:
            st["templates"] = len(templates)
            st["edges"] = len(edges)
            self._log(
                st,
                f"[Resume] 已自动载入断点：{len(templates)} 个历史页面、{len(edges)} 条边、跳过已完成 Tab {sorted(completed_tabs_set)}",
            )

        def budget_ok(tab_steps_used: int) -> bool:
            return (not st["stop"]) and st["steps"] < global_cap and tab_steps_used < per_tab_steps

        def ensure_in_app() -> None:
            cur_pkg = self.adb.get_status().get("foreground_package") or ""
            if cur_pkg and cur_pkg != package:
                self.adb.launch_package(package)
                time.sleep(2.0)

        def observe(via: str, from_tid: str | None, tab_name: str, depth: int) -> dict[str, Any]:
            xml_str = self.adb.dump_xml()
            status = self.adb.get_status()
            act = status.get("foreground_activity") or "unknown"
            source = "uiautomator"
            png_bytes: bytes | None = None

            sh, texts, controls = self._parse_android_clickable(xml_str, package) if xml_str.strip() else ("empty", [], [])

            # Universal WebView / Flutter / Animated-screen fallback: invoke Vision OCR whenever XML is empty or opaque (< 2 controls)!
            if (not xml_str.strip()) or len(controls) < 2 or (len(controls) < 3 and act != main_activity):
                try:
                    png_bytes = self.adb.screenshot_png()
                    ocr_items = self.ocr.recognize_png(png_bytes)
                    if ocr_items:
                        ocr_sh, ocr_texts, ocr_ctrls = parse_ocr_controls(ocr_items, self.adb.width, self.adb.height)
                        source = "vision_ocr"
                        sh = f"ocr_{ocr_sh}"
                        texts = list(dict.fromkeys(ocr_texts + texts))[:16]
                        # Merge unique OCR controls ahead of any sparse native controls (always preserving bottom_tab!)
                        controls = ocr_ctrls + controls
                except Exception:
                    pass

            blackhole = is_blackhole_screen(act, texts)
            tid_seed = f"{act}|{source}|{sh}" if sh not in ("empty", "bad_xml") else f"{act}|empty|{via[:24]}"
            tid = "mob_" + hashlib.sha1(tid_seed.encode("utf-8")).hexdigest()[:10]
            is_new = tid not in templates

            if is_new:
                if png_bytes is None:
                    png_bytes = self.adb.screenshot_png()
                (shots_dir / f"{tid}.png").write_bytes(png_bytes)
                if xml_str.strip():
                    (xml_dir / f"{tid}.xml").write_text(xml_str, encoding="utf-8")
                lbl_core = " / ".join(texts[:3]) or act.split(".")[-1]
                tag_prefix = "[黑洞熔断] " if blackhole else ("[WebView/OCR] " if source == "vision_ocr" else "")
                lbl = f"{tag_prefix}{lbl_core}"[:52]
                templates[tid] = {
                    "id": tid,
                    "label": lbl,
                    "activity": act,
                    "root_tab": tab_name,
                    "depth": depth,
                    "source": source,
                    "is_blackhole": blackhole,
                    "texts": texts,
                    "screenshot": f"screenshots/{tid}.png",
                    "xml": f"ui_trees/{tid}.xml" if xml_str.strip() else "",
                    "control_count": len(controls),
                }
                activity_tpl_counts[act] = activity_tpl_counts.get(act, 0) + 1
                st["templates"] = len(templates)
                st["gallery"] = list(templates.values())[-48:]
                self._log(
                    st,
                    f"[{tab_name}|d={depth}] 新模板 #{len(templates)}: {tid} {lbl[:38]} ({act.split('.')[-1]}, {source}, ctrls={len(controls)})",
                )
            if from_tid and from_tid != tid:
                edges.append({"from": from_tid, "to": tid, "action": via, "root_tab": tab_name, "depth": depth})
                st["edges"] = len(edges)

            # Blackhole circuit-breaker: archive once, never click children inside paywall/legal/permission traps!
            if blackhole:
                controls = []

            return {
                "tid": tid, "is_new": is_new, "activity": act, "source": source,
                "texts": texts, "controls": controls, "blackhole": blackhole,
            }

        def dismiss_transient_popup(obs: dict[str, Any], tab_name: str) -> dict[str, Any]:
            for c in obs["controls"]:
                if DISMISS_POPUP_RE.search(c["label"]):
                    self.adb.tap_norm(c["cx"] / self.adb.width, c["cy"] / self.adb.height)
                    time.sleep(1.1)
                    return observe(f"dismiss:{c['label']}", obs["tid"], tab_name, 0)
            return obs

        def return_to_tab_root(tab_ctrl: dict[str, Any], cur_obs: dict[str, Any], tab_name: str) -> dict[str, Any]:
            obs = cur_obs
            for _ in range(5):
                if obs["activity"] == main_activity and any(c["bucket"] == "bottom_tab" for c in obs["controls"]):
                    break
                self.adb.key("back")
                time.sleep(1.2)
                ensure_in_app()
                obs = observe("back", obs["tid"], tab_name, 0)
                obs = dismiss_transient_popup(obs, tab_name)
            # Re-tap current root tab icon to ensure we are cleanly on its root
            if tab_ctrl:
                self.adb.tap_norm(tab_ctrl["cx"] / self.adb.width, tab_ctrl["cy"] / self.adb.height)
                time.sleep(1.2)
                obs = observe(f"reanchor:{tab_name}", obs["tid"], tab_name, 0)
            return obs

        try:
            self._log(st, f"开始 Mobile v2 均衡深度收敛遍历（serial={self.adb.serial}, package={package}, per_tab={per_tab_steps}, max_depth={max_depth}）...")
            self.adb.launch_package(package)
            time.sleep(2.4)

            init_obs = observe("init", None, "root", 0)
            init_obs = dismiss_transient_popup(init_obs, "root")
            # Universal Phase 0 Root-Shell Unwind: if app resumed on a deep subpage (no native bottom tabs),
            # unwind via Back up to 6 times until the true root navigation shell (>= 2 native bottom tabs) appears.
            for _ in range(6):
                b_cnt = sum(
                    1 for c in init_obs["controls"]
                    if c["bucket"] == "bottom_tab" and c.get("source") == "uiautomator" and is_safe_control(c["label"])
                )
                if b_cnt >= 2:
                    break
                self.adb.key("back")
                time.sleep(1.3)
                ensure_in_app()
                init_obs = observe("unwind_to_root", init_obs["tid"], "root", 0)
                init_obs = dismiss_transient_popup(init_obs, "root")
            # If still stuck on a deep activity with no native bottom tabs, clean relaunch to root shell
            if sum(1 for c in init_obs["controls"] if c["bucket"] == "bottom_tab" and c.get("source") == "uiautomator") < 2:
                if hasattr(self.adb, "_run"):
                    self.adb._run(["shell", "am", "force-stop", package], timeout=5.0)
                    time.sleep(1.0)
                self.adb.launch_package(package)
                time.sleep(3.0)
                init_obs = observe("cold_root", init_obs["tid"], "root", 0)
                init_obs = dismiss_transient_popup(init_obs, "root")
            main_activity = init_obs["activity"]

            # Discover all Root Bottom Tabs: anchor on the lowest aligned horizontal nav bar row (within 50px of max cy)
            raw_bottom = [
                c for c in init_obs["controls"]
                if c["bucket"] == "bottom_tab" and c.get("source") == "uiautomator" and is_safe_control(c["label"])
            ]
            if raw_bottom:
                max_cy = max(c["cy"] for c in raw_bottom)
                raw_bottom = [c for c in raw_bottom if abs(c["cy"] - max_cy) <= 50]
            raw_bottom.sort(key=lambda c: c["cx"])
            root_tabs: list[dict[str, Any]] = []
            seen_tab_x: list[int] = []
            for b in raw_bottom:
                # Skip center camera/publish '+' button sitting dead-center between main tabs
                if abs(b["cx"] - self.adb.width // 2) < 95 and (not b["label"] or any(k in b["label"] for k in ("发布", "创作", "投稿", "拍摄", "+"))):
                    continue
                if any(abs(b["cx"] - sx) < 70 for sx in seen_tab_x):
                    continue
                seen_tab_x.append(b["cx"])
                root_tabs.append(b)
            if not root_tabs:
                root_tabs = [{"label": "首页", "cx": int(self.adb.width * 0.12), "cy": int(self.adb.height * 0.94), "bucket": "bottom_tab"}]
            root_tab_labels = {str(t.get("label") or "").strip() for t in root_tabs if str(t.get("label") or "").strip()}

            tab_names_preview = [t["label"] or f"tab@{t['cx']}" for t in root_tabs]
            self._log(st, f"发现 {len(root_tabs)} 个底栏主 Tab: {tab_names_preview}")

            # Phase 1: Explore EVERY Root Tab with dedicated balanced budget & deep WebView drill
            all_tabs_converged = True
            for tab_idx, tab_ctrl in enumerate(root_tabs):
                if st["stop"] or st["steps"] >= global_cap:
                    all_tabs_converged = False
                    break

                tab_name = tab_ctrl["label"] or f"tab_{tab_idx + 1}"
                if resume and tab_name in completed_tabs_set:
                    self._log(st, f"=== [{tab_idx + 1}/{len(root_tabs)}] 跳过已完成底栏 Tab「{tab_name}」(断点续采) ===")
                    tab_coverage[tab_name] = {"templates_added": 0, "webview_ocr_templates": 0, "steps": 0, "converged": True, "resumed_skip": True}
                    continue
                tab_steps = 0
                tab_start_tpls = len(templates)
                tab_ocr_tpls = 0
                tab_clicked: set[str] = set(prior_clicked_sigs)
                self._log(st, f"=== [{tab_idx + 1}/{len(root_tabs)}] 进入底栏 Tab「{tab_name}」深度遍历 ===")

                # Ensure we are cleanly back on the main root navigation shell before tapping this Root Tab
                pre_obs = observe(f"pre_tab:{tab_name}", None, tab_name, 0)
                pre_obs = return_to_tab_root(tab_ctrl, pre_obs, tab_name)
                st["steps"] += 1
                tab_steps += 1
                root_obs = dismiss_transient_popup(pre_obs, tab_name)

                # Recursive bounded deep drill for subpages (works identically for native XML AND OCR WebViews!)
                def drill_subpage(parent_obs: dict[str, Any], depth: int) -> None:
                    nonlocal tab_steps, tab_ocr_tpls
                    if depth >= max_depth or not budget_ok(tab_steps):
                        return
                    if parent_obs["blackhole"]:
                        return
                    act = parent_obs["activity"]
                    # Prevent cross-tab drift: if a subpage click bounced back to the root bottom-tab shell, stop drilling here!
                    if depth >= 2 and act == main_activity and _has_root_tab_bar(parent_obs["controls"], root_tab_labels, self.adb.height):
                        return
                    if act != main_activity and activity_tpl_counts.get(act, 0) > max_templates_per_aux_act:
                        return

                    # On depth-1 detail pages (native OR WebView/OCR), scroll once to capture mid-page sections,
                    # keeping fixed top/bottom chrome from parent_obs + fresh mid-page controls from mid_obs.
                    if depth == 1 and budget_ok(tab_steps):
                        self.adb.swipe_norm(0.5, 0.72, 0.5, 0.28, duration_ms=420)
                        time.sleep(1.3)
                        st["steps"] += 1
                        tab_steps += 1
                        mid_obs = observe(f"scroll:{tab_name}:d1", parent_obs["tid"], tab_name, depth)
                        if mid_obs["source"] == "vision_ocr" and mid_obs["is_new"]:
                            tab_ocr_tpls += 1
                        fixed_chrome = [
                            c for c in parent_obs["controls"]
                            if int(c.get("cy") or 0) >= int(self.adb.height * 0.86)
                            or int(c.get("cy") or 0) <= int(self.adb.height * 0.14)
                        ]
                        raw_pool = list(mid_obs["controls"]) + fixed_chrome
                    else:
                        raw_pool = list(parent_obs["controls"])

                    # Domain-agnostic structural zone selection (covers bottom action bar + top-right icons + mid-page controls)
                    max_here = 6 if depth == 1 else 3
                    sub_candidates = select_subpage_targets(
                        raw_pool,
                        screen_w=self.adb.width,
                        screen_h=self.adb.height,
                        depth=depth,
                        root_tab_labels=root_tab_labels,
                        max_targets=max_here,
                    )

                    tried_here = 0
                    seen_sub_sig: set[str] = set()
                    for sc in sub_candidates:
                        if tried_here >= max_here or not budget_ok(tab_steps):
                            break
                        zone = sc.get("zone") or sc.get("bucket") or "action"
                        sig = f"{parent_obs['tid']}:{zone}:{sc['label'] or sc['rid']}:{sc['cx']//70}"
                        if sig in tab_clicked or sig in seen_sub_sig:
                            continue
                        seen_sub_sig.add(sig)
                        tab_clicked.add(sig)
                        tried_here += 1

                        self.adb.tap_norm(sc["cx"] / self.adb.width, sc["cy"] / self.adb.height)
                        time.sleep(1.9)
                        st["steps"] += 1
                        tab_steps += 1
                        ensure_in_app()
                        child_obs = observe(f"tap:{sc['label'] or sc['rid'] or zone}", parent_obs["tid"], tab_name, depth + 1)
                        if child_obs["source"] == "vision_ocr" and child_obs["is_new"]:
                            tab_ocr_tpls += 1

                        if child_obs["tid"] != parent_obs["tid"]:
                            if not child_obs["blackhole"]:
                                drill_subpage(child_obs, depth + 1)
                            # Step back to parent screen
                            self.adb.key("back")
                            time.sleep(1.3)
                            ensure_in_app()

                # Build Tab Root Frontier: top_tabs + key actions + representative cards (including scrolled cards!)
                root_ctrls = [
                    c for c in root_obs["controls"]
                    if c["bucket"] != "bottom_tab" and is_safe_control(c["label"])
                ]
                top_tabs = [c for c in root_ctrls if c["bucket"] == "top_tab"][:4]
                actions = [c for c in root_ctrls if c["bucket"] == "action"][:4]
                cards = [c for c in root_ctrls if c["bucket"] == "card"][:2]

                # 1) Explore Top Tabs on this Root Tab
                cur_obs = root_obs
                for tc in top_tabs:
                    if not budget_ok(tab_steps):
                        break
                    sig = f"root:{tab_name}:top:{tc['label'] or tc['cx']}"
                    if sig in tab_clicked:
                        continue
                    tab_clicked.add(sig)
                    self.adb.tap_norm(tc["cx"] / self.adb.width, tc["cy"] / self.adb.height)
                    time.sleep(1.5)
                    st["steps"] += 1
                    tab_steps += 1
                    cur_obs = observe(f"top_tab:{tc['label'] or tc['rid']}", root_obs["tid"], tab_name, 1)
                    if cur_obs["activity"] != main_activity:
                        drill_subpage(cur_obs, 1)
                        cur_obs = return_to_tab_root(tab_ctrl, cur_obs, tab_name)

                # Re-anchor to tab root before exploring actions & cards
                cur_obs = return_to_tab_root(tab_ctrl, cur_obs, tab_name)

                # 2) Explore Key Actions + Full Hub-Grid 1-Hop Tile Sweep (never truncate '我的服务' 12-tile grids!)
                hub_tiles = detect_hub_grid_tiles(
                    cur_obs["controls"], screen_w=self.adb.width, screen_h=self.adb.height
                )
                hub_action_pool = hub_tiles if hub_tiles else actions
                if hub_tiles:
                    self._log(
                        st,
                        f"  [Hub-Grid 1-hop] 检测到 {len(hub_tiles)} 个宫格入口，逐一截屏落点页（零遗漏）",
                    )
                for ac in hub_action_pool:
                    if not budget_ok(tab_steps):
                        break
                    sig = f"root:{tab_name}:act:{ac['label'] or ac['rid'] or ac['cx']}"
                    if sig in tab_clicked:
                        continue
                    tab_clicked.add(sig)
                    self.adb.tap_norm(ac["cx"] / self.adb.width, ac["cy"] / self.adb.height)
                    time.sleep(1.7)
                    st["steps"] += 1
                    tab_steps += 1
                    ensure_in_app()
                    sub_obs = observe(f"action:{ac['label'] or ac['rid']}", cur_obs["tid"], tab_name, 1)
                    if sub_obs["source"] == "vision_ocr" and sub_obs["is_new"]:
                        tab_ocr_tpls += 1
                    # For Hub-Grid tiles, 1-hop capture is sufficient to anchor true landing screen & prevent misroutes
                    if sub_obs["tid"] != cur_obs["tid"] and not hub_tiles:
                        drill_subpage(sub_obs, 1)
                    cur_obs = return_to_tab_root(tab_ctrl, sub_obs, tab_name)

                # 3) Scroll once on this Root Tab so cards/grids below the fold (e.g. 会员购 / 更多服务) are captured too!
                scrolled_cards: list[dict[str, Any]] = []
                if budget_ok(tab_steps):
                    self.adb.swipe_norm(0.5, 0.72, 0.5, 0.30, duration_ms=420)
                    time.sleep(1.4)
                    st["steps"] += 1
                    tab_steps += 1
                    scr_obs = observe(f"scroll:{tab_name}", cur_obs["tid"], tab_name, 0)
                    # If scrolling revealed additional Hub-Grid tiles (e.g. '我的服务' below the fold), sweep them 1-hop too!
                    extra_hub_tiles = [
                        t
                        for t in detect_hub_grid_tiles(
                            scr_obs["controls"], screen_w=self.adb.width, screen_h=self.adb.height
                        )
                        if f"root:{tab_name}:act:{t['label'] or t['rid'] or t['cx']}" not in tab_clicked
                    ]
                    if extra_hub_tiles:
                        self._log(
                            st,
                            f"  [Hub-Grid 1-hop 滚屏] 追加扫图 {len(extra_hub_tiles)} 个折叠宫格入口",
                        )
                        for tile in extra_hub_tiles:
                            if not budget_ok(tab_steps):
                                break
                            sig = f"root:{tab_name}:act:{tile['label'] or tile['rid'] or tile['cx']}"
                            tab_clicked.add(sig)
                            self.adb.tap_norm(tile["cx"] / self.adb.width, tile["cy"] / self.adb.height)
                            time.sleep(1.7)
                            st["steps"] += 1
                            tab_steps += 1
                            ensure_in_app()
                            sub_obs = observe(f"grid:{tile['label'] or tile['rid']}", scr_obs["tid"], tab_name, 1)
                            if sub_obs["tid"] != scr_obs["tid"]:
                                self.adb.key("back")
                                time.sleep(1.2)
                                ensure_in_app()
                    scrolled_cards = [
                        c for c in scr_obs["controls"]
                        if c["bucket"] == "card" and is_safe_control(c["label"])
                    ][:3]
                    if not scrolled_cards and scr_obs["controls"]:
                        # Fallback for grids whose cards have smaller bounds (e.g. 2-column Mall tiles)
                        scrolled_cards = [
                            c for c in scr_obs["controls"]
                            if c["bucket"] in ("card", "action")
                            and c["cy"] > int(self.adb.height * 0.25)
                            and c["cy"] < int(self.adb.height * 0.84)
                            and c["w"] >= int(self.adb.width * 0.22)
                            and is_safe_control(c["label"])
                        ][:2]
                    cur_obs = scr_obs

                # 4) Tap Representative Feed/Product Cards -> Deep Drill (Depth 1 -> Depth 2 -> Depth 3, incl. WebView OCR!)
                target_cards = scrolled_cards or cards
                for card_i, cc in enumerate(target_cards[:2]):
                    if not budget_ok(tab_steps):
                        break
                    self.adb.tap_norm(cc["cx"] / self.adb.width, cc["cy"] / self.adb.height)
                    time.sleep(2.3)
                    st["steps"] += 1
                    tab_steps += 1
                    ensure_in_app()
                    detail_obs = observe(f"card:{cc['label'] or f'#{card_i+1}'}", cur_obs["tid"], tab_name, 1)
                    if detail_obs["source"] == "vision_ocr" and detail_obs["is_new"]:
                        tab_ocr_tpls += 1
                    if detail_obs["tid"] != cur_obs["tid"]:
                        drill_subpage(detail_obs, 1)
                    cur_obs = return_to_tab_root(tab_ctrl, detail_obs, tab_name)
                    # Re-scroll once before tapping second card
                    if card_i == 0 and len(target_cards) > 1 and budget_ok(tab_steps):
                        self.adb.swipe_norm(0.5, 0.72, 0.5, 0.30, duration_ms=400)
                        time.sleep(1.1)

                tab_done = (not st["stop"]) and st["steps"] < global_cap
                if not tab_done:
                    all_tabs_converged = False
                else:
                    completed_tabs_set.add(tab_name)
                prior_clicked_sigs.update(tab_clicked)
                ckpt["nodes"] = templates
                ckpt["edges"] = edges
                ckpt["completed_tabs"] = sorted(completed_tabs_set)
                ckpt["clicked_sigs"] = sorted(prior_clicked_sigs)
                save_checkpoint_and_graph(gdir, ckpt)
                tab_coverage[tab_name] = {
                    "templates_added": len(templates) - tab_start_tpls,
                    "webview_ocr_templates": tab_ocr_tpls,
                    "steps": tab_steps,
                    "converged": tab_done,
                }
                st["tab_coverage"] = dict(tab_coverage)
                self._log(
                    st,
                    f"✓ 底栏「{tab_name}」完成：+{len(templates) - tab_start_tpls} 个模板（含 WebView/OCR {tab_ocr_tpls} 个），消耗 {tab_steps} 步",
                )

            if not st["stop"] and all_tabs_converged and len(tab_coverage) == len(root_tabs):
                st["converged"] = True

            graph = {
                "schema_version": "kakashi_mobile_graph_v2",
                "platform": "android_adb",
                "package": package,
                "templates": list(templates.values()),
                "edges": edges,
                "steps": st["steps"],
                "converged": st["converged"],
                "tab_coverage": tab_coverage,
            }
            (gdir / "graph.json").write_text(json.dumps(graph, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            export_lite_nav_graph(
                gdir,
                surface="mobile",
                target=package,
                nodes=templates,
                edges=[
                    {
                        "from": e.get("from", ""),
                        "to": e.get("to", ""),
                        "label": str(e.get("action") or "").split(":", 1)[-1],
                        "action_kind": str(e.get("action") or "tap").split(":", 1)[0],
                        "grid_tile": str(e.get("action") or "").startswith("grid:"),
                    }
                    for e in edges
                ],
            )
            self._log(
                st,
                f"Mobile v2 BFS 结束：共收敛 {len(templates)} 个唯一模板、{len(edges)} 条转移边（steps={st['steps']}, converged={st['converged']}）",
            )
            return graph
        except Exception as exc:
            self._log(st, f"Mobile BFS 异常: {exc}")
            return {"error": str(exc), "converged": False}
        finally:
            st["running"] = False


# ---------------------------------------------------------------------------
# 4. Single-Page Interactive Web Console (DSW Inspector Style — Zero Local Interference)
# ---------------------------------------------------------------------------

INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Kakashi 双端无干扰采集控制台 — Mobile (无窗 ADB) × PC (后台 Electron CDP)</title>
<style>
  :root { --bg:#0d1117; --card:#161b22; --card2:#1e2530; --bd:#2b3340; --tx:#e6edf3; --muted:#8b949e; --blue:#3b82f6; --pink:#fb7299; --green:#22c55e; --amber:#f59e0b; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--tx); font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif; height:100vh; display:flex; flex-direction:column; overflow:hidden; }
  header { height:54px; background:var(--card); border-bottom:1px solid var(--bd); padding:0 16px; display:flex; align-items:center; gap:12px; flex-shrink:0; }
  .brand { font-weight:700; font-size:15px; display:flex; align-items:center; gap:8px; }
  .pill { font-size:11.5px; padding:2px 9px; border-radius:99px; background:rgba(34,197,94,.14); color:#4ade80; border:1px solid rgba(34,197,94,.3); }
  .pill.warn { background:rgba(245,158,11,.14); color:#fbbf24; border-color:rgba(245,158,11,.35); }
  .btn { height:30px; padding:0 11px; border-radius:7px; border:1px solid var(--bd); background:var(--card2); color:var(--tx); font-size:12px; cursor:pointer; display:inline-flex; align-items:center; gap:5px; text-decoration:none; }
  .btn:hover { border-color:var(--blue); }
  .btn.primary { background:var(--blue); border-color:var(--blue); color:#fff; font-weight:600; }
  .btn.pink { background:var(--pink); border-color:var(--pink); color:#fff; font-weight:600; }
  .btn.danger { background:#dc2626; border-color:#dc2626; color:#fff; }
  main { flex:1; min-height:0; display:grid; grid-template-columns: 370px minmax(0,1fr); gap:12px; padding:12px; }
  .pane { background:var(--card); border:1px solid var(--bd); border-radius:12px; display:flex; flex-direction:column; min-height:0; overflow:hidden; }
  .pane-hd { padding:10px 12px; border-bottom:1px solid var(--bd); display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }
  .pane-hd h2 { margin:0; font-size:13.5px; display:flex; align-items:center; gap:7px; }
  .meta { font-size:11.5px; color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:340px; }
  .screen-wrap { flex:1; min-height:0; display:flex; align-items:center; justify-content:center; background:#090c10; position:relative; overflow:hidden; padding:8px; }
  .screen-wrap img { max-width:100%; max-height:100%; object-fit:contain; border-radius:8px; cursor:crosshair; box-shadow:0 6px 24px rgba(0,0,0,.55); user-select:none; -webkit-user-drag:none; }
  .controls { padding:8px 10px; border-top:1px solid var(--bd); display:flex; align-items:center; gap:6px; flex-wrap:wrap; background:var(--card); }
  .inp { height:28px; padding:0 9px; border-radius:6px; border:1px solid var(--bd); background:#0d1117; color:var(--tx); font-size:12px; flex:1; min-width:90px; }
  .logbox { height:92px; overflow-y:auto; padding:8px 10px; background:#090c10; border-top:1px solid var(--bd); font-family:ui-monospace,Menlo,monospace; font-size:11px; color:#93c5fd; line-height:1.5; white-space:pre-wrap; }
  .gallery-strip { height:76px; overflow-x:auto; display:flex; gap:6px; padding:6px 10px; background:#11161f; border-top:1px solid var(--bd); align-items:center; }
  .g-item { flex-shrink:0; display:flex; flex-direction:column; align-items:center; gap:2px; font-size:10px; color:var(--muted); max-width:86px; cursor:pointer; }
  .g-item img { height:46px; border-radius:4px; border:1px solid var(--bd); transition:border-color .15s; }
  .g-item:hover img { border-color:var(--pink); }
  .g-item span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:84px; }
  .lb { position:fixed; inset:0; background:rgba(0,0,0,.78); display:none; align-items:center; justify-content:center; flex-direction:column; gap:10px; z-index:99; padding:24px; }
  .lb.open { display:flex; }
  .lb img { max-width:92vw; max-height:84vh; border-radius:10px; box-shadow:0 12px 40px rgba(0,0,0,.6); }
</style>
</head>
<body>
<header>
  <div class="brand">🥷 Kakashi 双端后台虚拟机控制台</div>
  <span class="pill" id="mob-pill">Mobile 检测中...</span>
  <span class="pill" id="pc-pill">PC CDP 检测中...</span>
  <div style="margin-left:auto;display:flex;gap:8px;align-items:center">
    <a class="btn pink" href="http://127.0.0.1:5198/desktop" target="_blank">PC 桌面端 :5198/desktop</a>
    <a class="btn pink" href="http://127.0.0.1:5198/m" target="_blank">手机端 :5198/m</a>
    <a class="btn" href="http://127.0.0.1:5198/triple" target="_blank">三端同库 :5198/triple</a>
    <a class="btn" href="http://127.0.0.1:5202/" target="_blank">Web 对比台 :5202</a>
  </div>
</header>

<main>
  <!-- Left: Headless Android Emulator -->
  <section class="pane">
    <div class="pane-hd">
      <div>
        <h2>📱 Mobile 无窗模拟器 <span id="mob-stat" style="color:var(--green);font-size:11.5px"></span></h2>
        <div class="meta" id="mob-meta">dsw_arm64 (-no-window)</div>
      </div>
      <div style="display:flex;gap:6px">
        <button class="btn pink" id="btn-mob-bfs" onclick="startMobileBfs()">▶ 重遍历 BFS</button>
        <button class="btn danger" id="btn-mob-stop" style="display:none" onclick="stopMobileBfs()">■ 停止</button>
      </div>
    </div>
    <div class="screen-wrap">
      <img id="mob-img" src="/api/mobile/screen.jpg" alt="Android Screen">
    </div>
    <div class="controls">
      <button class="btn" onclick="mobKey('back')">◀ 返回</button>
      <button class="btn" onclick="mobKey('home')">● 主页</button>
      <button class="btn" onclick="mobSwipe(0.5,0.75,0.5,0.28)">↑ 上滑</button>
      <button class="btn" onclick="mobSwipe(0.5,0.30,0.5,0.78)">↓ 下滑</button>
      <button class="btn" onclick="mobLaunch('tv.danmaku.bili')">启动 B站</button>
      <input class="inp" id="mob-txt" placeholder="输入文字回车发送" onkeydown="if(event.key==='Enter')mobInput()">
    </div>
    <div class="gallery-strip" id="mob-gallery"><span style="font-size:11px;color:var(--muted)">点击屏幕可直接交互/登录；点「▶ 重遍历 BFS」后台自动收敛采图</span></div>
    <div class="logbox" id="mob-log">Mobile 就绪（纯后台 -no-window，0 桌面弹窗）。</div>
  </section>

  <!-- Right: Background PC Electron Client via CDP -->
  <section class="pane">
    <div class="pane-hd">
      <div>
        <h2>💻 PC 桌面客户端（后台 Electron CDP） <span id="pc-stat" style="color:var(--green);font-size:11.5px"></span></h2>
        <div class="meta" id="pc-meta" style="max-width:560px">127.0.0.1:9333</div>
      </div>
      <div style="display:flex;gap:6px">
        <button class="btn primary" id="btn-pc-bfs" onclick="startPcBfs()">▶ PC 重遍历 BFS</button>
        <button class="btn danger" id="btn-pc-stop" style="display:none" onclick="stopPcBfs()">■ 停止</button>
      </div>
    </div>
    <div class="screen-wrap">
      <img id="pc-img" src="/api/pc/screen.jpg" alt="PC Client Screen">
    </div>
    <div class="controls">
      <button class="btn" onclick="pcKey('Back')">◀ 后退</button>
      <button class="btn" onclick="pcKey('Reload')">↻ 刷新</button>
      <button class="btn" onclick="pcWheel(420)">↓ 下滚</button>
      <button class="btn" onclick="pcWheel(-420)">↑ 上滚</button>
      <input class="inp" id="pc-txt" placeholder="向 PC 客户端聚焦输入框输入文字，回车发送" onkeydown="if(event.key==='Enter')pcInput()">
      <button class="btn" onclick="pcKey('Enter')">↵ 回车</button>
    </div>
    <div class="gallery-strip" id="pc-gallery"><span style="font-size:11px;color:var(--muted)">直接点画面即可在网页里操作/扫码登录 PC 客户端，0 抢本机鼠标焦点</span></div>
    <div class="logbox" id="pc-log">PC 客户端就绪（后台 Electron CDP，0 抢本机焦点）。</div>
  </section>
</main>

<script>
const mobImg = document.getElementById('mob-img');
const pcImg = document.getElementById('pc-img');

function refreshOne(imgEl, baseUrl, delayMs) {
  const loader = new Image();
  loader.onload = () => {
    imgEl.src = loader.src;
    setTimeout(() => refreshOne(imgEl, baseUrl, delayMs), delayMs);
  };
  loader.onerror = () => {
    setTimeout(() => refreshOne(imgEl, baseUrl, delayMs + 800), delayMs + 800);
  };
  loader.src = baseUrl + '?t=' + Date.now();
}
function refreshScreens() {
  const t = Date.now();
  const m = new Image(); m.onload = () => { mobImg.src = m.src; }; m.src = '/api/mobile/screen.jpg?t=' + t;
  const p = new Image(); p.onload = () => { pcImg.src = p.src; }; p.src = '/api/pc/screen.jpg?t=' + t;
}

let mobDragStart = null;
mobImg.addEventListener('mousedown', e => {
  const r = mobImg.getBoundingClientRect();
  mobDragStart = { nx: (e.clientX - r.left)/r.width, ny: (e.clientY - r.top)/r.height, t: Date.now() };
});
mobImg.addEventListener('mouseup', async e => {
  if (!mobDragStart) return;
  const r = mobImg.getBoundingClientRect();
  const nx = (e.clientX - r.left)/r.width, ny = (e.clientY - r.top)/r.height;
  const dist = Math.hypot(nx - mobDragStart.nx, ny - mobDragStart.ny);
  if (dist > 0.06) {
    await mobSwipe(mobDragStart.nx, mobDragStart.ny, nx, ny);
  } else {
    await fetch('/api/mobile/tap', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({nx, ny}) });
  }
  mobDragStart = null;
  setTimeout(refreshScreens, 450);
});

pcImg.addEventListener('click', async e => {
  const r = pcImg.getBoundingClientRect();
  const nx = (e.clientX - r.left)/r.width, ny = (e.clientY - r.top)/r.height;
  await fetch('/api/pc/click', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({nx, ny}) });
  setTimeout(refreshScreens, 350);
});
pcImg.addEventListener('wheel', async e => {
  e.preventDefault();
  const r = pcImg.getBoundingClientRect();
  const nx = (e.clientX - r.left)/r.width, ny = (e.clientY - r.top)/r.height;
  await fetch('/api/pc/wheel', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({nx, ny, delta_y: e.deltaY}) });
  setTimeout(refreshScreens, 250);
}, { passive: false });

async function mobKey(k) { await fetch('/api/mobile/key', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({key:k})}); setTimeout(refreshScreens, 400); }
async function mobSwipe(x1,y1,x2,y2) { await fetch('/api/mobile/swipe', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({nx1:x1,ny1:y1,nx2:x2,ny2:y2})}); setTimeout(refreshScreens, 450); }
async function mobLaunch(pkg) { await fetch('/api/mobile/launch', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({package:pkg})}); setTimeout(refreshScreens, 1200); }
async function mobInput() { const el=document.getElementById('mob-txt'); if(!el.value)return; await fetch('/api/mobile/input', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({text:el.value})}); el.value=''; setTimeout(refreshScreens, 400); }

async function pcKey(k) { await fetch('/api/pc/key', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({key:k})}); setTimeout(refreshScreens, 350); }
async function pcWheel(dy) { await fetch('/api/pc/wheel', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({nx:0.5,ny:0.5,delta_y:dy})}); setTimeout(refreshScreens, 300); }
async function pcInput() { const el=document.getElementById('pc-txt'); if(!el.value)return; await fetch('/api/pc/input', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({text:el.value})}); el.value=''; setTimeout(refreshScreens, 350); }

async function startMobileBfs() { await fetch('/api/crawl/mobile/start', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({package:'tv.danmaku.bili', max_steps:0, per_tab_steps:38, max_depth:4})}); pollStatus(); }
async function stopMobileBfs() { await fetch('/api/crawl/mobile/stop', {method:'POST'}); pollStatus(); }
async function startPcBfs() { await fetch('/api/crawl/pc/start', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({max_steps:80})}); pollStatus(); }
async function stopPcBfs() { await fetch('/api/crawl/pc/stop', {method:'POST'}); pollStatus(); }

async function pollStatus() {
  try {
    const r = await fetch('/api/status');
    const d = await r.json();
    const mp = document.getElementById('mob-pill');
    mp.textContent = d.mobile.connected ? `Mobile 在线 (${d.mobile.serial})` : 'Mobile 离线';
    mp.className = 'pill' + (d.mobile.connected ? '' : ' warn');
    document.getElementById('mob-meta').textContent = `${d.mobile.foreground_package || ''} ${d.mobile.foreground_activity || ''}`;

    const pp = document.getElementById('pc-pill');
    pp.textContent = d.pc.connected ? `PC CDP 在线 (${d.pc.width}×${d.pc.height})` : 'PC CDP 离线';
    pp.className = 'pill' + (d.pc.connected ? '' : ' warn');
    document.getElementById('pc-meta').textContent = d.pc.url || d.pc.error || '';

    const mc = d.crawl.mobile;
    document.getElementById('btn-mob-bfs').style.display = mc.running ? 'none' : '';
    document.getElementById('btn-mob-stop').style.display = mc.running ? '' : 'none';
    document.getElementById('mob-stat').textContent = mc.templates ? `模板 ${mc.templates} · 边 ${mc.edges} · 步 ${mc.steps}${mc.converged?' ✓已收敛':''}` : '';
    if (mc.log && mc.log.length) {
      const box = document.getElementById('mob-log');
      box.textContent = mc.log.join('\n');
      box.scrollTop = box.scrollHeight;
    }
    if (mc.gallery && mc.gallery.length) {
      document.getElementById('mob-gallery').innerHTML = mc.gallery.map(g =>
        `<div class="g-item" title="${g.label}" onclick="openLb('/api/artifact/mobile_graph/${g.screenshot}', '${(g.label||'').replace(/'/g,'')}')"><img src="/api/artifact/mobile_graph/${g.screenshot}"><span>${g.label}</span></div>`
      ).join('');
    }

    const pc = d.crawl.pc;
    document.getElementById('btn-pc-bfs').style.display = pc.running ? 'none' : '';
    document.getElementById('btn-pc-stop').style.display = pc.running ? '' : 'none';
    document.getElementById('pc-stat').textContent = pc.templates ? `模板 ${pc.templates} · 边 ${pc.edges} · 步 ${pc.steps}${pc.converged?' ✓已收敛':''}` : '';
    if (pc.log && pc.log.length) {
      const box = document.getElementById('pc-log');
      box.textContent = pc.log.join('\n');
      box.scrollTop = box.scrollHeight;
    }
    if (pc.gallery && pc.gallery.length) {
      document.getElementById('pc-gallery').innerHTML = pc.gallery.map(g =>
        `<div class="g-item" title="${g.label}" onclick="openLb('/api/artifact/pc_graph/${g.screenshot}', '${(g.label||'').replace(/'/g,'')}')"><img src="/api/artifact/pc_graph/${g.screenshot}"><span>${g.label}</span></div>`
      ).join('');
    }
  } catch (e) {}
}

function openLb(src, title) {
  let el = document.getElementById('lb');
  if (!el) {
    el = document.createElement('div');
    el.id = 'lb'; el.className = 'lb';
    el.innerHTML = '<div id="lb-t" style="font-size:13px;color:#e6edf3"></div><img id="lb-img" src=""><div style="font-size:11px;color:#8b949e">点击任意处关闭</div>';
    el.onclick = () => el.classList.remove('open');
    document.body.appendChild(el);
  }
  document.getElementById('lb-t').textContent = title;
  document.getElementById('lb-img').src = src;
  el.classList.add('open');
}

refreshOne(mobImg, '/api/mobile/screen.jpg', 1200);
refreshOne(pcImg, '/api/pc/screen.jpg', 900);
setInterval(pollStatus, 2000);
pollStatus();
</script>
</body>
</html>"""


def create_app(adb: HeadlessAdbBridge, cdp: RawCDPClient, out_root: Path) -> Flask:
    app = Flask(__name__)
    crawler = KakashiCrawlManager(adb, cdp, out_root)

    @app.get("/")
    def index():
        return Response(INDEX_HTML, mimetype="text/html; charset=utf-8")

    @app.get("/api/status")
    def api_status():
        return jsonify({
            "mobile": adb.get_status(),
            "pc": cdp.get_status(),
            "crawl": {"mobile": crawler.mobile_state, "pc": crawler.pc_state},
        })

    @app.get("/api/mobile/screen.jpg")
    def api_mobile_screen():
        try:
            data = adb.screenshot_jpeg(force=False)
            return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 503

    @app.post("/api/mobile/tap")
    def api_mobile_tap():
        b = request.get_json(silent=True) or {}
        return jsonify(adb.tap_norm(float(b.get("nx", 0.5)), float(b.get("ny", 0.5))))

    @app.post("/api/mobile/swipe")
    def api_mobile_swipe():
        b = request.get_json(silent=True) or {}
        return jsonify(adb.swipe_norm(float(b["nx1"]), float(b["ny1"]), float(b["nx2"]), float(b["ny2"])))

    @app.post("/api/mobile/key")
    def api_mobile_key():
        b = request.get_json(silent=True) or {}
        return jsonify(adb.key(str(b.get("key", "back"))))

    @app.post("/api/mobile/input")
    def api_mobile_input():
        b = request.get_json(silent=True) or {}
        return jsonify(adb.input_text(str(b.get("text", ""))))

    @app.post("/api/mobile/launch")
    def api_mobile_launch():
        b = request.get_json(silent=True) or {}
        return jsonify(adb.launch_package(str(b.get("package", "tv.danmaku.bili"))))

    @app.get("/api/pc/screen.jpg")
    def api_pc_screen():
        try:
            data = cdp.screenshot_jpeg(quality=78)
            return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 503

    @app.post("/api/pc/click")
    def api_pc_click():
        b = request.get_json(silent=True) or {}
        return jsonify(cdp.click_norm(float(b.get("nx", 0.5)), float(b.get("ny", 0.5))))

    @app.post("/api/pc/wheel")
    def api_pc_wheel():
        b = request.get_json(silent=True) or {}
        return jsonify(cdp.wheel_norm(float(b.get("nx", 0.5)), float(b.get("ny", 0.5)), float(b.get("delta_y", 300))))

    @app.post("/api/pc/key")
    def api_pc_key():
        b = request.get_json(silent=True) or {}
        return jsonify(cdp.send_key(str(b.get("key", "Enter"))))

    @app.post("/api/pc/input")
    def api_pc_input():
        b = request.get_json(silent=True) or {}
        return jsonify(cdp.insert_text(str(b.get("text", ""))))

    @app.post("/api/crawl/mobile/start")
    def api_crawl_mob_start():
        b = request.get_json(silent=True) or {}
        return jsonify(crawler.start_mobile_bfs(
            str(b.get("package", "tv.danmaku.bili")),
            int(b.get("max_steps", 0)),
            int(b.get("per_tab_steps", 38)),
            int(b.get("max_depth", 4)),
        ))

    @app.post("/api/crawl/mobile/stop")
    def api_crawl_mob_stop():
        return jsonify(crawler.stop_mobile_bfs())

    @app.post("/api/crawl/pc/start")
    def api_crawl_pc_start():
        b = request.get_json(silent=True) or {}
        return jsonify(crawler.start_pc_bfs(int(b.get("max_steps", 80)), float(b.get("settle_s", 1.3))))

    @app.post("/api/crawl/pc/stop")
    def api_crawl_pc_stop():
        return jsonify(crawler.stop_pc_bfs())

    @app.get("/api/artifact/<path:relpath>")
    def api_artifact(relpath: str):
        p = (out_root / relpath).resolve()
        if not str(p).startswith(str(out_root.resolve())) or not p.is_file():
            return jsonify({"error": "not found"}), 404
        return send_file(p)

    return app


def main() -> None:
    ap = argparse.ArgumentParser(description="Kakashi Headless Dual-Device Console & BFS Hub")
    ap.add_argument("--port", type=int, default=5205)
    ap.add_argument("--adb-serial", default=None)
    ap.add_argument("--cdp-url", default="http://127.0.0.1:9333")
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()
    adb = HeadlessAdbBridge(serial=args.adb_serial)
    cdp = RawCDPClient(cdp_http_url=args.cdp_url)
    app = create_app(adb, cdp, args.out_dir)
    print(f"Kakashi Dual-Device Console listening on http://127.0.0.1:{args.port}/", flush=True)
    app.run(host="127.0.0.1", port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
