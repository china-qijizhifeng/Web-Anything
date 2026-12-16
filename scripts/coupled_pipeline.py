#!/usr/bin/env python3
"""Run the source-coupled Explorer/Builder compatibility pipeline.

This entry point preserves the high-fidelity workflow used by the early
WebHarbor production runs: one SDK context explores the live source while it
builds, followed by a separate read-only Verifier.  Runtime credentials and
browser storage are injected by path/environment and never copied into the
workspace or run manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlsplit


SCHEMA = "webanything-coupled-run-v1"
SITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
REASONING_EFFORTS = ("minimal", "low", "medium", "high", "xhigh")


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def node_executable() -> str:
    explicit = os.environ.get("WEBANYTHING_NODE")
    candidates = [
        Path(explicit).expanduser() if explicit else None,
        Path(found) if (found := shutil.which("node")) else None,
        Path("/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node"),
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.resolve())
    raise SystemExit("Node.js 18+ is required; install node or set WEBANYTHING_NODE")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        temporary = Path(handle.name)
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def require_public_url(raw: str) -> str:
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SystemExit("source URL must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password:
        raise SystemExit("source URL must not contain credentials")
    return raw


def initialize_workspace(root: Path, workspace: Path) -> bool:
    """Create an isolated git workspace once; never replace an existing one."""
    if workspace.exists():
        if not (workspace / ".git").exists():
            raise SystemExit(f"existing workspace is not an isolated git checkout: {workspace}")
        return False
    workspace.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", "--local", str(root), str(workspace)],
        check=False,
        text=True,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"failed to initialize coupled workspace: {completed.stderr.strip()}")
    return True


def install_browser_worker_client(root: Path, workspace: Path) -> None:
    """Install the stdlib-only client into old and new isolated workspaces.

    Existing run directories intentionally keep their original git checkout.
    The controller may still update this narrowly scoped transport client so a
    checkpoint created before the host worker existed can resume without
    modifying any generated candidate under ``sites/``.
    """
    relative_paths = (
        Path("scripts/browser_worker_client.py"),
        Path("src/webanything/browser_worker_client.py"),
    )
    controller_root = Path(__file__).resolve().parents[1]
    for relative in relative_paths:
        source = root / relative
        if not source.is_file() or source.is_symlink():
            source = controller_root / relative
        target = workspace / relative
        if not source.is_file() or source.is_symlink():
            raise SystemExit(f"browser worker client source is unavailable: {source}")
        if target.is_symlink():
            raise SystemExit(f"refusing to replace symlinked browser worker client: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def prepare_task_request(run_root: Path, source_url: str, raw_query: str | None) -> dict[str, Any] | None:
    path = run_root / "task-request.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    if existing is not None:
        saved_query = existing.get("query")
        if (existing.get("schema_version") != 1 or not isinstance(saved_query, str)
                or existing.get("query_sha256") != hashlib.sha256(saved_query.encode("utf-8")).hexdigest()):
            raise SystemExit("task request checkpoint is invalid or was modified")
    if raw_query is None:
        if existing is not None and existing.get("source_url") != source_url:
            raise SystemExit("source URL differs from this task checkpoint; use a new --run-dir")
        return existing
    query = raw_query.strip()
    if not query or len(query) > 4000 or "\x00" in query:
        raise SystemExit("--task-query must contain 1 to 4000 characters")
    if existing is not None:
        if existing.get("source_url") != source_url or existing.get("query") != query:
            raise SystemExit("task query or source URL differs from this run checkpoint; use a new --run-dir")
        return existing
    if (run_root / "workspace").exists():
        raise SystemExit("cannot add a task query to an existing non-task checkpoint; use a new --run-dir")
    request = {
        "schema_version": 1,
        "source_url": source_url,
        "query": query,
        "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
    }
    atomic_json(path, request)
    return request


def prepare_requirements(
    run_root: Path, source: Path | None, task_request: dict[str, Any] | None = None,
    *, auto_full: bool = False, source_url: str = "",
) -> Path:
    target = run_root / "requirements.md"
    if task_request is not None:
        if target.is_file() and (run_root / "workspace").exists():
            if task_request["query_sha256"] not in target.read_text(encoding="utf-8"):
                raise SystemExit("task requirements differ from this run checkpoint")
            return target
        supplemental = ""
        if source is not None:
            source = source.expanduser().resolve()
            if not source.is_file():
                raise SystemExit(f"requirements file does not exist: {source}")
            supplemental = source.read_text(encoding="utf-8")
        brief = f"""# Task-grounded reconstruction

