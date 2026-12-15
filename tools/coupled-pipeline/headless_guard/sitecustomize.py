"""Opt-in headless-only Playwright guard for unattended coupled-pipeline runs.

When ``WEBANYTHING_FORCE_HEADLESS=1`` is set and this directory is prepended to
``PYTHONPATH``, any ``BrowserType.launch(...)`` call inside Builder/Verifier
subprocesses is forced to ``headless=True`` and strips desktop-app ``channel``
overrides (such as ``channel="chrome"``) that activate macOS AppKit bundles and
steal user window focus.
"""

from __future__ import annotations

import os


def _install_headless_guard() -> None:
    if os.environ.get("WEBANYTHING_FORCE_HEADLESS") != "1":
        return

    def _sanitize_kwargs(kwargs: dict) -> dict:
        cleaned = dict(kwargs)
        cleaned["headless"] = True
        ch = str(cleaned.get("channel") or "").strip().lower()
        if ch in {"chrome", "chrome-beta", "chrome-dev", "chrome-canary", "msedge", "msedge-beta", "msedge-dev", "msedge-canary"}:
            cleaned.pop("channel", None)
        return cleaned

    try:
        from playwright.sync_api import BrowserType as SyncBrowserType

        if not getattr(SyncBrowserType.launch, "_webanything_headless_guarded", False):
            _orig_sync_launch = SyncBrowserType.launch

            def _guarded_sync_launch(self, *args, **kwargs):
                return _orig_sync_launch(self, *args, **_sanitize_kwargs(kwargs))

            _guarded_sync_launch._webanything_headless_guarded = True  # type: ignore[attr-defined]
            SyncBrowserType.launch = _guarded_sync_launch  # type: ignore[method-assign]
    except Exception:
        pass

    try:
        from playwright.async_api import BrowserType as AsyncBrowserType

        if not getattr(AsyncBrowserType.launch, "_webanything_headless_guarded", False):
            _orig_async_launch = AsyncBrowserType.launch

            async def _guarded_async_launch(self, *args, **kwargs):
                return await _orig_async_launch(self, *args, **_sanitize_kwargs(kwargs))

            _guarded_async_launch._webanything_headless_guarded = True  # type: ignore[attr-defined]
            AsyncBrowserType.launch = _guarded_async_launch  # type: ignore[method-assign]
    except Exception:
        pass


_install_headless_guard()
