"""Page dimensions, related categories and the anonymized community collection."""
import json
from pathlib import Path

def apply_seed(conn):
    meta = json.loads(Path(__file__).with_name('gallery_metadata.json').read_text())
    conn.executescript("""
        CREATE TABLE preview_sizes(path TEXT PRIMARY KEY REFERENCES templates, width INTEGER, height INTEGER, official INTEGER);
        CREATE TABLE related_tags(category TEXT, slug TEXT, label TEXT, PRIMARY KEY(category,slug));
    """)
    conn.executemany('insert into preview_sizes values(?,?,?,?)', [
        (path, *size, path in meta['approved']) for path,size in meta['pages'].items()
        if conn.execute('select 1 from templates where path=?',(path,)).fetchone()
    ])
    for category, entries in meta['related'].items():
        conn.executemany('insert or ignore into related_tags values(?,?,?)',
                         [(category, slug, label) for slug,label in entries])
    papers = json.loads(Path(__file__).with_name('community.json').read_text())
    for i,(title,author,abstract,section,body) in enumerate(papers):
        path = '/articles/' + str(i)
        source = (r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\title{%s}
\author{%s}
\date{December 2026}
\begin{document}
\maketitle
\begin{abstract}
%s
\end{abstract}
\section{%s}
%s
\end{document}
""" % (title,author,abstract,section,body))
        if not conn.execute("select 1 from templates where path=?",(path,)).fetchone():
            conn.execute("insert into templates values(?,?,'academic-journal','article',?)",(path,title,source))
        conn.execute("insert into template_details values(?,?,?,'','','')",(path,abstract,author))
        conn.execute("insert into gallery_sections values('/articles','Recent',?)",(path,))

    archive = json.loads(Path(__file__).with_name('blog_archive.json').read_text())
    for path,title,date,summary,tags,blocks in archive:
        conn.execute('insert or ignore into blog_posts values(?,?,?,?,?)',
                     (path,title,date,json.dumps(summary),json.dumps(tags)))
        conn.execute('insert or ignore into stories values(?,?,?)',(path,title,json.dumps(blocks)))
    conn.execute("create table git_keys(id integer primary key autoincrement, suffix text not null)")
