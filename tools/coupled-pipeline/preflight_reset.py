"""Deterministic preflight gates before freezing and invoking the independent Verifier.

Checks run locally in milliseconds using Flask test_client and SQLite without
consuming LLM tokens or mutating candidate code:
1. Static code hygiene (blocks hardcoded host/sandbox absolute paths like /tmp/...).
2. Immutable SQLite seed + active mutation-then-reset proof + byte-identical double reset.
3. Anti-hardcoding DB grounding (blocks dummy 1-row state tables and tests live
   sentinel reflection in rendered HTML before restoring runtime DB via reset).
4. Local route, static asset, and external resource-leak smoke audit via test_client.
"""

from __future__ import annotations

import ast
import contextlib
import gzip
import hashlib
from html.parser import HTMLParser
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit


FORBIDDEN_ABS_PATH_RE = re.compile(
    r"^(?:/tmp/|/private/tmp/|/private/var/|/Users/|/home/|/cuaxietianci/|/opt/webanything)"
)
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
DUMMY_TABLE_NAMES = {"state", "meta", "metadata", "kv", "settings", "version", "app_state"}
SKIP_SENTINEL_COL_RE = re.compile(
    r"(?:^id$|_id$|slug|url|href|path|src|img|image|icon|avatar|hash|sha|token|password|secret|date|time|created|updated)",
    re.IGNORECASE,
)
PREFERRED_SENTINEL_COL_RE = re.compile(
    r"(?:title|name|label|heading|subject|description|desc|summary|body|content|text|code|artist|author|category)",
    re.IGNORECASE,
)
PRIVACY_TEXT_EXTS = {
    ".py", ".html", ".htm", ".js", ".mjs", ".css", ".json", ".svg",
    ".md", ".txt", ".yaml", ".yml", ".csv", ".tsv", ".tex", ".bib", ".cff",
}
GENERIC_HOST_USERNAMES = {
    "root", "user", "users", "admin", "administrator", "ubuntu", "debian",
    "runner", "sandbox", "worker", "ci", "vscode", "codespace", "default",
    "guest", "nobody", "test", "demo", "dev", "developer", "builder",
}
SYNTHETIC_EMAIL_DOMAINS = (
    "@local.invalid", "@example.com", "@example.org", "@example.net",
    "@test.local", "@localhost", "@noreply.github.com", "@users.noreply.github.com",
)
DATA_INSTRUMENTATION_RE = re.compile(r"data-webanything-[a-z0-9_-]+", re.IGNORECASE)