Source URL: {task_request['source_url']}
Task query: {task_request['query']}
Task query SHA-256: {task_request['query_sha256']}

Explore the public source from the supplied URL and record the complete, shortest legitimate
user workflow needed to answer the task. Include each required navigation, search/filter,
selection, expansion, state transition, and terminal outcome. Preserve the order and the
source-observed preconditions. Do not substitute a direct deep link for an interaction the
task requires, or omit intermediate controls merely because the destination can load.

Build all routes and controls on that workflow with enough surrounding context to discover
and complete it locally. Save a task-contract.json beside build-result.json with the query
hash and ordered steps. Each step needs a stable id, source route, local route, action,
target, and observable expected state. Exercise the full local workflow in a real browser;
include task_workflow in build-result.json checks. The independent Verifier will replay
every contract step and the terminal outcome before a task run can complete.
"""
        if supplemental:
            brief += "\n## Additional requirements\n\n" + supplemental + "\n"
        target.write_text(brief, encoding="utf-8")
        return target
    if source is None:
        if not target.is_file():
            if not auto_full:
                raise SystemExit("--requirements-file is required for a new coupled run")
            target.write_text(f"""# Full public-site reconstruction

Source URL: {source_url}

Explore the public, same-origin website from the supplied entry URL. Inventory the
discoverable route families and visible first-order controls, then build their
observable navigation, interactions, state, content, and visual structure.
Follow meaningful links and workflows until coverage closes. Exclude only
clearly unbounded or duplicate URL families with an explicit documented rule.
Do not claim full coverage when a discovered in-scope route or control remains
unbuilt or untested. Report inaccessible, authentication-gated, and unbounded
areas as limitations with source evidence; do not invent their behavior.

