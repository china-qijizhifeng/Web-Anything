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
                self._run(["shell", "uiautomator", "dump", "--compressed", "/sdcard/kakashi_ui.xml"], timeout=14.0)
                r = self._run(["shell", "cat", "/sdcard/kakashi_ui.xml"], timeout=6.0)
                return r.stdout or ""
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

SAFETY_BLOCK_RE = re.compile(r"(退出登录|注销|删除账号|支付|充值|立即购买|确认付款|解绑|清除全部|清空全部|关闭账号|logout|sign out|多语言|语言设置|^语言$|^Language$|切换账号|青少年模式)", re.I)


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
            "gallery": [],
        }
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
            self._log(st, f"PC BFS 结束：共收敛 {len(templates)} 个唯一模板、{len(edges)} 条转移边（steps={st['steps']}, converged={st['converged']}）")
        except Exception as exc:
            self._log(st, f"PC BFS 异常: {exc}")
        finally:
            st["running"] = False

    # ---- Mobile Android Deep BFS (wraps DSW v3 utg_crawler when available, or built-in ADB BFS) ----
    def start_mobile_bfs(self, package: str = "tv.danmaku.bili", max_steps: int = 70) -> dict[str, Any]:
        if self.mobile_state["running"]:
            return {"started": False, "reason": "already running"}
        self.mobile_state.update({"running": True, "stop": False, "converged": False, "steps": 0, "log": [], "gallery": []})
        t = threading.Thread(target=self._run_mobile_bfs, args=(package, max_steps), daemon=True)
        t.start()
        return {"started": True}

    def stop_mobile_bfs(self) -> dict[str, Any]:
        self.mobile_state["stop"] = True
        return {"stopping": True}

    def _parse_android_clickable(self, xml_str: str) -> tuple[str, list[str], list[dict[str, Any]]]:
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
        for node in root.iter("node"):
            pkg = node.attrib.get("package", "")
            if pkg and pkg not in ("tv.danmaku.bili", "android"):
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
            if label and len(label) <= 24:
                texts.append(label)
            struct_parts.append(f"{cls}:{rid}:{y1//160}")
            clickable = node.attrib.get("clickable") == "true"
            if clickable and w < 960 and h < 1200:
                cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                # Bucket: bottom tab / top tab / normal button / feed card
                if y1 >= 2100:
                    bucket = "bottom_tab"
                elif y2 <= 420:
                    bucket = "top_tab"
                elif h >= 320 and w >= 380:
                    bucket = "card"
                else:
                    bucket = "action"
                sig = f"{bucket}:{label[:20]}:{cx//40}:{cy//40}"
                if sig not in seen:
                    seen.add(sig)
                    controls.append({"label": label[:32], "rid": rid, "bucket": bucket, "cx": cx, "cy": cy, "w": w, "h": h})
        sh = hashlib.sha1(("|".join(struct_parts[:140])).encode("utf-8")).hexdigest()[:10]
        return sh, list(dict.fromkeys(texts))[:12], controls

    def _run_mobile_bfs(self, package: str, max_steps: int) -> None:
        st = self.mobile_state
        gdir = self.out_root / "mobile_graph"
        shots_dir = gdir / "screenshots"
        xml_dir = gdir / "ui_trees"
        shots_dir.mkdir(parents=True, exist_ok=True)
        xml_dir.mkdir(parents=True, exist_ok=True)

        templates: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []
        clicked: dict[str, set[str]] = {}
        card_hits: dict[str, int] = {}

        try:
            self._log(st, f"开始 Android 无窗后台（{self.adb.serial}）模板级重遍历 BFS（package={package}）...")
            self.adb.launch_package(package)
            time.sleep(2.5)

            def observe(via: str, from_tid: str | None) -> tuple[str, bool, list[dict[str, Any]]]:
                xml_str = self.adb.dump_xml()
                status = self.adb.get_status()
                act = status.get("foreground_activity") or "unknown"
                if not xml_str.strip():
                    # Animated screen (e.g. Live stream / video playback) blocked uiautomator idle wait:
                    # still archive the screenshot as a distinct template and let caller press back!
                    png = self.adb.screenshot_png()
                    tid = "mob_" + hashlib.sha1(f"{act}|anim|{via}".encode("utf-8")).hexdigest()[:10]
                    is_new = tid not in templates
                    if is_new:
                        (shots_dir / f"{tid}.png").write_bytes(png)
                        templates[tid] = {
                            "id": tid, "label": f"[动画/播放页] {via}"[:48], "activity": act,
                            "texts": [via], "screenshot": f"screenshots/{tid}.png", "xml": "", "control_count": 0,
                        }
                        clicked[tid] = set()
                        st["templates"] = len(templates)
                        st["gallery"] = list(templates.values())[-40:]
                        self._log(st, f"发现新 Mobile 模板 #{len(templates)}: {tid} [[动画/播放页] {via[:26]}] ({act})")
                    if from_tid and from_tid != tid:
                        edges.append({"from": from_tid, "to": tid, "action": via})
                        st["edges"] = len(edges)
                    return tid, is_new, []
                sh, texts, controls = self._parse_android_clickable(xml_str)
                tid = "mob_" + hashlib.sha1(f"{act}|{sh}".encode("utf-8")).hexdigest()[:10]
                is_new = tid not in templates
                if is_new:
                    (shots_dir / f"{tid}.png").write_bytes(self.adb.screenshot_png())
                    (xml_dir / f"{tid}.xml").write_text(xml_str, encoding="utf-8")
                    lbl = " / ".join(texts[:3]) or act
                    templates[tid] = {
                        "id": tid,
                        "label": lbl[:48],
                        "activity": act,
                        "texts": texts,
                        "screenshot": f"screenshots/{tid}.png",
                        "xml": f"ui_trees/{tid}.xml",
                        "control_count": len(controls),
                    }
                    clicked[tid] = set()
                    st["templates"] = len(templates)
                    st["gallery"] = list(templates.values())[-40:]
                    self._log(st, f"发现新 Mobile 模板 #{len(templates)}: {tid} [{lbl[:36]}] ({act})")
                if from_tid and from_tid != tid:
                    edges.append({"from": from_tid, "to": tid, "action": via})
                    st["edges"] = len(edges)
                return tid, is_new, controls

            cur_tid, _, cur_ctrls = observe("init", None)
            no_new = 0
            prio = {"bottom_tab": 0, "top_tab": 1, "action": 2, "card": 3}

            while st["steps"] < max_steps and not st["stop"] and no_new < 16:
                # Pick next unclicked safe control on current screen
                cur_ctrls.sort(key=lambda c: (prio.get(c["bucket"], 9), c["cy"], c["cx"]))
                picked = None
                for c in cur_ctrls:
                    lbl = c["label"]
                    if SAFETY_BLOCK_RE.search(lbl):
                        continue
                    coord_fb = f"{c['cx']},{c['cy']}"
                    key = f"{c['bucket']}:{lbl or c['rid'] or coord_fb}"
                    if key in clicked.setdefault(cur_tid, set()):
                        continue
                    if c["bucket"] == "card":
                        if card_hits.get(cur_tid, 0) >= 2:
                            continue
                        card_hits[cur_tid] = card_hits.get(cur_tid, 0) + 1
                    picked = (key, c)
                    break

                if not picked:
                    # Press back to explore parent's remaining siblings
                    self.adb.key("back")
                    time.sleep(1.3)
                    # Make sure still inside target app
                    if self.adb.get_status().get("foreground_package") != package:
                        self.adb.launch_package(package)
                        time.sleep(2.0)
                    prev_tid = cur_tid
                    cur_tid, is_new, cur_ctrls = observe("back", prev_tid)
                    no_new = 0 if is_new else (no_new + 1)
                    continue

                key, c = picked
                clicked[cur_tid].add(key)
                st["steps"] += 1
                self.adb.tap_norm(c["cx"] / self.adb.width, c["cy"] / self.adb.height)
                time.sleep(1.6)
                if self.adb.get_status().get("foreground_package") != package:
                    self.adb.launch_package(package)
                    time.sleep(2.0)
                prev_tid = cur_tid
                cur_tid, is_new, cur_ctrls = observe(f"tap:{c['label'] or c['rid']}", prev_tid)
                no_new = 0 if is_new else (no_new + 1)

            if not st["stop"] and no_new >= 16:
                st["converged"] = True
            graph = {
                "schema_version": "kakashi_mobile_graph_v1",
                "platform": "android_adb",
                "package": package,
                "templates": list(templates.values()),
                "edges": edges,
                "steps": st["steps"],
                "converged": st["converged"],
            }
            (gdir / "graph.json").write_text(json.dumps(graph, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            self._log(st, f"Mobile BFS 结束：共收敛 {len(templates)} 个唯一模板、{len(edges)} 条转移边（steps={st['steps']}, converged={st['converged']}）")
        except Exception as exc:
            self._log(st, f"Mobile BFS 异常: {exc}")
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

async function startMobileBfs() { await fetch('/api/crawl/mobile/start', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({package:'tv.danmaku.bili', max_steps:70})}); pollStatus(); }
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
        return jsonify(crawler.start_mobile_bfs(str(b.get("package", "tv.danmaku.bili")), int(b.get("max_steps", 70))))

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
