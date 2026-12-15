"""UI counts and empty states only. The example projects below are original local fixtures."""
import db


def apply_seed(conn):
    conn.executescript("""
    CREATE TABLE project_shells(
        repo INTEGER PRIMARY KEY REFERENCES repos, branches INTEGER, history INTEGER,
        baseline INTEGER, branch_base INTEGER, release_base INTEGER,
        can_admin INTEGER, custom_fields INTEGER, show_languages INTEGER);
    CREATE TABLE project_invites(
        repo INTEGER REFERENCES repos, login TEXT REFERENCES users,
        PRIMARY KEY(repo,login));
    CREATE TABLE project_lists(
        repo INTEGER REFERENCES repos, title TEXT NOT NULL, PRIMARY KEY(repo,title));
    """)
    # Preserve the original main tree under an additional ref when editing the
    # sample directory layout. Existing commits and the development ref stay intact.
    shapes = {
        "china-qijizhifeng/NexGarden": (2,87,1,1,1),
        "china-qijizhifeng/ic-skills": (1,4,0,1,1),
        "china-qijizhifeng/yicloud-skill": (46,82,1,1,1),
        "sxy1499894281/Digital-Society-World": (4,104,1,0,1),
        "sxy1499894281/dsw-hub": (1,66,1,0,1),
        "octomori/homepage": (1,2,1,0,1),
        "octomori/NexSight-paper": (1,4,1,0,0),
        "octomori/road-crack-inspection": (0,0,1,0,0),
    }
    sql = conn.execute
    for slug,(branches,history,admin,custom,languages) in shapes.items():
        rid,bid=sql("""SELECT r.id,b.id FROM repos r JOIN branches b ON r.id=b.repo
                 WHERE r.owner||'/'||r.name=? AND b.name='main'""",(slug,)).fetchone()
        name=slug.split('/')[1]
        def add(path,body,message):
            db.commit(conn,bid,path,body,message,db.ME,db.DATE)

        def select_examples(names):
            db.branch(conn,rid,'examples',bid)
            for path, in sql("SELECT path FROM files WHERE branch=?",(bid,)).fetchall():
                if path.split('/')[0] not in names:
                    sql("DELETE FROM files WHERE branch=? AND path=?",(bid,path))

        if name=='NexGarden':
            for path,body,note in (
                ('benchmarks/batches.py','from nexgarden.cli import batches\nprint(len(list(batches(range(1000)))))','Count batches for a thousand rows'),
                ('data/input.json','[0, 1, 2, 3, 4]','Include a short input sequence'),
                ('reports/README.md','# Reports\nRun the report tool from the project root.','Document the report command'),
                ('scripts/check.py','from nexgarden.cli import batches\nassert list(batches([])) == []','Check empty batches'),
                ('tests/test_limits.py','from nexgarden.cli import batches\ndef test_one():\n    assert list(batches([1])) == [[1]]','Test single item input'),
                ('assets/theme.css','body { font-family: system-ui, sans-serif; }','Set the report font'),
                ('SECURITY.md','# Security policy\nDo not include secrets or personal data in bug reports.','Describe how to report issues'),
                ('Makefile','test:\n\tpython -m unittest discover\n','Add a test target'),
                ('.editorconfig','root = true\n[*]\ncharset = utf-8\nindent_style = space','Set editor defaults'),
                ('CHANGELOG.md','# Changes\nAdded checks for empty and single item inputs.','Document edge cases'),
                ('requirements.txt','# The command line tools use the Python standard library.','Clarify dependencies'),
            ):add(path,body,note)
        elif name=='homepage':
            select_examples({'.gitignore','LICENSE'})
            add('assets/site.css','body { max-width: 48rem; margin: 4rem auto; font-family: system-ui; }','Use a readable column width')
            add('index.html','<!doctype html><title>Home</title><link rel="stylesheet" href="assets/site.css"><h1>Projects</h1><a href="about.html">About</a>','Add the projects landing page')
            add('about.html','<!doctype html><title>About</title><a href="index.html">Projects</a>','Link back to the homepage')
            add('README.md','# Homepage\nA small personal website built with HTML and CSS.\n## Getting started\nOpen `index.html` in a browser. Use the About link to move between pages.\n## Project structure\n- `index.html` — Home page\n- `about.html` — About page\n- `assets/site.css` — Typography and page width\n## Editing\nUpdate either HTML document and reload the page to see the changes.','Document the site structure')
        elif name=='ic-skills':
            select_examples({'.github','configs','docs','examples','ic_skills','test','.gitignore','README.md','pyproject.toml','.env.example','.pre-commit-config.yaml'})
        elif name=='yicloud-skill':
            select_examples({'configs','docs','examples','test','yicloud_skill','README.md','pyproject.toml','.gitignore'})
        elif name=='NexSight-paper':
            add('drafts/outline.md','# Outline\n- Introduction\n- Method\n- Results','Outline the paper sections')
            add('figures/README.md','# Figures\nKeep editable figures alongside their exports.','Document the figure directory')
            add('README.md','# NexSight-paper\nWriting notes for the NexSight project.\n## Drafts\n- Start with the section outline in `drafts`.\n- Update the outline when adding a new section.\n## Figures\n- Store editable files in `figures`.\n- Use descriptive file names and include a caption for each figure.','Add a guide to the writing folders')
        elif name=='Digital-Society-World':
            add('world/step.py','def step(population, arrivals):\n    return max(0, population + arrivals)','Keep population nonnegative')
            add('examples/day.py','from world.step import step\nprint(step(10, 2))','Run a single day')
            add('data/days.csv','day,arrivals\n1,2\n2,-1\n3,0','Add a three day scenario')
            add('tests/test_world.py','from world.step import step\ndef test_empty():\n    assert step(0,-1) == 0','Test a departure from an empty town')
            add('docs/model.md','# Population model\nA time step applies net arrivals to the previous population.','Explain the update rule')
            add('configs/start.json','{"population": 10}','Configure the starting population')
            add('.gitignore','__pycache__/\n*.pyc','Ignore bytecode')
            add('README.md','# Digital Society World\nA small population model for exploring how arrivals and departures affect a town over time.\n## Run an example\nFrom the project root, run the example for a population of ten residents.\n```sh\npython -m examples.day\n```\n## Inputs\n- The initial population is defined in `configs/start.json`.\n- The daily change is recorded in `data/days.csv`.\n## Model\nThe population is updated once per day. The total cannot fall below zero.\n## Tests\nThe boundary case is covered in `tests/test_world.py`.','Document daily population changes')
        elif name=='dsw-hub':
            for path,body,note in (
                ('hub/catalog.py','import json\nfrom pathlib import Path\ndef load(path):\n    return json.loads(Path(path).read_text())','Load a JSON catalog'),
                ('data/catalog.json','[{"name":"Village","days":3}]','Add a village scenario'),
                ('examples/list.py','from hub.catalog import load\nfor row in load("data/catalog.json"):\n    print(row["name"])','List scenario names'),
                ('docs/format.md','# Format\nEach entry contains a name and a number of days.','Explain the record format'),
                ('tests/test_catalog.py','from hub.catalog import load\ndef test_catalog():\n    assert load("data/catalog.json")[0]["days"] > 0','Validate scenario duration'),
                ('scripts/verify.py','import json\nprint(json.load(open("data/catalog.json")))','Check catalog syntax'),
                ('web/index.html','<!doctype html><title>Scenarios</title><h1>Scenario catalog</h1>','Start the catalog page'),
                ('.gitignore','*.pyc\n__pycache__/','Ignore Python cache files'),
                ('pyproject.toml','[project]\nname = "dsw-hub"\nversion = "0.1.0"','Define package metadata'),
                ('Makefile','list:\n\tpython -m examples.list','Add a listing command'),
                ('requirements.txt','# Python 3.11 or newer','Note the Python version'),
                ('CHANGELOG.md','# Changes\nAdded the scenario list command.','Record catalog changes'),
                ('README.md','# DSW Hub\nA catalog of scenarios for population experiments. Each entry has a name and a duration.\n## List scenarios\nUse the Python standard library to read the JSON catalog.\n```sh\npython -m examples.list\n```\n## Add a scenario\n- Choose a unique name.\n- Set a positive number of days.\n- Save the entry in `data/catalog.json`.\n## Validation\nRun `python scripts/verify.py` to check the catalog before committing changes.','Document how to extend the catalog')
            ):add(path,body,note)
        if name in ('Digital-Society-World','dsw-hub'):
            introduction=sql("""SELECT body FROM commits c JOIN files f ON f.revision=c.id
                WHERE f.branch=? AND f.path='README.md'""",(bid,)).fetchone()[0].splitlines()[1]
            sql("UPDATE repos SET description=? WHERE id=? AND description=''",(introduction,rid))
        if name=='yicloud-skill':
            sql("UPDATE repos SET description='' WHERE id=?",(rid,))
        rev=sql("SELECT coalesce(max(revision),0) FROM files WHERE branch=?",(bid,)).fetchone()[0]
        refs=sql("SELECT count(*) FROM branches WHERE repo=?",(rid,)).fetchone()[0]
        rel=sql("SELECT coalesce(max(id),0) FROM releases WHERE repo=?",(rid,)).fetchone()[0]
        sql("INSERT INTO project_shells VALUES(?,?,?,?,?,?,?,?,?)",(rid,branches,history,rev,refs,rel,admin,custom,languages))
