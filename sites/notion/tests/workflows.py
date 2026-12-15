"""Run with Python and Playwright. Uses a disposable copy, never the active workspace."""

import hashlib
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def exercise(url, seed, runtime):
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        p = b.new_page(viewport={"width": 1440, "height": 1000})
        p.set_default_timeout(6000)
        bad = []
        p.on("pageerror", lambda e: bad.append(str(e)))
        p.on(
            "request",
            lambda r: bad.append(r.url) if not r.url.startswith(url) else None,
        )
        p.on(
            "response",
            lambda r: bad.append((r.status, r.url)) if r.status >= 400 else None,
        )

        def go(path):
            p.goto(url + path)

        def do(action):
            p.locator('[data-do="' + action + '"]:visible').first.click()

        def reload():
            p.wait_for_timeout(380)
            p.reload()

        def ok(label):
            print(label, p.url, bad, flush=True)
            assert not bad

        def waiturl(path):
            p.wait_for_url(url + path)

        p.request.post(url + "/_reset")
        try:
            go("/")
            do("new:私人")
            waiturl("/p/11")
            p.locator("#title").press_sequentially("New design notes")
            p.reload()
            expect(p.locator("#title")).to_have_text("New design notes")
            p.locator(".editable").first.fill("Opening text")
            p.locator(".editable").first.press("End")
            p.keyboard.press("Enter")
            p.keyboard.press("/")
            do("replace:1,todo")
            p.locator("#b1 .editable").fill("Complete the review")
            p.locator("[data-todo]").check()
            reload()
            expect(p.locator("[data-todo]")).to_be_checked()
            expect(p.locator("#title")).to_have_text("New design notes")
            p.locator(".paper").hover()
            do("icon")
            do("setIcon:📚")
            do("cover")
            do("setCover:sea")
            reload()
            expect(p.locator(".banner")).to_be_visible()
            do("block:1")
            do("up:1")
            reload()
            expect(p.locator("#b0 .editable")).to_have_text("Complete the review")
            ok("editor")
            do("comments")
            p.locator("textarea").fill("Please review")
            p.locator("form .blue").click()
            expect(p.locator("article")).to_contain_text("Please review")
            do("close")
            do("share")
            p.locator("form input").fill("陈默")
            p.locator("form .blue").click()
            expect(p.locator(".notice")).to_contain_text("陈默")
            do("published")
            p.locator('a[href="/published/11"]').click()
            waiturl("/published/11")
            assert not p.locator("[contenteditable=true]").count()
            go("/p/11")
            do("share")
            do("published")
            expect(p.locator("[data-do=published]")).to_have_text("发布")
            assert p.request.get(url + "/published/11").status == 404
            do("close")
            do("menu:11")
            do("history")
            p.locator('[data-do^="version:"]').last.click()
            p.locator('[data-do^="revert:"]').click()
            expect(p.locator("#title")).to_be_empty()
            ok("comments/share/version")
            go("/p/3")
            do("newItem:0")
            p.locator("#itemForm [name=title]").fill("Memory profiles")
            p.locator("#itemForm [name=assignee]").fill("Lin")
            p.locator("#itemForm [name=due]").fill("2026-12-19")
            p.locator("#itemForm .blue").click()
            reload()
            expect(p.locator(".board")).to_contain_text("Memory profiles")
            p.locator('[data-card="0,8"]').drag_to(p.locator('[data-lane="0,2"]'))
            reload()
            expect(p.locator('[data-lane="0,2"]')).to_contain_text("Memory profiles")
            do("view:0,table")
            p.locator('[data-cell="0,8,tag"]').fill("ML")
            p.locator('[data-cell="0,8,status"]').select_option("进行中")
            do("view:0,calendar")
            reload()
            expect(p.locator(".calendar")).to_contain_text("Memory profiles")
            do("view:0,gallery")
            reload()
            expect(p.locator(".cards")).to_contain_text("ML")
            do("peek:0,8")
            expect(p.locator("[name=assignee]")).to_have_value("Lin")
            do("close")
            p.keyboard.press("Meta+k")
            p.locator("#query").fill("Memory profiles")
            p.locator("#results a").last.click()
            expect(p.locator("#itemForm [name=title]")).to_have_value("Memory profiles")
            ok("views/search")
            go("/p/5")
            do("menu:5")
            do("duplicate:5")
            waiturl("/p/12")
            do("favorite:12")
            expect(p.locator("header .gold")).to_be_visible()
            do("menu:12")
            do("trash:12")
            waiturl("/trash")
            do("restore:12")
            waiturl("/p/12")
            expect(p.locator('main a[href="/p/13"]')).to_be_visible()
            go("/settings")
            p.locator("[name=theme]").select_option("深色")
            p.locator("form .blue").click()
            expect(p.locator("body")).to_have_class("dark")
            do("switch")
            do("switchTo:2")
            waiturl("/")
            expect(p.locator("#title")).to_have_text("视觉设计规范")
            ok("tree/settings")
            do("switch")
            do("switchTo:1")
            expect(p.locator("#title")).to_contain_text("Atlas Search")
            go("/templates")
            do("template:2")
            expect(p.locator("#title")).to_have_text("会议记录")
            do("menu:15")
            do("rename:15")
            p.locator("[role=dialog] input").fill("Weekly notes")
            p.locator("[role=dialog] .blue").click()
            expect(p.locator("#title")).to_have_text("Weekly notes")
            do("menu:15")
            do("child:15")
            waiturl("/p/16")
            p.locator("#title").fill("Block catalog")
            for index, kind in enumerate(
                (
                    "paragraph",
                    "h1",
                    "h2",
                    "h3",
                    "bullet",
                    "number",
                    "toggle",
                    "callout",
                    "quote",
                    "code",
                    "divider",
                    "database",
                ),
                1,
            ):
                do("append")
                do(f"add:{index},{kind}")
                if kind != "divider":
                    p.locator(f"#b{index} .editable").first.fill(kind + " text")
            do("fold:7")
            p.locator("[data-key=detail]").fill("Toggle body")
            reload()
            expect(p.locator("[data-key=detail]")).to_have_text("Toggle body")
            expect(p.locator("#b12 .db")).to_be_visible()
            do("block:10")
            do("del:10")
            reload()
            expect(p.locator(".block.code")).to_have_count(0)
            ok("templates/rename/child/blocks")
            with sqlite3.connect(runtime) as c:
                assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
                assert not c.execute("pragma foreign_key_check").fetchall()
                assert (
                    c.execute("select count(*) from versions where page=16").fetchone()[
                        0
                    ]
                    > 10
                )
                assert c.execute(
                    "select status,tag from items where title='Memory profiles'"
                ).fetchone() == ("进行中", "ML")
                assert (
                    c.execute("select parent from pages where id=16").fetchone()[0]
                    == 15
                )
            assert seed.read_bytes() != runtime.read_bytes()
        finally:
            print("bad", bad)
            p.request.post(url + "/_reset")
            b.close()
            assert seed.read_bytes() == runtime.read_bytes()
            print("reset", hashlib.sha256(runtime.read_bytes()).hexdigest())


def main():
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as directory:
        seed = root / "instance_seed/seed.db"
        runtime = Path(directory) / "app.db"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        code = """import sys,db
db.LIVE=db.Path(sys.argv[1])
from app import app
app.run(host='127.0.0.1',port=int(sys.argv[2]))"""
        with subprocess.Popen(
            [sys.executable, "-c", code, str(runtime), str(port)], cwd=root
        ) as server:
            try:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("application stopped")
                    try:
                        with urlopen(url + "/_health", timeout=1) as r:
                            if r.status == 200:
                                break
                    except OSError:
                        time.sleep(0.05)
                exercise(url, seed, runtime)
            finally:
                server.terminate()


if __name__ == "__main__":
    main()
