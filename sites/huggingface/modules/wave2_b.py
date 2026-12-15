from flask import request,render_template,g,redirect,abort
from .surfaces import register

def install(app,get_conn):
    register(app,['/IndexTeam','/discuss','/mariagrandury','/meta-llama','/learn','/pricing','/tasks'],'community')
    @app.route('/subscribe/pro',methods=['GET','POST'])
    @app.route('/contact/sales',methods=['GET','POST'])
    def contact():
        category=request.path
        if request.method=='POST':
            get_conn().execute('insert into requests(category,actor,detail) values(?,?,?)',
                               (category,g.me['handle'],request.form.get('detail','PRO')))
            return redirect(category)
        return render_template('plans.html',contact=category.endswith('sales'),submitted=get_conn().execute(
            'select * from requests where category=? and actor=? order by id desc limit 1',(category,g.me['handle'])).fetchone())

    @app.get('/references/<key>')
    def citation(key):
        record=get_conn().execute('select * from sources where key=?',(key,)).fetchone()
        if not record:abort(404)
        return render_template('citation.html',record=record)
