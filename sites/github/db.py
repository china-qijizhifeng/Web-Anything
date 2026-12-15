"""Reproducible public-project examples and immutable file revisions."""

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "instance_seed/seed.db"
LIVE = ROOT / "instance" / ("visual.db" if os.environ.get("WEBHARBOR_VISUAL_INSTANCE")=="1" else "app.db")
PROFILE = json.loads((ROOT / "auth_profile.json").read_text())
ME = PROFILE["handle"]

SCHEMA = """
CREATE TABLE users(login TEXT PRIMARY KEY, name TEXT, avatar TEXT, bio TEXT DEFAULT '', location TEXT DEFAULT '', theme TEXT DEFAULT 'light');
CREATE TABLE preferences(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE repos(id INTEGER PRIMARY KEY, owner TEXT REFERENCES users, name TEXT COLLATE NOCASE, description TEXT, visibility TEXT, language TEXT, stars INTEGER, forks INTEGER, watchers INTEGER, parent INTEGER REFERENCES repos, algorithm TEXT DEFAULT 'SHA-1', UNIQUE(owner,name));
CREATE TABLE topics(repo INTEGER REFERENCES repos, topic TEXT, PRIMARY KEY(repo,topic));
CREATE TABLE subscriptions(repo INTEGER REFERENCES repos, login TEXT REFERENCES users, kind TEXT, PRIMARY KEY(repo,login,kind));
CREATE TABLE branches(id INTEGER PRIMARY KEY, repo INTEGER REFERENCES repos, name TEXT, UNIQUE(repo,name));
CREATE TABLE branch_origins(branch INTEGER REFERENCES branches, path TEXT, revision INTEGER REFERENCES commits, PRIMARY KEY(branch,path));
CREATE TABLE commits(id INTEGER PRIMARY KEY, branch INTEGER REFERENCES branches, author TEXT REFERENCES users, message TEXT, path TEXT, body TEXT, created TEXT);
CREATE TABLE files(branch INTEGER REFERENCES branches, path TEXT, revision INTEGER REFERENCES commits, PRIMARY KEY(branch,path));
CREATE TABLE threads(id INTEGER PRIMARY KEY, repo INTEGER REFERENCES repos, number INTEGER, kind TEXT, title TEXT, body TEXT, author TEXT REFERENCES users, state TEXT DEFAULT 'open', head INTEGER REFERENCES branches, base_rev INTEGER REFERENCES commits, assignee TEXT REFERENCES users, UNIQUE(repo,number));
CREATE TABLE merged_files(thread INTEGER REFERENCES threads, path TEXT, before INTEGER REFERENCES commits, after INTEGER REFERENCES commits, PRIMARY KEY(thread,path));
CREATE TABLE labels(repo INTEGER REFERENCES repos, name TEXT, color TEXT, PRIMARY KEY(repo,name));
CREATE TABLE thread_labels(thread INTEGER REFERENCES threads, name TEXT, PRIMARY KEY(thread,name));
CREATE TABLE comments(id INTEGER PRIMARY KEY, thread INTEGER REFERENCES threads, author TEXT REFERENCES users, body TEXT, verdict TEXT, created TEXT);
CREATE TABLE runs(id INTEGER PRIMARY KEY, repo INTEGER REFERENCES repos, workflow TEXT, revision INTEGER REFERENCES commits, status TEXT, attempt INTEGER, created TEXT);
CREATE TABLE jobs(id INTEGER PRIMARY KEY, run INTEGER REFERENCES runs, name TEXT, status TEXT, logs TEXT);
CREATE TABLE releases(id INTEGER PRIMARY KEY, repo INTEGER REFERENCES repos, tag TEXT, title TEXT, body TEXT, revision INTEGER REFERENCES commits, UNIQUE(repo,tag));
CREATE TABLE notifications(id INTEGER PRIMARY KEY, repo INTEGER REFERENCES repos, title TEXT, url TEXT, reason TEXT, seen INTEGER DEFAULT 0, saved INTEGER DEFAULT 0, done INTEGER DEFAULT 0, created TEXT);
CREATE TABLE workspaces(id INTEGER PRIMARY KEY, branch INTEGER REFERENCES branches UNIQUE, created TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY, repo INTEGER REFERENCES repos, actor TEXT REFERENCES users, summary TEXT, url TEXT, created TEXT);
"""

