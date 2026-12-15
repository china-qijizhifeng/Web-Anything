import hashlib
import runpy
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from threading import RLock

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "instance_seed/seed.db"
DB = ROOT / "instance/app.db"
lock = RLock()
public = json.loads((ROOT / "public.json").read_text())
profile = json.loads((ROOT / "auth_profile.json").read_text())
SCHEMA = """
CREATE TABLE account(id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, affiliation TEXT DEFAULT '', theme TEXT DEFAULT 'dark', consent TEXT DEFAULT '', promo INTEGER DEFAULT 1, ai INTEGER DEFAULT 1, password_hash TEXT, logged_in INTEGER DEFAULT 1);
CREATE TABLE emails(email TEXT PRIMARY KEY COLLATE NOCASE, preferred INTEGER);
CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT, owner TEXT, status TEXT DEFAULT 'active', modified INTEGER, selected INTEGER DEFAULT 0, main TEXT DEFAULT 'main.tex', sharing TEXT DEFAULT 'Off', share_id TEXT UNIQUE, zoom INTEGER DEFAULT 100, auto INTEGER DEFAULT 0);
CREATE TABLE files(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT REFERENCES projects ON DELETE CASCADE, parent INTEGER REFERENCES files ON DELETE CASCADE, name TEXT, folder INTEGER, content TEXT);
CREATE UNIQUE INDEX sibling ON files(project,ifnull(parent,0),name COLLATE NOCASE);
CREATE TABLE tags(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE);
CREATE TABLE project_tags(project TEXT REFERENCES projects ON DELETE CASCADE, tag INTEGER REFERENCES tags ON DELETE CASCADE, PRIMARY KEY(project,tag));
CREATE TABLE snapshots(id INTEGER PRIMARY KEY, project TEXT REFERENCES projects ON DELETE CASCADE, stamp INTEGER, main TEXT, tree TEXT);
CREATE TABLE comments(id INTEGER PRIMARY KEY, project TEXT REFERENCES projects ON DELETE CASCADE, author TEXT, filename TEXT, line INTEGER, body TEXT, resolved INTEGER DEFAULT 0, stamp INTEGER);
CREATE TABLE collaborators(project TEXT REFERENCES projects ON DELETE CASCADE, email TEXT COLLATE NOCASE, permission TEXT, PRIMARY KEY(project,email));
CREATE TABLE templates(path TEXT PRIMARY KEY, name TEXT, category TEXT, kind TEXT, source TEXT);
CREATE TABLE refs(id INTEGER PRIMARY KEY, citekey TEXT UNIQUE, title TEXT, author TEXT, year TEXT, trashed INTEGER DEFAULT 0);
CREATE TABLE enquiries(id INTEGER PRIMARY KEY, organization TEXT, email TEXT, message TEXT);
CREATE TABLE training(course TEXT PRIMARY KEY, registered INTEGER);
"""
BIB = r"""@article{shannon1948,
  title={A Mathematical Theory of Communication},
  author={Claude E. Shannon},
  journal={Bell System Technical Journal},
  year={1948}
}
@book{knuth1984,
  title={The TeXbook},
  author={Donald E. Knuth},
  year={1984}
}"""


def blank(name, author):
    return r"""\documentclass{article}
\usepackage{graphicx}
\title{%s}
\author{%s}
\date{\today}

\begin{document}
\maketitle

\section{Introduction}

\end{document}
""" % (name, author)


def paper(title, abstract, method, body):
    return r"""%% Research article • reproducible methods
\documentclass[11pt,a4paper]{article}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage[english]{babel}
\usepackage{amsmath}
\usepackage{amssymb}
\usepackage{graphicx}
\usepackage{booktabs}
\usepackage{geometry}
\geometry{margin=25mm}

\title{%s}
\author{Alex Morgan \and Jamie Park}
\date{September 2026}

\begin{document}
\maketitle

\begin{abstract}
%s
\end{abstract}

\section{Introduction}
%s

\section{Methods}
\subsection{Experimental design}
%s
\begin{equation}
  H(X) = -\sum_{i=1}^{n} p_i \log_2 p_i
\end{equation}

\subsection{Evaluation protocol}
\begin{itemize}
  \item Fix the random seed before drawing the sample.
  \item Report the median and range over five runs.
\end{itemize}

\section{Results}
\input{results}

\section{Discussion}
The improvement is largest for the smallest sample. A larger study should vary the source distribution and isolate the effect of sampling noise.

\bibliographystyle{plain}
\bibliography{references}
\end{document}
""" % (title, abstract, method, body)


