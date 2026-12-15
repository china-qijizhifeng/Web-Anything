"""Exercise the actual HTML controls on a temporary runtime DB."""

import json
import logging
import tempfile
import threading
from hashlib import sha256
from pathlib import Path

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

import db
from app import app

REPO = "/EvolvingLMMs-Lab/lmms-eval"


def verify(page, base):
    page.set_default_timeout(4000)
    errors = []
    page.on(
        "request",
        lambda r: errors.append(r.url) if not r.url.startswith(base + "/") else None,
    )
    page.on(
        "response",
        lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None,
    )
    page.on("pageerror", lambda e: errors.append(str(e)))

    def go(path):
        assert page.goto(base + path).status == 200

    def click(selector):
        page.locator(selector).click()
        page.wait_for_load_state()

    def check(text):
        page.reload()
        assert text in page.locator("body").inner_text(), (text, page.url)

    def sql(query):
        con = db.connect()
        try:
            return con.execute(query).fetchone()[0]
        finally:
            con.close()

    seed = sha256(db.SEED.read_bytes()).hexdigest()
    assert page.request.get(base + "/_health").json() == {
        "ok": True,
        "site_id": "github",
    }
    for title, path in [
        ("home", "/"),
        ("main_detail_or_editor", REPO),
        ("secondary_view", "/new"),
        ("issues", "/issues"),
        ("pr", "/pulls"),
        ("notes", "/notifications"),
        ("explore", "/explore"),
    ]:
        go(path)
        page.evaluate("document.fonts.ready")
        assert page.evaluate("Array.from(document.images).every(i=>i.naturalWidth>0)")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=db.LIVE.parent / f"github_verify_{title}.png")
    go("/")
    click(".searchbtn")
    page.fill("#search input", "lmms-eval")
    page.press("#search input", "Enter")
    check("lmms-eval")
    for kind, q, text in [
        ("issues", "Empty input", "validation report"),
        ("code", "argparse", "cli.py"),
        ("users", "octomori", "Alex Mori"),
    ]:
        go("/search?type=" + kind + "&q=" + q)
        check(text)
    go(REPO)
    click('[action$="/manage/star"] button')
    check("Starred")
    click('[action$="/manage/watch"] button')
    check("Unwatch")
    click('[action$="/manage/fork"] button')
    check("Forked from")
    assert page.url.endswith("/octomori/lmms-eval")
    click('.fileline a[href$="/lmms_eval"]')
    click('.fileline a[href$="cli.py"]')
    assert page.locator("pre.source span").count() > 2
    click('[title="Edit this file"]')
    page.fill(".editor", 'print("hello from the fork")')
    page.fill("[name=message]", "Update fork CLI")
    click("main .green")
    check("hello from the fork")
    click('[data-open="detach"]')
    click("#detach form button:first-child")
    page.reload()
    assert sql("SELECT count(*) FROM repos WHERE parent=7") == 0
    go(REPO + "/blob/main/lmms_eval/cli.py")
    check("size=16")
    go(REPO)
    click(".controls .left summary")
    click('.branch-choice[href$="/dev"]')
    click('.fileline a[href$="/lmms_eval"]')
    click('.fileline a[href$="cli.py"]')
    check("size=32")
    go(REPO + "/issues")
    click("main a.green")
    page.fill("[name=title]", "Preserve timestamp offsets")
    page.fill("[name=body]", "The last frame is duplicated.")
    page.check("[name=label][value=bug]")
    page.check("[name=assign]")
    click("main button.green")
    check("Preserve timestamp offsets")
    page.fill("textarea", "Reproduced in the second clip.")
    click("button[value=comment]")
    check("Reproduced in the second clip.")
    click("button[value=close]")
    check("Reopen issue")
    click("button[value=reopen]")
    check("Close issue")
    go(REPO + "/issues?label=bug")
    check("Preserve timestamp offsets")
    go("/issues/assigned")
    check("Preserve timestamp offsets")
    go(REPO + "/pulls")
    click('main a[href$="/pull/2"]')
    click('a[href$="/pull/2/files"]')
    check("size=32")
    page.fill("textarea", "Verified the tail batch.")
    page.select_option("[name=verdict]", "Approve")
    click("button[value=comment]")
    check("Verified the tail batch.")
    click("button[value=merge]")
    check("Merged")
    check("size=32")
    go(REPO + "/blob/main/lmms_eval/cli.py")
    check("size=32")
    go(REPO + "/actions")
    click("main section .box a:first-child")
    click("main form button")
    check("Attempt 2")
    check("All source checks passed")
    go(REPO + "/releases")
    click("main .green")
    page.fill("[name=tag]", "v0.8.0")
    page.fill("[name=title]", "Batched evaluation")
    click("main button.green")
    check("Batched evaluation")
    go("/notifications")
    page.check("#all")
    click("#bulk [value=read]")
    page.reload()
    assert not sql("SELECT count(*) FROM notifications WHERE seen=0")
    go("/new")
    page.fill("[name=name]", "signal-kit")
    page.fill("[name=description]", "Time series exploration")
    page.check("[name=readme]")
    click("main .green")
    check("Time series exploration")
    assert page.locator(".markdown h1").inner_text() == "signal-kit"
    go("/")
    check("octomori/signal-kit")
    go("/octomori/signal-kit/branches")
    page.fill("[name=branch]", "guide")
    click("main .green")
    click('main a[href*="/new/guide"]')
    page.fill("[name=path]", "guide.md")
    page.fill(".editor", "# Signal processing")
    click("main .green")
    check("Signal processing")
    go("/octomori/signal-kit/compare")
    page.fill("[name=title]", "Add signal guide")
    click("main .green")
    check("Add signal guide")
    click("button[value=merge]")
    go("/octomori/signal-kit/blob/main/guide.md")
    check("Signal processing")
    go("/settings/profile")
    page.fill("[name=name]", "River Stone")
    click("main .green")
    go("/octomori")
    check("River Stone")
    assert sql("SELECT state FROM threads WHERE repo=7 AND number=2") == "merged"
    assert sql("SELECT count(*) FROM comments WHERE author='octomori'") == 2
    assert sql("PRAGMA integrity_check") == "ok"
    assert sha256(db.LIVE.read_bytes()).hexdigest() != seed
    for method in ["post", "get"]:
        result = getattr(page.request, method)(base + "/_reset").json()
        assert (
            result["runtime_sha256"] == seed
            and db.LIVE.read_bytes() == db.SEED.read_bytes()
        )
    assert not errors, errors
    print(json.dumps(dict(status="passed", reset_sha256=seed, errors=errors)))


if __name__ == "__main__":
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory(dir=db.ROOT / "instance") as td, sync_playwright() as pw:
        db.LIVE = Path(td) / "app.db"
        db.reset()
        server = make_server("127.0.0.1", 0, app)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=True)
        try:
            verify(
                browser.new_page(viewport=dict(width=1440, height=1000)),
                f"http://127.0.0.1:{server.server_port}",
            )
        finally:
            browser.close()
            server.shutdown()
            server.server_close()