CATALOG = [
    (
        "china-qijizhifeng/Web-Anything",
        "Build and evaluate web agents across reproducible browser environments.",
        "Python",
        846,
        "web-agents automation evaluation",
    ),
    (
        "china-qijizhifeng/NexGarden",
        "Growing scalable, self-hosted web environments for agent learning.",
        "TypeScript",
        368,
        "web-agents typescript systems",
    ),
    (
        "octomori/paper-reading-companion",
        "A keyboard-first reader for open access research.",
        "TypeScript",
        72,
        "research typescript",
    ),
    (
        "china-qijizhifeng/NexSight",
        "Tools for video understanding and analysis.",
        "Python",
        294,
        "video-understanding multimodal",
    ),
    (
        "octomori/streaming-pipelines",
        "Backpressure-aware stream processing for event logs.",
        "Python",
        51,
        "systems streaming",
    ),
    (
        "octomori/vision-transformers",
        "A compact implementation of image patch embeddings.",
        "Python",
        126,
        "vision machine-learning",
    ),
    (
        "EvolvingLMMs-Lab/lmms-eval",
        "One-for-All Multimodal Evaluation Toolkit Across Text, Image, Video, and Audio Tasks",
        "Python",
        4500,
        "agi audio-evaluation benchmark evaluation large-language-models llm-evaluation multimodal multimodal-evaluation video-understanding vision-language-model vlm",
    ),
    (
        "octomori/homepage",
        "A personal portfolio built with static pages.",
        "HTML",
        9,
        "web html",
    ),
    (
        "zrui239/FORA",
        "Fast offline retrieval and aggregation.",
        "Python",
        231,
        "retrieval benchmark",
    ),
    (
        "octomori/VAA-LLM",
        "Audio and visual alignment for language models.",
        "Python",
        79,
        "multimodal audio-evaluation",
    ),
    (
        "coin-dataset/annotations",
        "Temporal annotations for instructional videos.",
        "Python",
        132,
        "dataset video-understanding",
    ),
    (
        "lupantech/MathVista",
        "Evaluating mathematical reasoning in visual contexts.",
        "Python",
        368,
        "benchmark reasoning",
    ),
    (
        "heygen-com/hyperframes",
        "Open-source AI video editor. Edit your own footage, or create and remake any video with code.",
        "TypeScript",
        105000,
        "video editing",
    ),
    (
        "mksglu/context-mode",
        "Free, local plugin that keeps tool output out of your coding agent’s context window.",
        "TypeScript",
        40500,
        "agent tools",
    ),
    (
        "abhinavxd/libredesk",
        "Open-source, self-hosted customer support desk in a single binary.",
        "Go",
        5100,
        "support go",
    ),
    (
        "horizon-rust/horizon",
        "A voxel game engine written in Rust.",
        "Rust",
        13100,
        "rust games",
    ),
    (
        "china-qijizhifeng/ic-skills",
        "Engineering workflows for analog circuit design.",
        "Python",
        91,
        "engineering",
    ),
    (
        "china-qijizhifeng/yicloud-skill",
        "A command line toolkit for cloud jobs.",
        "Python",
        43,
        "cloud",
    ),
    (
        "pytorch/pytorch",
        "Tensors and dynamic neural networks in Python.",
        "Python",
        92800,
        "machine-learning tensors",
    ),
    (
        "huggingface/transformers",
        "State-of-the-art models for text, vision and audio.",
        "Python",
        151000,
        "machine-learning multimodal",
    ),
]
LABELS = [
    ("bug", "d73a4a"),
    ("documentation", "0075ca"),
    ("enhancement", "a2eeef"),
    ("good first issue", "7057ff"),
    ("help wanted", "008672"),
]
DATE = "2026-10-17"


