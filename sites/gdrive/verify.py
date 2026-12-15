"""Drive integration tests on a private runtime copy. Invoke with python verify.py."""

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

import db as store
from app import app

sandbox = tempfile.TemporaryDirectory(prefix="drive-test-")
store.DB = db = Path(sandbox.name) / "app.db"
seed = store.SEED
store.reset()
server = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


checks = []


def ok(s):
    print(s, flush=True)
    checks.append(s)


def sql(q):
    with sqlite3.connect(db) as c:
        return c.execute(q).fetchone()[0]


with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 1440, "height": 1000})
    page.set_default_timeout(3500)
    errors = []
    outside = []
    page.on(
        "request",
        lambda r: outside.append(r.url) if not r.url.startswith((url, "blob:", "data:")) else None,
    )
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append([r.url, r.status]) if r.status >= 400 else None)

    def nav(path):
        page.goto(url + "/drive/" + path)

    def click(sel):
        page.locator(sel).first.click()

    def choose(s):
        page.locator("#popup").get_by_text(s, exact=True).click()

    def action(id, s):
        click(f'[data-id="{id}"] [data-do=more]')
        choose(s)

    def reset():
        h = page.request.post(url + "/_reset").json()["runtime_sha256"]
        assert h == sha(seed) == sha(db)

    reset()
    nav("my-drive")
    assert page.request.get(url + "/_health").json() == {"ok": True, "site_id": "gdrive"}
    initial = sql("select sum(size) from catalog where owner=1")
    click("#new")
    choose("New folder")
    page.fill("dialog input", "Atlas")
    click("dialog .primary")
    page.wait_for_selector('.filename a[title="Atlas"]')
    page.reload()
    click('.filename a[title="Atlas"]')
    page.wait_for_selector(".crumbs")
    assert "Atlas" in page.inner_text(".crumbs")
    ok("Create and navigate folder")
    for label, sel, value in [
        ("Google Docs", "#paper", "Launch notes"),
        ("Google Sheets", '[aria-label="A1"]', "42"),
        ("Google Slides", "#headline", "Chapter I"),
    ]:
        click("#new")
        choose(label)
        page.wait_for_selector(sel)
        page.fill("#title", "Atlas " + label)
        page.fill(sel, value)
        click("[data-do=save]")
        page.wait_for_selector("#snack")
        page.reload()
        expect(page.locator("#title")).to_have_value("Atlas " + label)
        if sel == "#paper":
            expect(page.locator(sel)).to_have_text(value)
        else:
            expect(page.locator(sel)).to_have_value(value)
        click("[data-do=exit]")
        page.wait_for_selector(".crumbs")
        ok(label + " create edit save reload")
    with page.expect_file_chooser() as chooser:
        click("#new")
        choose("File upload")
    chooser.value.set_files({"name": "study.txt", "mimeType": "text/plain", "buffer": b"Run 92"})
    page.wait_for_selector('[title="study.txt"]')
    page.reload()
    assert sql("select sum(size) from catalog where owner=1") > initial
    click('[title="study.txt"]')
    expect(page.locator("#text")).to_have_value("Run 92")
    with page.expect_download() as result:
        click("[data-do=download]:visible")
    assert result.value.path().read_bytes() == b"Run 92"
    ok("Upload, quota and byte-exact download")
    nav("my-drive")
    action(5, "Add to Starred")
    page.wait_for_selector('[data-id="5"] .starredOn')
    nav("starred")
    action(5, "Remove from Starred")
    page.wait_for_selector('[data-id="5"]', state="detached")
    page.reload()
    assert not page.locator('[data-id="5"]').count()
    ok("Star and unstar")
    nav("my-drive")
    action(5, "Rename")
    page.fill("dialog input", "New costs")
    click("dialog .primary")
    page.wait_for_selector('[title="New costs"]')
    action(5, "Share")
    page.fill("dialog input", "reader@example.org")
    page.select_option("dialog [name=role]", "Viewer")
    click("dialog .primary")
    page.wait_for_selector('[data-id="5"] .shared')
    page.reload()
    action(5, "Share")
    expect(page.locator('[data-email="reader@example.org"]')).to_have_value("Viewer")
    page.select_option("dialog [data-email]", "Commenter")
    click("dialog .primary")
    page.wait_for_load_state("networkidle")
    assert sql("select role from permissions where item=5") == "Commenter"
    ok("Rename and change collaborator role")
    action(5, "Make a copy")
    page.wait_for_selector('[title="Copy of New costs"]')
    action(5, "Move to")
    page.select_option("dialog select", "3")
    click("dialog .primary")
    page.wait_for_selector('[data-id="5"]', state="detached")
    nav("folders/3")
    page.wait_for_selector('[title="New costs"]')
    click('[data-id="5"] .owner')
    click("[data-do=details]")
    page.fill("#drawer textarea", "Quarterly spend")
    click("[data-do=description]")
    page.wait_for_selector("#snack")
    click("[data-do=Activity]")
    expect(page.locator("#drawer")).to_contain_text("moved to Benchmarks")
    ok("Copy, nested move, details and activity")
    page.fill(".searchbar input", "Quarterly spend")
    page.press(".searchbar input", "Enter")
    page.wait_for_url("**/search?*")
    page.wait_for_selector('[title="New costs"]')
    click("[data-do=grid]")
    page.wait_for_selector(".tiles")
    page.reload()
    page.wait_for_selector(".tiles")
    click("[data-do=list]")
    page.wait_for_selector(".labels")
    ok("Search and view preference reload")
    action(5, "Move to trash")
    page.wait_for_selector('[data-id="5"]', state="detached")
    nav("trash")
    action(5, "Restore")
    page.wait_for_selector('[data-id="5"]', state="detached")
    nav("folders/3")
    page.wait_for_selector('[data-id="5"]')
    nav("trash")
    click("[data-do=empty]")
    click("dialog .primary")
    page.wait_for_selector(".blank")
    page.reload()
    assert sql("select count(*) from items where state='trash'") == 0
    ok("Trash, restore and empty trash")
    nav("file/5")
    expect(page.locator("[aria-label=D6]")).to_have_value("1396")
    page.fill("[aria-label=B2]", "10")
    page.press("[aria-label=B2]", "Enter")
    expect(page.locator("[aria-label=D2]")).to_have_value("15")
    nav("file/6")
    click("[data-do=addslide]")
    page.fill("#headline", "Milestones")
    click("[data-do=save]")
    page.wait_for_selector("#snack")
    page.reload()
    expect(page.locator("#pages")).to_contain_text("Milestones")
    ok("Recalculate SUM and insert slide")
    for i in [7, 8]:
        nav("file/" + str(i))
        page.wait_for_selector("#pdf[width], #picture")
        click("[data-do=rotate]")
        click("[data-do=notes]")
        page.fill("#notes textarea", "Rotate page")
        click("[data-do=save]")
        page.wait_for_selector("#snack")
        page.reload()
        assert sql("select rotation from contents where item=" + str(i)) == 90
        expect(page.locator("#notes textarea")).to_have_value("Rotate page")
    ok("Render PDF and image with persisted rotation and notes")
    nav("home")
    click("[data-do=tasks]")
    click("[data-task]")
    page.wait_for_selector("#drawer s")
    page.reload()
    click("[data-do=tasks]")
    expect(page.locator("[data-task]")).to_be_checked()
    ok("Task checkbox persisted")
    nav("settings")
    click('[data-setting=theme][value="Dark"]')
    page.wait_for_selector("html[data-theme=Dark]")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "Dark")
    ok("Dark appearance persisted")
    nav("file/4")
    click("[data-action=star]")
    page.wait_for_selector("[data-action=star][aria-pressed=false]")
    page.reload()
    expect(page.locator("[data-action=star]")).to_have_attribute("aria-pressed", "false")
    nav("spam")
    action(14, "Not spam")
    page.wait_for_selector(".blank")
    nav("shared-with-me")
    page.wait_for_selector('[data-id="14"]')
    nav("home")
    click("[data-filter=type]")
    choose("Spreadsheets")
    page.wait_for_url("**/search?type=sheet")
    assert (
        page.locator(".entry").count() >= 2
        and page.locator(".entry").count() == page.locator(".entry .sheet").count()
    )
    ok("Star from editor, recover spam and filter from home")
    assert not errors and not outside, (errors, outside)
    assert sha(db) != sha(seed)
    page.goto("about:blank")
    reset()
    assert sql("pragma integrity_check") == "ok"
    ok("No external requests or runtime errors; post-reset hash matches")
    Path(os.environ.get("DRIVE_REPORT", "gdrive_smoke.json")).write_text(
        json.dumps(
            {
                "checks": checks,
                "errors": errors,
                "external": outside,
                "seed": sha(seed),
                "runtime": sha(db),
            },
            indent=2,
        )
    )
    b.close()

server.shutdown()
sandbox.cleanup()
