#!/usr/bin/env bash
set -uo pipefail

if [[ $# -lt 3 || $# -gt 4 ]]; then
  echo "usage: $0 SITE_ID SOURCE_URL RUN_ROOT [MAX_CYCLES]" >&2
  exit 64
fi

site_id=$1
source_url=$2
run_root=$(cd "$3" && pwd)
script_dir=$(cd "$(dirname "$0")" && pwd)
workspace="$run_root/workspace"
candidate="$workspace/sites/$site_id"
requirements="$run_root/requirements.md"
storage_state=${WEBANYTHING_STORAGE_STATE:-"$run_root/.session/browser-state.json"}
if [[ ! -f "$storage_state" && -f "$run_root/.session/$site_id-region-state.json" ]]; then
  storage_state="$run_root/.session/$site_id-region-state.json"
fi
status_file="$run_root/auto-supervisor-status.json"
max_cycles=${4:-${WEBANYTHING_COUPLED_MAX_CYCLES:-12}}
model=${WEBANYTHING_COUPLED_MODEL:-gpt-5.6-sol}
reasoning_effort=${WEBANYTHING_COUPLED_REASONING_EFFORT:-xhigh}
timeout_minutes=${WEBANYTHING_COUPLED_TIMEOUT_MINUTES:-90}
parallel_waves=${WEBANYTHING_PARALLEL_WAVES:-1}
parallel_verify=${WEBANYTHING_PARALLEL_VERIFY:-0}
wave_concurrency=${WEBANYTHING_WAVE_CONCURRENCY:-3}
allow_auto_recapture=${WEBANYTHING_AUTO_RECAPTURE:-1}
browser_backend=${WEBANYTHING_BROWSER_BACKEND:-direct}
browser_worker_pid=""
browser_worker_ready="$run_root/.session/browser-worker.json"
browser_worker_log="$run_root/browser-worker.log"
node_bin=${WEBANYTHING_NODE:-node}
allow_frozen_source_evidence=0
if [[ ${WEBANYTHING_ALLOW_FROZEN_SOURCE_EVIDENCE:-0} == 1 || -f "$run_root/.allow-frozen-source-evidence.json" ]]; then
  allow_frozen_source_evidence=1
fi

if [[ ! -f "$requirements" || ! -f "$storage_state" || ! -d "$workspace" ]]; then
  echo "required checkpoint input is missing under $run_root" >&2
  exit 66
fi
if [[ ! "$max_cycles" =~ ^[1-9][0-9]*$ ]]; then
  echo "MAX_CYCLES must be a positive integer" >&2
  exit 64
fi

exec 9>"$run_root/.auto-supervisor.lock"
if command -v flock >/dev/null 2>&1; then
  lock_acquired=$(flock -n 9 && echo yes)
else
  # macOS has fcntl.flock but often no flock executable. The child acquires
  # the lock on the shell's inherited fd; the shell keeps that fd open.
  lock_acquired=$(python3 -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)' 9>&9 && echo yes)
fi
if [[ "$lock_acquired" != yes ]]; then
  echo "another supervisor already owns $run_root" >&2
  exit 73
fi

codex_auth_mode=${WEBANYTHING_CODEX_AUTH_MODE:-responses_api}
codex_bin=${WEBANYTHING_CODEX_BIN:-/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex}
if [[ -n ${WEBANYTHING_ENV_FILE:-} ]]; then
  if [[ ! -f "$WEBANYTHING_ENV_FILE" ]]; then
    echo "WEBANYTHING_ENV_FILE does not exist: $WEBANYTHING_ENV_FILE" >&2
    exit 66
  fi
  set -a
  # shellcheck disable=SC1090
  source "$WEBANYTHING_ENV_FILE"
  set +a
fi
if [[ "$codex_auth_mode" == "local_cli" ]]; then
  if [[ ! -x "$codex_bin" ]]; then
    echo "WEBANYTHING_CODEX_BIN is not executable: $codex_bin" >&2
    exit 66
  fi
  export WEBANYTHING_CODEX_AUTH_MODE="local_cli"
  export WEBANYTHING_CODEX_BIN="$codex_bin"
else
  if [[ -z ${WEBANYTHING_RESPONSES_BASE_URL:-} && -n ${NORTHCUA_OPENAI_RESPONSES_BASE_URL:-} ]]; then
    export WEBANYTHING_RESPONSES_BASE_URL="$NORTHCUA_OPENAI_RESPONSES_BASE_URL"
  fi
  if [[ -z ${WEBANYTHING_RESPONSES_API_KEY:-} && -n ${NORTHCUA_OPENAI_RESPONSES_API_KEY:-} ]]; then
    export WEBANYTHING_RESPONSES_API_KEY="$NORTHCUA_OPENAI_RESPONSES_API_KEY"
  fi
  if [[ -z ${WEBANYTHING_RESPONSES_BASE_URL:-} || -z ${WEBANYTHING_RESPONSES_API_KEY:-} ]]; then
    echo "WEBANYTHING_RESPONSES_BASE_URL and WEBANYTHING_RESPONSES_API_KEY are required" >&2
    exit 66
  fi
  unset NORTHCUA_OPENAI_RESPONSES_API_KEY OPENAI_API_KEY
fi

log() {
  echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') [$site_id] $*"
}

write_status() {
  local state=$1
  local detail=${2:-}
  local cycle=${3:-0}
  local resume_state=${4:-}
  local resume_detail=${5:-}
  python3 - "$status_file" "$site_id" "$state" "$detail" "$cycle" "$resume_state" "$resume_detail" <<'PY'
from pathlib import Path
import json, os, sys, time
path, site_id, state, detail, cycle, resume_state, resume_detail = sys.argv[1:]
target=Path(path)
temporary=target.with_name(f".{target.name}.{os.getpid()}.tmp")
body=json.dumps({
    "schema_version": 1,
    "site_id": site_id,
    "state": state,
    "detail": detail,
    "cycle": int(cycle),
    "resume_state": resume_state,
    "resume_detail": resume_detail,
    "updated_at_epoch": time.time(),
}, ensure_ascii=False, indent=2) + "\n"
with temporary.open("w") as handle:
    handle.write(body)
    handle.flush()
    os.fsync(handle.fileno())
os.replace(temporary, target)
PY
}

if ! command -v "$node_bin" >/dev/null 2>&1; then
  write_status runtime_unavailable "Node.js executable is unavailable: $node_bin" 0
  echo "Node.js executable is unavailable: $node_bin" >&2
  exit 69
fi

cleanup_browser_worker() {
  if [[ -n "$browser_worker_pid" ]]; then
    kill "$browser_worker_pid" 2>/dev/null || true
    wait "$browser_worker_pid" 2>/dev/null || true
  fi
  rm -f "$browser_worker_ready"
}

handle_supervisor_signal() {
  local signal_name=$1
  local exit_code=$2
  trap - HUP INT TERM
  local previous_state="unknown"
  local previous_detail=""
  local previous_cycle=0
  local status_line=""
  status_line=$(python3 - "$status_file" <<'PY'
from pathlib import Path
import json, sys
try:
    value=json.loads(Path(sys.argv[1]).read_text())
except Exception:
    value={}
print(value.get("state", "unknown"), value.get("cycle", 0),
      json.dumps(value.get("detail", ""), ensure_ascii=False))
PY
  )
  read -r previous_state previous_cycle previous_detail_json <<< "$status_line"
  previous_detail=$(python3 - "$previous_detail_json" <<'PY'
import json, sys
try: print(json.loads(sys.argv[1]))
except Exception: print("")
PY
  )
  cleanup_browser_worker
  write_status interrupted "$signal_name" "$previous_cycle" "$previous_state" "$previous_detail"
  log "supervisor interrupted by $signal_name while state=$previous_state detail=$previous_detail"
  exit "$exit_code"
}
trap cleanup_browser_worker EXIT
trap 'handle_supervisor_signal SIGHUP 129' HUP
trap 'handle_supervisor_signal SIGINT 130' INT
trap 'handle_supervisor_signal SIGTERM 143' TERM

if [[ "$browser_backend" == "local-worker" ]]; then
  worker_python=${WEBANYTHING_PYTHON:-python3}
  rm -f "$browser_worker_ready"
  worker_args=( \
    --source-url "$source_url" \
    --storage-state "$storage_state" \
    --artifact-root "$workspace/evidence/browser-worker" \
    --ready-file "$browser_worker_ready" \
  )
  if [[ -n ${WEBANYTHING_BROWSER_CDP_URL:-} ]]; then
    worker_args+=(--cdp-url "$WEBANYTHING_BROWSER_CDP_URL")
  fi
  if [[ ${WEBANYTHING_AUTHORIZED_SOURCE_NETWORK:-0} == 1 ]]; then
    if [[ -z ${WEBANYTHING_BROWSER_CDP_URL:-} ]]; then
      write_status browser_worker_unavailable \
        "authorized source network requires WEBANYTHING_BROWSER_CDP_URL" 0
      echo "authorized source network requires a local CDP browser" >&2
      exit 70
    fi
    worker_args+=(--allow-source-non-read)
  fi
  "$worker_python" -B -m webanything.browser_worker "${worker_args[@]}" \
    >"$browser_worker_log" 2>&1 &
  browser_worker_pid=$!
  for _worker_attempt in $(seq 1 200); do
    [[ -f "$browser_worker_ready" ]] && break
    if ! kill -0 "$browser_worker_pid" 2>/dev/null; then
      write_status browser_worker_unavailable "browser worker exited during startup" 0
      echo "browser worker exited during startup; see $browser_worker_log" >&2
      exit 70
    fi
    sleep 0.1
  done
  if [[ ! -f "$browser_worker_ready" ]]; then
    write_status browser_worker_unavailable "browser worker did not become ready" 0
    echo "browser worker did not become ready; see $browser_worker_log" >&2
    exit 70
  fi
  read -r WEBANYTHING_BROWSER_WORKER_URL WEBANYTHING_BROWSER_WORKER_TOKEN < <(
    "$worker_python" -B - "$browser_worker_ready" <<'PY'
from pathlib import Path
import json, sys
value=json.loads(Path(sys.argv[1]).read_text())
print(value["url"], value["token"])
PY
  )
  export WEBANYTHING_BROWSER_WORKER_URL WEBANYTHING_BROWSER_WORKER_TOKEN
elif [[ "$browser_backend" != "direct" ]]; then
  echo "WEBANYTHING_BROWSER_BACKEND must be local-worker or direct" >&2
  exit 64
fi

latest_verifiable_builder_result() {
  python3 - "$run_root" "$site_id" <<'PY'
from pathlib import Path
import json, os, sys
root=Path(sys.argv[1])
paths=list(root.glob("sdk-output*/build-result.json"))+list((root/"workspace").glob("sdk-output*/build-result.json"))
# Explicit, scoped recovery of a historical nonstandard report path. No broad
# fallback scan: an old arbitrary pass must not silently supersede a repair.
override=os.environ.get("WEBANYTHING_BUILDER_REPORT")
if override:
    p=Path(override).resolve()
    if not p.is_relative_to(root/"workspace") or p.name != "build-result.json":
        raise SystemExit("Builder report override must be inside this workspace")
    data=json.loads(p.read_text())
    if data.get("site_id") != sys.argv[2] or data.get("status") != "passed":
        raise SystemExit("Builder report override is not a matching local pass")
    print(p)
    raise SystemExit
for p in sorted(paths, key=lambda x:x.stat().st_mtime, reverse=True):
    try:
        data=json.loads(p.read_text())
        if p.parent.name.startswith("sdk-output-auto-"):
            run_path = root/p.parent.name/"sdk-run.json"
            run = json.loads(run_path.read_text()) if run_path.exists() else {}
            ctrl_ok = bool(data.get("synthesized_by_controller"))
            if not ctrl_ok and (run.get("turn_status") != "completed" or run.get("site_id") != sys.argv[2]):
                continue
            if data.get("site_id") != sys.argv[2]:
                continue
    except Exception:
        continue
    status=data.get("status")
    checks=data.get("checks") or {}
    def _chk_passed(*keys):
        for k in keys:
            v = checks.get(k)
            if v == "passed" or (isinstance(v, dict) and v.get("status") == "passed"):
                return True
        return False
    local_gates_passed = _chk_passed("preflight_reset", "preflight-reset", "reset") and _chk_passed("preflight_browser", "preflight-browser", "browser")
    if status == "passed" or (
        status in {"source_blocked", "auth_required"}
        and data.get("candidate_status") == "local_passed"
    ) or (
        status in {"partial", "incomplete", "needs_repair"}
        and local_gates_passed
    ):
        print(p)
        break
PY
}

builder_result_for() {
  local output_name=$1
  python3 - "$run_root" "$output_name" "$site_id" <<'PY'
from pathlib import Path
import json, sys
root=Path(sys.argv[1]); name=sys.argv[2]
for p in [root/name/"build-result.json", root/"workspace"/name/"build-result.json"]:
    if not p.exists():
        continue
    try:
        data=json.loads(p.read_text())
        run_path = root/name/"sdk-run.json"
        run = json.loads(run_path.read_text()) if run_path.exists() else {}
        ctrl_ok = bool(data.get("synthesized_by_controller"))
        if not ctrl_ok and (run.get("turn_status") != "completed" or run.get("site_id") != sys.argv[3]):
            continue
        if data.get("site_id") != sys.argv[3]:
            continue
    except Exception:
        continue
    status=data.get("status")
    checks=data.get("checks") or {}
    def _chk_passed(*keys):
        for k in keys:
            v = checks.get(k)
            if v == "passed" or (isinstance(v, dict) and v.get("status") == "passed"):
                return True
        return False
    local_gates_passed = _chk_passed("preflight_reset", "preflight-reset", "reset") and _chk_passed("preflight_browser", "preflight-browser", "browser")
    if status == "passed" or (
        status in {"source_blocked", "auth_required"}
        and data.get("candidate_status") == "local_passed"
    ) or (
        status in {"partial", "incomplete", "needs_repair"}
        and local_gates_passed
    ):
        print(p)
        break
PY
}

synthesize_controller_build_result() {
  # Deterministic recovery when Builder ran out of time after editing a runnable candidate
  # without finishing its own preflight/build-result.json. Prevents wasting 45m+ turns.
  local output_name=$1
  local out_dir="$run_root/$output_name"
  local py_bin=${WEBANYTHING_PYTHON:-python3}
  [[ "${WEBANYTHING_CONTROLLER_PREFLIGHT_FALLBACK:-1}" == "1" ]] || return 1
  [[ -f "$candidate/app.py" ]] || return 1
  [[ ! -f "$run_root/task-request.json" ]] || return 1
  mkdir -p "$out_dir"
  if ! "$py_bin" -m py_compile "$candidate/app.py" >/dev/null 2>&1; then
    return 1
  fi
  local reset_json="$out_dir/controller-preflight-reset.json"
  local browser_json="$out_dir/controller-preflight-browser.json"
  if [[ -f "$script_dir/preflight_reset.py" ]]; then
    "$py_bin" -B "$script_dir/preflight_reset.py" "$candidate" "$reset_json" >/dev/null 2>&1 || true
  fi
  if [[ -f "$script_dir/preflight_browser.py" ]]; then
    WEBANYTHING_FORCE_HEADLESS=1 "$py_bin" -B "$script_dir/preflight_browser.py" "$candidate" "$browser_json" >/dev/null 2>&1 || true
  fi
  "$py_bin" - "$out_dir" "$reset_json" "$browser_json" "$site_id" <<'PY'
from pathlib import Path
import json, sys

out_dir, reset_p, browser_p, site_id = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except Exception:
        return None

rj = _load(reset_p)
bj = _load(browser_p)
reset_ok = isinstance(rj, dict) and rj.get("status") == "passed"
browser_ok = isinstance(bj, dict) and bj.get("status") == "passed" and not bj.get("critical_failures")
if not (reset_ok and browser_ok):
    raise SystemExit(1)

payload = {
    "schema_version": 2,
    "site_id": site_id,
    "status": "partial",
    "synthesized_by_controller": True,
    "checks": {
        "preflight_reset": "passed",
        "preflight_browser": "passed",
    },
    "evidence_paths": [reset_p.name, browser_p.name],
    "limitations": [
        "Controller synthesized verifiable handoff after deterministic preflight_reset and preflight_browser passed."
    ],
}
(out_dir / "build-result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
}

extract_parallel_shards() {
  local plan_file=$1
  local require_empty_wave1=${2:-0}
  python3 - "$plan_file" "$require_empty_wave1" <<'PY'
from pathlib import Path
import json, sys

p = Path(sys.argv[1])
req_empty_w1 = sys.argv[2] == "1"
if not p.is_file():
    raise SystemExit(0)
try:
    plan = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    raise SystemExit(0)
if not (plan.get("disjoint_check") or {}).get("passed"):
    raise SystemExit(0)
if req_empty_w1 and ((plan.get("wave1_base") or {}).get("families") or []):
    raise SystemExit(0)
shards = (plan.get("wave2_parallel") or {}).get("shards") or []
if len(shards) < 2:
    raise SystemExit(0)
for sh in shards:
    sid = str(sh.get("shard_id") or "").strip()
    if sid:
        print(sid)
PY
}

run_parallel_shard_workers() {
  local wave_kind=$1
  local plan_file=$2
  local shard_timeout=$3
  local cycle_num=$4
  shift 4
  local shards=("$@")
  local max_conc=$wave_concurrency
  if [[ ! "$max_conc" =~ ^[1-9][0-9]*$ ]]; then
    max_conc=3
  fi
  local pids=()
  local names=()
  local running=0
  local idx=0
  local total=${#shards[@]}
  local resume_flag=()
  if [[ "$wave_kind" == "repair_shard" ]]; then
    resume_flag=(--resume)
  fi
  log "Fork-Join $wave_kind: dispatching $total disjoint shards in parallel (concurrency=$max_conc, timeout=${shard_timeout}m/shard)"
  while [[ $idx -lt $total ]]; do
    pids=()
    names=()
    running=0
    while [[ $idx -lt $total && $running -lt $max_conc ]]; do
      local sid="${shards[$idx]}"
      local shard_out="sdk-output-auto-b${cycle_num}-${wave_kind}-${sid}-$(date +%s)"
      log "  -> launching shard $sid in $shard_out"
      set +u
      "$node_bin" "$script_dir/run_coupled_builder.mjs" \
        --workspace "$workspace" \
        --output "$run_root/$shard_out" \
        --requirements "$requirements" \
        --source-url "$source_url" \
        --site-id "$site_id" \
        --storage-state "$storage_state" \
        --model "$model" \
        --reasoning-effort "$reasoning_effort" \
        --timeout-minutes "$shard_timeout" \
        --wave "$wave_kind" \
        --shard "$sid" \
        --wave-plan "$plan_file" \
        "${resume_flag[@]}" \
        >"$run_root/${shard_out}.log" 2>&1 &
      set -u
      pids+=($!)
      names+=("$sid:$shard_out")
      idx=$((idx + 1))
      running=$((running + 1))
    done
    local j=0
    for pid in "${pids[@]}"; do
      wait "$pid"
      local rc=$?
      log "  <- shard ${names[$j]} exited rc=$rc"
      j=$((j + 1))
    done
  done
}

run_fork_join_verifier() {
  local verifier_output=$1
  local builder_dir=$2
  local plan_file=$3
  local cycle_num=$4
  local py_bin=${WEBANYTHING_PYTHON:-python3}
  local shards_dir="$verifier_output/shards"
  local verified_shards_file="$workspace/evidence/fidelity_ledger/verified-shards.json"
  local prev_repair="$workspace/evidence/independent-repair-package-latest.json"
  mkdir -p "$verifier_output" "$shards_dir"

  # 1) Whole-site deterministic preflight ONCE before fanning out parallel Shard Verifiers
  log "Symmetric Fork-Join Verifier: running whole-site deterministic preflight once in $(basename "$verifier_output")"
  if [[ "${WEBANYTHING_PREFLIGHT_RESET:-1}" != "0" && -f "$script_dir/preflight_reset.py" ]]; then
    if ! "$py_bin" -B "$script_dir/preflight_reset.py" "$candidate" "$verifier_output/preflight-reset.json" >/dev/null 2>&1; then
      "$py_bin" - "$verifier_output" "$site_id" <<'PY'
from pathlib import Path
import json, sys
out, site_id = Path(sys.argv[1]), sys.argv[2]
diag = (out / "preflight-reset.json").read_text(encoding="utf-8") if (out / "preflight-reset.json").is_file() else "preflight_reset failed"
(out / "repair-package.json").write_text(json.dumps({"schema_version": 2, "site_id": site_id, "failures": [{"id": "PR-01-preflight-reset", "gate": "preflight_reset", "severity": "critical", "routing_action": "local_repair", "route": "/_reset", "expected": "Deterministic preflight_reset passes", "observed": diag[:600], "evidence_paths": ["preflight-reset.json"]}]}, indent=2) + "\n")
(out / "verifier-result.json").write_text(json.dumps({"schema_version": 1, "site_id": site_id, "status": "failed", "gates": {"preflight_reset": {"status": "failed"}}}, indent=2) + "\n")
(out / "sdk-run.json").write_text(json.dumps({"schema_version": 1, "site_id": site_id, "turn_status": "preflight_failed", "short_circuited_by": "preflight_reset", "candidate_unchanged": None}, indent=2) + "\n")
PY
      return 2
    fi
  fi
  if [[ "${WEBANYTHING_PREFLIGHT_BROWSER:-1}" != "0" && -f "$script_dir/preflight_browser.py" ]]; then
    local pb_args=("$script_dir/preflight_browser.py" "$candidate" "$verifier_output/preflight-browser.json")
    if [[ "${WEBANYTHING_PREFLIGHT_ALL_ROUTES:-1}" != "0" ]]; then
      pb_args+=(--all-routes)
    fi
    if [[ -d "$workspace/evidence" ]]; then
      pb_args+=(--evidence-dir "$workspace/evidence")
    fi
    WEBANYTHING_FORCE_HEADLESS=1 "$py_bin" -B "${pb_args[@]}" >/dev/null 2>&1 || true
    if [[ "${WEBANYTHING_PREFLIGHT_BROWSER_STRICT:-1}" != "0" && -f "$verifier_output/preflight-browser.json" ]]; then
      local pb_crit
      pb_crit=$("$py_bin" - "$verifier_output" "$site_id" <<'PY'
from pathlib import Path
import json, sys
out, site_id = Path(sys.argv[1]), sys.argv[2]
pb = json.loads((out / "preflight-browser.json").read_text(encoding="utf-8"))
crits = pb.get("critical_failures") or []
if crits:
    fails = pb.get("repair_candidates") or [{"id": "PB-01-critical", "gate": "preflight_browser", "severity": "critical", "routing_action": "local_repair", "route": "/", "expected": "Zero critical browser preflight failures", "observed": "; ".join(crits), "evidence_paths": ["preflight-browser.json"]}]
    (out / "repair-package.json").write_text(json.dumps({"schema_version": 2, "site_id": site_id, "status": "failed", "failures": fails}, indent=2) + "\n")
    (out / "verifier-result.json").write_text(json.dumps({"schema_version": 1, "site_id": site_id, "status": "failed", "gates": {"preflight_browser": {"status": "failed", "critical_failures": crits}}, "evidence_paths": ["preflight-browser.json"]}, indent=2) + "\n")
    (out / "sdk-run.json").write_text(json.dumps({"schema_version": 1, "site_id": site_id, "turn_status": "preflight_failed", "short_circuited_by": "preflight_browser", "error": "; ".join(crits), "candidate_unchanged": None}, indent=2) + "\n")
    print("FAIL")
PY
)
      if [[ "$pb_crit" == "FAIL" ]]; then
        return 2
      fi
    fi
  fi
  if [[ "${WEBANYTHING_PREFLIGHT_ANTI_LAZINESS:-1}" != "0" && -f "$script_dir/anti_laziness_gate.py" ]]; then
    "$py_bin" -B "$script_dir/anti_laziness_gate.py" --site-dir "$candidate" --json-out "$verifier_output/preflight-anti-laziness.json" >/dev/null 2>&1 || true
  fi
  if [[ "${WEBANYTHING_PREFLIGHT_DIFF:-1}" != "0" && -d "$workspace/evidence" && -f "$script_dir/preflight_visual_diff.py" ]]; then
    WEBANYTHING_FORCE_HEADLESS=1 "$py_bin" -B "$script_dir/preflight_visual_diff.py" "$candidate" "$verifier_output/preflight-diff.json" --evidence-dir "$workspace/evidence" --max-routes "${WEBANYTHING_PREFLIGHT_DIFF_MAX_ROUTES:-0}" >/dev/null 2>&1 || true
  fi

  # 2) Plan Shard Verifiers with Incremental Lock-in (skip unchanged already-passed shards!)
  local plan_json="$verifier_output/verifier-shard-plan.json"
  "$py_bin" -B "$script_dir/verifier_shards.py" plan \
    --candidate "$candidate" \
    --wave-plan "$plan_file" \
    --verified-shards "$verified_shards_file" \
    --out-shards-dir "$shards_dir" >"$plan_json" 2>/dev/null || true

  local shards_to_run=()
  local shards_cached=()
  while IFS= read -r _sid; do
    [[ -n "$_sid" ]] && shards_to_run+=("$_sid")
  done < <("$py_bin" - "$plan_json" <<'PY'
import json, sys
try:
    d = json.loads(open(sys.argv[1]).read())
    for s in d.get("shards_to_run") or []:
        print(s)
except Exception:
    pass
PY
)
  while IFS= read -r _sid; do
    [[ -n "$_sid" ]] && shards_cached+=("$_sid")
  done < <("$py_bin" - "$plan_json" <<'PY'
import json, sys
try:
    d = json.loads(open(sys.argv[1]).read())
    for s in d.get("shards_cached") or []:
        print(s)
except Exception:
    pass
PY
)

  if [[ ${#shards_cached[@]} -gt 0 ]]; then
    log "Symmetric Fork-Join Verifier Lock-in: reusing cached pass for unchanged shard(s): ${shards_cached[*]}"
  fi

  local v_shard_t=${WEBANYTHING_VERIFY_SHARD_TIMEOUT_MINUTES:-$(( timeout_minutes * 45 / 100 ))}
  [[ $v_shard_t -lt 12 ]] && v_shard_t=12
  local v_global_t=${WEBANYTHING_VERIFY_GLOBAL_TIMEOUT_MINUTES:-$(( timeout_minutes * 35 / 100 ))}
  [[ $v_global_t -lt 12 ]] && v_global_t=12

  local common_extra=()
  if [[ $allow_frozen_source_evidence -eq 1 ]]; then
    common_extra+=(--allow-frozen-source-evidence)
  fi
  if [[ -f "$prev_repair" ]]; then
    common_extra+=(--previous-repair "$prev_repair")
  fi

  # 3) Fan-out parallel Shard Verifiers on lightweight isolated runtime clones (zero SQLite race!)
  local total=${#shards_to_run[@]}
  if [[ $total -gt 0 ]]; then
    local max_conc=$wave_concurrency
    [[ ! "$max_conc" =~ ^[1-9][0-9]*$ ]] && max_conc=3
    log "Symmetric Fork-Join Verifier: dispatching $total shard verifier(s) in parallel (concurrency=$max_conc, timeout=${v_shard_t}m/shard)"
    local idx=0
    while [[ $idx -lt $total ]]; do
      local pids=()
      local names=()
      local iso_dirs=()
      local running=0
      while [[ $idx -lt $total && $running -lt $max_conc ]]; do
        local sid="${shards_to_run[$idx]}"
        local shard_out="$shards_dir/$sid"
        local iso_dir="${TMPDIR:-/tmp}/wa-vshard-${site_id}-${sid}-$$-${idx}"
        mkdir -p "$shard_out"
        "$py_bin" -B "$script_dir/verifier_shards.py" isolate --candidate "$candidate" --dest "$iso_dir" >/dev/null 2>&1 || cp -R "$candidate" "$iso_dir"
        log "  -> launching verify_shard $sid in shards/$sid (isolated runtime: $iso_dir)"
        set +u
        "$node_bin" "$script_dir/run_independent_verifier.mjs" \
          --workspace "$workspace" \
          --output "$shard_out" \
          --builder-output "$builder_dir" \
          --source-url "$source_url" \
          --site-id "$site_id" \
          --storage-state "$storage_state" \
          --model "$model" \
          --reasoning-effort "$reasoning_effort" \
          --timeout-minutes "$v_shard_t" \
          --verify-mode shard \
          --shard "$sid" \
          --wave-plan "$plan_file" \
          --shard-reports-dir "$shards_dir" \
          --isolated-candidate-dir "$iso_dir" \
          --skip-preflight \
          "${common_extra[@]}" \
          >"$shards_dir/${sid}.log" 2>&1 &
        set -u
        pids+=($!)
        names+=("$sid")
        iso_dirs+=("$iso_dir")
        idx=$((idx + 1))
        running=$((running + 1))
      done
      local j=0
      for pid in "${pids[@]}"; do
        wait "$pid"
        local rc=$?
        log "  <- verify_shard ${names[$j]} exited rc=$rc"
        rm -rf "${iso_dirs[$j]}" 2>/dev/null || true
        j=$((j + 1))
      done
    done
  fi

  # 4) Serial Global Integration Verifier (cross-module nav, auth isolation, bleed, global /_reset + merge)
  log "Symmetric Fork-Join Verifier Wave 3 (Global Gatekeeper) in $(basename "$verifier_output") (timeout=${v_global_t}m)"
  set +u
  "$node_bin" "$script_dir/run_independent_verifier.mjs" \
    --workspace "$workspace" \
    --output "$verifier_output" \
    --builder-output "$builder_dir" \
    --source-url "$source_url" \
    --site-id "$site_id" \
    --storage-state "$storage_state" \
    --model "$model" \
    --reasoning-effort "$reasoning_effort" \
    --timeout-minutes "$v_global_t" \
    --verify-mode global \
    --wave-plan "$plan_file" \
    --shard-reports-dir "$shards_dir" \
    --skip-preflight \
    "${common_extra[@]}"
  local global_rc=$?
  set -u

  # 5) Deterministically merge all shard findings & update verified-shards.json Lock-in registry
  "$py_bin" -B "$script_dir/verifier_shards.py" merge \
    --verifier-dir "$verifier_output" \
    --shards-dir "$shards_dir" \
    --wave-plan "$plan_file" \
    --verified-shards "$verified_shards_file" \
    --candidate "$candidate" >"$verifier_output/shard-merge-summary.json" 2>/dev/null || true

  return $global_rc
}

builder_terminal_state_for() {
  local output_name=$1
  python3 - "$run_root" "$output_name" "$site_id" <<'PY'
from pathlib import Path
import json, sys
root=Path(sys.argv[1]); name=sys.argv[2]
for p in [root/name/"build-result.json", root/"workspace"/name/"build-result.json"]:
    if not p.exists():
        continue
    try:
        data=json.loads(p.read_text())
        run_path = root/name/"sdk-run.json"
        run = json.loads(run_path.read_text()) if run_path.exists() else {}
        ctrl_ok = bool(data.get("synthesized_by_controller"))
        if not ctrl_ok and (run.get("turn_status") != "completed" or run.get("site_id") != sys.argv[3]):
            continue
        if data.get("site_id") != sys.argv[3]:
            continue
    except Exception:
        continue
    status=data.get("status")
    if status == "blocked_source":
        status = "source_blocked"
    elif status == "blocked":
        access = data.get("checks", {}).get("source_access", {})
        access_status = access.get("status") if isinstance(access, dict) else None
        if access_status in {"source_blocked", "blocked_source", "policy_blocked"}:
            status = "source_blocked"
        elif access_status in {"auth_required", "auth_expired"}:
            status = "auth_required"
        else:
            # An unexplained block is not permission to retry indefinitely.
            status = "handoff_blocked"
    # A locally functional candidate can still be unable to establish source
    # fidelity because the remaining task states are behind an upstream login.
    # That is a user-controlled authorization boundary, not a repairable Builder
    # failure.  Persist it as auth_required instead of burning the automatic
    # repair budget on an unchanged candidate.
    if status == "incomplete" and data.get("local_functional_status") == "passed":
        limitations = data.get("limitations", [])
        limitation_codes = {
            item.get("code") for item in limitations if isinstance(item, dict)
        }
        if "UPSTREAM_AUTH_REQUIRED" in limitation_codes:
            status = "auth_required"
    if status in {"source_blocked", "auth_required", "handoff_blocked"}:
        print(status)
        break
PY
}

verifier_state() {
  local verifier_output=$1
  local builder_output=$2
  local cycle_num=${3:-1}
  local validator_script="$script_dir/validate_verifier_artifacts.py"
  local prev_repair="$workspace/evidence/independent-repair-package-latest.json"
  local recap_attempts="$workspace/evidence/fidelity_ledger/recapture-attempts.json"
  local py_bin=${WEBANYTHING_PYTHON:-python3}
  if [[ -f "$validator_script" && -f "$verifier_output/verifier-result.json" ]]; then
    local val_args=("$validator_script" "$verifier_output" "--workspace-evidence" "$workspace/evidence")
    if [[ -f "$prev_repair" ]]; then
      val_args+=("--previous-repair" "$prev_repair")
      if [[ "$cycle_num" -ge 2 ]]; then
        val_args+=("--regression-bounded")
      fi
    fi
    if [[ -f "$recap_attempts" ]]; then
      val_args+=("--recapture-attempts" "$recap_attempts")
    fi
    if [[ $allow_frozen_source_evidence -eq 1 && "$allow_auto_recapture" != "1" ]]; then
      val_args+=("--frozen-source-evidence")
    fi
    "$py_bin" -B "${val_args[@]}" >/dev/null 2>&1 || true
  fi
  python3 - "$verifier_output" "$builder_output" "$run_root/task-request.json" "$script_dir/../../scripts/validate_task_gate.py" <<'PY'
from pathlib import Path
import json, subprocess, sys
out=Path(sys.argv[1])
try:
    run=json.loads((out/"sdk-run.json").read_text())
    result=json.loads((out/"verifier-result.json").read_text())
except Exception:
    print("incomplete")
    raise SystemExit
if run.get("turn_status") == "preflight_failed":
    print("failed")
elif run.get("turn_status") != "completed":
    print("incomplete")
elif not run.get("candidate_unchanged"):
    print("candidate_changed")
else:
    state=result.get("status", "failed")
    if state == "passed" and Path(sys.argv[3]).is_file():
        gate=subprocess.run([sys.executable, sys.argv[4], sys.argv[3], sys.argv[2], sys.argv[1]], check=False)
        if gate.returncode != 0:
            state="failed"
    print(state)
PY
}

recovery=$(python3 - "$status_file" "$run_root" "$site_id" <<'PY'
from pathlib import Path
import json, sys
status_path, root, site_id = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
try:
    status = json.loads(status_path.read_text())
except (OSError, ValueError):
    raise SystemExit
if status.get("site_id") != site_id:
    raise SystemExit
state = status.get("state")
detail = status.get("detail", "")
if state in {"blocked_retry_limit", "interrupted"}:
    state, detail = status.get("resume_state"), status.get("resume_detail", "")
if state in {"builder_running", "builder_retry", "repair_required"}:
    print("builder")
elif state in {"verifier_running", "verifier_retry"}:
    name = detail.split(":", 1)[0]
    if (name.startswith("verifier-output-auto-") and Path(name).name == name
            and (root/name).is_dir()):
        print("verifier:" + name)
PY
)
builder_result=$(latest_verifiable_builder_result) || exit 66
force_builder=${WEBANYTHING_FORCE_BUILDER_ON_START:-0}
resume_verifier_output=""
if [[ "$recovery" == builder ]]; then
  force_builder=1
  builder_result=""
elif [[ "$recovery" == verifier:* && $force_builder -eq 0 && -n "$builder_result" ]]; then
  resume_verifier_output="$run_root/${recovery#verifier:}"
fi
if [[ ${WEBANYTHING_PROVIDER_PREFLIGHT:-1} != 0 ]]; then
  if [[ "$codex_auth_mode" == "local_cli" ]]; then
    codex_ver=$("$codex_bin" --version 2>&1)
    preflight_rc=$?
    if [[ $preflight_rc -ne 0 ]]; then
      write_status provider_unavailable "local codex CLI failed: $codex_ver" 0
      log "local codex CLI preflight failed: $codex_ver"
      exit 75
    fi
    log "local codex CLI preflight passed ($codex_ver, model=$model)"
  else
    preflight_result=$(python3 "$script_dir/provider_preflight.py" "$model")
    preflight_rc=$?
    if [[ $preflight_rc -ne 0 ]]; then
      write_status provider_unavailable "$preflight_result" 0
      log "provider HTTP/SSE preflight failed: $preflight_result"
      exit 75
    fi
    log "provider HTTP/SSE preflight passed"
  fi
fi

for ((cycle=1; cycle<=max_cycles; cycle+=1)); do
  if [[ $cycle -eq 1 && ${WEBANYTHING_FULL_PRESCAN:-0} == 1 && ! -f "$run_root/task-request.json" && -f "$script_dir/web_prescan.py" ]]; then
    if ! head -n 1 "$requirements" | grep -q '^# Task-grounded reconstruction'; then
      prescan_py=${WEBANYTHING_PYTHON:-python3}
      set +u
      if [[ $allow_frozen_source_evidence -eq 1 && -f "$workspace/evidence/web_graph/graph.json" ]]; then
        log "frozen pre-scan graph already present at $workspace/evidence/web_graph/graph.json; skipping redundant live crawl"
      else
        prescan_resume_args=()
        if [[ -f "$workspace/evidence/web_graph/checkpoint.json" ]]; then
          prescan_resume_args+=(--resume)
        fi
        log "running 0-LLM Full-mode breadth pre-scan (web_prescan.py --converge --probe-in-page)"
        prescan_converge_args=()
        if [[ ${WEBANYTHING_PRESCAN_CONVERGE:-1} == 1 ]]; then
          prescan_converge_args+=(--converge --probe-in-page)
        fi
        "$prescan_py" "$script_dir/web_prescan.py" scan \
          --site-id "$site_id" \
          --url "$source_url" \
          --evidence-dir "$workspace/evidence" \
          --storage-state "$storage_state" \
          --max-pages "${WEBANYTHING_PRESCAN_MAX_PAGES:-80}" \
          --max-depth "${WEBANYTHING_PRESCAN_MAX_DEPTH:-4}" \
          --max-family-deep "${WEBANYTHING_PRESCAN_MAX_FAMILY_DEEP:-2}" \
          "${prescan_converge_args[@]}" \
          "${prescan_resume_args[@]}" \
          >"$run_root/web-prescan.json" 2>"$run_root/web-prescan.log" || log "warning: web_prescan exited non-zero; continuing with Coupled Builder"
      fi
      if [[ -f "$workspace/evidence/web_graph/graph.json" && -f "$script_dir/wave_planner.py" ]]; then
        "$prescan_py" "$script_dir/wave_planner.py" plan \
          --graph-dir "$workspace/evidence/web_graph" \
          --out "$workspace/evidence/web_graph/wave-plan.json" \
          --max-shards "${WEBANYTHING_WAVE_MAX_SHARDS:-3}" \
          >"$run_root/wave-plan-summary.json" 2>"$run_root/wave-plan.log" || log "warning: wave_planner exited non-zero; continuing"
      fi
      if [[ -d "$workspace/evidence/authorized-browser-export/routes" && -f "$script_dir/capture_ingestor.py" ]]; then
        "$prescan_py" "$script_dir/capture_ingestor.py" compile-catalog \
          --capture-dir "$workspace/evidence" \
          --site-dir "$workspace/evidence/ingested_catalog" \
          --site-id "$site_id" \
          >"$run_root/capture-ingestor.json" 2>"$run_root/capture-ingestor.log" || log "warning: capture_ingestor exited non-zero; continuing"
      fi
      set -u
    fi
  fi
  if [[ -z "$builder_result" || $force_builder -eq 1 ]]; then
    output_name="sdk-output-auto-b${cycle}-$(date +%s)"
    candidate_has_files=0
    if [[ -d "$candidate" ]] && find "$candidate" -mindepth 1 -print -quit | grep -q .; then
      candidate_has_files=1
    fi
    wave_plan_file="$workspace/evidence/web_graph/wave-plan.json"
    repair_plan_file="$workspace/evidence/fidelity_ledger/repair-wave-plan.json"
    ran_fork_join=0

    # Fork-Join Parallel Execution (Full mode, disjoint >= 2 shards):
    # (A) Initial build on empty candidate: Wave 1 serial base -> Wave 2 parallel shards -> Wave 3 serial integrator
    # (B) Repair cycle with disjoint affected Wave 2 shards: parallel repair shards -> Wave 3 serial integrator
    if [[ "$parallel_waves" == "1" && ! -f "$run_root/task-request.json" ]]; then
      if [[ $candidate_has_files -eq 0 && -f "$wave_plan_file" ]]; then
        fj_shards=()
        while IFS= read -r _sid; do
          [[ -n "$_sid" ]] && fj_shards+=("$_sid")
        done < <(extract_parallel_shards "$wave_plan_file" 0)
        if [[ ${#fj_shards[@]} -ge 2 ]]; then
          ran_fork_join=1
          w1_t=${WEBANYTHING_WAVE1_TIMEOUT_MINUTES:-$(( timeout_minutes * 45 / 100 ))}
          [[ $w1_t -lt 15 ]] && w1_t=15
          w2_t=${WEBANYTHING_WAVE2_TIMEOUT_MINUTES:-$(( timeout_minutes * 55 / 100 ))}
          [[ $w2_t -lt 15 ]] && w2_t=15
          w3_t=${WEBANYTHING_WAVE3_TIMEOUT_MINUTES:-$(( timeout_minutes * 45 / 100 ))}
          [[ $w3_t -lt 15 ]] && w3_t=15

          w1_out="sdk-output-auto-b${cycle}-wave1-$(date +%s)"
          log "Fork-Join Wave 1 (serial base) in $w1_out (timeout=${w1_t}m)"
          write_status builder_running "$w1_out" "$cycle"
          "$node_bin" "$script_dir/run_coupled_builder.mjs" \
            --workspace "$workspace" \
            --output "$run_root/$w1_out" \
            --requirements "$requirements" \
            --source-url "$source_url" \
            --site-id "$site_id" \
            --storage-state "$storage_state" \
            --model "$model" \
            --reasoning-effort "$reasoning_effort" \
            --timeout-minutes "$w1_t" \
            --wave wave1 \
            --wave-plan "$wave_plan_file"
          log "Fork-Join Wave 1 exited rc=$?"

          if [[ -f "$candidate/app.py" ]]; then
            write_status builder_running "wave2-parallel-c${cycle}" "$cycle"
            run_parallel_shard_workers "wave2" "$wave_plan_file" "$w2_t" "$cycle" "${fj_shards[@]}"
          fi

          log "Fork-Join Wave 3 (serial integrator) in $output_name (timeout=${w3_t}m)"
          write_status builder_running "$output_name" "$cycle"
          "$node_bin" "$script_dir/run_coupled_builder.mjs" \
            --workspace "$workspace" \
            --output "$run_root/$output_name" \
            --requirements "$requirements" \
            --source-url "$source_url" \
            --site-id "$site_id" \
            --storage-state "$storage_state" \
            --model "$model" \
            --reasoning-effort "$reasoning_effort" \
            --timeout-minutes "$w3_t" \
            --wave wave3 \
            --wave-plan "$wave_plan_file" \
            --resume
          builder_rc=$?
          log "Fork-Join Wave 3 Integrator exited rc=$builder_rc"
        fi
      elif [[ $candidate_has_files -eq 1 && -f "$repair_plan_file" ]]; then
        rp_shards=()
        while IFS= read -r _sid; do
          [[ -n "$_sid" ]] && rp_shards+=("$_sid")
        done < <(extract_parallel_shards "$repair_plan_file" 1)
        if [[ ${#rp_shards[@]} -ge 2 ]]; then
          ran_fork_join=1
          rp_t=${WEBANYTHING_REPAIR_SHARD_TIMEOUT_MINUTES:-$(( timeout_minutes * 50 / 100 ))}
          [[ $rp_t -lt 12 ]] && rp_t=12
          w3_t=${WEBANYTHING_WAVE3_TIMEOUT_MINUTES:-$(( timeout_minutes * 40 / 100 ))}
          [[ $w3_t -lt 12 ]] && w3_t=12

          write_status builder_running "repair-shards-c${cycle}" "$cycle"
          run_parallel_shard_workers "repair_shard" "$repair_plan_file" "$rp_t" "$cycle" "${rp_shards[@]}"

          log "Fork-Join Repair Wave 3 (serial integrator) in $output_name (timeout=${w3_t}m)"
          write_status builder_running "$output_name" "$cycle"
          "$node_bin" "$script_dir/run_coupled_builder.mjs" \
            --workspace "$workspace" \
            --output "$run_root/$output_name" \
            --requirements "$requirements" \
            --source-url "$source_url" \
            --site-id "$site_id" \
            --storage-state "$storage_state" \
            --model "$model" \
            --reasoning-effort "$reasoning_effort" \
            --timeout-minutes "$w3_t" \
            --wave wave3 \
            --wave-plan "$repair_plan_file" \
            --resume
          builder_rc=$?
          log "Fork-Join Repair Integrator exited rc=$builder_rc"
        fi
      fi
    fi

    if [[ $ran_fork_join -eq 0 ]]; then
      log "starting/resuming Builder in $output_name"
      write_status builder_running "$output_name" "$cycle"
      builder_mode_args=()
      if [[ $candidate_has_files -eq 1 ]]; then
        builder_mode_args+=(--resume)
      elif find "$run_root" -maxdepth 1 -type d -name 'sdk-output*' -print -quit | grep -q .; then
        builder_mode_args+=(--resume)
      fi
      set +u  # Bash 3.2 treats an empty array expansion as unbound under set -u.
      "$node_bin" "$script_dir/run_coupled_builder.mjs" \
        --workspace "$workspace" \
        --output "$run_root/$output_name" \
        --requirements "$requirements" \
        --source-url "$source_url" \
        --site-id "$site_id" \
        --storage-state "$storage_state" \
        --model "$model" \
        --reasoning-effort "$reasoning_effort" \
        --timeout-minutes "$timeout_minutes" \
        "${builder_mode_args[@]}"
      builder_rc=$?
      set -u
      log "Builder exited rc=$builder_rc"
    fi

    builder_result=$(builder_result_for "$output_name")
    if [[ -z "$builder_result" ]]; then
      builder_terminal_state=$(builder_terminal_state_for "$output_name")
      if [[ "$builder_terminal_state" == "source_blocked" || "$builder_terminal_state" == "auth_required" || "$builder_terminal_state" == "handoff_blocked" ]]; then
        [[ "$builder_terminal_state" == "handoff_blocked" ]] && builder_terminal_state=failed
        write_status "$builder_terminal_state" "$output_name" "$cycle"
        log "Builder reached $builder_terminal_state before producing a locally verifiable candidate"
        exit 2
      fi
      if synthesize_controller_build_result "$output_name"; then
        builder_result=$(builder_result_for "$output_name")
        log "controller deterministic preflight fallback PASSED; proceeding to independent Verifier ($builder_result)"
      fi
    fi
    if [[ -z "$builder_result" ]]; then
      log "no valid verifiable Builder result; resuming from checkpoint"
      write_status builder_retry "$output_name" "$cycle"
      force_builder=1
      continue
    fi
    force_builder=0
  fi

  if [[ -n "$resume_verifier_output" ]]; then
    verifier_output="$resume_verifier_output"
    verifier_name=$(basename "$verifier_output")
  else
    verifier_name="verifier-output-auto-v${cycle}-$(date +%s)"
    verifier_output="$run_root/$verifier_name"
  fi
  log "starting independent Verifier in $verifier_name"
  write_status verifier_running "$verifier_name" "$cycle"
  verifier_source_args=()
  task_request_args=()
  if [[ -f "$run_root/task-request.json" ]]; then
    task_request_args+=(--task-request "$run_root/task-request.json")
  fi
  if [[ $allow_frozen_source_evidence -eq 1 ]]; then
    verifier_source_args+=(--allow-frozen-source-evidence)
  fi
  prev_repair_for_v="$workspace/evidence/independent-repair-package-latest.json"
  if [[ -f "$prev_repair_for_v" ]]; then
    verifier_source_args+=(--previous-repair "$prev_repair_for_v")
  fi
  v_wave_plan="$workspace/evidence/web_graph/wave-plan.json"
  ran_sharded_verifier=0
  if [[ "$parallel_verify" == "1" && ! -f "$run_root/task-request.json" && -f "$v_wave_plan" && -f "$script_dir/verifier_shards.py" ]]; then
    v_shards_check=()
    while IFS= read -r _vsid; do
      [[ -n "$_vsid" ]] && v_shards_check+=("$_vsid")
    done < <(extract_parallel_shards "$v_wave_plan" 0)
    if [[ ${#v_shards_check[@]} -ge 2 ]]; then
      ran_sharded_verifier=1
      run_fork_join_verifier "$verifier_output" "$(dirname "$builder_result")" "$v_wave_plan" "$cycle"
      verifier_rc=$?
    fi
  fi
  if [[ $ran_sharded_verifier -eq 0 ]]; then
    set +u  # Optional argument arrays may be empty on macOS Bash.
    "$node_bin" "$script_dir/run_independent_verifier.mjs" \
      --workspace "$workspace" \
      --output "$verifier_output" \
      --builder-output "$(dirname "$builder_result")" \
      --source-url "$source_url" \
      --site-id "$site_id" \
      --storage-state "$storage_state" \
      --model "$model" \
      --reasoning-effort "$reasoning_effort" \
      --timeout-minutes "$timeout_minutes" \
      "${task_request_args[@]}" \
      "${verifier_source_args[@]}"
    verifier_rc=$?
    set -u
  fi
  state=$(verifier_state "$verifier_output" "$(dirname "$builder_result")" "$cycle")
  log "Verifier exited rc=$verifier_rc state=$state"

  if [[ "$state" == "passed" ]]; then
    write_status complete "$verifier_name" "$cycle"
    log "pipeline complete"
    exit 0
  fi
  if [[ "$state" == "incomplete" ]]; then
    write_status verifier_retry "$verifier_name:infrastructure_incomplete" "$cycle"
    log "Verifier infrastructure did not complete; resuming the same Verifier output and candidate"
    resume_verifier_output="$verifier_output"
    force_builder=0
    continue
  fi
  resume_verifier_output=""
  if [[ "$state" == "candidate_changed" ]]; then
    write_status candidate_changed "$verifier_name" "$cycle"
    log "Verifier changed the frozen candidate; refusing automatic repair"
    exit 4
  fi
  if [[ "$state" == "source_blocked" || "$state" == "auth_required" ]]; then
    write_status "$state" "$verifier_name" "$cycle"
    log "human source authorization is required"
    exit 2
  fi

  if [[ -f "$verifier_output/repair-package.json" ]]; then
    cp "$verifier_output/repair-package.json" "$workspace/evidence/independent-repair-package-latest.json"
  fi
  # Controller Auto-Recapture & 1:1 Fidelity Ledger Gate (Full mode):
  # Deterministically compute fidelity_ledger.json + web_recapture_requests.json + affected_shards.json,
  # automatically recapture missing URLs / action_paths BEFORE handing off to the repair Builder.
  if [[ ! -f "$run_root/task-request.json" && -f "$script_dir/fidelity_ledger.py" ]]; then
    ledger_py=${WEBANYTHING_PYTHON:-python3}
    ledger_out="$workspace/evidence/fidelity_ledger"
    ledger_args=(
      "$script_dir/fidelity_ledger.py"
      --candidate "$candidate"
      --evidence-dir "$workspace/evidence"
      --out-dir "$ledger_out"
    )
    [[ -f "$verifier_output/preflight-browser.json" ]] && ledger_args+=(--browser-report "$verifier_output/preflight-browser.json")
    [[ -f "$verifier_output/preflight-diff.json" ]] && ledger_args+=(--visual-report "$verifier_output/preflight-diff.json")
    [[ -f "$verifier_output/repair-package.json" ]] && ledger_args+=(--repair-package "$verifier_output/repair-package.json")
    "$ledger_py" -B "${ledger_args[@]}" >"$run_root/fidelity-ledger-c${cycle}.json" 2>"$run_root/fidelity-ledger-c${cycle}.log" || true

    if [[ "$allow_auto_recapture" == "1" && -f "$ledger_out/web_recapture_requests.json" && -f "$script_dir/web_prescan.py" ]]; then
      recap_needed=$("$ledger_py" - "$ledger_out/web_recapture_requests.json" <<'PY'
import json, sys
try:
    d = json.loads(open(sys.argv[1], encoding="utf-8").read())
    print(len(d.get("requests") or []) + len(d.get("action_paths") or []))
except Exception:
    print(0)
PY
      )
      if [[ "${recap_needed:-0}" -gt 0 ]]; then
        log "Auto-Recapture Gate: capturing $recap_needed missing Web URL/action_path target(s) via headless browser before repair Builder"
        WEBANYTHING_FORCE_HEADLESS=1 "$ledger_py" -B "$script_dir/web_prescan.py" recapture \
          --site-id "$site_id" \
          --url "$source_url" \
          --evidence-dir "$workspace/evidence" \
          --storage-state "$storage_state" \
          --requests "$ledger_out/web_recapture_requests.json" \
          >"$run_root/auto-recapture-c${cycle}.json" 2>"$run_root/auto-recapture-c${cycle}.log" || log "warning: auto-recapture exited non-zero; continuing to Builder"
        if [[ -f "$script_dir/verifier_shards.py" ]]; then
          "$ledger_py" -B "$script_dir/verifier_shards.py" record-recapture \
            --requests "$ledger_out/web_recapture_requests.json" \
            --attempts "$ledger_out/recapture-attempts.json" >/dev/null 2>&1 || true
        fi
        "$ledger_py" -B "${ledger_args[@]}" >"$run_root/fidelity-ledger-c${cycle}-post.json" 2>>"$run_root/fidelity-ledger-c${cycle}.log" || true
      fi
    fi
    if [[ -f "$ledger_out/affected_shards.json" && -f "$script_dir/wave_planner.py" ]]; then
      "$ledger_py" -B "$script_dir/wave_planner.py" plan-repair \
        --affected-shards "$ledger_out/affected_shards.json" \
        --site-id "$site_id" \
        --out "$ledger_out/repair-wave-plan.json" \
        >"$run_root/repair-wave-plan-c${cycle}.json" 2>&1 || true
    fi
  fi
  force_builder=1
  builder_result=""
  write_status repair_required "$verifier_name:$state" "$cycle"
done

read -r resume_state resume_detail < <(python3 - "$status_file" <<'PY'
from pathlib import Path
import json, sys
status=json.loads(Path(sys.argv[1]).read_text())
print(status.get("state", ""), status.get("detail", ""))
PY
)
write_status blocked_retry_limit "exhausted $max_cycles automatic cycles" "$max_cycles" "$resume_state" "$resume_detail"
log "automatic retry limit reached"
exit 3