def connect(path=None):
    db = sqlite3.connect(path or LIVE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def branch(db, repo, name, source=None):
    bid = db.execute(
        "INSERT INTO branches(repo,name) VALUES(?,?)", (repo, name)
    ).lastrowid
    if source:
        db.execute(
            "INSERT INTO files SELECT ?,path,revision FROM files WHERE branch=?",
            (bid, source),
        )
        db.execute(
            "INSERT INTO branch_origins SELECT * FROM files WHERE branch=?", (bid,)
        )
    return bid


def repository(
    db,
    owner,
    name,
    description,
    visibility="Public",
    lang="Python",
    stars=0,
    parent=None,
    algorithm="SHA-1",
):
    rid = db.execute(
        "INSERT INTO repos(owner,name,description,visibility,language,stars,forks,watchers,parent,algorithm) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            owner,
            name,
            description,
            visibility,
            lang,
            stars,
            742 if stars == 4500 else stars // 9,
            11 if stars == 4500 else stars // 42,
            parent,
            algorithm,
        ),
    ).lastrowid
    db.executemany("INSERT INTO labels VALUES(?,?,?)", [(rid, *x) for x in LABELS])
    return rid


def commit(db, bid, path, body, message, author, day):
    rev = db.execute(
        "INSERT INTO commits(branch,path,body,message,author,created) VALUES(?,?,?,?,?,?)",
        (bid, path, body, message, author, day),
    ).lastrowid
    db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?)", (bid, path, rev))
    return rev


def run(db, rid, rev, day, attempt=1, error=""):
    status = "failure" if error else "success"
    runid = db.execute(
        "INSERT INTO runs(repo,workflow,revision,status,attempt,created) VALUES(?,'ci',?,?,?,?)",
        (rid, rev, status, attempt, day),
    ).lastrowid
    db.execute(
        "INSERT INTO jobs(run,name,status,logs) VALUES(?,'build','success',?)",
        (
            runid,
            f"Checking out revision {rev}\nSet up Python 3.12\nRead project tree\nCheckout complete",
        ),
    )
    db.execute(
        "INSERT INTO jobs(run,name,status,logs) VALUES(?,'test',?,?)",
        (
            runid,
            status,
            "Validate source files\n"
            + (
                error or "All source checks passed. Process completed with exit code 0."
            ),
        ),
    )
    return runid


