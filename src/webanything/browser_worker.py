"""Host-side Chromium worker for sandboxed WebAnything agents.

The coupled Builder and Verifier run in a workspace sandbox.  They must not
launch Chromium directly on macOS, where Chromium's Mach rendezvous bootstrap
is denied by the nested sandbox.  This module owns Playwright outside that
sandbox and exposes a short-lived, loopback-only JSON API.

The capability token and browser storage state are runtime inputs.  Neither is
written below the generated workspace or included in browser evidence.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import functools
import hashlib
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import signal
import socket
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Sequence

from .synthetic_replay_acquire import SNAPSHOT_SCRIPT


ROUTE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SENSITIVE_QUERY_RE = re.compile(
    r"(?:^|[_-])(?:access[_-]?token|auth|code|credential|key|password|secret|session|token)(?:[_-]|$)",
    re.IGNORECASE,
)
SENSITIVE_TEXT_RE = re.compile(
    r"(?i)(authorization|access[_-]?token|password|secret|session|token)(\s*[:=]\s*)[^\s&;,]+"
)
EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{7,}\d)(?!\d)")
COMPOUND_SUFFIXES = {"co.uk", "com.cn", "edu.cn", "gc.ca", "gov.cn", "gov.sg"}
PRIVATE_REGISTRY_SUFFIXES = {
    "appspot.com", "azurewebsites.net", "cloudfront.net", "firebaseapp.com", "github.io",
    "herokuapp.com", "netlify.app", "pages.dev", "vercel.app", "web.app",
}
ASSET_CONTENT_PREFIXES = ("image/", "font/")
ASSET_CONTENT_TYPES = {
    "text/css",
    "application/font-woff",
    "application/font-woff2",
    "application/vnd.ms-fontobject",
    "application/octet-stream",
}
MEDIA_URL_RE = re.compile(
    r"\.(?:aac|flac|flv|m3u8|m4a|m4s|mp3|mp4|mpd|ogg|ogv|ts|wav|webm)(?:$|[?#])",
    re.IGNORECASE,
)
DANGEROUS_SOURCE_ACTION_RE = re.compile(
    r"(?:"
    r"(?:立即(?:付款|支付|下单|购票)"
    r"|确认(?:付款|支付|下单|购票|退票|退款|取消订单|取消行程)"
    r"|提交(?:订单|购票|退票|退款)"
    r"|同意(?:付款|支付|退票|退款|取消订单|取消行程))"
    r"|(?:pay\s*now|confirm\s*(?:payment|purchase|booking|order|refund|cancell?ation)"
    r"|submit\s*(?:purchase|booking|order)|cancel\s*(?:booking|order|trip))"
    r")",
    re.IGNORECASE,
)


class BrowserWorkerError(RuntimeError):
    """A fail-closed worker request error."""


def _site_domain(hostname: str) -> str:
    labels = hostname.casefold().strip(".").split(".")
    if len(labels) <= 2:
        return ".".join(labels)
    suffix = ".".join(labels[-2:])
    if suffix in PRIVATE_REGISTRY_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-3:]) if suffix in COMPOUND_SUFFIXES else suffix


def _loopback_host(hostname: str) -> bool:
    value = hostname.casefold().strip("[]")
    if value == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


AUTH_WALL_HOST_PREFIXES = ("passport.", "login.", "signin.", "auth.", "accounts.", "sso.")
AUTH_WALL_PATH_RE = re.compile(
    r"^/(?:login|signin|sign-in|passport|oauth|sso|account/login)(?:/|$)",
    re.IGNORECASE,
)
SUBDOMAIN_INDEX_COLLAPSE = {
    "search": {"/", "/all", "/index", "/index.html"},
}


def _host_matches_whitelist(hostname: str, extra_allowed_hosts: Sequence[str] | None = None) -> bool:
    if not hostname or not extra_allowed_hosts:
        return False
    host = hostname.casefold().strip(".")
    for raw_rule in extra_allowed_hosts:
        rule = str(raw_rule or "").strip().casefold().strip(".")
        if not rule:
            continue
        if rule.startswith("*."):
            suffix = rule[2:]
            if host == suffix or host.endswith("." + suffix):
                return True
        elif host == rule or _site_domain(host) == rule:
            return True
    return False


def _same_site(left: str, right: str, *, extra_allowed_hosts: Sequence[str] | None = None) -> bool:
    left_host = urllib.parse.urlsplit(left).hostname or ""
    right_host = urllib.parse.urlsplit(right).hostname or ""
    if not left_host or not right_host:
        return False
    if _site_domain(left_host) == _site_domain(right_host):
        return True
    return _host_matches_whitelist(right_host, extra_allowed_hosts)


def subdomain_info(source_url: str, *, seed_url: str) -> dict[str, Any]:
    """Classify whether `source_url` lives on a sibling subdomain relative to `seed_url`."""
    src_host = (urllib.parse.urlsplit(source_url).hostname or "").casefold()
    seed_host = (urllib.parse.urlsplit(seed_url).hostname or "").casefold()
    site_dom = _site_domain(seed_host) if seed_host else _site_domain(src_host)
    if not src_host or src_host == seed_host or src_host == f"www.{site_dom}" or src_host == site_dom:
        return {
            "source_host": src_host,
            "seed_host": seed_host,
            "is_subdomain": False,
            "subdomain_label": "",
        }
    suffix = "." + site_dom
    if site_dom and src_host.endswith(suffix):
        prefix = src_host[: -len(suffix)].strip(".")
        label = prefix.split(".")[-1] if prefix else ""
    else:
        label = src_host.split(".")[0]
    is_sub = bool(label and label != "www")
    return {
        "source_host": src_host,
        "seed_host": seed_host,
        "is_subdomain": is_sub,
        "subdomain_label": label if is_sub else "",
    }


def canonical_local_route(source_url: str, *, seed_url: str) -> str:
    """Map multi-subdomain source URLs into collision-free single-origin local routes.

    Examples (seed_url = https://www.bilibili.com/):
      - https://www.bilibili.com/v/popular/all          -> /v/popular/all
      - https://search.bilibili.com/all?keyword=李白    -> /search?keyword=李白
      - https://space.bilibili.com/532741557            -> /space/532741557
      - https://t.bilibili.com/                         -> /t
      - https://member.bilibili.com/platform/home       -> /member/platform/home
    """
    parsed = urllib.parse.urlsplit(str(source_url or ""))
    path = parsed.path or "/"
    if not path.startswith("/"):
        path = "/" + path
    info = subdomain_info(source_url, seed_url=seed_url)
    label = info["subdomain_label"]
    if info["is_subdomain"] and label:
        collapsed = SUBDOMAIN_INDEX_COLLAPSE.get(label, set())
        if path in collapsed or path == "/":
            mapped_path = f"/{label}"
        elif path == f"/{label}" or path.startswith(f"/{label}/"):
            mapped_path = path
        else:
            mapped_path = f"/{label}{path}"
    else:
        mapped_path = path
    if len(mapped_path) > 1:
        mapped_path = mapped_path.rstrip("/") or "/"
    if parsed.query:
        safe_pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if not SENSITIVE_QUERY_RE.search(k)
        ]
        if safe_pairs:
            return f"{mapped_path}?{urllib.parse.urlencode(safe_pairs)}"
    return mapped_path


def is_auth_redirect(url: str, *, requested_url: str = "") -> bool:
    """Return True when a navigation landed on a login/SSO wall instead of the requested page."""
    parsed = urllib.parse.urlsplit(str(url or ""))
    host = (parsed.hostname or "").casefold()
    path = parsed.path or "/"
    req_parsed = urllib.parse.urlsplit(str(requested_url or ""))
    req_host = (req_parsed.hostname or "").casefold()
    req_path = req_parsed.path or "/"
    if host and any(host.startswith(prefix) for prefix in AUTH_WALL_HOST_PREFIXES):
        if not req_host or not any(req_host.startswith(prefix) for prefix in AUTH_WALL_HOST_PREFIXES):
            return True
    if AUTH_WALL_PATH_RE.search(path) and not AUTH_WALL_PATH_RE.search(req_path):
        return True
    return False


def _validate_url(
    raw: str,
    *,
    kind: str,
    seed_url: str,
    extra_allowed_hosts: Sequence[str] | None = None,
) -> str:
    parsed = urllib.parse.urlsplit(str(raw or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise BrowserWorkerError("browser URL must be absolute HTTP(S)")
    if parsed.username or parsed.password:
        raise BrowserWorkerError("browser URL must not contain credentials")
    for key, _value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        if SENSITIVE_QUERY_RE.search(key):
            raise BrowserWorkerError("browser URL contains a sensitive query parameter")
    if kind == "source":
        if not _same_site(seed_url, raw, extra_allowed_hosts=extra_allowed_hosts):
            raise BrowserWorkerError("source navigation must remain on the authorized site")
    elif kind == "candidate":
        if not _loopback_host(parsed.hostname):
            raise BrowserWorkerError("candidate navigation must remain on loopback")
    else:
        raise BrowserWorkerError("session kind must be source or candidate")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))


def _safe_log_url(raw: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(raw)
        pairs = [(key, "<redacted>") for key, _value in urllib.parse.parse_qsl(parsed.query)]
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(pairs), "")
        )
    except Exception:
        return "<invalid-url>"


def _safe_navigation_url(raw: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(raw)
        pairs = [
            (key, "<redacted>" if SENSITIVE_QUERY_RE.search(key) else value)
            for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        ]
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(pairs), "")
        )
    except Exception:
        return "<invalid-url>"


def _sanitize_text(value: Any, *, limit: int = 20_000) -> str:
    text = str(value or "")
    text = SENSITIVE_TEXT_RE.sub(lambda match: f"{match.group(1)}{match.group(2)}<redacted>", text)
    text = EMAIL_RE.sub("<redacted-email>", text)
    text = PHONE_RE.sub("<redacted-phone>", text)
    return text[:limit]


@functools.lru_cache(maxsize=256)
def _public_host(hostname: str, port: int) -> bool:
    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        }
        return bool(addresses) and all(
            not (
                ipaddress.ip_address(address).is_private
                or ipaddress.ip_address(address).is_loopback
                or ipaddress.ip_address(address).is_link_local
                or ipaddress.ip_address(address).is_reserved
            )
            for address in addresses
        )
    except (OSError, ValueError):
        return False


def _public_asset_url(raw: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username or parsed.password or _loopback_host(parsed.hostname):
            return False
        if any(SENSITIVE_QUERY_RE.search(key) for key, _ in urllib.parse.parse_qsl(parsed.query)):
            return False
        return _public_host(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except ValueError:
        return False


def _media_resource_url(raw: str) -> bool:
    """Identify audio/video payloads that must never be fetched or persisted."""
    try:
        parsed = urllib.parse.urlsplit(raw)
        return bool(MEDIA_URL_RE.search(parsed.path))
    except ValueError:
        return True


def _dangerous_source_action(value: Any) -> bool:
    """Identify controls that can commit an upstream account mutation."""
    return bool(DANGEROUS_SOURCE_ACTION_RE.search(str(value or "")))


def _closed_browser_error(error: BaseException) -> bool:
    """Return true when Playwright reports a stale browser/context connection."""
    message = str(error).casefold()
    return any(
        marker in message
        for marker in (
            "target page, context or browser has been closed",
            "browser has been closed",
            "browser context has been closed",
            "connection closed",
        )
    )


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        temporary = Path(handle.name)
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


SENSITIVE_JSON_KEY_RE = re.compile(
    r"(?:access[_-]?token|api[_-]?key|auth|authorization|cookie|credential|csrf|email|mobile|passwd|password|phone|refresh[_-]?token|secret|session|token)",
    re.IGNORECASE,
)
NOISY_XHR_URL_RE = re.compile(
    r"(?:/bfs/svg-next/|lottie|telemetry|analytics|beacon|metrics|log-reporter|sentry|doubleclick|googletagmanager|datadog|mixpanel)",
    re.IGNORECASE,
)
READ_ONLY_RPC_PATH_RE = re.compile(
    r"/(?:(?:load|get|query|fetch|find|list|read|search|syncRecordValues|getSpaces|getRecordValues|getUserSharedPages|getBacklinks)[A-Za-z0-9_-]*|graphql|batchexecute)(?:$|[/?])",
    re.IGNORECASE,
)
MUTATING_RPC_PATH_RE = re.compile(
    r"(?:save|submit|create|insert|delete|remove|destroy|trash|archive|update|edit|mutate|write|upload|publish|send|checkout|pay|order|cancel|logout|signout|revoke)",
    re.IGNORECASE,
)
MAX_CACHED_ASSETS_PER_SESSION = 600
MAX_CACHED_ASSET_TOTAL_BYTES = 64 * 1024 * 1024
MAX_CACHED_XHR_PER_SESSION = 120
MAX_CACHED_XHR_BYTES = 256 * 1024


def _is_noisy_xhr_payload(url: str, decoded: Any) -> bool:
    """Filter out animation/vector/telemetry JSON blobs that are not domain data."""
    if NOISY_XHR_URL_RE.search(url):
        return True
    if isinstance(decoded, dict):
        keys = set(decoded.keys())
        # Lottie animation JSON or vector icon bundles
        if {"v", "fr", "ip", "op", "layers"}.issubset(keys) or keys == {"axes", "default", "meta"}:
            return True
    return False


def _normalize_asset_key(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
        return f"{(p.hostname or '').casefold()}{p.path}{('?' + p.query) if p.query else ''}"
    except ValueError:
        return url


def _summarize_xhr_entities(responses: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract compact table/entity schemas from captured XHR JSON payloads for Builder."""
    collections: list[dict[str, Any]] = []

    def _infer_schema(rows: list[dict[str, Any]]) -> dict[str, str]:
        schema: dict[str, str] = {}
        for row in rows[:10]:
            for k, v in list(row.items())[:25]:
                if k in schema:
                    continue
                if isinstance(v, bool):
                    schema[k] = "bool"
                elif isinstance(v, int):
                    schema[k] = "int"
                elif isinstance(v, float):
                    schema[k] = "float"
                elif isinstance(v, str):
                    schema[k] = "str"
                elif isinstance(v, dict):
                    schema[k] = "object"
                elif isinstance(v, list):
                    schema[k] = "array"
        return schema

    def _compact_sample(row: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in list(row.items())[:12]:
            if isinstance(v, (str, int, float, bool)) or v is None:
                out[k] = v[:120] if isinstance(v, str) else v
            elif isinstance(v, dict):
                # Keep one shallow informative scalar if present
                sub = {sk: (sv[:80] if isinstance(sv, str) else sv) for sk, sv in list(v.items())[:4] if isinstance(sv, (str, int, float, bool))}
                if sub:
                    out[k] = sub
        return out

    def _walk(node: Any, path: str, source_url: str, depth: int = 0) -> None:
        if depth > 6 or len(collections) >= 40:
            return
        if isinstance(node, list):
            dict_rows = [item for item in node if isinstance(item, dict) and len(item) >= 2]
            if len(dict_rows) >= 2:
                collections.append(
                    {
                        "source_url": source_url,
                        "json_path": path or "$",
                        "item_count": len(dict_rows),
                        "schema": _infer_schema(dict_rows),
                        "sample_rows": [_compact_sample(r) for r in dict_rows[:2]],
                    }
                )
                return
        elif isinstance(node, dict):
            for k, v in list(node.items())[:40]:
                child = f"{path}.{k}" if path else str(k)
                _walk(v, child, source_url, depth + 1)

    for entry in responses:
        _walk(entry.get("data"), "", str(entry.get("url") or ""))

    collections.sort(key=lambda item: (-item["item_count"], item["source_url"], item["json_path"]))
    return {
        "schema_version": 1,
        "xhr_response_count": len(responses),
        "entity_collection_count": len(collections),
        "collections": collections[:25],
    }


def _sanitize_json_value(value: Any, *, depth: int = 0) -> Any:
    """Recursively redact sensitive keys/text inside captured XHR JSON payloads."""
    if depth > 10:
        return "<truncated-depth>"
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in list(value.items())[:200]:
            key_str = str(key)
            if SENSITIVE_JSON_KEY_RE.search(key_str):
                cleaned[key_str] = "<redacted>"
            else:
                cleaned[key_str] = _sanitize_json_value(item, depth=depth + 1)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_json_value(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, str):
        return _sanitize_text(value, limit=2_000)
    return value


@dataclass
class BrowserSession:
    session_id: str
    kind: str
    context: Any
    page: Any
    owns_context: bool = True
    owned_pages: list[Any] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    blocked_requests: list[dict[str, Any]] = field(default_factory=list)
    cached_assets: dict[str, dict[str, Any]] = field(default_factory=dict)
    cached_asset_bytes: int = 0
    cached_xhr: list[dict[str, Any]] = field(default_factory=list)
    cached_xhr_seen: set[str] = field(default_factory=set)


class BrowserWorker:
    def __init__(
        self,
        *,
        source_url: str,
        storage_state: Path,
        artifact_root: Path,
        headless: bool = True,
        cdp_url: str | None = None,
        allow_source_non_read: bool = False,
        block_source_network: bool = False,
        access_log: Path | None = None,
        stage_label: str = "",
        extra_allowed_hosts: Sequence[str] | None = None,
    ) -> None:
        self.extra_allowed_hosts = tuple(
            str(h).strip() for h in (extra_allowed_hosts or ()) if str(h).strip()
        )
        self.source_url = _validate_url(
            source_url,
            kind="source",
            seed_url=source_url,
            extra_allowed_hosts=self.extra_allowed_hosts,
        )
        self.storage_state = storage_state.expanduser().resolve()
        self.artifact_root = artifact_root.expanduser().resolve()
        self.block_source_network = bool(block_source_network)
        self.access_log = access_log.expanduser().resolve() if access_log else None
        self.stage_label = str(stage_label or "")
        if self.access_log is not None:
            self.access_log.parent.mkdir(parents=True, exist_ok=True)
        if not self.storage_state.is_file():
            raise BrowserWorkerError("browser storage state is missing")
        self.artifact_root.mkdir(parents=True, exist_ok=True)
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self.cdp_url = str(cdp_url or "").strip()
        self.allow_source_non_read = bool(allow_source_non_read)
        if self.allow_source_non_read and not self.cdp_url:
            raise BrowserWorkerError(
                "authorized source network requires an explicitly authorized local CDP browser"
            )
        self._connected_browser = bool(self.cdp_url)
        if self._connected_browser:
            parsed_cdp = urllib.parse.urlsplit(self.cdp_url)
            if parsed_cdp.scheme not in {"http", "https", "ws", "wss"} or not parsed_cdp.hostname:
                raise BrowserWorkerError("CDP URL must be an absolute HTTP(S)/WS(S) URL")
            if not _loopback_host(parsed_cdp.hostname):
                raise BrowserWorkerError("CDP browser must be exposed on loopback")
            if parsed_cdp.username or parsed_cdp.password or parsed_cdp.query or parsed_cdp.fragment:
                raise BrowserWorkerError("CDP URL must not contain credentials, query, or fragment")
            self._browser = self._playwright.chromium.connect_over_cdp(self.cdp_url)
            if not self._browser.contexts:
                raise BrowserWorkerError("authorized CDP browser has no reusable context")
            self._source_context = self._browser.contexts[0]
        else:
            self._browser = self._playwright.chromium.launch(headless=headless)
            self._source_context = None
        self.sessions: dict[str, BrowserSession] = {}

    def _reconnect_cdp(self) -> None:
        """Refresh a stale CDP connection without serializing browser state."""
        if not self._connected_browser:
            raise BrowserWorkerError("CDP reconnection is unavailable for an isolated browser")
        self._browser = self._playwright.chromium.connect_over_cdp(self.cdp_url)
        if not self._browser.contexts:
            raise BrowserWorkerError("authorized CDP browser has no reusable context")
        self._source_context = self._browser.contexts[0]

    def _create_page(
        self, *, kind: str, options: dict[str, Any]
    ) -> tuple[Any, Any, bool]:
        """Create one page and recover once from a stale long-lived CDP handle."""
        def create() -> tuple[Any, Any, bool]:
            if kind == "source" and self._source_context is not None:
                context = self._source_context
                return context, context.new_page(), False
            context = self._browser.new_context(**options)
            return context, context.new_page(), True

        try:
            return create()
        except Exception as error:
            if not self._connected_browser or not _closed_browser_error(error):
                raise
            self._reconnect_cdp()
            return create()

    def close(self) -> None:
        for session_id in list(self.sessions):
            try:
                self.close_session(session_id)
            except Exception:
                self.sessions.pop(session_id, None)
        try:
            if not self._connected_browser:
                self._browser.close()
        except Exception:
            pass
        try:
            self._playwright.stop()
        except Exception:
            pass

    def _record_console(self, session: BrowserSession, message: Any) -> None:
        if message.type == "error":
            session.console_errors.append(_sanitize_text(message.text, limit=2_000))
            del session.console_errors[:-100]

    def _record_response(self, session: BrowserSession, response: Any) -> None:
        raw_url = str(response.url or "")
        req = response.request
        ctype = (response.headers.get("content-type") or "").split(";")[0].strip().casefold()
        session.requests.append(
            {
                "method": req.method,
                "resource_type": req.resource_type,
                "status": response.status,
                "url": _safe_log_url(raw_url),
            }
        )
        del session.requests[:-500]
        if session.kind != "source" or not (200 <= int(response.status) < 300):
            return
        parsed_url = urllib.parse.urlsplit(raw_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            return
        if any(
            SENSITIVE_QUERY_RE.search(key)
            for key, _value in urllib.parse.parse_qsl(parsed_url.query, keep_blank_values=True)
        ):
            return
        if _media_resource_url(raw_url) or ctype.startswith(("audio/", "video/")):
            return
        is_asset = (
            ctype.startswith(ASSET_CONTENT_PREFIXES)
            or ctype in ASSET_CONTENT_TYPES
            or req.resource_type in {"image", "stylesheet", "font"}
        )
        is_json_xhr = (
            ctype == "application/json"
            or ctype.endswith("+json")
            or (req.resource_type in {"xhr", "fetch"} and (not ctype or "json" in ctype or ctype == "text/plain"))
        )
        if not is_asset and not is_json_xhr:
            return
        if is_asset and raw_url in session.cached_assets:
            return
        if is_asset and (
            len(session.cached_assets) >= MAX_CACHED_ASSETS_PER_SESSION
            or session.cached_asset_bytes >= MAX_CACHED_ASSET_TOTAL_BYTES
        ):
            # Evict oldest cached entries (preferring non-stylesheets) so long multi-page crawls
            # never starve later routes of their live Chromium CSS/font/image responses.
            while session.cached_assets and (
                len(session.cached_assets) >= int(MAX_CACHED_ASSETS_PER_SESSION * 0.85)
                or session.cached_asset_bytes >= int(MAX_CACHED_ASSET_TOTAL_BYTES * 0.85)
            ):
                evict_key = next(
                    (k for k, v in session.cached_assets.items() if str(v.get("content_type") or "") != "text/css"),
                    next(iter(session.cached_assets)),
                )
                evicted = session.cached_assets.pop(evict_key, None)
                if evicted:
                    session.cached_asset_bytes = max(0, session.cached_asset_bytes - len(evicted.get("bytes") or b""))
        if is_json_xhr and len(session.cached_xhr) >= MAX_CACHED_XHR_PER_SESSION:
            is_json_xhr = False
        if not is_asset and not is_json_xhr:
            return
        try:
            body = response.body()
        except Exception:
            return
        if not body:
            return
        if is_asset and len(body) <= 8_000_000 and (session.cached_asset_bytes + len(body)) <= MAX_CACHED_ASSET_TOTAL_BYTES:
            if not ctype or ctype == "application/octet-stream":
                guessed, _ = mimetypes.guess_type(parsed_url.path)
                if guessed and (guessed.startswith(ASSET_CONTENT_PREFIXES) or guessed in ASSET_CONTENT_TYPES):
                    ctype = guessed.casefold()
            if ctype.startswith(ASSET_CONTENT_PREFIXES) or ctype in ASSET_CONTENT_TYPES:
                session.cached_assets[raw_url] = {
                    "bytes": body,
                    "content_type": ctype or "application/octet-stream",
                }
                session.cached_asset_bytes += len(body)
        if is_json_xhr and len(body) <= MAX_CACHED_XHR_BYTES:
            try:
                decoded = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return
            if not isinstance(decoded, (dict, list)) or _is_noisy_xhr_payload(raw_url, decoded):
                return
            body_sha = hashlib.sha256(body).hexdigest()
            safe_url = _safe_navigation_url(raw_url)
            dedupe_key = f"{safe_url}:{body_sha}"
            if dedupe_key in session.cached_xhr_seen:
                return
            session.cached_xhr_seen.add(dedupe_key)
            session.cached_xhr.append(
                {
                    "url": safe_url,
                    "method": req.method.upper(),
                    "resource_type": req.resource_type,
                    "status": int(response.status),
                    "content_type": ctype or "application/json",
                    "bytes": len(body),
                    "sha256": body_sha,
                    "data": _sanitize_json_value(decoded),
                }
            )

    def _attach_page(self, session: BrowserSession, page: Any) -> None:
        if getattr(page, "_webanything_attached", False):
            return
        try:
            setattr(page, "_webanything_attached", True)
        except Exception:
            pass
        page.on("console", lambda message: self._record_console(session, message))
        page.on("response", lambda response: self._record_response(session, response))
        page.route("**/*", lambda route, request: self._route(session, route, request))

    def _on_new_page(self, session: BrowserSession, opened_page: Any) -> None:
        if opened_page not in session.owned_pages:
            session.owned_pages.append(opened_page)
        self._attach_page(session, opened_page)

    def _route(self, session: BrowserSession, route: Any, request: Any) -> None:
        method = request.method.upper()
        allowed = True
        reason = ""
        if session.kind == "source":
            is_readonly_rpc_post = (
                method == "POST"
                and request.resource_type in {"xhr", "fetch"}
                and _same_site(self.source_url, request.url, extra_allowed_hosts=self.extra_allowed_hosts)
                and bool(READ_ONLY_RPC_PATH_RE.search(urllib.parse.urlsplit(request.url).path or ""))
                and not bool(MUTATING_RPC_PATH_RE.search(urllib.parse.urlsplit(request.url).path or ""))
            )
            if method not in {"GET", "HEAD", "OPTIONS"} and not self.allow_source_non_read and not is_readonly_rpc_post:
                allowed, reason = False, "source_non_read_request"
            elif request.resource_type == "media" or _media_resource_url(request.url):
                allowed, reason = False, "source_media_blocked"
            elif request.resource_type == "document":
                if not _same_site(
                    self.source_url,
                    request.url,
                    extra_allowed_hosts=self.extra_allowed_hosts,
                ):
                    allowed, reason = False, "source_cross_site_document"
                elif any(
                    SENSITIVE_QUERY_RE.search(key)
                    for key, _value in urllib.parse.parse_qsl(
                        urllib.parse.urlsplit(request.url).query, keep_blank_values=True
                    )
                ):
                    allowed, reason = False, "source_sensitive_query"
        else:
            parsed = urllib.parse.urlsplit(request.url)
            if not parsed.hostname or not _loopback_host(parsed.hostname):
                allowed, reason = False, "candidate_external_request"
        if allowed:
            route.continue_()
            return
        session.blocked_requests.append(
            {"method": method, "resource_type": request.resource_type, "url": _safe_log_url(request.url), "reason": reason}
        )
        del session.blocked_requests[:-200]
        route.abort("blockedbyclient")

    def _log_access(self, **record: Any) -> None:
        if self.access_log is None:
            return
        entry = {"ts": time.time(), "stage": self.stage_label, **record}
        try:
            with self.access_log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
                handle.flush()
        except OSError:
            pass

    def _settle_page(self, page: Any, *, networkidle_ms: int = 2_000, post_ms: int = 250) -> None:
        """Wait briefly for SPA XHR/feed requests to settle without stalling on long-poll sockets.

        If the page is still an empty SPA loading shell (visible text < 20 chars), poll up to
        6 seconds for client hydration before returning so heavy SPAs (Notion, Figma, editors)
        never snapshot an empty spinner.
        """
        try:
            page.wait_for_load_state("networkidle", timeout=networkidle_ms)
        except Exception:
            pass
        try:
            page.wait_for_timeout(post_ms)
        except Exception:
            pass
        try:
            for _ in range(15):
                txt_len = page.evaluate("() => (document.body && document.body.innerText ? document.body.innerText.trim().length : 0)")
                if int(txt_len or 0) >= 20:
                    break
                page.wait_for_timeout(400)
        except Exception:
            pass

    def open_session(self, *, kind: str, url: str, width: int = 1920, height: int = 992) -> dict[str, Any]:
        if kind == "source" and self.block_source_network:
            self._log_access(method="open", kind=kind, url=_safe_log_url(url), allowed=False, reason="source_network_disabled_in_offline_arm")
            raise BrowserWorkerError("source_network_disabled_in_offline_arm")
        target = _validate_url(
            url,
            kind=kind,
            seed_url=self.source_url,
            extra_allowed_hosts=self.extra_allowed_hosts,
        )
        if width < 320 or height < 240 or width > 3840 or height > 2160:
            raise BrowserWorkerError("viewport is outside the supported range")
        options: dict[str, Any] = {
            "viewport": {"width": width, "height": height},
            "service_workers": "block",
            "accept_downloads": False,
            "user_agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
            ),
        }
        if kind == "source" and self._source_context is None:
            options["storage_state"] = str(self.storage_state)
        # A CDP-backed source page is created inside the user's explicitly
        # authorized local browser context. Cookies remain inside Chrome; the
        # worker never serializes or returns them to the agent. A stale CDP
        # handle is reconnected once before surfacing an infrastructure error.
        context, page, owns_context = self._create_page(kind=kind, options=options)
        if not owns_context:
            page.set_viewport_size({"width": width, "height": height})
        session_id = secrets.token_hex(12)
        session = BrowserSession(
            session_id=session_id, kind=kind, context=context, page=page,
            owns_context=owns_context, owned_pages=[page],
        )
        self.sessions[session_id] = session
        self._attach_page(session, page)
        if owns_context:
            context.on("page", lambda opened_page: self._on_new_page(session, opened_page))
        try:
            page.goto(target, wait_until="domcontentloaded", timeout=60_000)
            self._settle_page(page)
        except Exception:
            if owns_context:
                context.close()
            else:
                page.close()
            self.sessions.pop(session_id, None)
            raise
        state = self._page_state(session, requested_url=target)
        self._log_access(method="open", kind=kind, url=state["url"], allowed=True, session_id=session_id)
        return state

    def _session(self, session_id: str) -> BrowserSession:
        try:
            return self.sessions[session_id]
        except KeyError as exc:
            raise BrowserWorkerError("unknown browser session") from exc

    def _live_pages(self, session: BrowserSession) -> list[Any]:
        alive = [p for p in session.owned_pages if not p.is_closed()]
        if not alive and not session.page.is_closed():
            alive = [session.page]
        session.owned_pages = alive
        if alive and session.page not in alive:
            session.page = alive[-1]
        return alive

    def _page_state(self, session: BrowserSession, *, requested_url: str = "", opened_new_tab: bool = False) -> dict[str, Any]:
        alive = self._live_pages(session)
        safe_url = _safe_navigation_url(session.page.url)
        state: dict[str, Any] = {
            "session_id": session.session_id,
            "kind": session.kind,
            "title": _sanitize_text(session.page.title(), limit=500),
            "url": safe_url,
            "tab_count": len(alive),
            "active_tab_index": alive.index(session.page) if session.page in alive else 0,
            "opened_new_tab": bool(opened_new_tab),
        }
        if session.kind == "source":
            sub = subdomain_info(session.page.url, seed_url=self.source_url)
            state.update(sub)
            state["canonical_local_route"] = canonical_local_route(
                session.page.url, seed_url=self.source_url
            )
            state["auth_redirect_detected"] = is_auth_redirect(
                session.page.url, requested_url=requested_url
            )
        return state

    def list_tabs(self, session_id: str) -> dict[str, Any]:
        session = self._session(session_id)
        alive = self._live_pages(session)
        tabs: list[dict[str, Any]] = []
        for idx, page in enumerate(alive):
            tab_entry: dict[str, Any] = {
                "index": idx,
                "active": page is session.page,
                "title": _sanitize_text(page.title(), limit=300),
                "url": _safe_navigation_url(page.url),
            }
            if session.kind == "source":
                tab_entry["canonical_local_route"] = canonical_local_route(
                    page.url, seed_url=self.source_url
                )
                tab_entry["auth_redirect_detected"] = is_auth_redirect(page.url)
            tabs.append(tab_entry)
        return {
            "session_id": session_id,
            "active_tab_index": alive.index(session.page) if session.page in alive else 0,
            "tabs": tabs,
        }

    def switch_tab(self, session_id: str, index: int) -> dict[str, Any]:
        session = self._session(session_id)
        alive = self._live_pages(session)
        if index < 0 or index >= len(alive):
            raise BrowserWorkerError(f"tab index {index} out of range (0..{max(0, len(alive) - 1)})")
        session.page = alive[index]
        try:
            session.page.bring_to_front()
        except Exception:
            pass
        return self._page_state(session)

    def close_tab(self, session_id: str, index: int | None = None) -> dict[str, Any]:
        session = self._session(session_id)
        alive = self._live_pages(session)
        if len(alive) <= 1:
            raise BrowserWorkerError("cannot close the last remaining tab in a session; use close instead")
        target_idx = alive.index(session.page) if index is None else index
        if target_idx < 0 or target_idx >= len(alive):
            raise BrowserWorkerError(f"tab index {target_idx} out of range")
        victim = alive[target_idx]
        victim.close()
        remaining = self._live_pages(session)
        if victim is session.page and remaining:
            session.page = remaining[max(0, min(target_idx - 1, len(remaining) - 1))]
        return self._page_state(session)

    def goto(self, session_id: str, url: str) -> dict[str, Any]:
        session = self._session(session_id)
        if session.kind == "source" and self.block_source_network:
            self._log_access(method="goto", kind=session.kind, url=_safe_log_url(url), allowed=False, reason="source_network_disabled_in_offline_arm")
            raise BrowserWorkerError("source_network_disabled_in_offline_arm")
        target = _validate_url(
            url,
            kind=session.kind,
            seed_url=self.source_url,
            extra_allowed_hosts=self.extra_allowed_hosts,
        )
        session.page.goto(target, wait_until="domcontentloaded", timeout=60_000)
        self._settle_page(session.page)
        state = self._page_state(session, requested_url=target)
        self._log_access(method="goto", kind=session.kind, url=state["url"], allowed=True, session_id=session_id)
        return state

    def snapshot(self, session_id: str, *, max_actions: int = 200, include_offscreen: bool = False) -> dict[str, Any]:
        session = self._session(session_id)
        if max_actions < 1 or max_actions > 500:
            raise BrowserWorkerError("max_actions must be between 1 and 500")
        payload = session.page.evaluate(
            r"""({maxActions, includeOffscreen}) => {
              const visible = node => {
                const style = getComputedStyle(node); const rect = node.getBoundingClientRect();
                if (style.display === 'none' || style.visibility === 'hidden'
                  || Number.parseFloat(style.opacity || '1') <= 0.01
                  || rect.width <= 1 || rect.height <= 1) return false;
                if (includeOffscreen) return true;
                return rect.bottom > 0 && rect.right > 0
                  && rect.top < innerHeight && rect.left < innerWidth;
              };
              const selector = ['a[href]','button','input:not([type=hidden])','select','textarea','summary',
                '[role=button]','[role=link]','[role=checkbox]','[role=radio]','[role=tab]',
                '[role=menuitem]','[contenteditable=true]','[tabindex]:not([tabindex="-1"])'].join(',');
              const actions = []; let serial = 0;
              const used = new Set([...document.querySelectorAll('[data-webanything-worker-id]')]
                .map(node => node.getAttribute('data-webanything-worker-id')).filter(Boolean));
              for (const node of document.querySelectorAll(selector)) {
                if (!visible(node) || actions.length >= maxActions) continue;
                let id = node.getAttribute('data-webanything-worker-id');
                if (!id) {
                  do { id = `control_${++serial}`; } while (used.has(id));
                  used.add(id); node.setAttribute('data-webanything-worker-id', id);
                }
                const rect = node.getBoundingClientRect();
                actions.push({
                  selector: `[data-webanything-worker-id="${id}"]`,
                  tag: node.tagName.toLowerCase(), role: node.getAttribute('role'),
                  type: node.getAttribute('type'),
                  target: node.getAttribute('target') || null,
                  label: String(node.getAttribute('aria-label') || node.getAttribute('title')
                    || node.textContent || node.getAttribute('placeholder') || node.tagName)
                    .replace(/\s+/g, ' ').trim().slice(0, 200),
                  href: node.href || null,
                  rect: {x: Math.round(rect.x), y: Math.round(rect.y),
                    width: Math.round(rect.width), height: Math.round(rect.height)}
                });
              }
              return {title: document.title || '', url: location.href,
                body_text: document.body ? document.body.innerText : '', actions,
                viewport: {width: innerWidth, height: innerHeight},
                scroll: {x: scrollX, y: scrollY, height: document.documentElement.scrollHeight}};
            }""",
            {"maxActions": max_actions, "includeOffscreen": bool(include_offscreen)},
        )
        payload["title"] = _sanitize_text(payload.get("title"), limit=500)
        payload["url"] = _safe_navigation_url(str(payload.get("url") or ""))
        payload["body_text"] = _sanitize_text(payload.get("body_text"))
        for action in payload.get("actions") or []:
            action["label"] = _sanitize_text(action.get("label"), limit=200)
            if action.get("href"):
                raw_href = str(action["href"])
                action["href"] = _safe_navigation_url(raw_href)
                if session.kind == "source" and _same_site(
                    self.source_url, raw_href, extra_allowed_hosts=self.extra_allowed_hosts
                ):
                    sub = subdomain_info(raw_href, seed_url=self.source_url)
                    action["is_subdomain"] = sub["is_subdomain"]
                    action["canonical_local_route"] = canonical_local_route(
                        raw_href, seed_url=self.source_url
                    )
        payload.update(
            {
                "session_id": session_id,
                "console_errors": session.console_errors[-20:],
                "blocked_requests": session.blocked_requests[-20:],
            }
        )
        self._log_access(method="snapshot", kind=session.kind, url=payload.get("url"), allowed=True, session_id=session_id, action_count=len(payload.get("actions") or []))
        return payload

    def ask(
        self,
        session_id: str,
        *,
        question: str,
        max_actions: int = 200,
        max_matches: int = 30,
    ) -> dict[str, Any]:
        """Return a persisted, source-grounded evidence pack for one Builder question.

        The worker does not invent an answer. It ranks visible text and controls
        from the live page so the Builder can decide which bounded browser action
        to take next, then ask again or capture the resulting state.
        """
        question = _sanitize_text(question, limit=2_000).strip()
        if not question:
            raise BrowserWorkerError("question must not be empty")
        if max_matches < 1 or max_matches > 100:
            raise BrowserWorkerError("max_matches must be between 1 and 100")
        snapshot = self.snapshot(session_id, max_actions=max_actions)
        terms = {
            token.casefold()
            for token in re.findall(r"[A-Za-z0-9_\-]{2,}", question)
        }
        for chunk in re.findall(r"[\u3400-\u9fff]{1,24}", question):
            terms.add(chunk)
            terms.update(chunk[index:index + 2] for index in range(max(0, len(chunk) - 1)))
            terms.update(chunk)

        def rank(value: Any) -> int:
            lowered = str(value or "").casefold()
            return sum(1 for term in terms if term in lowered)

        lines = [line.strip() for line in str(snapshot.get("body_text") or "").splitlines() if line.strip()]
        ranked_lines = sorted(
            enumerate(lines), key=lambda item: (rank(item[1]), -item[0]), reverse=True
        )
        relevant_text = [
            _sanitize_text(line, limit=500)
            for _index, line in ranked_lines
            if rank(line) > 0
        ][:max_matches]
        actions = list(snapshot.get("actions") or [])
        relevant_actions = sorted(
            actions, key=lambda action: rank(f"{action.get('label', '')} {action.get('href', '')}"),
            reverse=True,
        )
        if terms:
            matched_actions = [
                action for action in relevant_actions
                if rank(f"{action.get('label', '')} {action.get('href', '')}") > 0
            ]
        else:
            matched_actions = []
        if not relevant_text:
            relevant_text = [_sanitize_text(line, limit=500) for line in lines[:max_matches]]
        if not matched_actions:
            matched_actions = relevant_actions[:max_matches]

        session = self._session(session_id)
        question_id = hashlib.sha256(
            f"{time.time_ns()}:{question}".encode("utf-8")
        ).hexdigest()[:16]
        directory = self.artifact_root / session_id / "questions"
        directory.mkdir(parents=True, exist_ok=True)
        screenshot_path = directory / f"{question_id}.png"
        session.page.screenshot(path=str(screenshot_path), full_page=False)
        result = {
            "schema_version": 1,
            "session_id": session_id,
            "question_id": question_id,
            "question": question,
            "page": {
                "title": snapshot.get("title"), "url": snapshot.get("url"),
                "viewport": snapshot.get("viewport"), "scroll": snapshot.get("scroll"),
            },
            "relevant_text": relevant_text,
            "relevant_actions": matched_actions[:max_matches],
            "screenshot_path": str(screenshot_path),
            "grounding": "live_browser_observation",
            "login_state_source": (
                "authorized_local_browser" if not session.owns_context else "provided_storage_state"
            ),
        }
        evidence_path = directory / f"{question_id}.json"
        _atomic_json(evidence_path, result)
        result["evidence_path"] = str(evidence_path)
        return result

    def action(
        self,
        session_id: str,
        *,
        action: str,
        selector: str,
        value: Any = None,
        timeout_ms: int = 15_000,
    ) -> dict[str, Any]:
        session = self._session(session_id)
        if action == "scroll":
            pixels = int(value)
            if abs(pixels) > 10_000:
                raise BrowserWorkerError("scroll distance is too large")
            session.page.mouse.wheel(0, pixels)
            session.page.wait_for_timeout(400)
            return self._page_state(session)
        if action == "back":
            session.page.go_back(wait_until="domcontentloaded", timeout=30_000)
            return self._page_state(session)
        if action == "reload":
            session.page.reload(wait_until="domcontentloaded", timeout=30_000)
            return self._page_state(session)
        if not selector or len(selector) > 500:
            raise BrowserWorkerError("selector is invalid")
        locator = session.page.locator(selector)
        if locator.count() != 1:
            raise BrowserWorkerError("selector must resolve to exactly one element")
        if session.kind == "source" and self.allow_source_non_read and action in {"click", "press"}:
            action_text = locator.evaluate(
                """node => [node.innerText, node.textContent, node.value,
                  node.getAttribute('aria-label'), node.getAttribute('title'),
                  node.closest('button')?.innerText, node.closest('form')?.innerText]
                  .filter(Boolean).join(' ')"""
            )
            if _dangerous_source_action(action_text):
                raise BrowserWorkerError(
                    "final upstream purchase, payment, cancellation, or refund action is blocked"
                )
        pages_before = set(session.context.pages)
        action_timeout = max(500, min(60_000, int(timeout_ms)))
        if action == "click":
            locator.click(timeout=action_timeout)
        elif action == "hover":
            locator.hover(timeout=action_timeout)
        elif action == "fill":
            locator.fill(str(value or ""), timeout=action_timeout)
        elif action == "press":
            locator.press(str(value or ""), timeout=action_timeout)
        elif action == "select":
            locator.select_option(str(value or ""), timeout=action_timeout)
        elif action == "check":
            locator.set_checked(bool(value), timeout=action_timeout)
        else:
            raise BrowserWorkerError("unsupported browser action")
        session.page.wait_for_timeout(500)
        new_pages = [page for page in session.context.pages if page not in pages_before and not page.is_closed()]
        opened_new_tab = False
        if new_pages:
            opened_new_tab = True
            for opened_page in new_pages:
                self._on_new_page(session, opened_page)
            session.page = new_pages[-1]
            # Wait briefly for a target="_blank" popup to leave about:blank and finish settling
            deadline = time.monotonic() + 2.5
            while session.page.url in {"", "about:blank"} and time.monotonic() < deadline:
                session.page.wait_for_timeout(100)
            try:
                session.page.wait_for_load_state("domcontentloaded", timeout=30_000)
            except Exception:
                pass
            self._settle_page(session.page)
        state = self._page_state(session, opened_new_tab=opened_new_tab)
        self._log_access(method=f"action:{action}", kind=session.kind, url=state["url"], allowed=True, session_id=session_id, selector=selector[:120], opened_new_tab=opened_new_tab)
        return state

    def screenshot(self, session_id: str, *, name: str, full_page: bool = False) -> dict[str, Any]:
        session = self._session(session_id)
        if not NAME_RE.fullmatch(name):
            raise BrowserWorkerError("screenshot name is invalid")
        directory = self.artifact_root / session_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{name}.png"
        serial = 2
        while target.exists():
            target = directory / f"{name}-{serial}.png"
            serial += 1
        session.page.screenshot(path=str(target), full_page=bool(full_page))
        return {
            "session_id": session_id,
            "path": str(target),
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "bytes": target.stat().st_size,
        }

    def capture_in_page_screenshot(
        self,
        session_id: str,
        *,
        state_id: str,
        full_page: bool = False,
    ) -> dict[str, Any]:
        """Capture a viewport screenshot of an in-page interactive state (modal/tab/drawer)
        alongside route evidence under `authorized-browser-export/routes/<state_id>.in-page.png`.
        """
        session = self._session(session_id)
        if not ROUTE_ID_RE.fullmatch(state_id):
            raise BrowserWorkerError("state_id is invalid")
        route_dir = self.artifact_root / "authorized-browser-export" / "routes"
        route_dir.mkdir(parents=True, exist_ok=True)
        target = route_dir / f"{state_id}.in-page.png"
        session.page.screenshot(path=str(target), full_page=bool(full_page))
        raw = target.read_bytes()
        return {
            "session_id": session_id,
            "state_id": state_id,
            "path": str(target.resolve()),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
        }

    def _asset_urls(self, session: BrowserSession, snapshot: dict[str, Any]) -> list[str]:
        urls = session.page.evaluate(
            r"""() => {
              const values = new Set(performance.getEntriesByType('resource').map(item => item.name));
              const add = (raw, base = location.href) => {
                if (!raw) return;
                const trimmed = String(raw).trim();
                if (!trimmed || trimmed.startsWith('data:') || trimmed.startsWith('blob:') || trimmed.startsWith('#')) return;
                try { values.add(new URL(trimmed, base).href); } catch (_) {}
              };
              for (const node of document.querySelectorAll('img[src],img[srcset],img[data-src],source[src],source[srcset],link[href],video[src],video[poster]')) {
                for (const name of ['src','data-src','href','poster']) add(node.getAttribute(name));
                const srcset = node.getAttribute('srcset');
                if (srcset) {
                  for (const part of srcset.split(',')) {
                    const candidate = part.trim().split(/\s+/)[0];
                    if (candidate) add(candidate);
                  }
                }
              }
              const cssUrlRe = /url\(\s*(['"]?)(.*?)\1\s*\)/gi;
              for (const sheet of document.styleSheets) {
                if (sheet.href) add(sheet.href);
                let rules;
                try { rules = sheet.cssRules; } catch (_) { continue; }
                const base = sheet.href || location.href;
                for (const rule of rules || []) {
                  const text = rule.cssText || '';
                  let match;
                  while ((match = cssUrlRe.exec(text)) !== null) {
                    add(match[2], base);
                  }
                }
              }
              // Explicitly harvest loaded FontFace URLs and stylesheet <link> tags
              for (const link of document.querySelectorAll('link[rel~="stylesheet"][href], link[as="font"][href], link[as="style"][href]')) {
                add(link.getAttribute('href'));
              }
              return [...values];
            }"""
        )
        urls.extend(snapshot.get("background_assets") or [])
        urls.extend(session.cached_assets.keys())
        return list(dict.fromkeys(str(item) for item in urls if isinstance(item, str)))

    def _capture_full_page_screenshot(
        self,
        session: BrowserSession,
        target_path: Path,
        *,
        max_height: int = 12_000,
    ) -> dict[str, Any]:
        """Capture a bounded full-page screenshot so below-the-fold sections have 1:1 visual ground truth."""
        try:
            dims = session.page.evaluate(
                "() => ({w: Math.max(document.documentElement.clientWidth || 1440, window.innerWidth || 1440), "
                "h: Math.max(document.documentElement.scrollHeight || 0, document.body ? document.body.scrollHeight : 0, window.innerHeight || 1000)})"
            )
            w = max(320, int(dims.get("w") or 1440))
            total_h = max(320, int(dims.get("h") or 1000))
            if total_h <= max_height:
                session.page.screenshot(path=str(target_path), full_page=True)
                captured_h = total_h
                truncated = False
            else:
                session.page.screenshot(
                    path=str(target_path),
                    full_page=True,
                    clip={"x": 0, "y": 0, "width": w, "height": max_height},
                )
                captured_h = max_height
                truncated = True
            return {
                "path": str(target_path),
                "width": w,
                "height": captured_h,
                "total_scroll_height": total_h,
                "truncated": truncated,
                "bytes": target_path.stat().st_size if target_path.exists() else 0,
            }
        except Exception as exc:
            return {"path": "", "error": str(exc)[:200]}

    def _extract_dom_and_style_manifest(
        self,
        session: BrowserSession,
        *,
        max_html_chars: int = 1_500_000,
        max_inline_css_chars: int = 400_000,
    ) -> tuple[str, dict[str, Any]]:
        """Extract sanitized rendered DOM HTML + stylesheet/webfont/iframe/shadow-DOM inventory for 1:1 reconstruction."""
        try:
            payload = session.page.evaluate(
                r"""({maxHtmlChars, maxInlineCssChars}) => {
                  const clone = document.documentElement.cloneNode(true);
                  // Strip scripts, noscripts, and sensitive form values
                  for (const node of clone.querySelectorAll('script, noscript')) {
                    node.remove();
                  }
                  for (const inp of clone.querySelectorAll('input, textarea')) {
                    const t = (inp.getAttribute('type') || '').toLowerCase();
                    if (t === 'password' || t === 'hidden') {
                      inp.removeAttribute('value');
                    }
                  }
                  let html = '<!doctype html>\n' + (clone.outerHTML || '');
                  const htmlTruncated = html.length > maxHtmlChars;
                  if (htmlTruncated) html = html.slice(0, maxHtmlChars);

                  const stylesheetUrls = [];
                  const inlineStyles = [];
                  let inlineCssLen = 0;
                  const fontFamilies = new Set();
                  const fontFaceUrls = new Set();
                  const cssUrlRe = /url\(\s*(['"]?)(.*?)\1\s*\)/gi;

                  for (const sheet of document.styleSheets) {
                    if (sheet.href) {
                      stylesheetUrls.push(sheet.href);
                    }
                    let rules;
                    try { rules = sheet.cssRules; } catch (_) { continue; }
                    const base = sheet.href || location.href;
                    let inlineBuf = '';
                    for (const rule of rules || []) {
                      const cssText = rule.cssText || '';
                      if (rule.type === 5) { // CSSRule.FONT_FACE_RULE
                        const famMatch = cssText.match(/font-family:\s*([^;]+)/i);
                        if (famMatch) fontFamilies.add(famMatch[1].trim().replace(/^['"]|['"]$/g, ''));
                        let m;
                        while ((m = cssUrlRe.exec(cssText)) !== null) {
                          if (m[2] && !m[2].startsWith('data:')) {
                            try { fontFaceUrls.add(new URL(m[2], base).href); } catch (_) {}
                          }
                        }
                      }
                      if (!sheet.href && inlineCssLen + inlineBuf.length < maxInlineCssChars) {
                        inlineBuf += cssText + '\n';
                      }
                    }
                    if (!sheet.href && inlineBuf) {
                      inlineStyles.push(inlineBuf);
                      inlineCssLen += inlineBuf.length;
                    }
                  }

                  // Inspect computed body/root tokens
                  const bodyStyle = document.body ? getComputedStyle(document.body) : null;
                  const rootStyle = getComputedStyle(document.documentElement);
                  const cssVars = {};
                  let varCount = 0;
                  for (const sheet of document.styleSheets) {
                    let rules;
                    try { rules = sheet.cssRules; } catch (_) { continue; }
                    for (const rule of rules || []) {
                      if (rule.selectorText === ':root' && rule.style) {
                        for (let i = 0; i < rule.style.length && varCount < 120; i++) {
                          const prop = rule.style[i];
                          if (prop && prop.startsWith('--')) {
                            cssVars[prop] = rule.style.getPropertyValue(prop).trim();
                            varCount++;
                          }
                        }
                      }
                    }
                  }

                  // Inventory visible iframes and Shadow DOM hosts
                  const iframes = [];
                  for (const fr of document.querySelectorAll('iframe')) {
                    const r = fr.getBoundingClientRect();
                    if (r.width < 10 || r.height < 10) continue;
                    let sameOrigin = false;
                    try { sameOrigin = Boolean(fr.contentDocument); } catch (_) {}
                    iframes.push({
                      src: fr.getAttribute('src') || '',
                      name: fr.getAttribute('name') || fr.id || '',
                      same_origin: sameOrigin,
                      bbox: { x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height) },
                    });
                    if (iframes.length >= 20) break;
                  }

                  const shadowHosts = [];
                  const allEls = document.querySelectorAll('*');
                  for (let i = 0; i < allEls.length && shadowHosts.length < 30; i++) {
                    const el = allEls[i];
                    if (el.shadowRoot) {
                      const r = el.getBoundingClientRect();
                      shadowHosts.push({
                        tag: el.tagName.toLowerCase(),
                        id: el.id || '',
                        class_hint: String(el.className || '').slice(0, 60),
                        child_count: el.shadowRoot.childElementCount || 0,
                        bbox: { x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height) },
                      });
                    }
                  }

                  return {
                    html,
                    html_truncated: htmlTruncated,
                    manifest: {
                      stylesheet_urls: [...new Set(stylesheetUrls)],
                      inline_style_blocks: inlineStyles,
                      font_families: [...fontFamilies],
                      font_face_urls: [...fontFaceUrls],
                      css_variables: cssVars,
                      body_font_family: bodyStyle ? bodyStyle.fontFamily : '',
                      body_background: bodyStyle ? bodyStyle.backgroundColor : '',
                      body_color: bodyStyle ? bodyStyle.color : '',
                      root_font_size: rootStyle ? rootStyle.fontSize : '',
                      iframes,
                      shadow_hosts: shadowHosts,
                    },
                  };
                }""",
                {"maxHtmlChars": max_html_chars, "maxInlineCssChars": max_inline_css_chars},
            )
            html = str((payload or {}).get("html") or "")
            manifest = dict((payload or {}).get("manifest") or {})
            manifest["html_chars"] = len(html)
            manifest["html_truncated"] = bool((payload or {}).get("html_truncated"))
            return html, manifest
        except Exception as exc:
            return "", {"error": str(exc)[:200], "stylesheet_urls": [], "font_face_urls": [], "iframes": [], "shadow_hosts": []}

    def _scroll_for_lazy_assets(self, session: BrowserSession, *, max_steps: int = 4) -> None:
        """Perform a bounded scroll sweep to hydrate lazy-loaded images and feeds, then return to top."""
        try:
            metrics = session.page.evaluate(
                "() => ({y: window.scrollY, h: window.innerHeight, total: document.documentElement.scrollHeight})"
            )
            orig_y = int(metrics.get("y") or 0)
            vh = max(300, int(metrics.get("h") or 900))
            total = int(metrics.get("total") or vh)
            if total <= vh + 120:
                return
            steps = min(max_steps, max(1, (total - vh + vh - 1) // vh))
            for step in range(1, steps + 1):
                target_y = min(total - vh, step * vh)
                session.page.evaluate("(y) => window.scrollTo(0, y)", target_y)
                session.page.wait_for_timeout(250)
            session.page.evaluate("(y) => window.scrollTo(0, y)", orig_y)
            session.page.wait_for_timeout(250)
        except Exception:
            pass

    def scroll_for_lazy_comments(self, session: BrowserSession, *, max_steps: int = 3) -> None:
        """Hydrate detail comments before DOM/XHR export, then restore viewport.

        Runs even on deep routes with scroll_lazy=False. Bounded bottom sweeps
        accommodate a growing comment section without chasing an infinite feed.
        No clicks, submissions, or changes to source request restrictions.
        """
        if not re.search(r'/(?:video|opus|detail)(?:/|$)', urllib.parse.urlsplit(session.page.url).path):
            return
        original = None
        try:
            original = session.page.evaluate('() => ({x: window.scrollX, y: window.scrollY})')
            for _ in range(max_steps):
                session.page.evaluate('''() => {
                    const comment = document.querySelector('#comment, #comments, #commentapp, .comment-container, bili-comments');
                    if (comment) comment.scrollIntoView({block: 'start', behavior: 'instant'});
                    else window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'});
                }''')
                session.page.wait_for_timeout(350)
                session.page.evaluate("() => window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'})")
                session.page.wait_for_timeout(350)
        except Exception:
            # Comment hydration is best effort, never a new route failure.
            pass
        finally:
            if original is not None:
                try:
                    session.page.evaluate("(p) => window.scrollTo({left: p.x, top: p.y, behavior: 'instant'})", original)
                except Exception:
                    pass

    def _write_asset_record(
        self,
        *,
        url: str,
        data: bytes,
        content_type: str,
        directory: Path,
        source: str,
    ) -> dict[str, Any]:
        suffix = mimetypes.guess_extension(content_type) or Path(urllib.parse.urlsplit(url).path).suffix
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", suffix or ""):
            suffix = ".bin"
        content_sha256 = hashlib.sha256(data).hexdigest()
        # Content-addressed cross-route shared asset pool: eliminates 80%+ duplicate CSS/logo/image copies
        pool_dir = directory.parent / "_shared_pool"
        pool_dir.mkdir(parents=True, exist_ok=True)
        pool_name = content_sha256[:24] + suffix.casefold()
        target = pool_dir / pool_name
        reused = target.is_file()
        if not reused:
            tmp = pool_dir / f".{pool_name}.{secrets.token_hex(4)}.tmp"
            tmp.write_bytes(data)
            try:
                os.replace(tmp, target)
            except OSError:
                tmp.unlink(missing_ok=True)
        return {
            "url": url,
            "path": str(target.resolve()),
            "contentType": content_type,
            "kind": (
                "stylesheet" if content_type == "text/css" else
                "image" if content_type.startswith("image/") else
                "font" if content_type.startswith("font/") or "font" in content_type else
                "other"
            ),
            "bytes": len(data),
            "sha256": content_sha256,
            "capture_source": source,
            "deduplicated": reused,
        }

    def _download_asset(
        self,
        url: str,
        directory: Path,
        *,
        max_bytes: int,
        referer: str = "",
        cached_assets: dict[str, dict[str, Any]] | None = None,
        cached_assets_norm: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        if _media_resource_url(url):
            return None
        cached = None
        if cached_assets and url in cached_assets:
            cached = cached_assets[url]
        elif cached_assets_norm:
            cached = cached_assets_norm.get(_normalize_asset_key(url))
        if cached is not None:
            data = cached.get("bytes") or b""
            content_type = str(cached.get("content_type") or "application/octet-stream").casefold()
            if data and len(data) <= max_bytes and not content_type.startswith(("audio/", "video/")):
                return self._write_asset_record(
                    url=url, data=data, content_type=content_type, directory=directory, source="browser_cache"
                )
        if not _public_asset_url(url):
            return None
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
            ),
            "Accept": "text/css,image/avif,image/webp,image/apng,image/*,font/*,*/*;q=0.1",
        }
        if referer and referer.startswith(("http://", "https://")):
            headers["Referer"] = referer
        request = urllib.request.Request(url, headers=headers)
        try:
            # Honor configured ambient HTTP(S) proxy for public external assets; SSRF to
            # loopback/private IPs is already rejected by _public_asset_url().
            opener = urllib.request.build_opener()
            with opener.open(request, timeout=8) as response:
                content_type = (response.headers.get_content_type() or "application/octet-stream").casefold()
                if not (
                    content_type.startswith(ASSET_CONTENT_PREFIXES)
                    or content_type in ASSET_CONTENT_TYPES
                ):
                    return None
                if content_type.startswith(("audio/", "video/")):
                    return None
                data = response.read(max_bytes + 1)
        except (OSError, urllib.error.URLError, ValueError):
            return None
        if not data or len(data) > max_bytes:
            return None
        return self._write_asset_record(
            url=url, data=data, content_type=content_type, directory=directory, source="http_fallback"
        )

    def _extract_inline_svgs(self, session: BrowserSession, *, max_svgs: int = 120) -> list[dict[str, Any]]:
        """Extract deduplicated, standalone official inline <svg> logos & UI icons from live DOM."""
        raw_items = session.page.evaluate(
            r"""({maxSvgs}) => {
              const out = [];
              const nodes = document.querySelectorAll('svg');
              const classifyZone = (el) => {
                if (el.closest('header, [class*="header"], [class*="topbar"], [id*="header"]')) return 'header';
                if (el.closest('nav, [role="navigation"]')) return 'nav';
                if (el.closest('[class*="player"], [class*="video-stage"], video')) return 'player';
                if (el.closest('[class*="toolbar"], [class*="action-bar"], [role="toolbar"]')) return 'toolbar';
                if (el.closest('footer, [class*="footer"]')) return 'footer';
                if (el.closest('article, [class*="card"]')) return 'card';
                return 'main';
              };
              const resolveSvgMarkup = (svg) => {
                const clone = svg.cloneNode(true);
                // Resolve local <use href="#symId"> into standalone vector markup when possible
                const uses = [...clone.querySelectorAll('use')];
                for (const u of uses) {
                  const ref = u.getAttribute('href') || u.getAttribute('xlink:href') || '';
                  if (ref.startsWith('#') && ref.length > 1) {
                    const sym = document.getElementById(ref.slice(1));
                    if (sym) {
                      if (!clone.getAttribute('viewBox') && sym.getAttribute('viewBox')) {
                        clone.setAttribute('viewBox', sym.getAttribute('viewBox'));
                      }
                      const g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
                      g.innerHTML = sym.innerHTML;
                      u.replaceWith(g);
                    }
                  }
                }
                return clone.outerHTML || '';
              };
              for (const svg of nodes) {
                const style = getComputedStyle(svg);
                if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') <= 0.01) {
                  continue;
                }
                const rect = svg.getBoundingClientRect();
                if (rect.width < 8 || rect.height < 8 || rect.width > 600 || rect.height > 400) continue;
                if (!svg.querySelector('path,circle,rect,polygon,polyline,line,ellipse,use')) continue;
                const markup = resolveSvgMarkup(svg);
                if (!markup || markup.length > 24000) continue;
                const host = svg.closest('a,button,[role="button"],li,div') || svg.parentElement;
                const label = String(
                  svg.getAttribute('aria-label')
                  || host?.getAttribute?.('aria-label')
                  || host?.getAttribute?.('title')
                  || host?.innerText
                  || ''
                ).replace(/\s+/g, ' ').trim().slice(0, 60);
                const cls = typeof svg.className === 'string' ? svg.className : (svg.getAttribute('class') || '');
                out.push({
                  zone: classifyZone(svg),
                  label,
                  class_hint: cls.slice(0, 80),
                  viewBox: svg.getAttribute('viewBox') || '',
                  width: Math.round(rect.width),
                  height: Math.round(rect.height),
                  svg: markup,
                });
                if (out.length >= maxSvgs * 4) break;
              }
              return out;
            }""",
            {"maxSvgs": max_svgs},
        )
        deduped: dict[str, dict[str, Any]] = {}
        for item in raw_items or []:
            raw_svg = str(item.get("svg") or "")
            cleaned = re.sub(r"<!--.*?-->", "", raw_svg, flags=re.S)
            cleaned = re.sub(r'\s+data-webanything-[a-z0-9-]+="[^"]*"', "", cleaned)
            cleaned = re.sub(r'\s+data-v-[a-z0-9-]+="[^"]*"', "", cleaned)
            cleaned = re.sub(r'\s+data-pointer="[^"]*"', "", cleaned)
            cleaned = re.sub(r'\s+(?:t|p-id)="\d+"', "", cleaned)
            cleaned = re.sub(r'\s+xmlns:xlink="[^"]*"', "", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if not cleaned:
                continue
            digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:20]
            if digest in deduped:
                deduped[digest]["occurrence_count"] += 1
                continue
            if len(deduped) >= max_svgs:
                break
            path_sig_matches = re.findall(r'd="([^"]{8,48})', cleaned)
            deduped[digest] = {
                "id": digest,
                "zone": item.get("zone") or "main",
                "label": _sanitize_text(item.get("label") or "", limit=60),
                "class_hint": _sanitize_text(item.get("class_hint") or "", limit=80),
                "viewBox": str(item.get("viewBox") or ""),
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "occurrence_count": 1,
                "path_prefixes": path_sig_matches[:4],
                "svg": cleaned,
            }
        zone_rank = {"header": 0, "nav": 1, "toolbar": 2, "player": 3, "card": 4, "main": 5, "footer": 6}
        return sorted(
            deduped.values(),
            key=lambda x: (zone_rank.get(x["zone"], 9), -x["occurrence_count"], -x["width"]),
        )

    def capture(
        self,
        session_id: str,
        *,
        route_id: str,
        max_actions: int = 200,
        max_assets: int = 250,
        max_asset_bytes: int = 8_000_000,
        scroll_lazy: bool = True,
    ) -> dict[str, Any]:
        session = self._session(session_id)
        if session.kind != "source":
            raise BrowserWorkerError("only source sessions can produce authorized capture bundles")
        if not ROUTE_ID_RE.fullmatch(route_id):
            raise BrowserWorkerError("route_id is invalid")
        route_dir = self.artifact_root / "authorized-browser-export" / "routes"
        asset_dir = self.artifact_root / "authorized-browser-export" / "assets" / route_id
        shared_pool_dir = asset_dir.parent / "_shared_pool"
        route_dir.mkdir(parents=True, exist_ok=True)
        shared_pool_dir.mkdir(parents=True, exist_ok=True)
        if scroll_lazy:
            self._scroll_for_lazy_assets(session)
        self.scroll_for_lazy_comments(session)
        self._settle_page(session.page, networkidle_ms=1_200, post_ms=150)
        snapshot = session.page.evaluate(
            SNAPSHOT_SCRIPT,
            {"routeId": route_id, "maxActions": max_actions, "privateSelectors": []},
        )
        captured_source_url = _validate_url(
            session.page.url,
            kind="source",
            seed_url=self.source_url,
            extra_allowed_hosts=self.extra_allowed_hosts,
        )
        sub_meta = subdomain_info(captured_source_url, seed_url=self.source_url)
        mapped_local_route = canonical_local_route(captured_source_url, seed_url=self.source_url)
        auth_redirected = is_auth_redirect(captured_source_url)
        snapshot.update(
            {
                "source_url": captured_source_url,
                "source_host": sub_meta["source_host"],
                "seed_host": sub_meta["seed_host"],
                "is_subdomain": sub_meta["is_subdomain"],
                "subdomain_label": sub_meta["subdomain_label"],
                "canonical_local_route": mapped_local_route,
                "auth_redirect_detected": auth_redirected,
                "title": session.page.title(),
                "captured_at_epoch": time.time(),
                "source_auth_persisted": False,
            }
        )
        screenshot_path = route_dir / f"{route_id}.source-visible.png"
        session.page.screenshot(path=str(screenshot_path), full_page=False)
        full_screenshot_path = route_dir / f"{route_id}.source-full.png"
        full_shot_meta = self._capture_full_page_screenshot(session, full_screenshot_path)
        dom_html, style_manifest = self._extract_dom_and_style_manifest(session)
        dom_snapshot_path = route_dir / f"{route_id}.dom.html"
        style_manifest_path = route_dir / f"{route_id}.styles.json"
        if dom_html:
            dom_snapshot_path.write_text(dom_html, encoding="utf-8")
        assets: list[dict[str, Any]] = []
        cached_snapshot = dict(session.cached_assets)
        cached_norm = {_normalize_asset_key(k): v for k, v in cached_snapshot.items()}
        asset_urls_raw = self._asset_urls(session, snapshot)
        # Ensure discovered stylesheets and @font-face font URLs are prioritized for 1:1 visual fidelity
        priority_urls = list(style_manifest.get("stylesheet_urls") or []) + list(style_manifest.get("font_face_urls") or [])
        asset_urls = list(dict.fromkeys(priority_urls + asset_urls_raw))[:max_assets]
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(asset_urls)))) as pool:
            futures = [
                pool.submit(
                    self._download_asset,
                    url,
                    asset_dir,
                    max_bytes=max_asset_bytes,
                    referer=captured_source_url,
                    cached_assets=cached_snapshot,
                    cached_assets_norm=cached_norm,
                )
                for url in asset_urls
            ]
            for future in futures:
                record = future.result()
                if record is not None:
                    assets.append(record)
        assets.sort(key=lambda item: item["url"])
        # Flush persisted non-stylesheet blobs from session RAM so subsequent routes in a multi-page
        # crawl always capture 100% of their live Chromium CSS, font, and image payloads.
        for k in [
            ck
            for ck, cv in list(session.cached_assets.items())
            if str(cv.get("content_type") or "") != "text/css"
        ]:
            removed = session.cached_assets.pop(k, None)
            if removed:
                session.cached_asset_bytes = max(0, session.cached_asset_bytes - len(removed.get("bytes") or b""))
        asset_cache_hits = sum(1 for item in assets if item.get("capture_source") == "browser_cache")
        asset_fallback_fetches = sum(1 for item in assets if item.get("capture_source") == "http_fallback")
        asset_dedup_hits = sum(1 for item in assets if item.get("deduplicated"))
        stylesheet_count = sum(1 for item in assets if item.get("kind") == "stylesheet")
        font_count = sum(1 for item in assets if item.get("kind") == "font")
        snapshot_path = route_dir / f"{route_id}.json"
        bundle_path = route_dir / f"{route_id}.assets.json"
        svg_bundle_path = route_dir / f"{route_id}.svgs.json"
        xhr_path = route_dir / f"{route_id}.xhr.json"
        xhr_summary_path = route_dir / f"{route_id}.xhr-summary.json"
        xhr_entries = list(session.cached_xhr)
        xhr_summary = _summarize_xhr_entities(xhr_entries)
        inline_svgs = self._extract_inline_svgs(session)
        snapshot["full_screenshot"] = full_shot_meta
        snapshot["dom_snapshot_path"] = str(dom_snapshot_path) if dom_html else ""
        snapshot["style_manifest_path"] = str(style_manifest_path)
        snapshot["iframe_count"] = len(style_manifest.get("iframes") or [])
        snapshot["shadow_host_count"] = len(style_manifest.get("shadow_hosts") or [])
        _atomic_json(snapshot_path, snapshot)
        _atomic_json(bundle_path, {"schema_version": 1, "assets": assets})
        _atomic_json(
            style_manifest_path,
            {
                "schema_version": 1,
                "source_url": captured_source_url,
                "canonical_local_route": mapped_local_route,
                "stylesheet_downloaded_count": stylesheet_count,
                "font_downloaded_count": font_count,
                **style_manifest,
            },
        )
        _atomic_json(
            svg_bundle_path,
            {
                "schema_version": 1,
                "source_url": captured_source_url,
                "canonical_local_route": mapped_local_route,
                "svg_count": len(inline_svgs),
                "svgs": inline_svgs,
            },
        )
        _atomic_json(xhr_path, {"schema_version": 1, "source_url": captured_source_url, "responses": xhr_entries})
        _atomic_json(xhr_summary_path, xhr_summary)
        self._log_access(
            method="capture",
            kind=session.kind,
            url=_safe_navigation_url(captured_source_url),
            allowed=True,
            session_id=session_id,
            route_id=route_id,
            asset_count=len(assets),
            stylesheet_count=stylesheet_count,
            font_count=font_count,
            inline_svg_count=len(inline_svgs),
            iframe_count=len(style_manifest.get("iframes") or []),
            shadow_host_count=len(style_manifest.get("shadow_hosts") or []),
            asset_cache_hits=asset_cache_hits,
            asset_fallback_fetches=asset_fallback_fetches,
            xhr_count=len(xhr_entries),
            xhr_entity_collections=xhr_summary["entity_collection_count"],
            action_count=len(snapshot.get("actions") or []),
            screenshot_path=str(screenshot_path),
            full_screenshot_path=full_shot_meta.get("path", ""),
        )
        return {
            "session_id": session_id,
            "route_id": route_id,
            "source_url": _safe_navigation_url(captured_source_url),
            "canonical_local_route": mapped_local_route,
            "is_subdomain": sub_meta["is_subdomain"],
            "subdomain_label": sub_meta["subdomain_label"],
            "auth_redirect_detected": auth_redirected,
            "snapshot_path": str(snapshot_path),
            "screenshot_path": str(screenshot_path),
            "full_screenshot_path": full_shot_meta.get("path", ""),
            "dom_snapshot_path": str(dom_snapshot_path) if dom_html else "",
            "style_manifest_path": str(style_manifest_path),
            "asset_bundle_path": str(bundle_path),
            "svg_bundle_path": str(svg_bundle_path),
            "xhr_bundle_path": str(xhr_path),
            "xhr_summary_path": str(xhr_summary_path),
            "asset_count": len(assets),
            "stylesheet_count": stylesheet_count,
            "font_count": font_count,
            "inline_svg_count": len(inline_svgs),
            "iframe_count": len(style_manifest.get("iframes") or []),
            "shadow_host_count": len(style_manifest.get("shadow_hosts") or []),
            "asset_cache_hits": asset_cache_hits,
            "asset_fallback_fetches": asset_fallback_fetches,
            "asset_dedup_hits": asset_dedup_hits,
            "xhr_count": len(xhr_entries),
            "xhr_entity_collections": xhr_summary["entity_collection_count"],
            "action_count": len(snapshot.get("actions") or []),
            "source_auth_persisted": False,
        }

    def logs(self, session_id: str) -> dict[str, Any]:
        session = self._session(session_id)
        return {
            "session_id": session_id,
            "console_errors": session.console_errors,
            "requests": session.requests,
            "blocked_requests": session.blocked_requests,
        }

    def close_session(self, session_id: str) -> dict[str, Any]:
        session = self._session(session_id)
        if session.owns_context:
            session.context.close()
        else:
            for page in reversed(session.owned_pages):
                try:
                    page.close()
                except Exception:
                    pass
        self.sessions.pop(session_id, None)
        return {"session_id": session_id, "closed": True}