RESULTS = r"""Table 1 compares the entropy estimates in bits. The corrected estimator reduces the gap to the known value of $2.0$ bits.

\begin{table}[ht]
\centering
\caption{Entropy estimates for a uniform source}
\begin{tabular}{lrr}
\toprule
Samples & Empirical & Corrected \\
\midrule
16 & 1.82 & 1.96 \\
64 & 1.95 & 1.98 \\
256 & 1.99 & 2.00 \\
\bottomrule
\end{tabular}
\end{table}"""
samples = [
    (
        "Information Theory Seminar Notes",
        "A four-symbol alphabet illustrates how uncertainty changes with sample size.",
        "We begin with a discrete channel. The sender emits one of four symbols with equal probability. How many bits do we need to describe a message?",
    ),
    (
        "Estimating Entropy from Small Samples",
        "We compare empirical and bias-corrected entropy estimates for short sequences. Across three sample sizes, a first-order correction reduces error without changing the underlying alphabet.",
        "Rare events are often missing from a short trace. This leads to a systematic underestimate of uncertainty. We examine the size of this effect using a source with known entropy.",
    ),
    (
        "Adaptive Coding for Sensor Networks",
        "A battery-powered sensor must transmit observations under a strict bit budget. We estimate the gain from adapting code lengths to recent observations.",
        "Fixed-length codes waste bandwidth when a sensor repeatedly reports the same state. We use a sliding window to characterize changes in traffic.",
    ),
    (
        "Language Modeling Lab Report",
        "Token frequencies provide a baseline for comparing predictive models on short documents.",
        "We group tokens into four frequency bands and measure the uncertainty of the next band. This baseline ignores word order.",
    ),
    (
        "Compression and the Limits of Prediction",
        "Can a compact representation preserve every observation? We examine a simple coding experiment with a finite alphabet.",
        "The cost of a code depends on its assumptions about the source. Equal probabilities give a useful reference point for the shortest achievable average code length.",
    ),
    (
        "Conference Abstract • Coding",
        "We investigate finite sample effects in source coding.",
        "Short recordings make rare symbols difficult to count.",
    ),
    (
        "Reading Group • Week 3",
        "Notes on entropy and channel capacity.",
        "What happens when the distribution of messages is unknown?",
    ),
    (
        "Workshop Proceedings 2025",
        "Selected exercises in information theory.",
        "The workshop connects probability to data compression.",
    ),
]


def tree(c, p):
    return [
        dict(x)
        for x in c.execute(
            "select id,parent,name,folder,content from files where project=? order by id",
            (p,),
        )
    ]


def snapshot(c, p, stamp):
    c.execute(
        "insert into snapshots(project,stamp,main,tree) select id,?,main,? from projects where id=?",
        (stamp, json.dumps(tree(c, p)), p),
    )


def insert_tree(c, p, items):
    ids = {}
    for i in items:
        parent = ids.get(i.get("parent"))
        key = c.execute(
            "insert into files(project,parent,name,folder,content) values(?,?,?,?,?)",
            (p, parent, i["name"], i.get("folder", 0), i.get("content", "")),
        ).lastrowid
        if "id" in i:
            ids[i["id"]] = key


def starter(title, category):
    content = {
        "cv": r"""\section*{Education}
\textbf{North Coast University} \hfill 2022--2026
\section*{Experience}
\textbf{Research Assistant} — Numerical Methods Lab
\begin{itemize}\item Designed a sparse matrix benchmark.\item Published a reproducible analysis.\end{itemize}
\section*{Skills}
Python, Julia, LaTeX""",
        "bibliography": r"""\section{Annotated references}
For typesetting, see \cite{knuth1984}. For communication theory, see \cite{shannon1948}.
\bibliographystyle{plain}
\bibliography{references}""",
        "thesis": r"""\section{Background}
Describe the open research question.
\subsection{Related work}
\section{Methodology}
\section{Findings}
\section{Conclusion}""",
        "book": r"\section{Preface} A short guide for the reader. \section{The first journey} At first light, the tide turned.",
        "calendar": r"\section*{January}\begin{tabular}{ll}Week & Milestone \\ 1 & Proposal \\ 2 & Review \\ 3 & Draft \\ 4 & Submit\end{tabular}",
        "formal-letter": r"Dear Editor,\\Please consider our manuscript for publication. All authors have approved this submission.\\Sincerely,\\Alex Morgan",
        "homework": r"\section{Problem 1} Find the roots of $x^2-4=0$.\subsection*{Solution} Factor as $(x-2)(x+2)=0$.",
        "newsletter": r"\section{From the lab} This month we welcome our summer students.\section{Upcoming events} Research talks begin on Friday.",
        "poster": r"\section{Motivation} How does noise affect prediction?\section{Experiment} Compare two sensors.\section{Key finding} Averaging reduces variance.",
        "presentation": r"\section{Overview}\begin{itemize}\item Introduction\item Results\item Next steps\end{itemize}\newpage\section{Questions} Thank you!",
    }.get(
        category,
        r"""\begin{abstract}
Summarize the central result of your study here.
\end{abstract}
\section{Introduction}
This article illustrates how to typeset mathematics in LaTeX.
\section{Methods}
The sample mean is
\begin{equation}\bar{x}=\frac{1}{n}\sum_{i=1}^n x_i.\end{equation}
\section{Results}
\section{Conclusion}""",
    )
    return blank(title, "Alex Morgan").replace(r"\section{Introduction}", content)


