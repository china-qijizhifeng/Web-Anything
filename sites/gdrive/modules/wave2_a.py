from flask import abort, render_template, redirect


def install(app, get_conn):
    core = app.extensions["drive"]

    @app.get("/")
    @app.get("/drive/folders/<int:parent>")
    def workspace(page=None, parent=None):
        if page == 'plans':
            return redirect('/one/plans')
        with get_conn() as c:
            ctx = core.context(c)
            page = page or ("my-drive" if parent else ctx["p"]["start"])
            if page not in core.PAGES:
                abort(404)
            crumbs = core.chain(c, parent)
            if crumbs:
                page = ("computers" if crumbs[0]["source"] == "Computer"
                        else "shared-with-me" if crumbs[0]["owner"] != 1 else "my-drive")
            items, order = core.listing(c, page, parent, ctx["p"])
            return render_template("drive.html", page=page, parent=parent,
                                   year=str(core.BASELINE.year), crumbs=crumbs,
                                   title=crumbs[-1]["name"] if crumbs else ctx["nav"].get(page,core.PAGES[page]),
                                   items=items, order=order, **ctx)

    for key in core.PAGES:
        app.add_url_rule("/drive/"+key, "drive_"+key, workspace, defaults={"page":key})
