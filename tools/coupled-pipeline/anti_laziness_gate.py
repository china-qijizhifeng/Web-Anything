#!/usr/bin/env python3
"""Offline-capable anti-stubbing evidence gates for Flask/static mirrors.

Static checks are heuristics, not a fidelity verdict. Runtime checks fail closed:
missing probes/dependencies/data are reported as skipped, never as a pass. The
HTTP client adapter accepts Flask's app.test_client() without opening sockets.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler


GATE_NAMES = ("no_mega_stub", "no_dead_or_collapsed_entry", "mutation_reload_persistence", "no_hardcoded_catalog", "no_empty_detail_engagement", "no_placeholder_metadata")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
IGNORED = {"script", "style", "template", "noscript", "head", "svg"}
SUBSTANTIVE = {"a", "button", "input", "select", "textarea", "img", "p", "li", "td", "th", "label", "h1", "h2", "h3", "h4", "video", "audio", "summary"}


class Node:
    def __init__(self, tag: str, attrs=(), parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children: list[Node] = []
        self.parts: list[str] = []
        self.content: list = []

    def ancestors(self):
        node = self
        while node:
            yield node
            node = node.parent

    @property
    def hidden(self):
        return any(n.tag in IGNORED or "hidden" in n.attrs or n.attrs.get("aria-hidden") == "true"
                   or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", n.attrs.get("style") or "", re.I)
                   for n in self.ancestors())

    def text(self):
        if self.hidden:
            return ""
        return re.sub(r"\s+", " ", " ".join(c if isinstance(c, str) else c.text() for c in self.content)).strip()


class Document(HTMLParser):
    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.root = Node("document")
        self.current = self.root
        self.nodes: list[Node] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        self.current.content.append(node)
        self.nodes.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for node in self.current.ancestors():
            if node.tag == tag:
                self.current = node.parent or self.root
                return

    def handle_data(self, data):
        self.current.parts.append(data)
        self.current.content.append(data)


def _report(findings, checked, *, skipped=None):
    return {"status": "failed" if findings else ("skipped" if skipped else "passed"),
            "passed": False if findings else (None if skipped else True),
            "checked": checked, "findings": findings, **({"reason": skipped} if skipped else {})}


def _normalize(text):
    return re.sub(r"\s+", "", text).casefold()


def _parameterized(route):
    return bool(re.search(r"[<>{}:*]|(?:^|/)\d+(?:/|$)", urlsplit(route).path) or urlsplit(route).query)


def discover_route_templates(site_dir: Path):
    """Read Python AST only: no app import, DB initialization, or source execution.

    Follows local render helpers and Blueprint constructor prefixes. Computed
    routing/template expressions need an explicit route_to_template_map.
    """
    result: dict[str, set[str]] = defaultdict(set)
    for path in sorted(Path(site_dir).rglob("*.py")):
        if any(p in {"vendor", ".venv", "node_modules", "__pycache__"} for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeError):
            continue
        functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        prefixes = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) and n.value.func.id == "Blueprint":
                prefix = next((k.value.value for k in n.value.keywords if k.arg == "url_prefix" and isinstance(k.value, ast.Constant)), "")
                for target in n.targets:
                    if isinstance(target, ast.Name):
                        prefixes[target.id] = str(prefix).rstrip("/")

        def templates(fn, seen):
            if fn.name in seen:
                return set()
            seen = seen | {fn.name}
            found = set()
            for call in ast.walk(fn):
                if not isinstance(call, ast.Call):
                    continue
                name = call.func.id if isinstance(call.func, ast.Name) else ""
                if name == "render_template" and call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                    found.add(call.args[0].value)
                elif name in functions:
                    found.update(templates(functions[name], seen))
            return found

        for fn in functions.values():
            for dec in fn.decorator_list:
                if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute) or dec.func.attr not in {"route", "get"}:
                    continue
                if not dec.args or not isinstance(dec.args[0], ast.Constant) or not isinstance(dec.args[0].value, str):
                    continue
                obj = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                route = prefixes.get(obj, "") + dec.args[0].value
                result[route].update(templates(fn, set()))
    return {r: sorted(t) for r, t in result.items()}


def check_no_mega_stub(site_dir, route_to_template_map=None, *, html_by_route=None):
    mapping = route_to_template_map if route_to_template_map is not None else discover_route_templates(Path(site_dir))
    by_template = defaultdict(set)
    for route, templates in mapping.items():
        if not _parameterized(route):
            for template in ([templates] if isinstance(templates, str) else templates):
                by_template[template].add(urlsplit(route).path.rstrip("/") or "/")
    findings = [{"code": "mega_stub", "template": t, "routes": sorted(routes), "family_count": len(routes)}
                for t, routes in sorted(by_template.items()) if len(routes) >= 5]
    evidence = "rendered_html"
    if html_by_route is None:
        evidence = "static_html_heuristic"
        html_by_route = {}
        for path in sorted(Path(site_dir).rglob("*.html")):
            if path.name.startswith("_") or "partials" in path.parts:
                continue
            if not any(p in {"vendor", ".venv", "node_modules"} for p in path.parts):
                html = path.read_text(encoding="utf-8", errors="replace")
                # Unrendered Jinja cannot establish rendered sparsity.
                if "{{" not in html and "{%" not in html:
                    html_by_route[str(path.relative_to(site_dir))] = html
    for route, html in html_by_route.items():
        doc = Document(html)
        if any(n.tag == "meta" and (n.attrs.get("http-equiv") or "").lower() == "refresh" for n in doc.nodes):
            continue
        text = doc.root.text()
        # CJK characters are lexical units; whitespace-only counts misclassify Chinese UIs.
        words = len(re.findall(r"[\u3400-\u9fff]|[^\W_]+", text, re.UNICODE))
        elements = sum(not n.hidden and n.tag in SUBSTANTIVE for n in doc.nodes)
        if words < 25 or elements < 15:
            findings.append({"code": "sparse_page", "route": route, "words": words, "substantive_elements": elements, "evidence": evidence})
    return _report(findings, len(mapping) + len(html_by_route), skipped="no inspectable HTML or routes" if not mapping and not html_by_route else None)


def _interactive(node):
    return (node.tag in {"a", "button", "summary", "input", "select"}
            or bool(node.attrs.get("onclick"))
            or any(k.startswith("data-") and re.search(r"(?:^|-)(?:action|click|toggle|target|href|route|handler|url|on|command)(?:-|$)", k[5:]) for k in node.attrs))


def check_no_dead_or_collapsed_entry(html_by_route):
    findings = []
    for route, html in html_by_route.items():
        doc = Document(html)
        dead = []
        links = defaultdict(set)
        for node in doc.nodes:
            if node.hidden:
                continue
            text = node.text()
            classes = node.attrs.get("class") or ""
            is_card_subpart = bool(re.search(r"(?:card|entry)[_-](?:meta|stats|desc|info|body|head|foot|footer|title|sub|badge|tag|date|time|author|up)\b", classes))
            entry_class = bool(re.search(r"(?:^|[\s_-])(?:card|entry)(?:$|[\s_-])", classes)) and not is_card_subpart
            marker = any(x in " ".join(node.parts) for x in ("›", ">", "查看更多"))
            if (entry_class or marker) and text and not any(_interactive(n) for n in node.ancestors()):
                # A card wrapping a real link/button is a legitimate linked entry.
                descendants = [n for n in doc.nodes if n is not node and node in n.ancestors()]
                if not any(_interactive(n) and not n.hidden for n in descendants):
                    dead.append(node)
            if node.tag == "a":
                href = (node.attrs.get("href") or "").strip()
                parsed = urlsplit(href)
                if href and parsed.path and not parsed.query and not parsed.fragment and parsed.scheme in {"", "http", "https"} and text:
                    links[href].add(re.sub(r"[\s›>]+", "", text))
        for node in dead:
            if not any(parent in dead for parent in list(node.ancestors())[1:]):
                findings.append({"code": "dead_visual_entry", "route": route, "label": node.text()[:160], "class": node.attrs.get("class", "")})
        for href, labels in sorted(links.items()):
            labels.discard("")
            if len(labels) >= 3:
                findings.append({"code": "collapsed_fallback", "route": route, "href": href, "labels": sorted(labels)})
    return _report(findings, len(html_by_route), skipped="no rendered routes" if not html_by_route else None)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HTTPReader:
    """Session-preserving local HTTP or Flask test-client transport."""
    def __init__(self, base_url, client=None):
        self.base_url, self.client = base_url, client
        self.opener = build_opener(HTTPCookieProcessor(), _NoRedirect())

    def get(self, path):
        if self.client is not None:
            r = self.client.get(path, follow_redirects=False)
            return r.status_code, r.get_data(as_text=True)
        try:
            response = self.opener.open(urljoin(self.base_url.rstrip("/") + "/", path), timeout=10)
        except HTTPError as exc:
            response = exc
        with response as r:
            return r.status, r.read().decode("utf-8", errors="replace")


def _http_matches(html, expected):
    if not isinstance(expected.get("text_contains"), str) or not expected["text_contains"]:
        raise ValueError("HTTP expectation requires nonempty text_contains")
    return _normalize(expected["text_contains"]) in _normalize(Document(html).root.text())


def check_mutation_reload_persistence(base_url, probes, *, client=None, page=None):
    """Browser probe: {route, actions:[{action,selector,value?}], expect:{selector,text|value|checked}}.

    Flask helper probe: {route, request:{method,path,data|json}, expect:{text_contains}}.
    Checks the expectation is false BEFORE mutation, then true both before and
    after reload. HTTP probes verify server state only, not JavaScript behavior.
    """
    if not probes:
        return _report([], 0, skipped="no mutation probes supplied")
    if page is None and client is None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    return check_mutation_reload_persistence(base_url, probes, page=browser.new_page())
                finally:
                    browser.close()
        except Exception as exc:
            return _report([], 0, skipped=f"browser unavailable: {type(exc).__name__}: {exc}")
    findings = []
    for i, probe in enumerate(probes):
        try:
            route, expected = probe["route"], probe["expect"]
            if client is not None:
                reader = HTTPReader(base_url, client)
                status, before = reader.get(route)
                if status != 200 or _http_matches(before, expected):
                    raise ValueError("precondition failed: expectation already true or route unavailable")
                req = probe["request"]
                if req.get("method", "POST").upper() not in {"POST", "PUT", "PATCH", "DELETE"}:
                    raise ValueError("mutation request must use a write method")
                response = client.open(req["path"], method=req.get("method", "POST"),
                                       **{k: req[k] for k in ("json", "data") if k in req})
                if response.status_code >= 400:
                    raise ValueError(f"mutation HTTP {response.status_code}")
                for _ in range(2):  # Independent GETs are the HTTP reload equivalent.
                    status, html = reader.get(route)
                    if status != 200 or not _http_matches(html, expected):
                        raise AssertionError("mutated state missing on fresh GET")
            else:
                from playwright.sync_api import expect
                page.goto(urljoin(base_url, route), wait_until="domcontentloaded")
                target = page.locator(expected["selector"])
                kind = next((k for k in ("text", "value", "checked") if k in expected), None)
                if kind is None:
                    raise ValueError("expect requires text, value, or checked")
                def assert_state(negate=False):
                    assertion = expect(target)
                    if kind == "text":
                        (assertion.not_to_have_text if negate else assertion.to_have_text)(str(expected[kind]))
                    elif kind == "value":
                        (assertion.not_to_have_value if negate else assertion.to_have_value)(str(expected[kind]))
                    else:
                        assertion.to_be_checked(checked=bool(expected[kind]) != negate)
                assert_state(negate=True)
                if not probe.get("actions"):
                    raise ValueError("no mutation actions")
                for action in probe["actions"]:
                    locator = page.locator(action["selector"])
                    op = action["action"]
                    if op in {"click", "check", "uncheck"}:
                        getattr(locator, op)()
                    elif op in {"fill", "select_option", "press"}:
                        getattr(locator, op)(str(action["value"]))
                    elif op == "submit":
                        locator.evaluate("form => form.requestSubmit()")
                    else:
                        raise ValueError(f"unsupported action: {op}")
                assert_state()
                page.reload(wait_until="domcontentloaded")
                assert_state()
        except Exception as exc:
            findings.append({"code": "mutation_not_persisted", "probe": probe.get("name", i), "detail": f"{type(exc).__name__}: {exc}"})
    report = _report(findings, len(probes))
    report["transport"] = "flask_test_client" if client is not None else "playwright"
    return report


def _quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


def _result_values(body):
    try:
        value = json.loads(body)
    except ValueError:
        doc = Document(body)
        # Exclude echoed queries in forms, headings, scripts and document titles.
        return [n.text() for n in doc.nodes if n.tag in {"a", "p", "li", "td", "span", "div"}
                and not n.hidden and not any(p.tag in {"form", "header", "nav", "h1", "h2", "h3"} for p in n.ancestors())
                and not any(c.tag in {"form", "header", "nav", "h1", "h2", "h3", "input"} for c in doc.nodes if c is not n and n in c.ancestors())]
    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k not in {"query", "keyword", "q", "search", "message"}:
                    yield from walk(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from walk(v)
        elif isinstance(obj, str):
            yield obj
    return list(walk(value))


def check_no_hardcoded_catalog(base_url, db_path, search_path="/search", query_param="keyword", sample_count=5, *, client=None, table=None, title_column=None):
    if sample_count < 1:
        raise ValueError("sample_count must be positive")
    findings, samples = [], []
    try:
        with sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True) as conn:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            selected = []
            for name in ([table] if table else sorted(tables, key=lambda t: (t not in {"videos", "hotels"}, t))):
                if name not in tables:
                    raise ValueError(f"table not found: {name}")
                cols = list(conn.execute(f"PRAGMA table_info({_quote_identifier(name)})"))
                title = title_column or next((c[1] for c in cols if c[1] in {"title", "name", "hotel_name", "video_title"}), None)
                if not title or title not in {c[1] for c in cols}:
                    continue
                order = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]] or [title]
                qtitle = _quote_identifier(title)
                rows = conn.execute(f"SELECT {qtitle} FROM {_quote_identifier(name)} WHERE {qtitle} IS NOT NULL AND TRIM({qtitle}) != '' ORDER BY " + ','.join(map(_quote_identifier, order))).fetchall()
                if len(rows) > 3:
                    selected = rows
                    break
            if not selected:
                return _report([], 0, skipped="no eligible catalog with more than three titled records")
            start = max(3, len(selected) // 2)
            count = min(sample_count, len(selected) - start)
            indices = sorted({start + (len(selected) - 1 - start) * i // max(1, count - 1) for i in range(count)})
            samples = [{"table": name, "column": title, "offset": i, "title": str(selected[i][0])} for i in indices]
        reader = HTTPReader(base_url, client)
        for sample in samples:
            path = search_path + ("&" if "?" in search_path else "?") + urlencode({query_param: sample["title"]})
            status, body = reader.get(path)
            # Exact result field match prevents query echo and substring false passes.
            if status != 200 or _normalize(sample["title"]) not in {_normalize(v) for v in _result_values(body)}:
                findings.append({"code": "catalog_record_missing", **sample, "status_code": status, "search_path": path})
    except Exception as exc:
        findings.append({"code": "catalog_check_error", "detail": f"{type(exc).__name__}: {exc}"})
    report = _report(findings, len(samples))
    report["samples"] = samples
    return report


def check_no_empty_detail_engagement(db_path, max_empty_ratio=0.10):
    """Check each video, including the catalog tail, without multiplying joins."""
    if not 0 <= max_empty_ratio <= 1:
        raise ValueError("max_empty_ratio must be between 0 and 1")
    findings, counts, total = [], {}, 0
    try:
        with sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'videos' not in tables:
                return _report([], 0, skipped='no videos table')
            total = conn.execute('SELECT COUNT(*) FROM videos').fetchone()[0]
            if not total:
                return _report([{'code': 'empty_video_catalog'}], 0)
            video_cols = {r[1] for r in conn.execute('PRAGMA table_info(videos)')}
            for table in ('comments', 'danmaku'):
                if table not in tables:
                    findings.append({'code': 'missing_engagement_table', 'table': table})
                    continue
                cols = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
                if 'bvid' in video_cols and 'bvid' in cols:
                    key, foreign = 'bvid', 'bvid'
                elif 'id' in video_cols and 'video_id' in cols:
                    key, foreign = 'id', 'video_id'
                else:
                    findings.append({'code': 'missing_video_join_key', 'table': table})
                    continue
                empty = conn.execute(f'''SELECT COUNT(*) FROM videos v WHERE NOT EXISTS
                    (SELECT 1 FROM {table} e WHERE e.{foreign}=v.{key})''').fetchone()[0]
                counts[table] = {'empty_videos': empty, 'empty_ratio': empty / total}
                if empty / total > max_empty_ratio:
                    findings.append({'code': 'empty_detail_engagement', 'table': table, **counts[table]})
    except (sqlite3.Error, OSError, TypeError) as exc:
        findings.append({'code': 'engagement_check_error', 'detail': str(exc)})
    return {**_report(findings, total), 'total_videos': total, 'engagement': counts,
            'max_empty_ratio': max_empty_ratio}


ROBOTIC_COMMENT_PHRASES = (
    '这期的体验讲得挺清楚', '我也是回看后才注意到', '同意先看完整段，我刚又把',
    '关于体验，我和前面几位的感受不太一样', '把体验这部分收藏了', '想看这个方向的后续',
)


def check_no_placeholder_metadata(db_path):
    """Reject bulk fake owners, missing views, default durations and canned replies."""
    findings, counts, total = [], {}, 0
    try:
        with sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'videos' not in tables:
                return _report([], 0, skipped='no videos table')
            total = conn.execute('SELECT COUNT(*) FROM videos').fetchone()[0]
            if not total:
                return _report([{'code': 'empty_video_catalog'}], 0)
            cols = {r[1] for r in conn.execute('PRAGMA table_info(videos)')}
            missing = {'owner_name', 'views', 'duration'} - cols
            if missing:
                findings.append({'code': 'missing_video_metadata_columns', 'columns': sorted(missing)})
            for key, column, condition in [
                ('placeholder_owner', 'owner_name', "TRIM(COALESCE(owner_name,'')) IN ('','创作者','UP主') OR TRIM(owner_name) LIKE '%精选UP'"),
                ('nonpositive_views', 'views', 'COALESCE(views,0)<=0'),
            ]:
                if column not in cols:
                    continue
                count = conn.execute(f'SELECT COUNT(*) FROM videos WHERE {condition}').fetchone()[0]
                counts[key] = {'count': count, 'ratio': count / total}
                if count / total > 0.02:
                    findings.append({'code': key, **counts[key]})
            if 'duration' in cols:
                duration, count = conn.execute('SELECT duration, COUNT(*) n FROM videos GROUP BY duration ORDER BY n DESC, duration LIMIT 1').fetchone()
                counts['dominant_duration'] = {'duration': duration, 'count': count, 'ratio': count / total}
                if count / total > 0.25:
                    findings.append({'code': 'dominant_default_duration', **counts['dominant_duration']})
            if 'comments' in tables:
                cols = {r[1] for r in conn.execute('PRAGMA table_info(comments)')}
                column = next((x for x in ('content', 'text', 'body') if x in cols), None)
                if column is None:
                    findings.append({'code': 'missing_comment_text_column'})
                else:
                    for phrase in ROBOTIC_COMMENT_PHRASES:
                        count = conn.execute(f'SELECT COUNT(*) FROM comments WHERE instr({column},?)>0', (phrase,)).fetchone()[0]
                        if count:
                            findings.append({'code': 'robotic_comment', 'phrase': phrase, 'count': count})
    except (sqlite3.Error, OSError, TypeError) as exc:
        findings.append({'code': 'placeholder_metadata_check_error', 'detail': str(exc)})
    return {**_report(findings, total), 'total_videos': total, 'metadata': counts}


def check_no_synthetic_template_echo(
    db_path,
    *,
    max_comment_repeat_entities: int = 8,
    max_danmaku_repeat_entities: int = 15,
    min_text_len: int = 8,
    top_entity_limit: int = 24,
):
    """Detect silent synthetic fallback poisoning where identical canned comments/danmaku/reviews repeat across many distinct entities."""
    findings = []
    stats: dict[str, Any] = {}
    checked = 0
    candidate_tables = (
        ("comments", ("content", "text", "body"), ("bvid", "video_id", "item_id", "post_id", "entity_id"), max_comment_repeat_entities),
        ("reviews", ("content", "text", "body", "comment"), ("hotel_id", "item_id", "product_id", "entity_id"), max_comment_repeat_entities),
        ("danmaku", ("text", "content"), ("bvid", "video_id", "room_id"), max_danmaku_repeat_entities),
    )
    try:
        with sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for tbl, text_cols, fk_cols, threshold in candidate_tables:
                if tbl not in tables:
                    continue
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")}
                tcol = next((c for c in text_cols if c in cols), None)
                fcol = next((c for c in fk_cols if c in cols), None)
                if not tcol or not fcol:
                    continue
                total_entities = conn.execute(f"SELECT COUNT(DISTINCT {fcol}) FROM {tbl}").fetchone()[0]
                if total_entities < threshold:
                    continue
                checked += total_entities
                echo_rows = conn.execute(
                    f"""SELECT TRIM({tcol}) AS txt, COUNT(DISTINCT {fcol}) AS n
                        FROM {tbl}
                        WHERE LENGTH(TRIM(COALESCE({tcol}, ''))) >= ?
                        GROUP BY TRIM({tcol})
                        HAVING COUNT(DISTINCT {fcol}) >= ?
                        ORDER BY n DESC
                        LIMIT 20""",
                    (min_text_len, threshold),
                ).fetchall()
                echo_texts = {r[0] for r in echo_rows}
                top_echo_entities = 0
                if "videos" in tables and fcol == "bvid" and echo_texts:
                    top_bvs = [
                        r[0]
                        for r in conn.execute(
                            "SELECT bvid FROM videos ORDER BY views DESC LIMIT ?",
                            (top_entity_limit,),
                        ).fetchall()
                    ]
                    for bv in top_bvs:
                        rows = [r[0] for r in conn.execute(f"SELECT TRIM({tcol}) FROM {tbl} WHERE {fcol}=?", (bv,)).fetchall()]
                        if rows and sum(1 for x in rows if x in echo_texts) >= max(1, len(rows) // 2):
                            top_echo_entities += 1
                stats[tbl] = {
                    "entities": total_entities,
                    "echo_phrase_count": len(echo_rows),
                    "top_echo_entities": top_echo_entities,
                    "top_echo_checked": top_entity_limit if ("videos" in tables and fcol == "bvid") else 0,
                    "worst_repeats": [{"text": r[0][:60], "entity_count": r[1]} for r in echo_rows[:5]],
                }
                if echo_rows:
                    findings.append({
                        "code": "synthetic_template_echo",
                        "table": tbl,
                        "echo_phrase_count": len(echo_rows),
                        "top_echo_entities": top_echo_entities,
                        "sample": {"text": echo_rows[0][0][:60], "entity_count": echo_rows[0][1]},
                    })
    except (sqlite3.Error, OSError, TypeError) as exc:
        findings.append({"code": "synthetic_echo_check_error", "detail": str(exc)})
    if not stats and not findings:
        return _report([], 0, skipped="no multi-entity engagement tables")
    return {**_report(findings, checked), "tables": stats}


META_LEAK_PATTERNS = (
    re.compile(r"本地演示账号|本地公益体验|本地体验的|不向公益机构转账"),
    re.compile(r"本次采集|按采集的|浏览采集作品|SQLite\s*实时保存"),
)
DEV_WORKBENCH_ROUTES = ("/triple", "/dual")


def check_no_meta_leak(html_by_route):
    """Detect immersion-breaking boundary disclaimers or capture/SQLite meta leaks on C-end routes."""
    findings = []
    checked = 0
    for route, raw_html in sorted((html_by_route or {}).items()):
        path = urlsplit(route).path.rstrip("/") or "/"
        if any(path == p or path.startswith(p + "/") for p in DEV_WORKBENCH_ROUTES):
            continue
        checked += 1
        text = re.sub(r"<(?:script|style)\b[^>]*>[\s\S]*?</(?:script|style)>", " ", raw_html or "", flags=re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        for pat in META_LEAK_PATTERNS:
            m = pat.search(text)
            if m:
                findings.append({"code": "meta_boundary_leak", "route": route, "matched": m.group(0)})
    return _report(findings, checked)


def scan_site(site_dir, base_url=None, routes=("/",), *, client=None, probes=None, db_path=None, search_path="/search", query_param="keyword", table=None, title_column=None, strict_echo=False):
    html_by_route, errors, redirects = {}, [], []
    template_mapping = discover_route_templates(Path(site_dir))
    if base_url or client is not None:
        reader = HTTPReader(base_url or "http://localhost", client)
        for route in routes:
            try:
                rendered_templates = set()
                if client is not None and hasattr(client, 'application'):
                    from flask import template_rendered
                    def record_template(sender, template, **extra):
                        if template.name:
                            rendered_templates.add(template.name)
                    with template_rendered.connected_to(record_template, client.application):
                        status, body = reader.get(route)
                else:
                    status, body = reader.get(route)
                if 300 <= status < 400:
                    redirects.append(route)
                elif status != 200:
                    errors.append({"route": route, "error": f"HTTP {status}"})
                else:
                    html_by_route[route] = body
                    # Observed templates resolve conditional login/empty-state
                    # fallbacks. Unvisited routes still retain the AST check;
                    # an actually rendered shared stub remains detectable.
                    path = urlsplit(route).path
                    if rendered_templates and path in template_mapping:
                        template_mapping[path] = sorted(rendered_templates)
            except Exception as exc:
                errors.append({"route": route, "error": f"{type(exc).__name__}: {exc}"})
    else:
        for route in routes:
            relative = urlsplit(route).path.strip("/")
            root = Path(site_dir).resolve()
            candidates = [root / relative / "index.html", root / f"{relative}.html"]
            for path in candidates:
                if path.resolve().is_relative_to(root) and path.is_file():
                    html = path.read_text(encoding="utf-8", errors="replace")
                    if "{{" not in html and "{%" not in html:
                        html_by_route[route] = html
                    break
    gates = {
        "no_mega_stub": check_no_mega_stub(site_dir, template_mapping, html_by_route=html_by_route if base_url or client is not None else None),
        "no_dead_or_collapsed_entry": check_no_dead_or_collapsed_entry(html_by_route),
        "no_meta_leak": check_no_meta_leak(html_by_route),
        "mutation_reload_persistence": check_mutation_reload_persistence(base_url, probes, client=client),
        "no_hardcoded_catalog": check_no_hardcoded_catalog(base_url, db_path, search_path, query_param, client=client, table=table, title_column=title_column)
        if db_path and (base_url or client is not None) else _report([], 0, skipped="requires --db-path and HTTP transport"),
    }
    synthetic_echo_audit = None
    if db_path:
        synthetic_echo_audit = check_no_synthetic_template_echo(db_path)
        if strict_echo:
            gates["no_synthetic_template_echo"] = synthetic_echo_audit
        try:
            with sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'videos' in tables and tables.intersection({'comments', 'danmaku'}):
                gates['no_empty_detail_engagement'] = check_no_empty_detail_engagement(db_path)
            if 'videos' in tables:
                gates['no_placeholder_metadata'] = check_no_placeholder_metadata(db_path)
        except (sqlite3.Error, OSError):
            gates['no_empty_detail_engagement'] = check_no_empty_detail_engagement(db_path)
            gates['no_placeholder_metadata'] = check_no_placeholder_metadata(db_path)
    return {"schema_version": 1, "site_dir": str(site_dir), "base_url": base_url,
            "transport": "flask_test_client" if client is not None else "urllib_static_html",
            "passed": not errors and all(g["passed"] is True for g in gates.values()),
            "gates": gates,
            **({"synthetic_echo_audit": synthetic_echo_audit} if synthetic_echo_audit is not None else {}),
            "fetch_errors": errors, "redirects": redirects, "rendered_routes": list(html_by_route)}


# Public name for pipeline callers; scan_site remains backward compatible.
run_anti_laziness_gate = scan_site


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-dir", type=Path, required=True)
    parser.add_argument("--base-url")
    parser.add_argument("--routes", default="/")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--db-path", type=Path)
    parser.add_argument("--search-path", default="/search")
    parser.add_argument("--query-param", default="keyword")
    parser.add_argument("--table")
    parser.add_argument("--title-column")
    parser.add_argument("--probes", type=Path, help="JSON list of browser mutation probes")
    parser.add_argument("--strict-echo", action="store_true", help="Fail gate if synthetic comment/danmaku/review template echo is detected")
    args = parser.parse_args(argv)
    report = scan_site(args.site_dir, args.base_url, [r.strip() for r in args.routes.split(",") if r.strip()],
                       probes=json.loads(args.probes.read_text()) if args.probes else None,
                       db_path=args.db_path, search_path=args.search_path, query_param=args.query_param,
                       table=args.table, title_column=args.title_column, strict_echo=args.strict_echo)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else (2 if report["fetch_errors"] or any(g["status"] == "failed" for g in report["gates"].values()) else 3)


if __name__ == "__main__":
    raise SystemExit(main())
