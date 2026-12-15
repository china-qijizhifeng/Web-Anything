"""Build the redistributable public catalog from an authorized-browser-export directory.
Run offline with lxml installed. No raw page, account, session or hydration payload is shipped.
"""

import copy
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from lxml import etree, html

root = Path(sys.argv[1])
routes = root / "routes"
out = Path("static/captured")
out.mkdir(parents=True, exist_ok=True)
pool = root / "assets/_shared_pool"
assets = {}
rows = {}
facets = {}
samples = []
members = []
files = {}
icons = {}
filters = {}
sources = {}
names = [
    "models",
    "models_2",
    "models_3",
    "datasets",
    "spaces",
    "papers",
    "papers_2611_22790",
    "collections",
    "organizations",
    "docs",
    "docs_hub_containers",
    "tasks",
    "users",
    "learn",
    "pricing",
    "pro",
    "blog",
    "containers",
    "hardware",
    "languages",
    "enterprise",
]
names += sorted(
    f.stem.split(".")[0]
    for f in routes.glob("*.dom.html")
    if f.name.startswith(
        (
            "deepseek_",
            "coherelabs_",
            "ideogram_",
            "nanbeige_",
            "datasets_google",
            "datasets_harness",
            "datasets_vyber",
        )
    )
)
for name in names:
    for x in json.loads((routes / (name + ".assets.json")).read_text())["assets"]:
        if x.get("path") and x.get("bytes", 0) < 1000000:
            assets[unquote(x["url"])] = pool / Path(x["path"]).name


def asset(url):
    f = assets.get(unquote(urljoin("https://huggingface.co/", url or "")))
    if not f or f.suffix not in (".webp", ".png", ".jpg", ".jpeg", ".woff2", ".svg", ".gif", ".avif"):
        return ""
    data = f.read_bytes()
    if f.suffix == ".svg" and re.search(
        rb'<script|<foreignObject|(?:href|src)="https?:|onload=', data, re.IGNORECASE
    ):
        return ""
    (out / f.name).write_bytes(data)
    return "/static/captured/" + f.name


def doc(name):
    data = (routes / (name + ".dom.html")).read_bytes()
    sources[name] = hashlib.sha256(data).hexdigest()
    return html.fromstring(data.decode())


def props(n, target):
    return json.loads(n.xpath("//*[@data-target=$t]", t=target)[0].get("data-props"))


def txt(n):
    return " ".join(n.text_content().split())


def clean(n):
    n = copy.deepcopy(n)
    etree.strip_elements(
        n,
        etree.Comment,
        "dialog",
        "input",
        "script",
        "style",
        "iframe",
        "form",
        "object",
        "video",
        "source",
        "picture",
        "audio",
        "embed",
        with_tail=False,
    )
    for x in list(n.iter()):
        if x.tag == "code":
            x.set("title", "Copy code")
            x.set("role", "button")
            x.set("tabindex", "0")
            x.set("data-command", "copy")
        if x.tag == "img":
            src = asset(x.get("src"))
            if not src:
                if "figures/logo.svg" in x.get("src", ""):
                    x.tag = "strong"
                    x.attrib.clear()
                    x.set("class", "deep-logo")
                    x.text = "deepseek"
                elif "figures/badge.svg" in x.get("src", ""):
                    x.tag = "span"
                    x.attrib.clear()
                    x.set("class", "deep-badge")
                    x.text = "DeepSeek   Homepage"
                else:
                    x.drop_tree()
                continue
            x.set("src", src)
        if x.tag == "a":
            href = x.get("href", "")
            if (
                not href.startswith(("/", "#"))
                or href.startswith("//")
                or (
                    href not in rows
                    and href not in ("/models", "/datasets")
                    and not href.startswith("#")
                )
            ):
                x.tag = "span"
                x.attrib.pop("href", None)
        if x.tag in ("button", "label", "summary") and x.get("class") != "paper-vote":
            x.tag = "span"
        for attr, val in list(x.attrib.items()):
            if x.tag == "code" and attr in ("data-command", "role", "tabindex"):
                continue
            if (
                attr.startswith(("on", "data-"))
                or attr
                in (
                    "tabindex",
                    "role",
                    "for",
                    "target",
                    "download",
                    "autofocus",
                    "contenteditable",
                    "srcset",
                    "poster",
                    "action",
                )
                or ("http" in val and attr != "xmlns")
                or "url(" in val
                and "url(#" not in val
            ):
                del x.attrib[attr]
    return (
        html.tostring(n, encoding="unicode", with_tail=False)
        .replace("viewbox=", "viewBox=")
        .replace("preserveaspectratio=", "preserveAspectRatio=")
    )


