"""A document renderer for a restricted TeX grammar. No TeX or shell execution."""

import re
from datetime import datetime, timezone
from pathlib import Path
import json

BASE_DATE = datetime.fromtimestamp(json.loads(Path(__file__).with_name("site_config.json").read_text())["baseline_clock"],timezone.utc)
from html import escape as esc
from html import unescape


def paths(files):
    names = {}
    for f in files:
        names[f["id"]] = (
            names.get(f.get("parent"), "") + f["name"] + ("/" if f["folder"] else "")
        )
    return names


def render(files, main="main.tex"):
    names = paths(files)
    docs = {names[f["id"]]: f["content"] for f in files if not f["folder"]}
    logs = []
    used = set()

    def expand(path):
        if path not in docs:
            logs.append("File not found: " + path)
            return ""
        if path in used:
            logs.append("Repeated input skipped: " + path)
            return ""
        used.add(path)
        src = re.sub(r"(?<!\\)%[^\n]*", "", docs[path])
        if len(used) > 60:
            logs.append("Too many input files")
            return ""
        return re.sub(
            r"\\(?:input|include)\{([^{}]+)\}",
            lambda m: expand(m[1] if m[1] in docs else m[1] + ".tex"),
            src,
        )

    src = expand(main)
    if src.count("{") != src.count("}"):
        logs.append("Unbalanced braces. Check for a missing } or {.")
    for env in set(re.findall(r"\\(?:begin|end)\{([^{}]+)\}", src)):
        if src.count("\\begin{" + env + "}") != src.count("\\end{" + env + "}"):
            logs.append("Unmatched environment: " + env)
    refs = {}
    for path, bib in docs.items():
        if path.endswith(".bib"):
            for entry in re.split(r"@\w+\s*\{", bib)[1:]:
                key = entry.split(",")[0].strip()
                fields = dict(re.findall(r'(\w+)\s*=\s*[{"]([^}"]+)', entry))
                refs[key] = ". ".join(
                    fields.get(k, "") for k in ("author", "title", "year")
                )
    citations = []

    def cite(keys):
        nums = []
        for key in map(str.strip, keys.split(",")):
            if key not in refs:
                logs.append("Undefined citation: " + key)
                nums.append("?")
            else:
                if key not in citations:
                    citations.append(key)
                nums.append(str(citations.index(key) + 1))
        return "[" + ", ".join(nums) + "]"

    def math(tex, display=False):
        return '<span class="formula%s">%s</span>' % (
            " display" if display else "",
            esc(tex.strip()),
        )

    def inline(s):
        s = (
            esc(s)
            .replace(r"\today", BASE_DATE.strftime("%B %d, %Y"))
            .replace(r"\and", " and ")
        )
        s = re.sub(r"\\cite[pt]?\{([^{}]*)\}", lambda m: cite(m[1]), s)
        s = re.sub(
            r"\\(?:label|bibliographystyle|bibliography|vspace|hspace)\{[^{}]*\}|\\(?:centering|noindent|hfill)\b",
            "",
            s,
        )
        for _ in range(8):
            s, n = re.subn(
                r"\\(textbf|emph|textit|texttt|underline)\{([^{}]*)\}",
                lambda m: "<{0}>{1}</{0}>".format(
                    dict(
                        textbf="b", emph="em", textit="i", texttt="code", underline="u"
                    )[m[1]],
                    m[2],
                ),
                s,
            )
            if not n:
                break
        s = (
            s.replace(r"\\", "<br>")
            .replace(r"\%", "%")
            .replace(r"\&amp;", "&amp;")
            .replace("~", " ")
        )
        return re.sub(
            r"\$(.+?)\$|\\\((.+?)\\\)", lambda m: math(unescape(m[1] or m[2])), s
        )

    def get(cmd, body=src):
        m = re.search(r"\\" + cmd + r"\*?\{((?:[^{}]|\{[^{}]*\})*)\}", body)
        return inline(m[1]) if m else ""

    body = src.split(r"\begin{document}", 1)[-1].split(r"\end{document}")[0]
    if r"\begin{document}" not in src:
        logs.append(r"Missing \begin{document}")
        body = re.sub(r"\\(?:title|author|date|documentclass)\{[^{}]+\}", "", body)
    out = []
    if get("Title") and not get("title"):
        out.append("<h1>" + get("Title") + "</h1>")
        if get("author"):
            out.append("<center>" + get("author") + "</center>")
        if get("abstract"):
            out.append("<aside><b>Abstract</b> " + get("abstract") + "</aside>")
    body = re.sub(r"\\(?:setcounter|addtocounter)\{[^{}]*\}\{[^{}]*\}", "", body)
    if get("title"):
        out.append(
            "<h1>"
            + get("title")
            + "</h1><center>"
            + get("author")
            + "<br>"
            + get("date")
            + "</center>"
        )
    numbering = [0, 0, 0]
    eq = table = 0

    def paragraphs(text):
        for para in re.split(r"\n\s*\n", text.replace(r"\maketitle", "").strip()):
            if para.strip():
                out.append("<p>" + inline(para) + "</p>")

    token = re.compile(
        r"\\(subsubsection|subsection|section)(\*?)\{((?:[^{}]|\{[^{}]*\})*)\}|\\begin\{(abstract|equation\*?|align\*?|itemize|enumerate|table\*?|tabular|center)\}(.*?)\\end\{\4\}|\\\[(.*?)\\\]|\$\$(.*?)\$\$|\\(?:newpage|clearpage)",
        re.S,
    )
    pos = 0
    for m in token.finditer(body):
        paragraphs(body[pos : m.start()])
        pos = m.end()
        env = m[4] or ""
        raw = (m[5] or "").strip()
        if m[1]:
            level = m[1].count("sub")
            num = ""
            if not m[2]:
                numbering[level] += 1
                numbering[level + 1 :] = [0] * (2 - level)
                num = ".".join(map(str, numbering[: level + 1])) + " "
            out.append("<h{0}>{1}{2}</h{0}>".format(level + 2, num, inline(m[3])))
        elif env == "abstract":
            out.append(
                "<aside><center><b>Abstract</b></center>" + inline(raw) + "</aside>"
            )
        elif env in ("itemize", "enumerate"):
            tag = "ul" if env == "itemize" else "ol"
            out.append(
                "<"
                + tag
                + ">"
                + "".join(
                    "<li>" + inline(item) + "</li>" for item in raw.split(r"\item")[1:]
                )
                + "</"
                + tag
                + ">"
            )
        elif env.startswith("tab"):
            table += 1
            caption = get("caption", raw)
            if caption:
                out.append(f"<center>Table {table}: {caption}</center>")
            rows = raw.split(r"\begin{tabular}")[-1].split(r"\end{tabular}")[0]
            rows = re.sub(
                r"^\s*\{[^{}]*\}|\\(?:toprule|midrule|bottomrule|hline|centering)|\\caption\{[^{}]*\}|\[[htbpH!]+\]",
                "",
                rows,
            )
            out.append(
                "<table>"
                + "".join(
                    "<tr>"
                    + "".join("<td>" + inline(c) + "</td>" for c in row.split("&"))
                    + "</tr>"
                    for row in rows.split(r"\\")
                    if row.strip()
                )
                + "</table>"
            )
        elif env == "center":
            out.append("<center>" + inline(raw) + "</center>")
        elif env or m[6] or m[7]:
            if env and "*" not in env:
                eq += 1
                out.append(f'<span style="float:right">({eq})</span>')
            if env.startswith("align"):
                raw = r"\begin{aligned}" + raw + r"\end{aligned}"
            out.append(math(raw or m[6] or m[7] or "", True))
        else:
            out.append("<hr>")
    paragraphs(body[pos:])
    if citations:
        out.append("<h2>References</h2>")
        for i, key in enumerate(citations, 1):
            out.append(f"<p>[{i}] {esc(refs[key])}</p>")
    return dict(html="".join(out), logs=logs, inputs=sorted(used))