def seed():
    SEED.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=SEED.parent, delete=False) as tmp:
        db = connect(tmp.name)
    db.executescript(SCHEMA)
    for i, login in enumerate(
        [ME, "Aafimalek", "ngquangtrung57", "flaviomartil", "pacocartones"]
    ):
        db.execute(
            "INSERT INTO users(login,name,avatar) VALUES(?,?,?)",
            (
                login,
                PROFILE["display_name"] if not i else login,
                ["cat", "blue", "axolotl", "blue", "duck"][i],
            ),
        )
    issues = [
        (
            "Browser traces lose scroll position on back navigation",
            "Open two pages and navigate back. The restored page always starts at the top.",
        ),
        (
            "Restore the initial workspace after reset",
            "Resetting a workspace keeps the previous task selection until refresh.",
        ),
        (
            "Footnote links jump to the first section",
            "Selecting a reference in section three lands on the introduction.",
        ),
        (
            "Handle variable frame rates in window sampling",
            "Window boundaries drift when a clip switches frame rate midway.",
        ),
        (
            "Bound memory use for slow consumers",
            "The queue keeps growing when the destination stops accepting writes.",
        ),
        (
            "Pad images smaller than the patch size",
            "Images under 16 pixels produce empty tensors.",
        ),
        (
            "Empty input breaks the validation report",
            "Running with --limit 0 produces an empty result. Return a clear diagnostic instead.",
        ),
        (
            "Improve contrast for navigation links",
            "The active project link blends into the dark background.",
        ),
        (
            "Deduplicate candidates before ranking",
            "Overlapping shards return the same document twice.",
        ),
        (
            "Keep audio aligned after trimming",
            "Audio starts before the first frame for clips with a nonzero offset.",
        ),
        (
            "Normalize inconsistent timestamp units",
            "Annotations mix millisecond and second offsets in the validation split.",
        ),
        (
            "Preserve units in numeric answers",
            "The evaluator drops percent signs before scoring.",
        ),
        (
            "Preserve caption timing on export",
            "Trimming a video shifts subtitles in the rendered file.",
        ),
        (
            "Index large tool results incrementally",
            "Long command output blocks the search index until completion.",
        ),
        (
            "Keep attachments when moving tickets",
            "An attachment link breaks when a conversation changes inboxes.",
        ),
        (
            "Avoid seams at chunk boundaries",
            "Terrain generation shows gaps between adjacent chunks.",
        ),
        (
            "Check input dimensions before layout",
            "Invalid widths cause a late failure in layout generation.",
        ),
        (
            "Show queued jobs separately",
            "Queued tasks should not be grouped with running jobs.",
        ),
        (
            "Unexpected dtype promotion for mixed tensors",
            "Combining low precision tensors changes the output dtype.",
        ),
        (
            "Tokenizer drops trailing whitespace",
            "Encoding and decoding a prompt changes its suffix.",
        ),
    ]
    for index, (slug, desc, lang, stars, topics) in enumerate(CATALOG):
        owner, name = slug.split("/")
        db.execute(
            "INSERT OR IGNORE INTO users(login,name,avatar) VALUES(?,?,?)",
            (
                owner,
                owner,
                "lmms"
                if index == 6
                else "blue"
                if owner.startswith("china")
                else "axolotl",
            ),
        )
        rid = repository(db, owner, name, desc, lang=lang, stars=stars)
        db.executemany(
            "INSERT INTO topics VALUES(?,?)", [(rid, x) for x in topics.split()]
        )
        if 12 <= index < 19:
            db.execute("INSERT INTO subscriptions VALUES(?,?,'star')", (rid, ME))
        main = branch(db, rid, "main")
        pkg = name.replace("-", "_").lower()
        readme = f"""# {name}

{desc}

## Getting started

Use **Python 3.11** or newer to run the example. Install from the project root.

```bash
python -m pip install -e .
python -m {pkg}.cli --limit 32
```

## Development

- Edit `configs/default.yaml` to change the input split.
- Run `python -m unittest` before opening a pull request.
- See [the guide](/{slug}/blob/main/docs/guide.md) for configuration details.

## License

Released under the MIT license."""
        code = f'''"""Command line tools for {name}."""
import argparse

def batches(records, size=16):
    """Yield contiguous batches without dropping the tail."""
    for start in range(0, len(records), size):
        yield records[start:start + size]

def main():
    parser = argparse.ArgumentParser(description="{name}")
    parser.add_argument("--limit", type=int, default=64)
    args = parser.parse_args()
    for batch in batches(list(range(args.limit))):
        print(batch)

if __name__ == "__main__":
    main()
'''
        tree = {
            ".github/workflows/ci.yml": "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: python -m unittest",
            "cicd/check.py": 'import compileall\nassert compileall.compile_dir(".", quiet=1)',
            "configs/default.yaml": f"project: {pkg}\nsplit: validation\nbatch_size: 16",
            "docs/guide.md": f"# Using {name}\n\nPass `--limit 8` for an eight-record sanity check. The last batch may be smaller than the requested size.",
            "examples/quickstart.py": f"from {pkg}.cli import batches\nprint(list(batches(range(35))))",
            pkg + "/cli.py": code,
            pkg + "/__init__.py": '__version__ = "0.7.4"',
            "miscs/metrics.json": '{"accuracy": 0.842, "count": 500}',
            "scripts/validation/check.py": 'import json\nprint(json.load(open("miscs/metrics.json")))',
            "skills/lmms-eval-guide/SKILL.md": "# Evaluation guide\n\nValidate the split and record the exact sample count.",
            "test/test_cli.py": f"from {pkg}.cli import batches\n\ndef test_tail():\n    assert len(list(batches(range(17)))) == 2",
            "tools/report.py": "import statistics\nprint(statistics.mean([0.8, 0.9]))",
            ".env.example": "BATCH_SIZE=16",
            ".gitignore": "__pycache__/\n.venv/\n*.egg-info/",
            ".pre-commit-config.yaml": "repos: []",
            "CITATION.cff": f"cff-version: 1.2.0\ntitle: {name}",
            "CODE_OF_CONDUCT.md": "# Code of conduct\n\nBe respectful and constructive in reviews.",
            "CONTRIBUTING.md": "# Contributing\n\nOpen an issue and include a minimal reproduction.",
            "LICENSE": "MIT License\n\nPermission is hereby granted, free of charge, to any person obtaining a copy of this software to use, copy, modify, merge, publish and distribute it.",
            "README.md": readme,
            "pyproject.toml": f'[project]\nname = "{name}"\nversion = "0.7.4"',
        }
        if index != 6:
            for path in list(tree):
                if path.startswith(("skills/", "miscs/", "scripts/", "cicd/")):
                    del tree[path]
        for path, body in tree.items():
            rev = commit(
                db,
                main,
                path,
                body,
                "Update " + path + " for " + name,
                "ngquangtrung57",
                DATE,
            )
        rev = commit(
            db,
            main,
            pkg + "/cli.py",
            code,
            "fix(mmvp): read a stated option letter, not a letter inside the answer"
            if index == 6
            else "Handle partial batches in " + name,
            "Aafimalek",
            DATE,
        )
        dev = branch(db, rid, "dev", main)
        commit(
            db,
            dev,
            pkg + "/cli.py",
            code.replace("size=16", "size=32"),
            "Increase default batch size",
            "Aafimalek",
            DATE,
        )
        for n, (kind, title, body, label) in enumerate(
            [
                ("issues", *issues[index], "bug"),
                (
                    "pulls",
                    "Increase default batch size to 32"
                    if index == 6
                    else "Batch " + name + " inputs in groups of 32",
                    "Reduces dispatch overhead while keeping the last partial batch.",
                    "enhancement",
                ),
                (
                    "issues",
                    "Document supported Python versions for " + name,
                    "Please include the minimum interpreter version in the installation guide.",
                    "documentation",
                ),
                (
                    "issues",
                    "Add a quickstart for " + name,
                    "Include a small input that runs on a laptop.",
                    "good first issue",
                ),
            ],
            1,
        ):
            tid = db.execute(
                "INSERT INTO threads(repo,number,kind,title,body,author,state,head,base_rev) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    rid,
                    n,
                    kind,
                    title,
                    body,
                    "Aafimalek",
                    "closed" if n == 4 else "open",
                    dev if n == 2 else None,
                    rev if n == 2 else None,
                ),
            ).lastrowid
            db.execute("INSERT INTO thread_labels VALUES(?,?)", (tid, label))
            db.execute(
                "INSERT INTO comments(thread,author,body,verdict,created) VALUES(?,?,?,?,?)",
                (
                    tid,
                    "ngquangtrung57",
                    [
                        "Reproduced on Python 3.12.",
                        "Please check the memory footprint on long inputs.",
                        "The CI matrix starts at 3.11.",
                        "Added to examples/quickstart.py.",
                    ][n - 1],
                    "Comment",
                    DATE,
                ),
            )
        db.execute(
            "INSERT INTO releases(repo,tag,title,body,revision) VALUES(?,'v0.7.4',?,?,?)",
            (
                rid,
                name + " v0.7.4",
                "## Changes\n- Improved batch handling\n- Updated Python support and command line examples",
                rev,
            ),
        )
        run(db, rid, rev, DATE)
        if index == 0:
            for i in range(3):
                num = run(
                    db,
                    rid,
                    rev,
                    DATE,
                    error="AssertionError: expected a non-empty validation split",
                )
                db.execute(
                    "INSERT INTO notifications(repo,title,url,reason,seen,created) VALUES(?,?,?,?,?,?)",
                    (
                        rid,
                        "ci workflow run failed for main branch",
                        f"/{slug}/actions/runs/{num}",
                        "ci activity",
                        int(i == 2),
                        DATE,
                    ),
                )
        db.execute(
            "INSERT INTO events(repo,actor,summary,url,created) VALUES(?,?,?,?,?)",
            (rid, "Aafimalek", "released v0.7.4", f"/{slug}/releases/tag/v0.7.4", DATE),
        )
    from runpy import run_path
    for fixture in sorted((ROOT / "seeds").glob("[0-9]*.py")):
        run_path(str(fixture))["apply_seed"](db)
    db.commit()
    db.close()
    os.replace(tmp.name, SEED)


def reset():
    LIVE.parent.mkdir(exist_ok=True)
    data = SEED.read_bytes()
    with tempfile.NamedTemporaryFile(dir=LIVE.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, LIVE)
    return hashlib.sha256(LIVE.read_bytes()).hexdigest()


if __name__ == "__main__":
    seed()
    print(reset())