def add(
    path,
    kind,
    title,
    owner="",
    desc="",
    image="",
    likes=0,
    downloads=0,
    updated="",
    size=0,
    card="",
    body="",
    featured=0,
):
    if path not in rows:
        rows[path] = [
            path,
            kind,
            title,
            owner,
            desc,
            image,
            likes or 0,
            downloads or 0,
            updated or "",
            size or 0,
            card,
            body,
            0,
            featured,
        ]


def tag(path, facet, values):
    if not isinstance(values, list):
        values = [values]
    for v in values:
        if v and isinstance(v, str):
            v = v.split(":")[-1]
            facets.setdefault((path, facet, v.lower()), [path, facet, v])


def person(handle, data=None):
    data = data or {}
    if handle:
        add(
            "/" + handle,
            "author",
            data.get("fullname") or handle,
            handle,
            "",
            asset(data.get("avatarUrl")),
            data.get("followerCount"),
        )


def repo(d, kind, card="", featured=0):
    if d.get("private") or not d.get("id") or "/" not in d["id"]:
        return
    path = ("/" if kind == "model" else "/" + kind + "s/") + d["id"]
    if path in rows:
        return
    owner = d["id"].split("/")[0]
    person(owner, d.get("authorData"))
    info = d.get("datasetsServerInfo") or {}
    size = d.get("numParameters") or info.get("numRows") or 0
    desc = d.get("shortDescription") or d.get("ai_short_description") or ""
    add(
        path,
        kind,
        d.get("title") or d["id"],
        owner,
        desc,
        rows["/" + owner][5],
        d.get("likes"),
        d.get("downloads"),
        d.get("lastModified"),
        size,
        card,
        featured=featured,
    )
    task = d.get("pipeline_tag") or d.get("ai_category")
    tag(path, "pipeline_tag", task)
    tag(path, "library", d.get("sdk") or info.get("libraries"))
    tag(path, "inference_provider", [p["provider"] for p in d.get("availableInferenceProviders", [])])
    tag(path, "format", info.get("formats"))
    tag(path, "modality", info.get("modalities"))
    if d.get("isBenchmark"):
        tag(path, "benchmark", "official")
    if d.get("isTraces"):
        tag(path, "format", "agent-traces")
    if d.get("isEnvironment"):
        tag(path, "other", "rl-environment")
    if kind == "model":
        if "gguf" in path.lower():
            tag(path, "other", ["llama.cpp", "lmstudio", "ollama", "jan"])
        if "mlx" in path.lower():
            tag(path, "other", "mlx-lm")
        if "gguf" in path.lower():
            tag(path, "library", "gguf")
        if "mlx" in path.lower():
            tag(path, "library", "mlx")
        if "diffus" in path.lower():
            tag(path, "library", "diffusers")
        if not ("gguf" in path.lower() or "mlx" in path.lower()) and any(
            x in path.lower() for x in ["qwen", "llama", "gemma", "deepseek", "nanbeige"]
        ):
            tag(path, "library", ["transformers", "pytorch"])
    meta = {
        k: d[k]
        for k in [
            "id",
            "pipeline_tag",
            "numParameters",
            "sdk",
            "tags",
            "datasetsServerInfo",
            "lastModified",
            "shortDescription",
        ]
        if k in d
    }
    files[path] = [desc or "\n".join(f"{k}: {v}" for k, v in meta.items()), meta]