def seed(c):
    c.executescript(SCHEMA)
    c.execute(
        "insert into account(id,first_name,last_name) values(1,?,?)",
        profile["display_name"].split(),
    )
    c.execute("insert into emails values(?,1)", (profile["email"],))
    c.execute(
        "insert into refs values(1,'shannon1948','A Mathematical Theory of Communication','Claude E. Shannon','1948',0)"
    )
    c.execute(
        "insert into refs values(2,'knuth1984','The TeXbook','Donald E. Knuth','1984',0)"
    )
    for i, (name, abstract, intro) in enumerate(samples):
        p = [
            "seminar",
            "sample-paper",
            "sensors",
            "language",
            "compression",
            "conference",
            "reading",
            "workshop",
        ][i]
        ts = 1791964800 - i * 86400 * [1, 1, 16, 103, 80, 75, 70, 65][i]
        c.execute(
            "insert into projects(id,name,owner,status,modified) values(?,?,?,?,?)",
            (
                p,
                name,
                "Jamie Park" if i == 0 else "You",
                "active" if i < 5 else "trashed" if i < 7 else "archived",
                ts,
            ),
        )
        main = paper(
            name,
            abstract,
            intro + r" The information measure follows Shannon \cite{shannon1948}.",
            r"We draw $n$ independent observations from a \textbf{uniform source}. For each symbol, let $p_i$ denote its \emph{observed frequency}. We evaluate",
        )
        insert_tree(
            c,
            p,
            [
                dict(name="main.tex", content=main),
                dict(name="references.bib", content=BIB),
                dict(name="results.tex", content=RESULTS),
                dict(
                    name="notation.tex",
                    content=r"\subsection{Notation} The alphabet is denoted by $\mathcal{X}$.",
                ),
                dict(
                    name="notes.md",
                    content="## Revision plan\nCheck finite-sample bias against the analytic result.\nAdd uncertainty intervals for the smallest sample.",
                ),
                dict(
                    name="samples.csv",
                    content="samples,empirical,corrected\n16,1.82,1.96\n64,1.95,1.98\n256,1.99,2.00",
                ),
                dict(
                    name="supplement.tex",
                    content=r"\section{Supplementary material} We enumerate all outcomes for the binary case.",
                ),
                dict(
                    name="symbols.tex",
                    content=r"\begin{itemize}\item $X$ random variable\item $n$ sample size\end{itemize}",
                ),
                dict(
                    name="validation.tex",
                    content=r"\section{Sanity checks} The estimate must be non-negative and never exceed $\log_2|\mathcal X|$.",
                ),
                dict(name="appendix", folder=1, id=1),
                dict(
                    name="proof.tex",
                    parent=1,
                    content=r"\section{Proof} Apply Jensen’s inequality to the logarithm.",
                ),
                dict(
                    name="README.txt",
                    content="Compile main.tex. The table is in results.tex. Use appendix/proof.tex for the extended version.",
                ),
            ],
        )
        snapshot(c, p, ts)
    c.execute(
        "insert into comments(project,author,filename,line,body,stamp) values('sample-paper','Jamie Park','main.tex',21,'Could we report the bias for each sample size in the table?',1791878400)"
    )
    for path, name in public["templates"].items():
        cat = (
            "cv"
            if "simple-cv" in path
            else "thesis"
            if any(s in path for s in ("thesis", "sirnak", "ufcirj"))
            else "academic-journal"
        )
        kind = "example" if "example" in path or "quick" in path else "template"
        c.execute(
            "insert into templates values(?,?,?,?,?)",
            (path, name, cat, kind, starter(name, cat)),
        )
    for cat, (name, desc) in public["categories"].items():
        title = {
            "academic-journal": "Research Article",
            "book": "Short Story",
            "cv": "Graduate CV",
            "thesis": "Master’s Thesis",
        }.get(cat, name.rstrip("s"))
        c.execute(
            "insert into templates values(?,?,?,?,?)",
            (
                "/latex/templates/" + cat + "/starter",
                title,
                cat,
                "template",
                starter(title, cat),
            ),
        )
    for i, (title, abstract, intro) in enumerate(samples[:4]):
        c.execute(
            "insert into templates values(?,?,?,?,?)",
            (
                "/articles/" + str(i),
                title,
                "academic-journal",
                "article",
                paper(title, abstract, intro, "We compare the empirical frequencies."),
            ),
        )
    for fixture in sorted((ROOT/"seeds").glob("[0-9]*.py")):
        runpy.run_path(str(fixture))["apply_seed"](c)
    c.commit()


def replace(path, data):
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def reset():
    with lock:
        replace(DB, SEED.read_bytes())
        return hashlib.sha256(DB.read_bytes()).hexdigest()


def init(force=False):
    if force or not SEED.exists():
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        seed(c)
        replace(SEED, c.serialize())
        c.close()
    if not DB.exists():
        reset()


if __name__ == "__main__":
    init(True)
    print(hashlib.sha256(SEED.read_bytes()).hexdigest())
