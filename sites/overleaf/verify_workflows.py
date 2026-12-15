"""Browser regression on a private, disposable database."""

import hashlib
import io
import logging
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

import db


def verify(base):
    seed = db.SEED.read_bytes()
    runtime = db.DB

    def sql(query, *args):
        with closing(sqlite3.connect(runtime)) as c:
            return c.execute(query, args).fetchall()

    errors = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(3800)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "request",
            lambda r: errors.append(r.url) if not r.url.startswith(base) else None,
        )
        page.on(
            "response",
            lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None,
        )

        def go(path):
            page.goto(base + path)

        def reset():
            r = page.request.post(base + "/_reset").json()
            assert (
                seed == runtime.read_bytes()
                and r["runtime_sha256"] == hashlib.sha256(seed).hexdigest()
            )

        def btn(name):
            page.get_by_role("button", name=name, exact=True).first.click()

        def click(s):
            page.locator(s).first.click()

        def fill(s, v):
            page.locator(s).first.fill(v)

        def submit(v):
            fill("dialog input", v)
            click("dialog .green")
            expect(page.locator("dialog")).not_to_be_visible()

        def seen(s):
            expect(page.get_by_text(s, exact=True).first).to_be_visible()

        reset()
        go("/project")
        btn("Essential cookies only")
        btn("New project")
        btn("Blank project")
        submit("Compiler test")
        page.wait_for_url("**/project/*")
        path = page.url.split(base)[1]
        pid = path.split("/")[-1]
        seen("main.tex")
        click(".CodeMirror")
        page.keyboard.press("ControlOrMeta+a")
        src = r"""\documentclass{article}
    \title{Working paper}
    \author{River}
    \begin{document}
    \maketitle
    \begin{abstract}Findings\end{abstract}
    \section{Discovery}
    \subsection{Ideas}
    \textbf{Success} \emph{Evidence} \cite{missing}
    \begin{equation}x^2 = \frac{1}{2}\end{equation}
    \begin{itemize}\item A\item B\end{itemize}
    \begin{table}\begin{tabular}{ll}Z & Y \\ X & W\end{tabular}\end{table}
    \end{document}"""
        page.keyboard.insert_text(src)
        seen("Saved")
        assert sql("select content from files where project=?", pid)[0][0] == src
        btn("Recompile")
        expect(page.locator("#pages h1")).to_have_text("Working paper")
        seen("Discovery")
        seen("Success")
        seen("Evidence")
        assert (
            page.locator("#pages .katex").count()
            and page.locator("#pages td").count() == 4
        )
        btn("Logs and output files")
        seen("Undefined citation: missing")
        click("#drawer [title=Close]")
        page.reload()
        seen("Working paper")
        print("New project, autosave, compile, math, table, warnings, reload passed")
        btn("Add files")
        btn("New folder")
        submit("sections")
        click('.file:has-text("sections") button:last-child')
        btn("New file")
        submit("chapter.tex")
        click(".CodeMirror")
        page.keyboard.insert_text("Version one")
        seen("Saved")
        btn("Recompile")
        expect(page.locator("#recompile")).to_be_enabled()
        click(".file.active button:last-child")
        btn("Rename")
        submit("methods.tex")
        click(".CodeMirror")
        page.keyboard.insert_text("Version two")
        seen("Saved")
        btn("History")
        click('.note button:has-text("Restore")')
        # Restore navigates after the pending writes have finished. The old
        # file tree can still contain main.tex while that request is in flight.
        with page.expect_navigation(wait_until="load"):
            click("dialog .green")
        seen("main.tex")
        page.reload()
        assert sql(
            "select content from files where project=? and name='chapter.tex'", pid
        ) == [("Version one",)]
        btn("Add files")
        btn("Upload file")
        page.set_input_files(
            "#upload",
            dict(
                name="works.bib",
                mimeType="text/plain",
                buffer=b"@book{works, title={Book}}",
            ),
        )
        seen("works.bib")
        z = zipfile.ZipFile(
            io.BytesIO(page.request.get(base + path + "/download").body())
        )
        assert z.read("sections/chapter.tex") == b"Version one" and z.read(
            "works.bib"
        ).startswith(b"@book")
        click(".file.active button:last-child")
        btn("Delete")
        click("dialog .green")
        expect(page.locator("#tree")).not_to_contain_text("works.bib")
        assert page.request.get(base + path + "/output.pdf").body().startswith(b"%PDF")
        print("Folder, file CRUD, restore, upload, ZIP, PDF passed")
        btn("Review")
        fill("#drawer textarea", "Check this note")
        btn("Comment")
        seen("Check this note")
        page.reload()
        btn("Review")
        seen("Check this note")
        btn("Resolve")
        btn("Show resolved")
        seen("Reopen")
        click("#drawer [title=Close]")
        btn("Share")
        fill("dialog [type=email]", "peer@local.invalid")
        click("dialog .green")
        expect(page.locator("#members")).to_contain_text("peer@local.invalid")
        page.reload()
        btn("Share")
        expect(page.locator("#members")).to_contain_text("peer@local.invalid")
        page.select_option("#sharing", "View")
        expect(page.locator("#shareLink")).to_be_visible()
        link = page.locator("#shareLink").input_value()
        assert "View only" in page.request.get(link).text()
        page.select_option("#sharing", "Off")
        expect(page.locator("#shareLink")).not_to_be_visible()
        assert page.request.get(link).status == 404
        print("Review, sharing and link revocation passed")
        go("/project")
        row = 'tr[data-id="' + pid + '"] '

        def action(name):
            page.hover(row.strip())
            click(row + '[title="' + name + '"]')

        action("Rename")
        submit("Final article")
        seen("Final article")
        action("Tags")
        submit("Weekly")
        seen("Weekly")
        page.reload()
        seen("Weekly")
        action("Make a copy")
        submit("Archive copy")
        seen("Archive copy")
        action("Archive")
        expect(page.locator(row.strip())).to_have_count(0)
        go("/project/archived")
        action("Unarchive")
        expect(page.locator(row.strip())).to_have_count(0)
        go("/project")
        action("Trash")
        click("dialog .green")
        expect(page.locator(row.strip())).to_have_count(0)
        go("/project/trashed")
        action("Restore")
        expect(page.locator(row.strip())).to_have_count(0)
        go("/project")
        seen("Final article")
        click(row + "input")
        click("tr[data-id=sample-paper] input")
        click('#batch button:has-text("Tags")')
        assert page.locator("dialog input[type=checkbox]").evaluate(
            "(e)=>e.indeterminate"
        )
        fill("dialog input[name=new]", "Research")
        click("dialog .green")
        seen("Research")
        assert sql(
            "select name,count(*) from tags join project_tags on tags.id=tag group by name order by name"
        ) == [("Research", 2), ("Weekly", 1)]
        page.reload()
        expect(page.locator(row + "input")).to_be_checked()
        go("/project/tag/1")
        expect(page.locator("tbody tr")).to_have_count(1)
        go("/project/sample-paper")
        btn("Check writing")
        seen("Writing suggestions")
        click("#drawer [title=Close]")
        btn("Insert citation")
        click("dialog .green")
        seen("Saved")
        assert (
            sql(
                "select content from files where project='sample-paper' and name='main.tex'"
            )[0][0].count(r"\cite{shannon1948}")
            == 2
        )
        btn("Bold")
        btn("Italic")
        click('[title="Insert equation"]')
        seen("Saved")
        text = sql(
            "select content from files where project='sample-paper' and name='main.tex'"
        )[0][0]
        assert r"\textbf{\emph{" in text and text.count(r"\begin{equation}") == 2
        go("/library")
        btn("Add reference")
        for key, value in [
            ("title", "Short notes"),
            ("author", "Taylor"),
            ("year", "2026"),
            ("key", "notes26"),
        ]:
            fill("dialog [name=" + key + "]", value)
        click("dialog .green")
        seen("Short notes")
        click('.reference:has-text("Short notes") button')
        expect(page.get_by_text("Short notes", exact=True)).to_have_count(0)
        go("/project/trashed")
        btn("References (1)")
        seen("Short notes")
        click('#refs button:has-text("Restore")')
        go("/library")
        seen("Short notes")
        print(
            "Dashboard lifecycle, mixed tag selection, toolbar and reference library passed"
        )
        go("/gallery")
        fill("[name=q]", "Modern Simple")
        btn("Search")
        click("article a")
        template_url = page.url
        template = template_url.removeprefix(base)
        original, filename, pages = sql(
            "select source,filename,pages from templates join template_documents "
            "using(path) where path=? and name='Modern Simple CV'", template
        )[0]
        assert pages == 2 and r"\section*{Degrees}" in original
        btn("View Source")
        expect(page.locator("#modalViewSource")).to_be_visible()
        assert page.locator("#modalViewSource code").inner_text() == original
        page.keyboard.press("Escape")
        expect(page.locator("dialog")).not_to_be_visible()
        published = (db.ROOT / "static" / "documents" / filename).read_bytes()
        assert published.startswith(b"%PDF")
        assert page.request.get(template_url + ".pdf").body() == published
        btn("Open as Template")
        submit("CV from template")
        page.wait_for_url("**/project/*")
        seen("main.tex")
        cv_id = page.url.rsplit("/", 1)[-1]
        main_query = "select content from files where project=? and name='main.tex'"
        assert sql(main_query, cv_id) == [(original,)]
        images = page.locator("#pages img.published-page")
        expect(images).to_have_count(pages)
        images.evaluate_all("imgs => Promise.all(imgs.map(i => i.decode()))")
        assert page.request.get(page.url + "/output.pdf").body() == published

        # The captured CV calls this section Degrees. Rename just that section
        # to test the change from the published PDF to the editable preview.
        edited = original.replace(r"\section*{Degrees}", r"\section*{Education}", 1)
        click("#code .CodeMirror")
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.insert_text(edited)
        seen("Saved")
        assert sql(main_query, cv_id) == [(edited,)]
        btn("Recompile")
        expect(page.locator("#pages h2", has_text="Education")).to_be_visible()
        expect(images).to_have_count(0)
        page.reload()
        expect(page.locator("#pages h2", has_text="Education")).to_be_visible()
        assert "Education" in page.locator("#pages").inner_text()
        go("/project")
        click(".side button.item")
        btn("Log out")
        page.wait_for_url("**/login")
        go("/project")
        seen("Log in")
        btn("Log in")
        page.wait_for_url("**/project")
        go("/user/settings")
        fill("#profile input[name=first]", "Jordan")
        btn("Update")
        seen("Account updated")
        page.reload()
        assert page.input_value("#profile input[name=first]") == "Jordan"
        assert seed != runtime.read_bytes()
        reset()
        assert page.request.get(base + "/_health").json() == {
            "site_id": "overleaf",
            "ok": True,
        }
        assert sql("PRAGMA integrity_check") == [("ok",)]
        assert sql("PRAGMA foreign_key_check") == []
        assert not errors, errors
        print(
            "Gallery, log out, log in, reset passed. SHA256",
            hashlib.sha256(seed).hexdigest(),
        )


if __name__ == "__main__":
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with TemporaryDirectory() as temp:
        db.DB = Path(temp) / "test.db"
        from app import app

        with make_server("127.0.0.1", 0, app, threaded=True) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                verify(f"http://127.0.0.1:{server.server_port}")
            finally:
                server.shutdown()
                thread.join()