css = assets["https://huggingface.co/front/build/kube-eb302cf/style.css"].read_text()
css = re.sub(
    r"@font-face\{[^}]*\}",
    lambda m: m[0] if "-latin-" in m[0] and asset(re.search(r"url\(([^)]+)", m[0])[1]) else "",
    css,
)


def localize(m):
    u = m[1].strip(" \"'")
    if u.startswith(("data:", "#")):
        return m[0]
    return "url(" + (asset(u) or "data:,") + ")"


css = re.sub(r"url\(([^)]*)\)", localize, css)
css = css.replace("https://img.shields.io/", "/static/captured/").replace(
    "https://tailwindcss.com", "tailwindcss.com"
)
Path("static/hub.css").write_text(css)
icons["logo"] = asset("/front/assets/huggingface_logo-noborder.svg")
for name in ["models", "models_2", "models_3", "datasets", "spaces"]:
    n = doc(name)
    kind = name.split("_")[0][:-1]
    values = props(n, kind.title() + "List")["initialValues"]
    for a in n.xpath("//header//a[.//svg]"):
        if txt(a) and len(txt(a)) < 28:
            icons[txt(a)] = clean(a.xpath(".//svg")[0])
    if name in ("models", "datasets"):
        filters[name] = []
        for a in n.xpath("//main//a[starts-with(@href,$f)]", f="/" + name + "?"):
            query = parse_qsl(urlsplit(a.get("href")).query)
            if not query or query[0][0] in ("p", "sort"):
                continue
            key, val = query[0]
            val = val.split(":")[-1]
            etree.strip_elements(a, "style", with_tail=False)
            if a.xpath(".//svg"):
                filters[name].append([key, val, txt(a), clean(a.xpath(".//svg")[0])])
    cards = {a.get("href"): a.getparent() for a in n.xpath("//main//article/a")}
    if name == "spaces":
        space_order = ["/spaces/" + d["id"] for d in values["spaces"] if not d.get("private")]
    for group in ["featuredSpaces", "spaces"] if name == "spaces" else [kind + "s"]:
        for d in values[group]:
            path = ("/" if kind == "model" else "/" + kind + "s/") + d["id"]
            repo(d, kind, featured=int(group == "featuredSpaces"))
            if path in cards and path in rows:
                a = copy.deepcopy(cards[path])
                if kind == "space":
                    for el in a.xpath('.//span[@class="text-white"]'):
                        if txt(el).replace(".", "").rstrip("k").isdigit():
                            el.text = "__LIKES__"
                elif d.get("likes"):
                    etree.strip_elements(a, etree.Comment, with_tail=False)
                    last = a.xpath(".//svg")[-1]
                    if last.tail and re.fullmatch(r"\s*[\d.kM]+\s*", last.tail):
                        last.tail = " __LIKES__"
                rows[path][10] = clean(a)
    if name == "spaces":
        for el in n.xpath(
            "//main//*[self::button or self::a or self::div][./svg and string-length(normalize-space(.))<28]"
        ):
            if txt(el):
                icons[txt(el)] = clean(el.xpath("./svg")[0])
for name in ["organizations", "users"]:
    for a in doc(name).xpath("//main//article[.//h4]"):
        path = a.xpath(".//a")[0].get("href")
        if not path or not re.fullmatch("/[A-Za-z0-9_.-]+", path):
            continue
        title = txt(a.xpath(".//h4")[0])
        details = txt(a).split(title, 1)[-1].strip()
        image = asset(next(iter(a.xpath(".//img/@src")), ""))
        person(path[1:])
        rows[path][1:6] = [
            "organization" if name == "organizations" else "user",
            title,
            path[1:],
            details,
            image,
        ]
        tag(path, "type", details.split("•")[0].replace("Enterprise", "").strip() or "Community")
        rows[path][10] = clean(a)