def _load_privacy_denylist(root: Path) -> tuple[list[str], dict[str, str]]:
    """Collect privacy-sensitive terms generically from env/evidence + host identity.

    Excludes any synthetic persona identifiers declared in the candidate's
    auth_profile.json so fictional demo accounts are never flagged.
    """
    persona: dict[str, str] = {}
    auth_path = root / "auth_profile.json"
    if auth_path.is_file():
        try:
            raw_auth = json.loads(auth_path.read_text(encoding="utf-8"))
            if isinstance(raw_auth, dict):
                for key in ("handle", "display_name", "email", "persona_id"):
                    val = str(raw_auth.get(key) or "").strip()
                    if val:
                        persona[key] = val
        except Exception:
            pass
    persona_lower = {v.lower() for v in persona.values() if v}

    terms: list[str] = []

    def _add_term(val: str) -> None:
        cleaned = (val or "").strip()
        if len(cleaned) < 4:
            return
        low = cleaned.lower()
        if low in persona_lower or low in GENERIC_HOST_USERNAMES:
            return
        if low not in {t.lower() for t in terms}:
            terms.append(cleaned)

    def _ingest_denylist_json(path: Path) -> None:
        if not path.is_file():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, str):
                    _add_term(item)
        elif isinstance(payload, dict):
            for key in ("terms", "handles", "emails", "repos", "papers", "names", "orgs"):
                vals = payload.get(key)
                if isinstance(vals, list):
                    for item in vals:
                        if isinstance(item, str):
                            _add_term(item)

    # 1. Explicit env var (path to JSON or comma/newline-separated terms)
    env_raw = os.environ.get("WEBANYTHING_PRIVACY_DENYLIST", "").strip()
    if env_raw:
        env_path = Path(env_raw)
        if env_path.is_file():
            _ingest_denylist_json(env_path)
        else:
            for tok in re.split(r"[,;\n]+", env_raw):
                _add_term(tok)

    # 2. Sibling workspace evidence/privacy_denylist.json (when running inside coupled pipeline)
    for cand_path in (
        root.parent.parent / "evidence" / "privacy_denylist.json",
        root.parent / "privacy_denylist.json",
    ):
        _ingest_denylist_json(cand_path)

    # 3. Generic host identity (OS home username + host git user.email when non-synthetic)
    if os.environ.get("WEBANYTHING_PRIVACY_AUTO_HOST", "1") != "0":
        home_user = Path.home().name.strip()
        if home_user and home_user.lower() not in GENERIC_HOST_USERNAMES:
            _add_term(home_user)
        try:
            git_email = subprocess.run(
                ["git", "config", "--global", "user.email"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            ).stdout.strip()
            if git_email and "@" in git_email and not git_email.lower().endswith(SYNTHETIC_EMAIL_DOMAINS):
                _add_term(git_email)
        except Exception:
            pass

    return terms, persona


def audit_privacy_leak(root: Path) -> dict[str, Any]:
    """Detect leaked real-user identifiers, persona-reversal code, or denylisted terms.

    Scans candidate filenames, text/code/SVG/JSON files, .json.gz archives, and
    immutable SQLite seed databases (instance_seed/*.db).
    """
    terms, persona = _load_privacy_denylist(root)
    lower_terms = [t.lower() for t in terms]
    findings: list[dict[str, Any]] = []

    # 1. Persona-reversal anti-pattern: code replacing synthetic auth_profile display_name/handle
    #    with another literal string (e.g. .replace('Alex Morgan', '<Real Name>')) to chase SSIM.
    persona_reversal_pats: list[tuple[str, re.Pattern[str]]] = []
    for key in ("display_name", "handle"):
        val = persona.get(key, "")
        if len(val) >= 4:
            pat = re.compile(
                rf"\.replace\(\s*(['\"]){re.escape(val)}\1\s*,\s*(['\"])([^'\"]{{3,}})\2\s*\)"
            )
            persona_reversal_pats.append((val, pat))

    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in ("__pycache__", "instance", ".git", ".ruff_cache")]
        for fn in sorted(fns):
            p = Path(dp) / fn
            rel = p.relative_to(root).as_posix()
            fn_low = fn.lower()
            for term, t_low in zip(terms, lower_terms):
                if t_low in fn_low:
                    findings.append({"kind": "filename", "location": rel, "term": term})
            ext = p.suffix.lower()
            if ext in PRIVACY_TEXT_EXTS:
                raw = p.read_text(encoding="utf-8", errors="ignore")
                if ext == ".py" and persona_reversal_pats:
                    for syn_val, pat in persona_reversal_pats:
                        for match in pat.finditer(raw):
                            repl_val = match.group(3).strip()
                            if repl_val.lower() != syn_val.lower():
                                findings.append(
                                    {
                                        "kind": "persona_reversal",
                                        "location": rel,
                                        "term": f"{syn_val} -> {repl_val}",
                                    }
                                )
                if lower_terms:
                    cleaned = DATA_INSTRUMENTATION_RE.sub("", raw).lower()
                    for term, t_low in zip(terms, lower_terms):
                        if t_low in cleaned:
                            findings.append({"kind": "text_file", "location": rel, "term": term})
            elif fn_low.endswith(".json.gz") and lower_terms:
                try:
                    raw = gzip.open(p, "rt", encoding="utf-8", errors="ignore").read()
                    cleaned = DATA_INSTRUMENTATION_RE.sub("", raw).lower()
                    for term, t_low in zip(terms, lower_terms):
                        if t_low in cleaned:
                            findings.append({"kind": "gzip_archive", "location": rel, "term": term})
                except Exception:
                    pass

    # 2. Scan immutable SQLite seed databases
    if lower_terms:
        for p in sorted(root.rglob("*.db")):
            rel = p.relative_to(root).as_posix()
            if not is_seed(rel):
                continue
            try:
                con = sqlite3.connect(p)
                try:
                    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                    for tbl in tables:
                        for row in con.execute(f'SELECT * FROM "{tbl}"').fetchall():
                            joined = " ".join(str(x) for x in row if x is not None)
                            cleaned = DATA_INSTRUMENTATION_RE.sub("", joined).lower()
                            for term, t_low in zip(terms, lower_terms):
                                if t_low in cleaned:
                                    findings.append(
                                        {
                                            "kind": "seed_db",
                                            "location": f"{rel}:{tbl}",
                                            "term": term,
                                        }
                                    )
                                    break
                            if len(findings) >= 50:
                                break
                        if len(findings) >= 50:
                            break
                finally:
                    con.close()
            except Exception:
                pass

    return {
        "status": "failed" if findings else "passed",
        "checked_terms_count": len(terms),
        "persona_detected": persona,
        "findings_count": len(findings),
        "findings": findings[:25],
    }


