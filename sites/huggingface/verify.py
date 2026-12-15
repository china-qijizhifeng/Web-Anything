"""Exercise the packaged site in a throwaway workspace without touching the user's runtime."""

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import Error, expect, sync_playwright

ROOT = Path(__file__).resolve().parent
MODEL = "/deepseek-ai/DeepSeek-V4.1-Flash-1214"
DATA = "/datasets/harness-hub/UltraTerminal"
SPACE = "/spaces/baidu/Unlimited-SVG"
PAPER = "/papers/2612.18501"


def exercise(site, base, pw):
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.set_default_timeout(4000)
    errors = []
    checks = []
    page.on(
        "request",
        lambda r: errors.append(r.url) if not r.url.startswith((base + "/", "data:", "blob:")) else None,
    )
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append([r.status, r.url]) if r.status >= 400 else None)
    page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
    api = page.request
    for i in range(50):
        try:
            if api.get(base + "/_health").json() == {"ok": True, "site_id": "huggingface"}:
                break
        except Error:
            time.sleep(0.1)
    else:
        raise RuntimeError("Server startup failed")
    live = site / "instance/app.db"
    seed = site / "instance_seed/seed.db"
    original = seed.read_bytes()
    assert live.read_bytes() == original

    def goto(path):
        assert page.goto(base + path).status == 200

    def click(selector):
        page.locator(selector).first.click()

    def assert_reload(selector, text):
        expect(page.locator(selector).first).to_contain_text(text)
        page.reload()
        expect(page.locator(selector).first).to_contain_text(text)

    goto("/")
    assert_reload(".leftnav", "demo-user")
    page.fill(".global input", "UltraTerminal")
    click("#suggest a")
    assert page.url == base + DATA
    click('a:has-text("Data Studio")')
    expect(page.locator("tbody tr")).to_have_count(10)
    click("[data-next]")
    expect(page.locator("td").first).to_have_text("11")
    page.fill('[placeholder="Search rows"]', "Masterminds")
    click("tbody tr")
    expect(page.locator("dialog[open]")).to_contain_text("Masterminds")
    checks.append("global search and Dataset Viewer")
    goto("/models")
    click('a[href*="pipeline_tag=text-generation"]')
    click('a[href*="library=transformers"]')
    assert "text-generation" in page.url and "transformers" in page.url
    assert page.locator(".gridlist article").count() > 0
    checks.append("combined task and library")
    for path in (MODEL, DATA, SPACE):
        goto(path)
        click("[data-action=like]")
        assert_reload("[data-action=like]", "Liked")
        click("[data-action=save]")
        assert_reload("[data-action=save]", "Bookmarked")
        if path == MODEL:
            click("[data-open=snippet]")
            expect(page.locator("#snippet")).to_be_visible()
            page.keyboard.press("Escape")
        click('.repotabs a:has-text("Files")')
        click('.filelist a:has-text("README.md")')
        assert page.locator("#file").inner_text()
        click('.repotabs a:has-text("Community")')
        click('a:has-text("New discussion")')
        page.fill("[name=title]", "Version question")
        page.fill("textarea", "Which revision?")
        click('button:has-text("Create discussion")')
        assert_reload("main", "Which revision?")
        page.fill("textarea", "Revision confirmed")
        click('form button:has-text("Comment")')
        assert_reload("main", "Revision confirmed")
        click('button:has-text("Close discussion")')
        assert_reload("main", "Closed")
        click('button:has-text("Reopen discussion")')
        assert_reload("main", "Open")
        checks.append(path + " files, engagement, discussions")
    goto(SPACE)
    page.fill("[name=prompt]", "Aurora")
    click(".console button")
    assert_reload(".consolebody", "Aurora")
    expect(page.locator(".consolebody svg")).to_be_visible()
    checks.append("Space run history")
    goto("/papers")
    click(".paper-vote")
    assert_reload(".paper-vote", "23")
    goto(PAPER)
    page.fill("textarea", "Research question")
    click('button:has-text("Comment")')
    assert_reload("main", "Research question")
    checks.append("paper vote and comment")
    for route, path in [
        ("/new", "/demo-user/atlas"),
        ("/new-dataset", "/datasets/demo-user/atlas"),
        ("/new-space", "/spaces/demo-user/atlas"),
    ]:
        goto(route)
        page.fill("[name=name]", "atlas")
        page.fill("textarea", "Original description")
        click("main button.black")
        assert page.url == base + path, page.url
        assert_reload("main", "atlas")
        goto(path + "/tree/main")
        click('a:has-text("README.md")')
        click('a:has-text("Edit file")')
        page.fill("textarea", "# A revised card")
        click('button:has-text("Commit changes")')
        click('a:has-text("README.md")')
        assert_reload("pre#file", "A revised card")
        click('summary:has-text("History")')
        click('a[href*="revision="]')
        assert_reload("pre#file", "Original description")
        checks.append(route + " with file history")
    goto("/datasets/demo-user/atlas/edit/main/data/train.jsonl")
    page.fill("textarea", '{"id":1,"label":"planet"}\n{"id":2,"label":"star"}')
    click('button:has-text("Commit changes")')
    goto("/datasets/demo-user/atlas/viewer")
    assert_reload("tbody", "planet")
    checks.append("new dataset JSONL")
    goto("/collections/new")
    page.fill("input[name=name]", "My list")
    click("main button.black")
    goto(MODEL)
    click("[data-open=collect]")
    click("#collect form button")
    assert_reload("main", "DeepSeek-V4.1-Flash-1214")
    goto("/new-bucket")
    page.fill("input[name=name]", "research")
    click("main button.black")
    goto(MODEL)
    click("[data-open=bucket]")
    click("#bucket form button")
    assert_reload("main", "config.json")
    checks.append("collection membership and bucket copy")
    goto("/settings/profile")
    page.fill("[name=name]", "Researcher")
    click('button:has-text("Save profile")')
    goto("/demo-user")
    assert_reload("main", "Researcher")
    goto("/demo-user?tab=saved")
    assert_reload("main", "UltraTerminal")
    goto("/")
    assert_reload("main", "atlas")
    goto("/notifications")
    click('button:has-text("Mark all as read")')
    goto("/")
    assert_reload(".leftnav", "Inbox (0)")
    click("main [data-pref=theme]")
    page.wait_for_selector("html.dark")
    page.reload()
    expect(page.locator("html")).to_have_class("dark")
    click('summary[aria-label="User menu"]')
    click('button:has-text("Log out")')
    assert_reload("header", "Log in")
    checks.append("settings, profile, notifications, theme and logout")
    assert api.post(base + "/action/like", form={"path": MODEL}).status == 403
    assert original != live.read_bytes()
    with sqlite3.connect(live) as c:
        counts = {
            k: c.execute("select count(*) from " + k).fetchone()[0]
            for k in ["discussions", "comments", "reactions", "events", "runs", "revisions", "copies"]
        }
        assert counts["discussions"] == 3 and counts["comments"] == 7
        assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert c.execute("pragma foreign_key_check").fetchall() == []
    for method in (api.post, api.get):
        res = method(base + "/_reset").json()
        assert original == live.read_bytes() == seed.read_bytes()
        assert res["runtime_sha256"] == hashlib.sha256(original).hexdigest()
    goto("/")
    assert_reload(".leftnav", "demo-user")
    checks.append("signed-out write denied, reset bytes, identity restored")
    widths = {}
    page.set_viewport_size({"width": 390, "height": 844})
    for path in [
        "/",
        MODEL,
        DATA,
        SPACE,
        "/models",
        "/datasets",
        "/papers",
        "/spaces",
        "/settings/profile",
        "/new",
    ]:
        goto(path)
        page.evaluate("document.fonts.ready")
        widths[path] = page.evaluate("document.documentElement.scrollWidth")
    browser.close()
    print(
        json.dumps(
            dict(checks=checks, counts_before_reset=counts, mobile_widths=widths, errors=errors, **res),
            indent=2,
        )
    )
    assert not errors and max(widths.values()) <= 390


def main():
    with tempfile.TemporaryDirectory() as td, sync_playwright() as pw:
        site = Path(td) / "hub"
        shutil.copytree(ROOT, site, ignore=shutil.ignore_patterns("instance", "__pycache__"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        proc = subprocess.Popen(
            [sys.executable, "app.py"],
            cwd=site,
            env=dict(os.environ, PORT=str(port)),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            exercise(site, "http://127.0.0.1:" + str(port), pw)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    main()