for name in names:
    if not name.startswith(("deepseek_", "coherelabs_", "ideogram_", "nanbeige_", "datasets_")):
        continue
    n = doc(name)
    kind = "dataset" if name.startswith("datasets") else "model"
    d = props(n, kind.title() + "Header")[kind]
    path = ("/datasets/" if kind == "dataset" else "/") + d["id"]
    if path not in rows:
        repo(d, kind)
    if path not in rows:
        continue
    row = rows[path]
    row[6] = d.get("likes", row[6])
    tag(path, "library", d.get("library_name"))
    for a in n.xpath("//main/*[1]//a[starts-with(@href,$pre)]", pre="/" + kind + "s?"):
        for k, v in parse_qsl(urlsplit(a.get("href")).query):
            tag(path, k, v)
    for v in d.get("tags", []):
        if v.startswith(("license:", "language:")):
            tag(path, v.split(":")[0], v)
    article = max(
        n.xpath('//main//div[contains(@class,"prose")]'), key=lambda a: len(txt(a)), default=None
    )
    if article is not None:
        row[11] = clean(article)
        row[4] = next((txt(x) for x in article.xpath(".//p") if len(txt(x)) > 60), "")[:650]
        files[path][0] = "\n\n".join(txt(x) for x in article if isinstance(x.tag, str) and txt(x))
    if kind == "model" and "vllm" in files[path][0].lower():
        tag(path, "other", "vllm")
    if kind == "model":
        files[path][1].update(
            {k: d[k] for k in ("config", "library_name", "pipeline_tag", "tags") if k in d}
        )
    if n.xpath('//*[@data-target="DatasetViewer"]'):
        sample = props(n, "DatasetViewer")["data"]["sampleData"]["sampleData"]
        for r in sample["rows"]:
            cells = {
                k: v.get("value")
                for k, v in r["cells"].items()
                if k
                in (
                    "task_id",
                    "pool",
                    "instruction",
                    "difficulty",
                    "language",
                    "category",
                    "reward",
                    "source",
                )
            }
            samples.append([path, r["rowIdx"], json.dumps(cells, ensure_ascii=False)])
    if n.xpath('//*[@data-target="DatasetLeaderboard"]'):
        for x in props(n, "DatasetLeaderboard")["evalResults"]:
            repo(
                {
                    "id": x["modelId"],
                    "authorData": x["author"],
                    "numParameters": x.get("num_parameters"),
                },
                "model",
            )
            samples.append(
                [
                    path,
                    x["rank"],
                    json.dumps(
                        {
                            "Model": x["modelId"],
                            "Score": x["value"],
                            "Parameters": x.get("num_parameters"),
                            "Source": (x.get("source") or {}).get("name"),
                        }
                    ),
                ]
            )
for name in ["papers", "papers_2611_22790"]:
    n = doc(name)
    papers = props(n, "DailyPapers")["dailyPapers"] if name == "papers" else [props(n, "PaperContent")]
    for entry in papers:
        d = entry["paper"]
        path = "/papers/" + d["id"]
        org = d.get("organization") or {}
        owner = org.get("name") or "Research community"
        if org:
            person(owner, org)
        add(
            path,
            "paper",
            d["title"],
            owner,
            d.get("summary"),
            asset(entry.get("thumbnail")),
            d.get("upvotes"),
            d.get("githubStars"),
            d.get("publishedAt"),
            body=", ".join(a["name"] for a in d.get("authors", []) if not a.get("hidden")),
        )
        tag(path, "type", owner)
        if name == "papers":
            a = n.xpath("//article[.//a[@href=$p]]", p=path)[0]
            vote = a.xpath(".//label")[0]
            vote.tag = "button"
            vote.attrib.clear()
            vote.set("class", "paper-vote")
            vote.set("value", path)
            vote.set("aria-label", "Upvote")
            vote.xpath('.//div[@class="leading-none"]')[0].text = "__LIKES__"
            card = clean(a)
            rows[path][10] = card