def inventory(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for p in root.rglob("*"):
        if p.is_symlink():
            raise ValueError(f"candidate contains symlink: {p.relative_to(root)}")
        if not p.is_file() or "__pycache__" in p.parts or p.name.endswith((".pyc", "-wal", "-shm")):
            continue
        result[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result


def sqlite_paths(root: Path, entries: dict[str, str]) -> set[str]:
    result: set[str] = set()
    for name in entries:
        if Path(name).suffix not in {".db", ".sqlite", ".sqlite3"}:
            continue
        with (root / name).open("rb") as f:
            if f.read(16) == b"SQLite format 3\x00":
                result.add(name)
    return result


def is_seed(name: str) -> bool:
    p = Path(name)
    return (
        "instance_seed" in p.parts
        or p.stem == "seed"
        or p.stem.endswith(("_seed", "-seed"))
        or p.stem.startswith(("seed_", "seed-"))
    )


def audit_static_hygiene(root: Path) -> dict[str, Any]:
    """Detect hardcoded sandbox/host paths and large hardcoded tuple/dict catalogs."""
    forbidden_paths: list[dict[str, Any]] = []
    hardcoded_catalogs: list[dict[str, Any]] = []
    for py_file in sorted(root.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        rel = py_file.relative_to(root).as_posix()
        try:
            source = py_file.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            raise ValueError(f"Python syntax error in {rel}:{exc.lineno}: {exc.msg}") from exc
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                raw = node.value.strip()
                if FORBIDDEN_ABS_PATH_RE.match(raw):
                    forbidden_paths.append({"file": rel, "line": getattr(node, "lineno", 0), "value": raw[:160]})
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.List):
                elts = node.value.elts
                if len(elts) >= 4 and all(isinstance(e, (ast.Tuple, ast.Dict)) for e in elts[:4]):
                    target_name = ast.unparse(node.targets[0]) if hasattr(ast, "unparse") else "list"
                    hardcoded_catalogs.append(
                        {"file": rel, "line": getattr(node, "lineno", 0), "name": target_name, "items": len(elts)}
                    )
    return {
        "status": "failed" if forbidden_paths else "passed",
        "forbidden_absolute_paths": forbidden_paths,
        "hardcoded_catalog_lists": hardcoded_catalogs,
    }


class _HTMLAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.external_resources: list[dict[str, str]] = []
        self.external_anchors: list[str] = []
        self.local_assets: list[str] = []
        self.internal_links: list[str] = []
        self.in_style = False
        self.style_chunks: list[str] = []

    def _classify_resource(self, tag: str, attr: str, raw: str) -> None:
        val = (raw or "").strip()
        if not val or val.startswith(("data:", "blob:", "#", "javascript:", "mailto:", "tel:")):
            return
        parsed = urlsplit(val)
        if parsed.scheme in {"http", "https"}:
            if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                self.external_resources.append({"tag": tag, "attr": attr, "url": val[:200]})
        elif val.startswith("/"):
            self.local_assets.append(val)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag == "style":
            self.in_style = True
        style_inline = attr_map.get("style", "")
        if style_inline:
            for _q, url in CSS_URL_RE.findall(style_inline):
                self._classify_resource(tag, "style", url)
        if tag in {"img", "script", "iframe", "source", "audio", "video"}:
            if "src" in attr_map:
                self._classify_resource(tag, "src", attr_map["src"])
            if "poster" in attr_map:
                self._classify_resource(tag, "poster", attr_map["poster"])
            if "srcset" in attr_map:
                for part in attr_map["srcset"].split(","):
                    tok = part.strip().split()
                    if tok:
                        self._classify_resource(tag, "srcset", tok[0])
        elif tag == "link":
            rel = attr_map.get("rel", "").lower()
            if "href" in attr_map and any(
                k in rel for k in ("stylesheet", "icon", "preload", "manifest", "modulepreload")
            ):
                self._classify_resource(tag, "href", attr_map["href"])
        elif tag == "a":
            href = attr_map.get("href", "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                return
            parsed = urlsplit(href)
            if parsed.scheme in {"http", "https"}:
                if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                    self.external_anchors.append(href[:200])
            elif href.startswith("/"):
                self.internal_links.append(href)

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self.in_style = False

    def handle_data(self, data: str) -> None:
        if self.in_style and data:
            self.style_chunks.append(data)

    def finalize_css(self) -> None:
        for _q, url in CSS_URL_RE.findall("\n".join(self.style_chunks)):
            self._classify_resource("style", "url()", url)


def _fetch_html(client: Any, path: str) -> tuple[int, str, str]:
    resp = client.get(path, follow_redirects=True)
    ctype = (resp.content_type or "").lower()
    body = resp.get_data(as_text=True) if ("html" in ctype or "text" in ctype or not ctype) else ""
    return resp.status_code, ctype, body


def _audit_routes_and_assets(client: Any, app: Any) -> tuple[dict[str, Any], list[str]]:
    home_status, _ctype, home_html = _fetch_html(client, "/")
    parser = _HTMLAuditParser()
    if home_html:
        parser.feed(home_html)
        parser.finalize_css()

    # Check local static assets referenced from home
    checked_assets: list[str] = []
    broken_assets: list[dict[str, Any]] = []
    seen_assets: set[str] = set()
    for asset_url in parser.local_assets:
        if asset_url in seen_assets or len(seen_assets) >= 60:
            continue
        seen_assets.add(asset_url)
        resp = client.get(asset_url, follow_redirects=True)
        checked_assets.append(asset_url)
        if resp.status_code != 200 or len(resp.data) == 0:
            broken_assets.append({"url": asset_url, "status": resp.status_code, "bytes": len(resp.data)})

    # Discover static GET routes from app.url_map + links on home
    candidate_routes: list[str] = []
    seen_routes: set[str] = {"/", "/_reset", "/api/reset", "/reset", "/reset/", "/_health", "/favicon.ico"}
    for link in parser.internal_links:
        clean = link.split("#", 1)[0]
        if clean and clean not in seen_routes and not clean.startswith(("/static/", "/asset/")):
            seen_routes.add(clean)
            candidate_routes.append(clean)
    for rule in app.url_map.iter_rules():
        if "GET" in (rule.methods or set()) and "<" not in rule.rule and rule.rule not in seen_routes:
            if not rule.rule.startswith(("/static", "/asset")):
                seen_routes.add(rule.rule)
                candidate_routes.append(rule.rule)

    sampled_routes = candidate_routes[:15]
    route_5xx: list[dict[str, Any]] = []
    route_404: list[dict[str, Any]] = []
    ok_routes: list[str] = ["/"] if home_status == 200 else []
    ext_resources = list(parser.external_resources)
    ext_anchors = list(dict.fromkeys(parser.external_anchors))

    for route in sampled_routes:
        st, _ct, html = _fetch_html(client, route)
        if st >= 500:
            route_5xx.append({"route": route, "status": st})
        elif st == 404:
            route_404.append({"route": route, "status": st})
        elif 200 <= st < 400:
            ok_routes.append(route)
            if html:
                sub = _HTMLAuditParser()
                sub.feed(html)
                sub.finalize_css()
                ext_resources.extend(sub.external_resources)
                for a in sub.external_anchors:
                    if a not in ext_anchors:
                        ext_anchors.append(a)
                for asset_url in sub.local_assets:
                    if asset_url not in seen_assets and len(seen_assets) < 80:
                        seen_assets.add(asset_url)
                        resp = client.get(asset_url, follow_redirects=True)
                        checked_assets.append(asset_url)
                        if resp.status_code != 200 or len(resp.data) == 0:
                            broken_assets.append({"url": asset_url, "status": resp.status_code, "bytes": len(resp.data)})

    # Deduplicate external resource leaks
    dedup_ext_res: list[dict[str, str]] = []
    seen_ext: set[tuple[str, str, str]] = set()
    for item in ext_resources:
        key = (item["tag"], item["attr"], item["url"])
        if key not in seen_ext:
            seen_ext.add(key)
            dedup_ext_res.append(item)

    hard_errors: list[str] = []
    if home_status != 200 or not home_html.strip():
        hard_errors.append(f"Home route '/' returned HTTP {home_status} (empty={not home_html.strip()})")
    if dedup_ext_res:
        hard_errors.append(f"External runtime resource leak(s) detected: {len(dedup_ext_res)}")
    if broken_assets:
        hard_errors.append(f"Broken local static asset(s): {len(broken_assets)}")
    if route_5xx:
        hard_errors.append(f"Internal route(s) returned HTTP 5xx: {len(route_5xx)}")

    report = {
        "status": "failed" if hard_errors else "passed",
        "home_status": home_status,
        "home_html_bytes": len(home_html.encode("utf-8")),
        "routes_checked": len(sampled_routes) + 1,
        "routes_ok": len(ok_routes),
        "routes_404": route_404[:20],
        "routes_5xx": route_5xx[:20],
        "local_assets_checked": len(checked_assets),
        "broken_local_assets": broken_assets[:20],
        "external_resource_leaks": dedup_ext_res[:20],
        "external_anchor_links_count": len(ext_anchors),
        "external_anchor_links_sample": ext_anchors[:10],
        "hard_errors": hard_errors,
    }
    return report, ok_routes


def _audit_db_grounding(root: Path, runtime_db_rel: str, client: Any, ok_routes: list[str]) -> dict[str, Any]:
    """Inspect SQLite schema and test whether mutating runtime.db reflects in rendered HTML."""
    db_path = root / runtime_db_rel
    con = sqlite3.connect(db_path)
    try:
        tables_info: dict[str, int] = {}
        candidate_targets: list[tuple[int, str, str, Any]] = []
        table_names = [
            row[0]
            for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        ]
        for table in table_names:
            count = int(con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            tables_info[table] = count
            if count <= 0:
                continue
            cols = con.execute(f'PRAGMA table_info("{table}")').fetchall()
            for col in cols:
                col_name = str(col[1])
                col_type = str(col[2] or "").upper()
                is_pk = bool(col[5])
                if is_pk or SKIP_SENTINEL_COL_RE.search(col_name):
                    continue
                if col_type and not any(t in col_type for t in ("TEXT", "CHAR", "CLOB", "VARCHAR")):
                    continue
                sample = con.execute(
                    f'SELECT rowid, "{col_name}" FROM "{table}" WHERE "{col_name}" IS NOT NULL AND LENGTH(CAST("{col_name}" AS TEXT)) > 0 LIMIT 1'
                ).fetchone()
                if not sample or not isinstance(sample[1], str):
                    continue
                score = 2 if PREFERRED_SENTINEL_COL_RE.search(col_name) else 1
                if table.lower() in DUMMY_TABLE_NAMES:
                    score = 0
                candidate_targets.append((score, table, col_name, sample[0]))
    finally:
        con.close()

    total_rows = sum(tables_info.values())
    is_dummy_db = (
        len(tables_info) == 0
        or total_rows == 0
        or (total_rows <= 1 and all(name.lower() in DUMMY_TABLE_NAMES for name in tables_info))
    )

    candidate_targets.sort(key=lambda item: (-item[0], item[1], item[2]))
    sentinel_tested = False
    sentinel_reflected = False
    tested_table = None
    tested_column = None
    reflected_route = None

    # Test up to 2 top business columns with a live sentinel mutation (reset restores it afterwards)
    for _score, table, col_name, rowid in candidate_targets[:2]:
        sentinel = f"WA_SENTINEL_{secrets.token_hex(4)}"
        con = sqlite3.connect(db_path)
        try:
            orig_row = con.execute(f'SELECT "{col_name}" FROM "{table}" WHERE rowid=?', (rowid,)).fetchone()
            if not orig_row or not isinstance(orig_row[0], str):
                continue
            mutated = f"{orig_row[0]} {sentinel}"
            con.execute(f'UPDATE "{table}" SET "{col_name}"=? WHERE rowid=?', (mutated, rowid))
            con.commit()
        except sqlite3.Error:
            continue
        finally:
            con.close()

        sentinel_tested = True
        tested_table = table
        tested_column = col_name

        probe_paths = list(ok_routes[:12])
        # Also query search routes with the sentinel so search-backed DB tables reflect it
        for route in list(ok_routes):
            if any(k in route.lower() for k in ("search", "find", "query", "discover")):
                sep = "&" if "?" in route else "?"
                probe_paths.append(f"{route}{sep}q={sentinel}")

        for route in probe_paths:
            try:
                st, _ct, html = _fetch_html(client, route)
                if st < 400 and sentinel in html:
                    sentinel_reflected = True
                    reflected_route = route
                    break
            except Exception:
                continue
        if sentinel_reflected:
            break

    status = "passed"
    reason = ""
    if total_rows == 0:
        status = "failed"
        reason = "Seed SQLite database has 0 rows across all user tables"
    elif is_dummy_db and not sentinel_reflected:
        status = "failed"
        reason = f"Seed SQLite database appears to be a dummy placeholder ({tables_info}) not rendered by any route"

    return {
        "status": status,
        "reason": reason,
        "tables": tables_info,
        "total_rows": total_rows,
        "is_dummy_db": is_dummy_db,
        "sentinel_tested": sentinel_tested,
        "sentinel_reflected": sentinel_reflected,
        "tested_table": tested_table,
        "tested_column": tested_column,
        "reflected_route": reflected_route,
    }


def _mutate_runtime_db_for_reset_proof(root: Path, runtime_db_rel: str) -> str:
    """Apply a real SQLite write to prove /_reset actively restores runtime.db from seed.db."""
    db_path = root / runtime_db_rel
    con = sqlite3.connect(db_path)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS _wa_preflight_probe (id INTEGER PRIMARY KEY, marker TEXT)")
        con.execute("INSERT INTO _wa_preflight_probe (marker) VALUES (?)", (secrets.token_hex(8),))
        con.commit()
    finally:
        con.close()
    return hashlib.sha256(db_path.read_bytes()).hexdigest()


def reset_candidate(root: Path) -> dict[str, Any]:
    static_audit = audit_static_hygiene(root)
    if static_audit["status"] != "passed":
        bad = static_audit["forbidden_absolute_paths"][0]
        raise ValueError(
            f"Hardcoded host/sandbox absolute path in {bad['file']}:{bad['line']}: {bad['value']}"
        )

    privacy_audit = audit_privacy_leak(root)

    before = inventory(root)
    seeds = {p: before[p] for p in sqlite_paths(root, before) if is_seed(p)}
    if not seeds:
        raise ValueError("No immutable SQLite seed found; Builder must supply a standard seed database")

    previous = Path.cwd()
    try:
        os.chdir(root)
        for py_file in root.glob("*.py"):
            if py_file.stem not in {"app", "__init__"}:
                sys.modules.pop(py_file.stem, None)
        sys.path.insert(0, str(root))
        spec = importlib.util.spec_from_file_location("_webanything_preflight_app", root / "app.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        app = getattr(module, "app", None)
        if app is None or not hasattr(app, "test_client"):
            raise ValueError("app.py must expose a Flask app for local API preflight")
        rules = {r.rule: r for r in app.url_map.iter_rules()}
        route = next((p for p in ["/_reset", "/api/reset", "/reset", "/reset/"] if p in rules), None)
        if route is None:
            raise ValueError("No supported local reset route; Builder must expose /_reset or /api/reset")
        method = "POST" if "POST" in rules[route].methods else "GET"
        client = app.test_client()

        # Pass 1: initial reset to establish clean baseline runtime DB
        r1 = client.open(route, method=method, follow_redirects=True)
        if r1.status_code != 200:
            raise ValueError(f"Reset API returned HTTP {r1.status_code}")
        snap1 = inventory(root)
        if any(snap1.get(p) != sha for p, sha in seeds.items()):
            raise ValueError("Reset modified an immutable seed")
        runtime = sqlite_paths(root, snap1) - set(seeds)
        if not runtime or any(snap1[p] not in seeds.values() for p in runtime):
            raise ValueError("Runtime SQLite bytes do not match immutable seed bytes after reset")

        # Pass 2: deterministic route/asset/external-resource audit + DB sentinel grounding audit
        # (run whenever the Flask app exposes any web GET route; minimal reset-only test fixtures skip HTML audits)
        has_web_routes = "/" in rules or any(
            "GET" in (r.methods or set())
            and not r.rule.startswith(("/_reset", "/api/reset", "/reset", "/_health", "/static", "/favicon"))
            for r in app.url_map.iter_rules()
        )
        primary_runtime = sorted(runtime)[0]
        if has_web_routes:
            route_audit, ok_routes = _audit_routes_and_assets(client, app)
            grounding_audit = _audit_db_grounding(root, primary_runtime, client, ok_routes)
        else:
            route_audit = {"status": "skipped_no_web_routes", "hard_errors": [], "routes_404": [], "external_anchor_links_count": 0}
            grounding_audit = {"status": "skipped_no_web_routes", "sentinel_tested": False, "sentinel_reflected": False}

        # Pass 3: active DB mutation -> verify runtime.db actually changed -> call reset -> prove restoration
        mutated_hash = _mutate_runtime_db_for_reset_proof(root, primary_runtime)
        if mutated_hash == snap1[primary_runtime]:
            raise ValueError("Failed to mutate runtime SQLite for active reset verification")

        response_codes = [r1.status_code]
        snapshots = [snap1]
        for _ in range(2):
            response = client.open(route, method=method, follow_redirects=True)
            response_codes.append(response.status_code)
            if response.status_code != 200:
                raise ValueError(f"Reset API returned HTTP {response.status_code}")
            snapshots.append(inventory(root))
            if any(snapshots[-1].get(p) != sha for p, sha in seeds.items()):
                raise ValueError("Reset modified an immutable seed")

        after = snapshots[-1]
        if snapshots[1] != after or snapshots[0] != after:
            raise ValueError("Reset after live DB mutation does not restore byte-identical candidate files")
        if any(after[p] not in seeds.values() for p in runtime):
            raise ValueError("Runtime SQLite bytes do not match immutable seed bytes after mutated reset")
        changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
        if set(changed) - runtime:
            raise ValueError(f"Reset changed non-runtime files: {sorted(set(changed) - runtime)}")

        # Aggregate hard-gate failures from grounding, route/asset, and privacy audits
        gate_failures: list[str] = []
        if privacy_audit["status"] == "failed":
            sample = "; ".join(
                f"{x['kind']}@{x['location']}({x['term']})" for x in privacy_audit["findings"][:5]
            )
            gate_failures.append(f"privacy_leak_check: {privacy_audit['findings_count']} leak(s) [{sample}]")
        if grounding_audit["status"] == "failed":
            gate_failures.append(f"db_grounding: {grounding_audit['reason']}")
        if route_audit["status"] == "failed":
            gate_failures.append(f"route_and_asset_audit: {'; '.join(route_audit['hard_errors'])}")

        warnings: list[str] = []
        if grounding_audit["sentinel_tested"] and not grounding_audit["sentinel_reflected"]:
            warnings.append(
                f"db_sentinel_not_reflected: mutating {grounding_audit['tested_table']}.{grounding_audit['tested_column']} was not observed in sampled routes; verify pages are not hardcoded"
            )
        if route_audit["routes_404"]:
            warnings.append(f"internal_404_routes: {[x['route'] for x in route_audit['routes_404'][:5]]}")
        if route_audit["external_anchor_links_count"] > 0:
            warnings.append(
                f"external_anchor_links: {route_audit['external_anchor_links_count']} external <a href> links found"
            )

        report = {
            "status": "failed" if gate_failures else "passed",
            "reset_route": route,
            "method": method,
            "response_codes": response_codes,
            "byte_identical_twice": True,
            "active_mutation_reset_verified": True,
            "seed_hashes": seeds,
            "runtime_hashes": {p: after[p] for p in sorted(runtime)},
            "changed_runtime_files": changed,
            "static_hygiene": static_audit,
            "privacy_leak_check": privacy_audit,
            "db_grounding": grounding_audit,
            "route_and_asset_audit": route_audit,
            "warnings": warnings,
        }
        if gate_failures:
            report["error"] = " | ".join(gate_failures)
        return report
    finally:
        os.chdir(previous)


def main() -> int:
    root, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if output.is_relative_to(root):
        raise ValueError("Preflight evidence must be outside the candidate")
    try:
        # Candidate startup output is not a diagnostic channel for credentials.
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            report = reset_candidate(root)
    except Exception as exc:
        report = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if report["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