class WorkerHTTPServer(HTTPServer):
    worker: BrowserWorker
    token: str


class WorkerHandler(BaseHTTPRequestHandler):
    server: WorkerHTTPServer

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _send(self, status: int, value: Any) -> None:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _authorized(self) -> bool:
        return secrets.compare_digest(
            self.headers.get("Authorization", ""), f"Bearer {self.server.token}"
        )

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send(200, {"status": "ok", "sessions": len(self.server.worker.sessions)})
            return
        if not self._authorized():
            self._send(401, {"error": "unauthorized"})
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 1_000_000:
                raise BrowserWorkerError("request body is too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise BrowserWorkerError("request body must be a JSON object")
            worker = self.server.worker
            if self.path == "/v1/open":
                result = worker.open_session(
                    kind=str(body.get("kind") or ""), url=str(body.get("url") or ""),
                    width=int(body.get("width") or 1920), height=int(body.get("height") or 992),
                )
            elif self.path == "/v1/goto":
                result = worker.goto(str(body.get("session_id") or ""), str(body.get("url") or ""))
            elif self.path == "/v1/snapshot":
                result = worker.snapshot(
                    str(body.get("session_id") or ""),
                    max_actions=int(body.get("max_actions") or 200),
                    include_offscreen=bool(body.get("include_offscreen")),
                )
            elif self.path == "/v1/ask":
                result = worker.ask(
                    str(body.get("session_id") or ""),
                    question=str(body.get("question") or ""),
                    max_actions=int(body.get("max_actions") or 200),
                    max_matches=int(body.get("max_matches") or 30),
                )
            elif self.path == "/v1/action":
                result = worker.action(
                    str(body.get("session_id") or ""), action=str(body.get("action") or ""),
                    selector=str(body.get("selector") or ""), value=body.get("value"),
                )
            elif self.path == "/v1/screenshot":
                result = worker.screenshot(
                    str(body.get("session_id") or ""), name=str(body.get("name") or ""),
                    full_page=bool(body.get("full_page")),
                )
            elif self.path == "/v1/capture":
                result = worker.capture(
                    str(body.get("session_id") or ""), route_id=str(body.get("route_id") or ""),
                    max_actions=int(body.get("max_actions") or 200),
                    max_assets=int(body.get("max_assets") or 250),
                    max_asset_bytes=int(body.get("max_asset_bytes") or 8_000_000),
                    scroll_lazy=bool(body.get("scroll_lazy", True)),
                )
            elif self.path == "/v1/tabs":
                result = worker.list_tabs(str(body.get("session_id") or ""))
            elif self.path == "/v1/switch-tab":
                result = worker.switch_tab(str(body.get("session_id") or ""), int(body.get("index", 0)))
            elif self.path == "/v1/close-tab":
                idx = body.get("index")
                result = worker.close_tab(
                    str(body.get("session_id") or ""),
                    int(idx) if idx is not None else None,
                )
            elif self.path == "/v1/logs":
                result = worker.logs(str(body.get("session_id") or ""))
            elif self.path == "/v1/close":
                result = worker.close_session(str(body.get("session_id") or ""))
            else:
                self._send(404, {"error": "not_found"})
                return
            self._send(200, result)
        except (BrowserWorkerError, ValueError, TypeError) as exc:
            self._send(400, {"error": str(exc)})
        except Exception as exc:  # Playwright errors are returned without a traceback or secret state.
            self._send(500, {"error": _sanitize_text(exc, limit=2_000)})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the loopback WebAnything browser worker")
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--storage-state", required=True)
    parser.add_argument("--artifact-root", required=True)
    parser.add_argument("--ready-file", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--visible", action="store_true")
    parser.add_argument(
        "--cdp-url",
        help="Loopback CDP endpoint for an explicitly authorized local Chrome session",
    )
    parser.add_argument(
        "--allow-source-non-read",
        action="store_true",
        help=(
            "Allow non-GET source requests in an explicitly authorized CDP session; final "
            "purchase, payment, cancellation, and refund controls remain blocked"
        ),
    )
    parser.add_argument(
        "--block-source-network",
        action="store_true",
        help="Hard-reject all source sessions/navigations for offline ablation arms",
    )
    parser.add_argument("--access-log", help="Append structured JSONL browser access audit records")
    parser.add_argument("--stage-label", default="", help="Stage identifier recorded in access log")
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        help="Additional authorized source host/domain or *.domain.com wildcard (repeatable)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.host not in {"127.0.0.1", "::1", "localhost"}:
        raise SystemExit("browser worker must bind to loopback")
    ready_file = Path(args.ready_file).expanduser().resolve()
    ready_file.parent.mkdir(parents=True, exist_ok=True)
    worker = BrowserWorker(
        source_url=args.source_url,
        storage_state=Path(args.storage_state),
        artifact_root=Path(args.artifact_root),
        headless=not args.visible,
        cdp_url=args.cdp_url,
        allow_source_non_read=args.allow_source_non_read,
        block_source_network=args.block_source_network,
        access_log=Path(args.access_log) if args.access_log else None,
        stage_label=args.stage_label,
        extra_allowed_hosts=args.allow_host,
    )
    token = secrets.token_urlsafe(32)
    server = WorkerHTTPServer((args.host, args.port), WorkerHandler)
    server.worker = worker
    server.token = token
    host, port = server.server_address[:2]
    _atomic_json(
        ready_file,
        {
            "schema_version": 1,
            "url": f"http://{host}:{port}",
            "token": token,
            "pid": os.getpid(),
            "storage_state_persisted": False,
            "browser_session_mode": (
                "authorized_local_browser" if args.cdp_url else "isolated_playwright"
            ),
        },
    )
    ready_file.chmod(0o600)
    previous_term = signal.getsignal(signal.SIGTERM)

    def stop_worker(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_worker)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        server.server_close()
        worker.close()
        ready_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