n = doc("collections")
for d in props(n, "CollectionsList")["collections"]:
    if d.get("private"):
        continue
    path = "/collections/" + re.sub(r"-[a-f0-9]{24}$", "", d["slug"])
    owner = d["owner"]["name"]
    person(owner, d["owner"])
    add(
        path,
        "collection",
        d["title"],
        owner,
        d.get("description"),
        asset(d["owner"].get("avatarUrl")),
        d.get("upvotes"),
        updated=d["lastUpdated"],
    )
    for x in d["items"]:
        kind = x.get("type")
        if kind not in ["model", "dataset", "space"]:
            continue
        repo(x, kind)
        target = ("/" if kind == "model" else "/" + kind + "s/") + x["id"]
        if target in rows and [path, target] not in members:
            members.append([path, target])
            tag(path, "type", kind)
for a in doc("docs").xpath("//main//a[.//p]"):
    path = a.get("href", "")
    if not path.startswith("/docs/"):
        continue
    paras = a.xpath(".//p")
    add(path, "doc", txt(paras[0]), "Hugging Face", txt(paras[-1]))
    tag(
        path,
        "type",
        "Libraries"
        if "library" in txt(a).lower()
        else "Tools"
        if "tool" in txt(a).lower()
        else "Guides",
    )
for name in [
    "docs_hub_containers",
    "learn",
    "pricing",
    "pro",
    "blog",
    "containers",
    "hardware",
    "languages",
    "tasks",
    "enterprise",
]:
    n = doc(name)
    blocks = [
        txt(x)
        for x in n.xpath("//main//h1|//main//h2|//main//h3|//main//p|//main//li")
        if 1 < len(txt(x)) < 1400
    ]
    if name == "docs_hub_containers":
        add(
            "/docs/hub/containers",
            "doc",
            "Container Repos",
            "Hugging Face",
            "Host Docker and other OCI images on the Hub",
            body="\n\n".join(blocks),
        )
    else:
        add("/" + name, "guide", name.title(), "Hugging Face", body="\n\n".join(dict.fromkeys(blocks)))
for path, row in rows.items():
    if row[1] == "dataset" and not any(s[0] == path for s in samples):
        for i, (k, v) in enumerate(files[path][1].items()):
            samples.append([path, i, json.dumps({"Field": k, "Value": v})])
    if row[1] in ("model", "space", "dataset") and not row[4]:
        row[4] = " · ".join(
            t[2] for t in facets.values() if t[0] == path and t[1] != "inference_provider"
        )
data = {
    "items": list(rows.values()),
    "files": files,
    "facets": list(facets.values()),
    "samples": samples,
    "membership": members,
}


def scrub(data):
    s = json.dumps(data, ensure_ascii=False).replace("https://<", "<")
    s = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "", s)
    s = re.sub(r'https?://[^\s"<>\\]+', "", s)
    assert not re.search(r"(?i)hf_[a-z0-9]{25,}|bearer\s+[\w.-]{20,}|eyJ[\w_-]{30,}\.", s)
    json.loads(s)
    return s


Path("catalog.json.gz").write_bytes(gzip.compress(scrub(data).encode(), mtime=0))
Path("design.json").write_text(scrub({"icons": icons, "filters": filters, "space_order": space_order}))
Path("provenance.json").write_text(
    json.dumps(
        {
            "source_sha256": sources,
            "items": len(rows),
            "files": len(files),
            "assets": len(list(out.iterdir())),
        },
        indent=2,
    )
)
print(len(rows), len(files), len(samples), len(members), icons["logo"])