The independent Verifier must inspect the source scope independently, execute
the contracted local workflows, check visual fidelity and resources, prove
byte-identical reset, and report any coverage gap as a failed gate.
""", encoding="utf-8")
        return target
    source = source.expanduser().resolve()
    if not source.is_file():
        raise SystemExit(f"requirements file does not exist: {source}")
    if source != target:
        shutil.copy2(source, target)
    return target


def prepare_storage_state(run_root: Path, source: Path | None) -> tuple[Path, bool]:
    if source is not None:
        source = source.expanduser().resolve()
        if not source.is_file():
            raise SystemExit(f"browser storage state does not exist: {source}")
        return source, True
    target = run_root / ".session/browser-state.json"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{"cookies":[],"origins":[]}\n', encoding="utf-8")
        target.chmod(0o600)
    return target, False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run coupled source exploration/build and independent verification from a URL."
    )
    parser.add_argument("source_url")
    parser.add_argument("--site", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--requirements-file")
    parser.add_argument("--task-query", help="user task to reconstruct through its complete interaction path")
    parser.add_argument("--mode", choices=("auto", "full", "jit"), default="auto")
    parser.add_argument(
        "--storage-state",
        help="private Playwright storage-state path; injected at runtime and never copied",
    )
    parser.add_argument("--env-file", help="private provider environment file sourced by the runner")
    parser.add_argument("--model", default="gpt-5.6-sol")
    parser.add_argument("--reasoning-effort", choices=REASONING_EFFORTS, default="xhigh")
    parser.add_argument(
        "--browser-backend",
        choices=("local-worker", "direct"),
        default="local-worker",
        help="run Chromium in a host worker (default) or directly inside the agent sandbox",
    )
    parser.add_argument(
        "--browser-cdp-url",
        help="loopback CDP endpoint for an explicitly authorized local browser login",
    )
    parser.add_argument("--timeout-minutes", type=int, default=90)
    parser.add_argument("--max-cycles", type=int, default=12)
    parser.add_argument(
        "--codex-auth-mode",
        choices=("responses_api", "local_cli"),
        default="responses_api",
        help="use Responses API key/base_url (default) or local signed-in Codex CLI",
    )
    parser.add_argument(
        "--codex-bin",
        help="path to local codex CLI binary when --codex-auth-mode=local_cli",
    )
    parser.add_argument(
        "--codex-sandbox-mode",
        choices=("workspace-write", "danger-full-access"),
        default="workspace-write",
        help="Codex sandbox policy for Builder and Verifier turns",
    )
    parser.add_argument(
        "--full-prescan",
        action="store_true",
        help="enable 0-LLM Full-mode prescan + wave planner + capture ingestor before Cycle 1",
    )
    parser.add_argument(
        "--parallel-waves",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="enable Fork-Join parallel Wave 2 shard execution (default: enabled in Full mode when disjoint shards >= 2)",
    )
    parser.add_argument(
        "--parallel-verify",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="enable Symmetric Fork-Join parallel Shard Verifiers + Global Integration Verifier (default: matches --parallel-waves)",
    )
    parser.add_argument(
        "--wave-concurrency",
        type=int,
        default=3,
        help="max parallel Wave 2 / repair shard Builder & Verifier workers (default: 3)",
    )
    parser.add_argument(
        "--auto-recapture",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="allow headless targeted recapture of missing evidence_gap modals/routes between cycles (default: enabled)",
    )
    parser.add_argument(
        "--allow-frozen-source-evidence",
        action="store_true",
        help="reuse pre-captured evidence under workspace/evidence/ and skip redundant initial whole-site crawl",
    )
    parser.add_argument("--initialize-only", action="store_true")
    return parser


def command(args: argparse.Namespace) -> int:
    source_url = require_public_url(args.source_url)
    if not SITE_ID_RE.fullmatch(args.site):
        raise SystemExit("--site must use letters, digits, dot, underscore, or hyphen")
    if args.timeout_minutes < 1 or args.max_cycles < 1:
        raise SystemExit("--timeout-minutes and --max-cycles must be positive")

    root = repository_root()
    run_root = Path(args.run_dir).expanduser().resolve()
    if args.mode == "full" and args.task_query is not None:
        raise SystemExit("Full mode cannot use --task-query; use JIT mode")
    run_root.mkdir(parents=True, exist_ok=True)
    task_request = prepare_task_request(run_root, source_url, args.task_query)
    mode = ("jit" if task_request else "custom") if args.mode == "auto" else args.mode
    if mode == "jit" and task_request is None:
        raise SystemExit("JIT mode requires --task-query")
    if mode == "full" and task_request is not None:
        raise SystemExit("Full mode cannot use --task-query; use JIT mode")
    existing_manifest = run_root / "coupled-run.json"
    if existing_manifest.is_file():
        saved = json.loads(existing_manifest.read_text(encoding="utf-8"))
        saved_mode = saved.get("mode") or ("jit" if saved.get("task_query_sha256") else "custom")
        if saved.get("site_id") != args.site or saved.get("source_url") != source_url or saved_mode != mode:
            raise SystemExit("source URL, site ID, or mode differs from this run checkpoint; use a new --run-dir")
    requirements = prepare_requirements(
        run_root,
        Path(args.requirements_file) if args.requirements_file else None,
        task_request,
        auto_full=args.mode == "full", source_url=source_url,
    )
    storage_state, authorized_state_supplied = prepare_storage_state(
        run_root,
        Path(args.storage_state) if args.storage_state else None,
    )
    workspace = run_root / "workspace"
    initialized = initialize_workspace(root, workspace)
    if args.browser_backend == "local-worker":
        install_browser_worker_client(root, workspace)

    manifest_path = run_root / "coupled-run.json"
    manifest = {
        "schema": SCHEMA,
        "created_at": utc_now(),
        "site_id": args.site,
        "mode": mode,
        "source_url": source_url,
        "workspace": str(workspace),
        "requirements": str(requirements),
        "task_query_sha256": task_request["query_sha256"] if task_request else None,
        "model": args.model,
        "reasoning_effort": args.reasoning_effort,
        "timeout_minutes": args.timeout_minutes,
        "max_cycles": args.max_cycles,
        "browser_backend": args.browser_backend,
        "authorized_local_browser": bool(args.browser_cdp_url),
        "authorized_storage_state_supplied": authorized_state_supplied,
        "storage_state_persisted_in_workspace": False,
        "workspace_initialized": initialized,
        "browser_worker_client_installed": args.browser_backend == "local-worker",
        "status": "initialized",
        "updated_at": utc_now(),
    }
    atomic_json(manifest_path, manifest)
    if args.initialize_only:
        print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    environment = dict(os.environ)
    py_bin_dir = str(Path(sys.executable).resolve().parent)
    existing_path = environment.get("PATH", "")
    if py_bin_dir not in existing_path.split(os.pathsep):
        environment["PATH"] = f"{py_bin_dir}{os.pathsep}{existing_path}" if existing_path else py_bin_dir
    environment.update(
        {
            "WEBANYTHING_STORAGE_STATE": str(storage_state),
            "WEBANYTHING_COUPLED_MODEL": args.model,
            "WEBANYTHING_COUPLED_REASONING_EFFORT": args.reasoning_effort,
            "WEBANYTHING_COUPLED_TIMEOUT_MINUTES": str(args.timeout_minutes),
            "WEBANYTHING_COUPLED_MAX_CYCLES": str(args.max_cycles),
            "WEBANYTHING_BROWSER_BACKEND": args.browser_backend,
            "WEBANYTHING_CODEX_AUTH_MODE": args.codex_auth_mode,
            "WEBANYTHING_CODEX_SANDBOX_MODE": args.codex_sandbox_mode,
            "WEBANYTHING_NODE": node_executable(),
        }
    )
    if args.codex_bin:
        environment["WEBANYTHING_CODEX_BIN"] = args.codex_bin
    if args.full_prescan or mode == "full":
        environment.setdefault("WEBANYTHING_FULL_PRESCAN", "1")
    if args.parallel_waves is True:
        environment["WEBANYTHING_PARALLEL_WAVES"] = "1"
    elif args.parallel_waves is False:
        environment["WEBANYTHING_PARALLEL_WAVES"] = "0"
    elif mode == "full":
        environment.setdefault("WEBANYTHING_PARALLEL_WAVES", "1")
    if args.parallel_verify is True:
        environment["WEBANYTHING_PARALLEL_VERIFY"] = "1"
    elif args.parallel_verify is False:
        environment["WEBANYTHING_PARALLEL_VERIFY"] = "0"
    elif mode == "full" and environment.get("WEBANYTHING_PARALLEL_WAVES") == "1":
        environment.setdefault("WEBANYTHING_PARALLEL_VERIFY", "1")
    if args.auto_recapture is False:
        environment["WEBANYTHING_AUTO_RECAPTURE"] = "0"
    else:
        environment.setdefault("WEBANYTHING_AUTO_RECAPTURE", "1")
    if args.wave_concurrency and args.wave_concurrency > 0:
        environment.setdefault("WEBANYTHING_WAVE_CONCURRENCY", str(args.wave_concurrency))
    if args.allow_frozen_source_evidence:
        environment["WEBANYTHING_ALLOW_FROZEN_SOURCE_EVIDENCE"] = "1"
    if args.browser_cdp_url:
        environment["WEBANYTHING_BROWSER_CDP_URL"] = args.browser_cdp_url
    # The independent preflight imports the candidate Flask app. Keep it on the
    # same Python environment used to invoke the pipeline, including its deps.
    environment.setdefault("WEBANYTHING_PYTHON", sys.executable)
    if args.env_file:
        environment["WEBANYTHING_ENV_FILE"] = str(Path(args.env_file).expanduser().resolve())
    runner = root / "tools/coupled-pipeline/run_site_to_completion.sh"
    completed = subprocess.run(
        [str(runner), args.site, source_url, str(run_root), str(args.max_cycles)],
        cwd=root,
        env=environment,
        check=False,
    )
    try:
        status = json.loads((run_root / "auto-supervisor-status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {"state": "incomplete"}
    manifest.update(
        {
            "status": status.get("state", "incomplete"),
            "supervisor_exit_code": completed.returncode,
            "updated_at": utc_now(),
        }
    )
    atomic_json(manifest_path, manifest)
    return int(completed.returncode)


def main(argv: Sequence[str] | None = None) -> int:
    return command(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
