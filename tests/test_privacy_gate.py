from __future__ import annotations

import gzip
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "coupled-pipeline"))

import preflight_reset  # noqa: E402


def _make_minimal_site(tmp_path: Path) -> Path:
    site = tmp_path / "sites" / "demo"
    (site / "instance_seed").mkdir(parents=True)
    (site / "static").mkdir(parents=True)
    (site / "seeds").mkdir(parents=True)
    (site / "auth_profile.json").write_text(
        json.dumps(
            {
                "handle": "demo-user",
                "display_name": "Alex Morgan",
                "email": "alex@local.invalid",
            }
        ),
        encoding="utf-8",
    )
    (site / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")
    con = sqlite3.connect(site / "instance_seed" / "seed.db")
    con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT)")
    con.execute("INSERT INTO items (title) VALUES ('StreamLens: Modular Video Benchmark')")
    con.commit()
    con.close()
    return site


def test_privacy_audit_passes_clean_anonymized_site(tmp_path: Path, monkeypatch) -> None:
    site = _make_minimal_site(tmp_path)
    monkeypatch.setenv("WEBANYTHING_PRIVACY_AUTO_HOST", "0")
    monkeypatch.setenv("WEBANYTHING_PRIVACY_DENYLIST", "SecretLab,PrivateRepo,RealAuthor")
    res = preflight_reset.audit_privacy_leak(site)
    assert res["status"] == "passed"
    assert res["findings_count"] == 0
    assert res["checked_terms_count"] == 3


def test_privacy_audit_catches_svg_gzip_filename_and_seed_db_leaks(tmp_path: Path, monkeypatch) -> None:
    site = _make_minimal_site(tmp_path)
    monkeypatch.setenv("WEBANYTHING_PRIVACY_AUTO_HOST", "0")
    ev = tmp_path / "evidence"
    ev.mkdir()
    (ev / "privacy_denylist.json").write_text(
        json.dumps({"terms": ["PrivatePaper", "RealOrgSlug", "SecretArxiv2611", "RealUserHandle"]}),
        encoding="utf-8",
    )

    # 1. Static SVG badge leak
    (site / "static" / "badge.svg").write_text(
        '<svg><text>arXiv | SecretArxiv2611</text></svg>', encoding="utf-8"
    )
    # 2. Gzip archive leak
    with gzip.open(site / "seeds" / "public.json.gz", "wt", encoding="utf-8") as gf:
        gf.write(json.dumps({"org": "RealOrgSlug"}))
    # 3. Filename leak
    (site / "templates").mkdir()
    (site / "templates" / "RealUserHandle_panel.html").write_text("<div>ok</div>", encoding="utf-8")
    # 4. SQLite seed.db leak
    con = sqlite3.connect(site / "instance_seed" / "seed.db")
    con.execute("INSERT INTO items (title) VALUES ('PrivatePaper: Real Work')")
    con.commit()
    con.close()

    res = preflight_reset.audit_privacy_leak(site)
    assert res["status"] == "failed"
    kinds = {f["kind"] for f in res["findings"]}
    assert {"text_file", "gzip_archive", "filename", "seed_db"} <= kinds


def test_privacy_audit_catches_persona_reversal_without_denylist(tmp_path: Path, monkeypatch) -> None:
    site = _make_minimal_site(tmp_path)
    monkeypatch.setenv("WEBANYTHING_PRIVACY_AUTO_HOST", "0")
    monkeypatch.delenv("WEBANYTHING_PRIVACY_DENYLIST", raising=False)
    (site / "surfaces.py").write_text(
        "def render(html):\n    return html.replace('Alex Morgan', 'Jane Realname')\n",
        encoding="utf-8",
    )
    res = preflight_reset.audit_privacy_leak(site)
    assert res["status"] == "failed"
    assert any(f["kind"] == "persona_reversal" for f in res["findings"])


def test_builder_and_verifier_prompts_include_privacy_synthesis_policy() -> None:
    builder_src = (ROOT / "tools" / "coupled-pipeline" / "run_coupled_builder.mjs").read_text(encoding="utf-8")
    verifier_src = (ROOT / "tools" / "coupled-pipeline" / "run_independent_verifier.mjs").read_text(encoding="utf-8")
    assert "AUTHENTICATED PRIVACY & PERSONAL-CONTENT SYNTHESIS RULE" in builder_src
    assert "privacy_leak_check" in builder_src
    assert "PRIVACY-SAFE VISUAL & CONTENT GRADING RULE" in verifier_src
    assert "privacy_leak_check" in verifier_src
