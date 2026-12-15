from flask import request, redirect, render_template, abort


def install(app, get_conn):
    @app.before_request
    def require_account():
        if request.path.startswith(('/static/', '/accounts/', '/_')) or request.path.startswith(('/policies/', '/support/accounts','/about')):
            return
        with get_conn() as c:
            signed = c.execute('SELECT signed_in FROM session_status').fetchone()[0]
        if not signed:
            if request.path.startswith(('/api/', '/media/')):
                abort(401)
            return redirect('/accounts/v3/signin/identifier')

    @app.get('/accounts/v3/signin/identifier')
    def identifier():
        return render_template('identifier.html')

    @app.get('/accounts/SignOutOptions')
    def chooser():
        with get_conn() as c:
            state = c.execute('SELECT * FROM session_status').fetchone()
            return render_template('accounts.html', state=state)

    @app.post('/accounts/signout')
    def signout():
        with get_conn() as c:
            c.execute("UPDATE session_status SET signed_in=0")
        return redirect('/accounts/v3/signin/identifier',303)

    @app.post('/accounts/locale')
    def locale():
        lang=request.form.get('lang')
        page=request.form.get('origin','/accounts/SignOutOptions')
        with get_conn() as c:
            topic = c.execute('SELECT parent FROM help_documents WHERE route=?',(page,)).fetchone()
            if not c.execute('SELECT 1 FROM languages WHERE page=? AND code=?',(topic[0] if topic else page,'en' if lang=='en-US' else lang)).fetchone():
                abort(400)
            c.execute('UPDATE session_status SET locale=?',(lang,))
        return redirect(page,303)
