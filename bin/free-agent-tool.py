#!/usr/bin/env python3
"""
free-agent-tool.py — run a subagent task on a FREE model instead of a paid Sonnet subagent.

Usage:
  free-agent-tool.py < task.json     # {"prompt", "description"?, "files"?: [paths],
                                     #  "role"?: operator|reasoner|validator|utility,
                                     #  "avoid_family"?: e.g. "google" for a cross-family review
                                     #  "lanes"?: ["entry-id", ...]  pin the curated entries: the
                                     #      unvetted local pool is excluded unless
                                     #      FA_DISPATCH_ALLOW_UNVETTED=1 (else FAILED pool-boundary)
  free-agent-tool.py --list          # show the dispatch order and what is available now; sends nothing
  free-agent-tool.py --help
  free-agent-tool.py --out FILE < task.json
                                     # same dispatch, and the result JSON is ALSO written
                                     # atomically to FILE: the FULL envelope (content,
                                     # model_used, display, route, family, role, attempts, …;
                                     # on total failure the error object) — never bare content
  free-agent-tool.py --background RUN_DIR < task.json
                                     # same ladder, resumable: writes RUN_DIR/plan.json +
                                     # events.jsonl (one JSON per attempt) + result.json and
                                     # prints ONE outcome line; exit 0 success · 5 every route
                                     # failed · 6 DECISION_NEEDED (wall cap hit with attempts
                                     # untried — the outcome line carries the resume command)
  free-agent-tool.py --resume RUN_DIR [--extend DUR]
                                     # continue a --background run from its first untried
                                     # attempt, in the same deterministic order

The model comes from the maintainer's PREFERENCE ORDER (config/dispatch-preferences.json): the
first available entry runs, and a failed dispatch falls over to the next. An entry may list
"alternates" — the same model on another keyed provider — tried before the next entry when the
primary 429s or times out (untested alternates are skipped unless FA_DISPATCH_INCLUDE_UNTESTED=1).
Remote entries need
~/.api_keys/<provider>; local entries need their weights on disk. Every attempt is ANNOUNCED on
stderr (model + route), and the JSON result names the model, its route and every attempt.

Council routing: each entry lists the roles it is strong at and its model family. A "role" (or a
subagent_type such as code-reviewer -> validator) is a SUGGESTION, not a hard requirement
(2026-11-09): entries listing that role run first, then every other available entry as
fallback. "avoid_family" skips the family that did the work: an adversarial review from a
different family often finds what a stronger same-family model misses. Both are preferences: when
nothing on this machine satisfies them, the dispatch runs on what is available, prints a
recommendation to add another model, and the result says so ("family_avoided"/"role_matched": false).

Thinking (waypoint fa-thinking-toggle): a dispatch has NO manual thinking toggle. An entry's
optional "thinking": "on"|"off"|"auto" field (absent = auto) resolves by ROLE first —
reasoner/validator dispatches think, operator/utility do not — then by MODEL CONSTRAINT last,
and the result JSON reports it ("thinking", "thinking_overridden", "thinking_note").

This is a STATELESS dispatch: one request, text in, text out. The model cannot read files or run
commands, so pass what it needs in the prompt or as "files" (their contents are attached). Work
that must drive tools belongs in a free SESSION (remote-session.sh / csl), not here.
An unreadable "files" path aborts with exit 2 before any attempt. Each file is capped at
100,000 characters; the result JSON's "attachments" lists {file, truncated, bytes_sent,
file_bytes} per file, a cut file's FILE header says TRUNCATED, and stderr names it — attach
line ranges or a diff instead of a file over the cap.

--out FILE persists the result: the file holds the full envelope (content, model_used, route,
attempts, …), not bare `content` — always persist results with `--out` so the model and attempt
history are never lost. The write is atomic (tmp file + rename in the same directory, fsynced);
a FILE in a missing directory exits 2 BEFORE anything is dispatched; a failed write exits 1 and
names FILE on stderr. --out cannot be combined with --list/--help, and a FILE value that
starts with "-" is refused (exit 2) rather than taken as a flag.

Status lines (stderr; stdout stays envelope-only):
  FA_STATUS: LANE_FAILED <id> <error-class>   per failed attempt (class: http-429 | transient | payment | quota |
                                               host-capacity | timeout | conn | stall | error)
  FA_STATUS: DONE <served-id> <pool>          exactly once when a lane answered
  FA_STATUS: FAILED <reason>                  final when no lane answered (all-lanes-failed | wall-clock-cap | pool-boundary)
  Watch the TERMINAL states with: watch-until --file-regex LOG 'FA_STATUS: (FAILED|DONE)' — the verdict
  is DETECTED-FAILED / DETECTED-DONE. Add LANE_FAILED to the pattern for per-lane events
  (DETECTED-LANE_FAILED); a lane failure is a normal ladder step, not the final verdict.

Environment:
  FA_DISPATCH_PREFS            preference file (default config/dispatch-preferences.local.json if
                               present, else config/dispatch-preferences.json)
  FA_DISPATCH_INCLUDE_UNTESTED 1 = also try entries/alternates marked smoke_tested=false
  FA_DISPATCH_WALL_S           wall-clock cap for the whole ladder, seconds (default 3600)
  FA_DISPATCH_ATTEMPT_TIMEOUT_S  per-attempt budget, seconds (default 900; an entry's own
                               "timeout" still wins when shorter)
  FA_DISPATCH_STALL_S          socket-silence budget per attempt, seconds (default 300);
                               any of the three set-but-invalid aborts naming the variable (exit 2)
  FA_DISPATCH_TIMEOUT_TIER     snappy | balanced (default) | patient — the response-time tier
                               (csl -> Cloud Session Configuration, key t); a rate-limited lane
                               (nvidia) auto-gets the patient timeout while LA_NVIDIA_THROTTLE_STATE
                               shows an active 429 cooldown; other providers keep the tier's values
  FA_DISPATCH_ROUTING=role     legacy: pick by role through council-router.sh instead
  A cap set below the active tier is ALLOWED but flagged: one stderr line per cap at start, the
  envelope gains "cap_note", and every timeout verdict names the cap
  ("cut at caller cap Ns; tier T allows Ms") — a timeout then reads as the cap cutting it, not
  the lane failing.
  FA_DISPATCH_ALLOW_UNVETTED=1   with "lanes": allow the unvetted local pool as fallback
                                 (default off for pinned dispatches). The envelope always records
                                 requested / served_by / pool / substituted.

  --list also shows each entry's last VERIFIED real dispatch: "verified <date> ≤ <KB>" /
  "unverified since <date>" (> 7 days stale) / "failed since <date>". Records live in
  $LA_USER_STATE_DIR/dispatch-verification.json — machine-local, never in the repo — and are
  written on every real attempt, success or failure.
  LA_API_KEYS_DIR              credential directory (default ~/.api_keys)
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# Add the repo root to path for config-lib
REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "config"))
sys.path.insert(0, str(REPO_ROOT / "bin"))
import fa_fallback_mark  # noqa: E402  (the session-scoped "free exhausted" mark)
import paid_lane_policy  # noqa: E402  (Plan A Task 6: paid lanes only when named or opted in)

# Role mapping from subagent_type to our internal roles
ROLE_MAP = {
    "general-purpose": "operator",
    "operator": "operator",
    "reasoner": "reasoner",
    "validator": "validator",
    "utility": "utility",
    "code-reviewer": "validator",
    "architect": "reasoner",
    "planner": "reasoner",
    "researcher": "reasoner",
    "analyst": "reasoner",
    "coder": "operator",
    "tester": "operator",
    "debugger": "reasoner",
}


def get_council_router_path():
    """Get the path to council-router.sh"""
    return REPO_ROOT / "bin" / "council-router.sh"


def resolve_role(subagent_type: str) -> str:
    """Map subagent_type to our internal role."""
    return ROLE_MAP.get(subagent_type, "operator")


# THINKING POLICY (waypoint fa-thinking-toggle). NO manual toggle for a stateless dispatch —
# fire-and-forget work pays in wall-clock, not money. Instead: an optional "thinking":
# "on"|"off"|"auto" field per dispatch-preferences entry (absent = "auto"), resolved by ROLE
# first, then constrained by the MODEL last. The council's cross-family validator is a
# validator, so the council rule (think ON where the model supports it) rides the role
# default. The resolution reaches the caller as "thinking" / "thinking_overridden" /
# "thinking_note" in the result JSON.
ROLE_THINKING_DEFAULT = {"reasoner": "on", "validator": "on", "operator": "off", "utility": "off"}
_UNRESOLVED = object()   # sentinel: dispatch_entry called without a resolution (legacy path)


def resolve_thinking(entry, role):
    """-> (resolved "on"|"off", reasoning_effort to send or None, overridden, note).

    Order of precedence: the entry's own thinking field, then the role default, then the
    model-constraint table LAST (the same measured facts remote-session.sh resolves — GLM on
    NIM always runs its thinking template, so OFF travels as reasoning_effort low; Nemotron
    gates reasoning with enable_thinking, which a stateless dispatch cannot send, so OFF is
    reported overridden rather than claimed)."""
    choice = entry.get("thinking", "auto")
    if choice not in ("on", "off", "auto"):
        choice = "auto"
    resolved = choice if choice in ("on", "off") else ROLE_THINKING_DEFAULT.get(role or "", "off")
    prov = entry.get("provider", "")
    model = (entry.get("model") or "").lower()
    explicit = entry.get("reasoning_effort")
    if prov == "nvidia" and "glm" in model:
        if resolved == "off":
            if explicit:
                # The maintainer's per-model dial is the more specific fact: it stands, and
                # the result says the OFF choice could not be honored.
                return resolved, explicit, True, (
                    f"GLM on NIM always thinks; the entry's reasoning_effort={explicit} "
                    "stands — the OFF choice cannot disable the thinking template")
            return resolved, "low", False, (
                "GLM on NIM always thinks; reasoning_effort low is the OFF choice "
                "(≈0 reasoning tokens, measured 2026-10-13)")
        return resolved, explicit or "high", False, None
    if prov == "nvidia" and "nemotron" in model:
        # Nemotron does NOT take reasoning_effort at all (it gates reasoning with
        # enable_thinking inside chat_template_kwargs): nothing to send in either direction.
        if resolved == "off":
            return resolved, None, True, (
                "Nemotron gates reasoning with enable_thinking, which a stateless dispatch "
                "cannot send — the OFF choice is not honored; the model still reasons")
        return resolved, None, False, None
    if resolved == "on":
        return resolved, explicit or "high", False, None
    return resolved, None, False, None      # off elsewhere: do not ask for reasoning


def select_model(role: str) -> str:
    """Use council-router.sh to select the best model for a role."""
    router = get_council_router_path()
    result = subprocess.run(
        [str(router), "--role", role],
        capture_output=True,
        text=True,
        timeout=30
    )
    if result.returncode != 0:
        raise RuntimeError(f"council-router.sh failed: {result.stderr}")
    alias = result.stdout.strip()
    if not alias:
        raise RuntimeError(f"No model available for role: {role}")
    return alias


def get_model_endpoint(alias: str) -> tuple[str, str, str, str]:
    """Get the endpoint URL and model name for an alias by sourcing config-lib.sh."""
    # Source config-lib.sh and get the serve backend and spoof_id for this alias
    config_lib = REPO_ROOT / "config" / "config-lib.sh"
    script = f"""
source "{config_lib}"
la_load_config >/dev/null 2>&1
echo "SERVE=${{LA_SERVE[{alias}]:-}}"
echo "SPOOF=${{LA_SPOOF[{alias}]:-}}"
echo "SUBDIR=${{LA_SUBDIR[{alias}]:-}}"
echo "REPO=${{LA_REPO[{alias}]:-}}"
"""
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30
    )
    if result.returncode != 0:
        raise RuntimeError(f"Failed to get model info: {result.stderr}")

    info = {}
    for line in result.stdout.strip().split("\n"):
        if "=" in line:
            key, val = line.split("=", 1)
            info[key] = val

    serve = info.get("SERVE", "")
    spoof = info.get("SPOOF", "")
    subdir = info.get("SUBDIR", "")
    repo = info.get("REPO", "")

    return serve, spoof, subdir, repo


# 0.54.0 Task 0: the hotswap failure message must carry the REASON, never the empty
# `Hotswap failed: ` seen on 0.53.1. Env overrides exist so tests can stub the hotswap; a SET
# but invalid override aborts naming it (never a silent fallthrough to the default).
DEFAULT_HOTSWAP_TIMEOUT_S = 120.0


def _hotswap_script() -> Path:
    """The hotswap script to run: FA_HOTSWAP_SCRIPT when set (must exist), else the repo's."""
    env = os.environ.get("FA_HOTSWAP_SCRIPT")
    if env:
        p = Path(env)
        if not p.is_file():
            raise RuntimeError(f"FA_HOTSWAP_SCRIPT is set but not a file: {env}")
        return p
    return REPO_ROOT / "bin" / "local-llm-hotswap.sh"


def _hotswap_timeout_s() -> float:
    raw = os.environ.get("FA_HOTSWAP_TIMEOUT_S")
    if not raw:
        return DEFAULT_HOTSWAP_TIMEOUT_S
    try:
        v = float(raw)
    except ValueError:
        raise RuntimeError(f"FA_HOTSWAP_TIMEOUT_S is set but not a number: {raw!r}") from None
    if v <= 0:
        raise RuntimeError(f"FA_HOTSWAP_TIMEOUT_S must be > 0, got {raw!r}")
    return v


def _hotswap_meta_dir() -> Path:
    """Where local-llm-hotswap.sh writes server_<port>.meta (pid=...); FA_HOTSWAP_META_DIR
    overrides for tests and must be an existing directory when set."""
    env = os.environ.get("FA_HOTSWAP_META_DIR")
    if env:
        p = Path(env)
        if not p.is_dir():
            raise RuntimeError(f"FA_HOTSWAP_META_DIR is set but not a directory: {env}")
        return p
    return Path.home() / ".claude" / "logs" / "local-agents-configs"


def _tail(text, limit: int = 400) -> str:
    if not text:
        return ""
    if isinstance(text, bytes):                 # TimeoutExpired output can be bytes
        text = text.decode("utf-8", "replace")
    text = text.strip()
    return text if len(text) <= limit else "…" + text[-limit:]


def _orphan_pids(meta_dir: Path, started: float) -> list:
    """Servers this attempt started that are STILL RUNNING: server_*.meta files touched since
    `started` whose pid answers os.kill(pid, 0). Reported, never killed by the dispatcher."""
    orphans = []
    try:
        metas = list(meta_dir.glob("server_*.meta"))
    except OSError:
        return orphans
    for m in metas:
        try:
            if m.stat().st_mtime < started - 1:
                continue
            pid = None
            port = m.stem.split("_", 1)[1] if "_" in m.stem else "?"
            for line in m.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("pid="):
                    pid = int(line.split("=", 1)[1].strip())
                    break
            if pid is None:
                continue
            os.kill(pid, 0)                      # raises when the pid is dead
            orphans.append((pid, port, str(m)))
        except (OSError, ValueError):
            continue
    return orphans


def _hotswap_failure_message(result: subprocess.CompletedProcess) -> str:
    """exit status + the hotswap's own last words (stderr first, then stdout)."""
    out = _tail(result.stderr) or _tail(result.stdout)
    return f"Hotswap failed (exit {result.returncode}): {out or '<no output>'}"


def _hotswap_timeout_message(exc: subprocess.TimeoutExpired, started: float,
                             timeout_s: float, meta_dir: Path) -> str:
    partial = _tail(getattr(exc, "stderr", None) or getattr(exc, "output", None)
                    or getattr(exc, "stdout", None))
    orphans = _orphan_pids(meta_dir, started)
    msg = (f"Hotswap timed out after {timeout_s:g}s"
           f"{': ' + partial if partial else ' (no output captured)'}")
    if orphans:
        listing = "; ".join(f"pid {pid} (port {port}, {path})" for pid, port, path in orphans)
        msg += (f" — server(s) started by this attempt still running: {listing}. "
                "Left running; kill them manually if unwanted.")
    return msg


SERVER_LIFETIMES = ("once", "run")


def _stop_started_since(started: float) -> None:
    """Stop servers THIS attempt started (meta written since `started`) that nobody holds —
    a hotswap that failed or timed out mid-load registered no holder (R3, 2026-12-06).
    Detached settle-and-stop (M5 QC finding 1): a concurrent hotswap registers its holder a
    moment after we decide, so the stop must wait out the settle window and re-check, off this
    attempt's failure path."""
    import server_holders as sh
    for _pid, port, _path in _orphan_pids(_hotswap_meta_dir(), started):
        if port.isdigit():
            sh.stop_detached(int(port))


def _release_once_holders(out) -> None:
    """Release any holders hotswap registered before failing (dogfood 0.74.0: hotswap can print
    HOLDER_ID and still exit 1 during the preflight warmup — that path leaked the holder until
    the next reclaim). Each released holder with no live peers gets a detached settle-and-stop."""
    import re
    import server_holders as sh
    for hid in re.findall(r"^HOLDER_ID=(\S+)", out or "", re.MULTILINE):
        sh.release_id(hid, stop=True)


def _shared_local_server(alias: str):
    """bin/local-fallback-config.py's shared_server_for (the one reader of config/local-fallback.json)."""
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("local_fallback_config",
                                                      REPO_ROOT / "bin" / "local-fallback-config.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.shared_server_for(alias)
    except Exception:  # a missing or broken reader must never block a dispatch: hotswap as before
        return None


def execute_local_dispatch(alias: str, prompt: str, spoof_id: str, max_tokens: int = 8192,
                           server: str = "once") -> str:
    """Execute a dispatch against a local model via hotswap + curl.

    server="once" (default): this dispatch holds the server only for this call — the holder is
    released on success, failure and timeout alike, and the server stops if nobody else holds it.
    server="run": the holder lives with the calling Claude session (SessionEnd releases it)."""
    shared = _shared_local_server(alias)
    if shared is not None:  # the user's live server already serves these weights: no second copy
        port, model_id = shared
        print(f"free-agents: reusing the live local server on :{port} ({model_id}) — no new copy",
              file=sys.stderr)
        return _local_chat(port, {"model": model_id, "messages": [{"role": "user", "content": prompt}],
                                  "max_tokens": max_tokens, "temperature": 0.7})
    import server_holders as sh
    owner = os.getpid() if server == "once" else (sh.claude_ancestor_pid() or os.getppid())
    henv = {**os.environ, "FA_HOLDER_KIND": server, "FA_HOLDER_OWNER_PID": str(owner)}
    if server == "run" and os.environ.get("CLAUDE_CODE_SESSION_ID"):
        henv["FA_HOLDER_SESSION"] = os.environ["CLAUDE_CODE_SESSION_ID"]
    hotswap = _hotswap_script()
    timeout_s = _hotswap_timeout_s()
    started = time.time()
    try:
        result = subprocess.run(
            [str(hotswap), alias],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=henv,
        )
    except subprocess.TimeoutExpired as exc:
        if server == "once":
            partial = exc.output.decode() if isinstance(exc.output, bytes) else (exc.output or "")
            _release_once_holders(partial)
            _stop_started_since(started)
        raise RuntimeError(_hotswap_timeout_message(exc, started, timeout_s,
                                                    _hotswap_meta_dir())) from exc
    import re
    port_match = re.search(r'SUCCESS_PORT=(\d+)', result.stdout or "")
    if result.returncode != 0:
        if port_match:
            # 2026-12-08 shape E: the script printed SUCCESS_PORT (the server IS live) but
            # still exited 1 afterwards — trust the port, warn loudly, do NOT release holders
            print(f"free-agents: hotswap exited {result.returncode} AFTER printing "
                  f"SUCCESS_PORT={port_match.group(1)} — proceeding with a warning; the "
                  "trailing exit code is the bug", file=sys.stderr)
        else:
            if server == "once":
                _release_once_holders(result.stdout)
                _stop_started_since(started)
            raise RuntimeError(_hotswap_failure_message(result))

    # Extract port from output (port_match computed above, before the exit-code branch)
    if not port_match:
        raise RuntimeError(f"Could not find port in hotswap output: {result.stdout}")
    port = port_match.group(1)
    holder = re.search(r'^HOLDER_ID=(\S+)', result.stdout, re.MULTILINE)

    # Now dispatch via curl - use first spoof_id if comma-separated
    model_name = (spoof_id.split(",")[0] if spoof_id else alias).strip()
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.7,
    }
    try:
        return _local_chat(port, payload)
    finally:
        if server == "once":
            left = sh.release(port, holder.group(1)) if holder else len(sh.live(port))
            if not left:
                sh.stop_detached(int(port))     # settle-and-stop off the answer path


def release_run_server(port: int, session_id) -> int:
    """`--release PORT`: drop this session's `run` holders on PORT (all `run` holders there when
    no session id is known), then stop the server if nobody holds it any more."""
    import server_holders as sh
    for f, rec in sh._records(port):
        if rec.get("kind") == "run" and (session_id is None or rec.get("session_id") == session_id):
            f.unlink(missing_ok=True)
    stopped = sh.stop_if_unheld(port)
    print(f"free-agents: released :{port}" + (" — server stopped" if stopped else
          " — still held or attached, left running"))
    return 0


def _local_chat(port, payload) -> str:
    """POST one chat completion to the local server on `port`; return the answer text.

    A server still LOADING the model answers {"detail": "model loading"} — wait bounded
    (FA_LOCAL_LOADING_WAIT_S, default 600 s; poll FA_LOCAL_LOADING_POLL_S, default 5 s)
    instead of failing the attempt (2026-12-08 dispatch guards, shape D)."""
    def _env_float(name, default):
        raw = os.environ.get(name)
        if raw is None or raw == "":
            return default
        try:
            v = float(raw)
        except ValueError:
            raise ValueError(f"{name}={raw!r} is not a number of seconds") from None
        if not v > 0:
            raise ValueError(f"{name}={raw!r} must be a positive number of seconds")
        return v

    wait_s = _env_float("FA_LOCAL_LOADING_WAIT_S", 600.0)
    poll_s = _env_float("FA_LOCAL_LOADING_POLL_S", 5.0)
    deadline = time.monotonic() + wait_s
    while True:
        curl_result = subprocess.run(
            [
                "curl", "-s", "--noproxy", "*",  # a local prompt never rides a proxy (QC 2026-12-28)
                f"http://localhost:{port}/v1/chat/completions",
                "-H", "Content-Type: application/json",
                "-d", json.dumps(payload)
            ],
            capture_output=True,
            text=True,
            timeout=1800
        )
        if curl_result.returncode != 0:
            raise RuntimeError(f"Curl dispatch failed: {curl_result.stderr}")
        try:
            response = json.loads(curl_result.stdout)
            return response["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError) as err:
            detail = ""
            try:
                detail = str(json.loads(curl_result.stdout).get("detail", ""))
            except (json.JSONDecodeError, AttributeError):
                pass
            if "loading" in detail.lower():
                if time.monotonic() < deadline:
                    time.sleep(poll_s)
                    continue
                raise RuntimeError(f"model still loading on port {port} after {wait_s:g}s "
                                   f"(FA_LOCAL_LOADING_WAIT_S): {curl_result.stdout[:200]}") from err
            raise RuntimeError(f"Failed to parse response: {curl_result.stdout[:500]}") from err


def execute_api_dispatch(_alias: str, prompt: str, subdir: str, repo: str) -> str:
    """Execute a dispatch against a free API provider."""
    # Determine provider from subdir
    provider = subdir

    # Map provider to remote-agent-dispatch.py arguments
    provider_args = {
        "nvidia": ["--provider", "nvidia"],
        "gemini": ["--provider", "gemini"],
        "groq": ["--provider", "groq"],
        "openrouter": ["--provider", "openrouter"],
        "cerebras": ["--provider", "cerebras"],
        "cloudflare": ["--provider", "cloudflare"],
        "github": ["--provider", "github"],
        "kimi": ["--provider", "openrouter"],  # Kimi via OpenRouter
        "deepseek": ["--provider", "openrouter"],  # DeepSeek via OpenRouter
    }

    # The subdir names the model ("nvidia-nemotron-550b"); the provider is its prefix. Matching
    # only the full subdir sent every model-specific subdir to the OpenRouter fallback.
    args = provider_args.get(provider) or provider_args.get(provider.split("-", 1)[0],
                                                            ["--provider", "openrouter"])

    # Use remote-agent-dispatch.py
    dispatch = REPO_ROOT / "bin" / "remote-agent-dispatch.py"
    cmd = [
        sys.executable, str(dispatch),
        *args,
        "--model", repo,
        "--prompt", prompt,
        "--max-tokens", "8192",
        "--outdir", "/tmp/fa-free-agent"
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

    if result.returncode != 0:
        # Check if output file was created despite non-zero exit
        outdir = Path("/tmp/fa-free-agent")
        output_file = outdir / "output.txt"
        if output_file.exists():
            return output_file.read_text()
        raise RuntimeError(f"API dispatch failed: {result.stderr}")

    # Read output from file
    outdir = Path("/tmp/fa-free-agent")
    output_file = outdir / "output.txt"
    if output_file.exists():
        return output_file.read_text()

    return result.stdout


def execute_litellm_dispatch(_alias: str, prompt: str, repo: str) -> str:
    """Execute a dispatch via LiteLLM proxy."""
    # Get LiteLLM config from environment
    litellm_config = os.environ.get("LA_LITELLM_CONFIG")
    if not litellm_config or not os.path.exists(litellm_config):
        raise RuntimeError("LA_LITELLM_CONFIG not set or file not found")

    # Use the proxy URL (default localhost:4141)
    proxy_url = "http://localhost:4141"

    payload = {
        "model": repo,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 8192,
        "temperature": 0.7,
    }

    curl_result = subprocess.run(
        [
            "curl", "-s",
            f"{proxy_url}/v1/chat/completions",
            "-H", "Content-Type: application/json",
            "-d", json.dumps(payload)
        ],
        capture_output=True,
        text=True,
        timeout=300
    )

    if curl_result.returncode != 0:
        raise RuntimeError(f"LiteLLM dispatch failed: {curl_result.stderr}")

    try:
        response = json.loads(curl_result.stdout)
        return response["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError) as err:
        raise RuntimeError(f"Failed to parse LiteLLM response: {curl_result.stdout[:500]}") from err


PREFS_SHIPPED = REPO_ROOT / "config" / "dispatch-preferences.json"
PREFS_LOCAL = REPO_ROOT / "config" / "dispatch-preferences.local.json"
MAX_FILE_CHARS = 100_000


class DispatchFailed(RuntimeError):
    """One preference entry failed in a way the next entry may not (quota, 5xx, timeout, empty)."""


def load_preferences(env) -> dict:
    """The preference order: FA_DISPATCH_PREFS, else the local overlay, else the shipped file.
    A SET override that is missing or unreadable, and an unreadable overlay, abort loudly
    (2026-12-06): silently dispatching on the shipped order hides the user's own setting."""
    override = env.get("FA_DISPATCH_PREFS")
    if override and not Path(override).is_file():
        raise SystemExit(f"free-agents: FA_DISPATCH_PREFS={override!r} does not exist")
    for name, p in (("FA_DISPATCH_PREFS", override), ("local overlay", PREFS_LOCAL)):
        if p and Path(p).is_file():
            try:
                return json.loads(Path(p).read_text())
            except (OSError, ValueError) as exc:
                raise SystemExit(f"free-agents: {name} {str(p)!r} is unreadable: {exc}")
    return json.loads(PREFS_SHIPPED.read_text())


def local_on_disk(alias: str) -> bool:
    """Weights for a local alias are on disk (config-lib's la_on_disk)."""
    script = (f'source "{REPO_ROOT / "config" / "config-lib.sh"}"; la_load_config >/dev/null 2>&1; '
              f'la_on_disk "{alias}"')
    try:
        return subprocess.run(["bash", "-c", script], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _has_key(provider: str, env) -> bool:
    p = Path(env.get("LA_API_KEYS_DIR") or Path.home() / ".api_keys") / provider
    return p.is_file() and p.stat().st_size > 0


_DUMP_REGISTRY = r"""
for a in "${LA_ALIASES[@]:-}"; do printf '%s\n' "$a"
  r="${LA_ROLES[$a]:-}"; o="$IFS"; IFS=","
  for t in $r; do [ -n "$t" ] && printf '%s\t%s\n' "$a" "$t"; done; IFS="$o"
done
for b in "${LA_ROLE_BINDINGS[@]:-}"; do
  role="${b%%|*}"; rest="${b#*|}"; al="${rest%%|*}"
  [ -n "$al" ] && printf '%s\t%s\n' "$al" "$role"
done
"""


def local_registry_roles(env) -> dict:
    """alias -> set(roles) from the LIVE csl registry — the config `la_load_config` resolves
    (explicit LA_CONFIG_DIR > the tree's own config.local.sh > the state dir's > the shipped
    example), the SAME route local_on_disk reads availability from, so roles and availability
    can never come from different registries. The 0.56.14 text-parse read
    REPO_ROOT/config/config.local.sh, which an INSTALLED plugin does not have (the cache ships
    only config.example.sh) — inert there, and bab2113 reverted its default-on for exactly
    that; fixed 2026-11-29 (train-2 E3). One bash subprocess dumps the resolved registry
    (sourcing the config is machine-owned state — the same trust local_on_disk already
    applies). A registry that cannot be read yields {}: the fallback list is empty, and the
    bash-4 case (the one cause with no other visible surface) says so on stderr."""
    script = (f'source "{REPO_ROOT / "config" / "config-lib.sh"}"; '
              f'la_load_config >/dev/null || exit 1' + _DUMP_REGISTRY)
    try:
        proc = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        if "bash 4" in (proc.stderr or ""):
            print("free-agents: local fallback registry skipped — bash 4+ required for the "
                  "config registry (associative arrays); the launchers relaunch under a "
                  "modern bash, this python child's PATH bash is not one", file=sys.stderr)
        return {}
    roles: dict = {}
    for line in proc.stdout.splitlines():
        if not line:
            continue
        if "\t" in line:
            alias, role = line.split("\t", 1)
            roles.setdefault(alias, set()).add(role)
        else:
            roles.setdefault(line, set())          # registered, untagged: serves every role
    return roles


def local_fallback_entries(env, role=None) -> list:
    """kind:local dispatch entries generated from the csl registry, appended AFTER the
    curated preference order (0.56.14, user): fallback once the known dispatch list is
    exhausted; usable from remote sessions too. Only on-disk aliases become entries
    (availability() double-checks)."""
    out = []
    for alias, roles in local_registry_roles(env).items():
        if not local_on_disk(alias):
            continue
        out.append({"id": f"local-{alias}", "kind": "local", "alias": alias,
                    "display": f"{alias} (local)", "family": "local",
                    "roles": sorted(roles), "smoke_tested": True,
                    "note": "csl-registered local model (auto-generated fallback)"})
    return out


def _dispatch_local_only(env) -> bool:
    """The csl local-only toggles (l: local sessions, c: cloud sessions; both opt-in, user
    2026-12-06) — decided in ONE place, bin/local_only_policy.py."""
    import local_only_policy
    return local_only_policy.dispatch_local_only(env)


def availability(entry, env, local_ok=None) -> str:
    """'' when the entry can run now, else the reason it is skipped."""
    if not entry.get("smoke_tested", True) and env.get("FA_DISPATCH_INCLUDE_UNTESTED") != "1":
        return "not smoke-tested yet"
    if entry.get("kind") == "remote":
        return "" if _has_key(entry["provider"], env) else f"no key (~/.api_keys/{entry['provider']})"
    if entry.get("kind") == "local":
        return "" if (local_ok or local_on_disk)(entry["alias"]) else "weights not on disk"
    if entry.get("kind") == "cli":
        import agy_client
        st = agy_client.usage_cached(env)
        if st.state == "ready" and (st.remaining_pct or 0) >= 10:
            return ""
        if st.state == "ready":
            return f"agy weekly quota below 10% ({st.remaining_pct}% left)"
        return {"not_installed": "agy not installed (brew install --cask antigravity-cli)",
                "not_signed_in": "agy not signed in (csl → API Keys → Antigravity)",
                "not_eligible": "agy account not eligible (verify it in the browser)",
                "unreachable": "agy unreachable"}.get(st.state, f"agy unavailable ({st.state})")
    if entry.get("kind") == "browser":
        import meta_ai_policy as _p
        import meta_ai_lane as _lane
        if not _p.enabled(env):
            return "meta.ai guest lane is off (csl → API Keys)"
        if _p.venv_python(env) is None:
            return "meta.ai browser venv missing (meta_ai_policy.py install)"
        if not Path("/Applications/Google Chrome.app").is_dir():
            return "Google Chrome not installed"
        reason = _lane.rate_gate(_lane._default_state_dir(env), time.time())
        if reason:
            return reason
        return ""
    return f"unknown kind {entry.get('kind')!r}"


class UnknownRole(ValueError):
    """A caller asked for a role name the roster does not use (a typo)."""


def request_role(input_data):
    """The role a request asks for: an explicit "role", else one implied by subagent_type.
    None (no filter) for general-purpose work, so the plain preference order applies.
    An unknown explicit role raises UnknownRole: it would match no entry, so the chain would
    silently reorder instead of failing (measured 2026-11-26: role=reviewer)."""
    if input_data.get("role"):
        role = input_data["role"]
        if role not in ROLE_THINKING_DEFAULT:
            raise UnknownRole(f"role {role!r} is not a dispatch role (valid: "
                              f"{', '.join(sorted(ROLE_THINKING_DEFAULT))}) — an unknown name "
                              "matches no entry, so the dispatch chain would silently reorder")
        return role
    st = input_data.get("subagent_type", "general-purpose")
    return None if st == "general-purpose" else ROLE_MAP.get(st)


def candidates(prefs, env, local_ok=None, role=None, avoid_family=None, local_fallback=False,
               lanes=None) -> list:
    """Available entries in preference order — the curated order is the authority
    (2026-12-08 dispatch guards): role tags no longer reorder it; a requested role only keys
    the curated task_exceptions below (and thinking defaults). avoid_family skips one model
    family. lanes (a pinned caller's entry ids) restrict the curated pool. Every returned
    entry is tagged pool=curated|unvetted; unvetted locals are appended only when
    local_fallback is true (a pinned caller passes it only with FA_DISPATCH_ALLOW_UNVETTED=1)."""
    excluded = {x.get("id") for x in prefs.get("exclusions") or []}
    order = []
    for e in prefs.get("order", []):
        if e.get("id") in excluded:
            continue                      # curated exclusion (prefs.exclusions, carries reason)
        if avoid_family and e.get("family") == avoid_family:
            continue
        if availability(e, env, local_ok):      # non-empty reason = not available now
            continue
        if lanes and e.get("id") not in lanes:
            continue
        order.append({**e, "pool": "curated"})
    if role and not lanes:
        # obs 0162: an unpinned default lane list is the roster owner's order ∩ the requested
        # role ∩ live availability (availability() above) — never a name pinned from history.
        # Entries without a roles list stay eligible; a role nothing lists keeps the order.
        role_fit = [e for e in order if not e.get("roles") or role in e["roles"]]
        if role_fit:
            order = role_fit
    # 0.56.14 (user): the auto-generated LOCAL list rides at the END of the order — a
    # fallback for after the curated dispatch preferences are exhausted (remote sessions too).
    # Unit tests calling candidates() without local_fallback see only the curated order, so
    # real machine aliases never leak into them.
    if local_fallback:
        seen = {e.get("id") for e in order}
        for e in local_fallback_entries(env, role):
            if e["id"] in seen:
                continue
            seen.add(e["id"])
            order.append({**e, "pool": "unvetted"})
    # csl local-only toggles: remote entries are dropped here, so every caller of
    # candidates() (run, the intercept's dispatch) sees the same filter
    if _dispatch_local_only(env):
        order = [e for e in order if e.get("kind") == "local"]
    # curated task exception: a request role may reorder ONLY the ids the maintainer listed in
    # prefs.task_exceptions[role].order (each entry carries its evidence) — never role tags
    exc = (prefs.get("task_exceptions") or {}).get(role or "") or {}
    want = exc.get("order") or []
    if want:
        # refill IN PLACE: the listed ids swap within the slots they already occupy, so a
        # curated exception never hoists a lane ahead of a higher-ranked one (Gemini stays
        # first for stateless dispatches; QC only swaps GLM above Mistral)
        slots = [i for i, e in enumerate(order) if e.get("id") in want]
        refill = sorted((order[i] for i in slots), key=lambda e: want.index(e["id"]))
        for i, e in zip(slots, refill):
            order[i] = e
    # 2026-12-09 R1 (user decision, verified in source transcript e77fb81b 2026-12-09T01:29:00Z):
    # the old 0.62.0 C7 weighted spread randomly promoted lower entries. Now ONLY a provider
    # that is ACTUALLY throttled is demoted — active 429 cooldown (load_detected) or headroom
    # at/below 0.05 — moved behind the unthrottled entries (locals never move). Re-evaluated
    # from live throttle state on EVERY dispatch, never persisted to a file; demotion is per
    # provider ROUTE (alternates of the same model on other providers stay usable).
    # Otherwise the curated order holds exactly.
    try:
        import rate_limiter as _rl
        throttled = set()
        for e in order:
            if e.get("kind") != "remote":
                continue
            prov = e.get("provider", "")
            if _rl.load_detected(prov, env) or _rl.provider_headroom(prov) <= 0.05:
                throttled.add(prov)
        if throttled:
            demoted = [e for e in order
                       if e.get("kind") == "remote" and e.get("provider") in throttled]
            keep = [e for e in order
                    if not (e.get("kind") == "remote" and e.get("provider") in throttled)]
            # R1b (user 2026-12-09T02:13:20Z, verified in source transcript): the POOL boundary
            # is the line — demoted entries go after every unthrottled CURATED entry (remote or
            # local; curated locals may legitimately answer during a throttle) and before the
            # first UNVETTED entry; at the end when no unvetted entries are present
            cut = next((i for i, e in enumerate(keep) if e.get("pool") == "unvetted"), len(keep))
            order = keep[:cut] + demoted + keep[cut:]
    except Exception:
        pass                                    # limiter stack unavailable: plain curated order
    # Plan A Task 6 (D6): paid entries run only when PINNED or after the paid-fallback opt-in, and
    # always after every free entry. LAST, so no reordering above can lift a paid entry forward;
    # every route that builds a plan (run, --background, the intercept) comes through here.
    return paid_lane_policy.apply_paid_gate(order, lanes,
                                            paid_lane_policy.paid_fallback_enabled(env))


def announce_order(order, role=None):
    """obs 0162: print the resolved lane order before the first dispatch — derived from the
    roster owner's order ∩ role ∩ live probe, never remembered from a past run."""
    tag = f" (role={role})" if role else ""
    print("free-agents: dispatch order" + tag + ": "
          + " > ".join(str(e.get("id", "?")) for e in order), file=sys.stderr)


def degraded_candidates(prefs, env, role=None, avoid_family=None, local_ok=None,
                        local_fallback=False, lanes=None):
    """candidates() with avoid_family relaxed when it would leave nothing (user 2026-10-23).
    Returns (order, role_honoured, family_avoided); an empty order means nothing is set up.
    role_honoured = some available entry actually lists the role."""
    for a in (avoid_family, None):
        order = candidates(prefs, env, local_ok=local_ok, role=role, avoid_family=a,
                           local_fallback=local_fallback, lanes=lanes)
        if order:
            honoured = bool(role) and any((not e.get("roles")) or role in e["roles"]
                                          for e in order)
            return order, honoured, (a == avoid_family)
    return [], False, False


def route_of(entry) -> str:
    if entry.get("kind") == "remote":
        return f"remote {entry['provider']} · stateless dispatch"
    if entry.get("kind") == "cli":
        return f"cli {entry.get('provider', '?')} · login lane (weekly meter)"
    if entry.get("kind") == "browser":
        return f"browser {entry.get('provider', '?')} · meta.ai guest lane (experimental)"
    return f"local {entry['alias']} · stateless dispatch"


def dispatch_entry(entry, prompt: str, env, thinking_effort=_UNRESOLVED,
                   timeout_s=None, stall_s=None, effort=None) -> str:
    """Run one preference entry; raise DispatchFailed so the caller tries the next.

    thinking_effort: the resolved reasoning_effort from resolve_thinking(). Left at the
    sentinel (direct callers, older tests) the entry's own reasoning_effort stands.
    effort: the resolved effort LEVEL (0.62.3 review fix: 0.62.0 recorded it in the receipt
    but never sent it) — mapped through effort_resolve.effort_to_reasoning, the one
    level->wire mapper; None keeps the thinking_effort path.
    timeout_s: the most this ONE attempt may take (run() passes what is left of the wall-clock
    cap); the entry's own "timeout" still wins when it is shorter. stall_s: seconds of silence
    on the socket before a remote attempt gives up (the dispatcher's --timeout is a per-read
    timer, not a total, so a streaming answer is never cut by it)."""
    if entry.get("kind") == "remote":
        import tempfile
        outdir = tempfile.mkdtemp(prefix="fa-free-agent-")   # fresh: never a previous run's output
        cmd = [sys.executable, str(REPO_ROOT / "bin" / "remote-agent-dispatch.py"),
               "--provider", entry["provider"], "--model", entry["model"],
               "--prompt", prompt, "--max-tokens", str(entry.get("max_tokens", 16384)),
               "--outdir", outdir]
        if effort is not None:
            import effort_resolve
            wire = effort_resolve.effort_to_reasoning(effort)
        else:
            wire = entry.get("reasoning_effort") if thinking_effort is _UNRESOLVED else thinking_effort
        if wire:
            cmd += ["--reasoning-effort", str(wire)]
        if stall_s:
            cmd += ["--timeout", f"{stall_s:g}"]
        # 0.56.2 fix (waypoint free-agent-tool-py-dispatch-2): an entry whose timeout is
        # EXPLICITLY null must behave like an absent one — `get(key, default)` returns the
        # stored None, and min(None, ...) crashed the whole dispatch before any request.
        limit = entry.get("timeout") or 1800
        if timeout_s is not None:
            limit = min(limit, timeout_s)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=limit)
        except subprocess.TimeoutExpired as err:
            raise DispatchFailed(f"timed out after {err.timeout:.0f}s (this attempt's budget)") from err
        out = Path(outdir) / "output.txt"
        text = out.read_text() if out.exists() else ""
        if r.returncode != 0 or not text.strip():
            msg = (r.stderr or r.stdout or "").strip().splitlines()
            # The dispatcher's verdict line ("✖ REMOTE ... failed: [...] HTTP 503 — ...") names
            # the cause; the last line is often only the tail of a multi-line JSON body.
            verdict = next((ln for ln in msg if "✖ REMOTE" in ln), msg[-1] if msg else "")
            raise DispatchFailed(verdict.strip()[:240] or f"exit {r.returncode}, no answer")
        return text
    if entry.get("kind") == "cli":
        import tempfile
        # M4 F2: a context-managed scratch dir: it holds the PROMPT, so it goes on every exit path
        with tempfile.TemporaryDirectory(prefix="fa-free-agent-") as outdir:
            pfile = Path(outdir) / "prompt.txt"
            pfile.write_text(prompt, encoding="utf-8")
            limit = entry.get("timeout") or 1800
            if timeout_s is not None:
                limit = min(limit, timeout_s)
            cmd = [sys.executable, str(REPO_ROOT / "bin" / "agy-dispatch.py"),
                   "--model", entry["model"], "--prompt-file", str(pfile),
                   "--outdir", outdir, "--timeout", str(int(limit))]
            try:
                # env passed EXPLICITLY: dispatch_entry's env argument is otherwise ignored
                # (the remote branch inherits os.environ — the leak that spent two live agy
                # calls from inside the tests before this fix, 2026-12-21).
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=limit + 5,
                                   env=dict(env))
            except subprocess.TimeoutExpired as err:
                raise DispatchFailed(
                    f"timed out after {err.timeout:.0f}s (this attempt's budget)") from err
            out = Path(outdir) / "output.txt"
            text = out.read_text() if out.exists() else ""
            if r.returncode != 0 or not text.strip():
                msg = (r.stderr or r.stdout or "").strip().splitlines()
                verdict = next((ln for ln in msg if "✖ AGY" in ln), msg[-1] if msg else "")
                raise DispatchFailed(verdict.strip()[:240] or f"exit {r.returncode}, no answer")
            return text
    if entry.get("kind") == "browser":
        import meta_ai_policy as _p
        import tempfile
        venv = _p.venv_python(env)
        with tempfile.TemporaryDirectory(prefix="fa-free-agent-") as outdir:
            pfile = Path(outdir) / "prompt.txt"
            pfile.write_text(prompt, encoding="utf-8")
            limit = entry.get("timeout") or 1800
            if timeout_s is not None:
                limit = min(limit, timeout_s)
            cmd = [str(venv), str(REPO_ROOT / "bin" / "meta-ai-dispatch.py"),
                   "--prompt-file", str(pfile), "--outdir", outdir, "--timeout", str(int(limit))]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=limit + 5,
                                   env=dict(env))
            except subprocess.TimeoutExpired as err:
                raise DispatchFailed(
                    f"timed out after {err.timeout:.0f}s (this attempt's budget)") from err
            out = Path(outdir) / "output.txt"
            text = out.read_text() if out.exists() else ""
            if r.returncode == 0 and text.strip():
                return text
            msg = (r.stderr or r.stdout or "").strip().splitlines()
            verdict = next((ln for ln in msg if "✖ META-AI" in ln),
                           msg[-1] if msg else "")
            raise DispatchFailed(verdict.strip()[:240] or f"exit {r.returncode}, no answer")
    _serve, spoof, _subdir, _repo = get_model_endpoint(entry["alias"])
    try:
        text = execute_local_dispatch(entry["alias"], prompt, spoof, entry.get("max_tokens", 8192),
                                      server=env.get("FA_DISPATCH_SERVER", "once"))
    except (RuntimeError, subprocess.SubprocessError) as err:
        raise DispatchFailed(str(err)) from err
    if not (text or "").strip():
        raise DispatchFailed("empty answer")
    return text


def attach_files(prompt: str, files) -> tuple[str, list[str], list[dict]]:
    """Attach file contents to the prompt -> (text, unreadable_paths, attachments).

    An unreadable file is REPORTED, never replaced by a placeholder: the caller aborts
    (port of 5a9026b, 0.57.1, which never reached main). A file over MAX_FILE_CHARS is
    stamped twice (obs 0125, D12): in its FILE header for the model, and in `attachments`
    ({file, truncated, bytes_sent, file_bytes}) for the caller's result envelope."""
    parts, missing, attachments = [prompt], [], []
    for f in files or []:
        path = Path(f).expanduser()
        try:
            file_bytes = path.stat().st_size
            # cap the READ itself, never load a huge file and slice it
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                raw = fh.read(MAX_FILE_CHARS + 1)
        except OSError as err:
            missing.append(f"{f} ({err})")
            continue
        truncated = len(raw) > MAX_FILE_CHARS
        body = raw[:MAX_FILE_CHARS]
        bytes_sent = len(body.encode("utf-8", "replace"))
        attachments.append({"file": str(f), "truncated": truncated,
                            "bytes_sent": bytes_sent, "file_bytes": file_bytes})
        header = (f"{f} (TRUNCATED: sent {bytes_sent} of {file_bytes} bytes; the tail is "
                  "missing, so report nothing about code past the cut)") if truncated else f
        parts.append(f"\n--- FILE: {header} ---\n{body}")
    return "\n".join(parts), missing, attachments


def attachment_problems(missing, attachments) -> bool:
    """Print the refusal (unreadable) or the truncation notes; True means abort with exit 2."""
    if missing:
        print(json.dumps({"error": "attached files not readable: " + "; ".join(missing)
                          + " — refusing to dispatch with an incomplete attachment"}),
              file=sys.stderr)
        return True
    for a in attachments:
        if a["truncated"]:
            print(f"free-agents: attachment {a['file']} TRUNCATED (sent {a['bytes_sent']} of "
                  f"{a['file_bytes']} bytes); attach line ranges or a diff for the rest",
                  file=sys.stderr)
    return False


# Honest-exhaustion policy (cloud-screen plan Task 4): only sent-and-failed requests count;
# the values are tunable in config/dispatch-preferences.json under "paid_fallback" and by the
# FA_DISPATCH_WALL_S / FA_DISPATCH_ATTEMPT_TIMEOUT_S / FA_DISPATCH_STALL_S env overrides.
# Plan 2026-11-08 route-watcher Task 3: generous defaults — on 2026-11-08 four remote
# preferences all failed under the shared NVIDIA 40 RPM while the old 600s wall cap still had
# untried local entries left.
DEFAULT_PAID_FALLBACK: dict[str, float] = {"min_real_attempts": 3, "min_providers": 2,
                         "retry_after_max_s": 30, "wall_clock_cap_s": 3600,
                         # Per-attempt budget: an attempt gets what is left of the wall cap, at
                         # most attempt_max_s and at least min_attempt_s (a late attempt still
                         # gets a fair window), and gives up after attempt_stall_s of silence
                         # (a streaming answer is never cut). An entry's own "timeout" still
                         # wins when shorter (dispatch_entry).
                         "attempt_stall_s": 300, "attempt_max_s": 900, "min_attempt_s": 180}

# --- dispatch timeout tiers (2026-11-08 route-watcher; csl -> Cloud Session Configuration, key t)
# The active tier (FA_DISPATCH_TIMEOUT_TIER, default "balanced") sets the ladder timeouts.
# RATE_LIMITED_PROVIDERS get the "patient" values per attempt whenever the shared rate limiter
# is in an active 429 cooldown; non-rate-limited providers (gemini, ...) always use the active
# tier's values — they have no rate limit to wait out.
# 0.62.0 C3: "rate-limited provider" = every provider with a bucket dimension in
# provider-limits.json — computed, not hard-coded.
def bucketed_providers() -> set:
    try:
        from provider_limits import load
        return {pid for pid, p in load().providers.items()
                if any(v is not None for v in (p.rpm, p.tpm, p.rpd, p.rpw, p.tpd))}
    except Exception:
        return {"nvidia"}


def load_detected(provider, env) -> bool:
    """0.62.0 C3: provider-generic bucket-load peek (was nvidia-only)."""
    from rate_limiter import load_detected as _ld
    return _ld(provider, env)


RATE_LIMITED_PROVIDERS = {"nvidia"}   # legacy name kept for older readers; see bucketed_providers()
DEFAULT_TIMEOUT_TIERS = {
    "snappy":   {"wall_clock_cap_s": 900,  "attempt_max_s": 120,  "attempt_stall_s": 60},
    "balanced": {"wall_clock_cap_s": 3600, "attempt_max_s": 900,  "attempt_stall_s": 300},
    "patient":  {"wall_clock_cap_s": 7200, "attempt_max_s": 1800, "attempt_stall_s": 600},
}


def nvidia_load_detected(env) -> bool:
    """Legacy name (0.62.0): the nvidia bucket's load state. See load_detected() for the
    provider-generic version. Read-only peek; never raises, never writes. L6: writers
    ftruncate+write, so a torn read is retried once before giving up."""
    from rate_limiter import load_detected as _ld
    return _ld("nvidia", env)
# remote-agent-dispatch.py does not surface Retry-After to its caller (verified 2026-10-24:
# its stderr carries only error_class + HTTP status + reason), so a 429 is a real failure
# with no retry; retry_after_max_s stays in the policy for the day the dispatch surfaces it.


def exhausted(attempts: list, available: list, policy: dict) -> bool:
    """True when the free attempts are honestly exhausted: at least `min_real_attempts`
    sent-and-failed requests across at least `min_providers` distinct providers — or every
    available entry was tried and failed (a one-key machine gets the paid escape too).
    Skipped entries (no key, no weights) never enter `attempts` and never count."""
    fails = [a for a in attempts if not a.get("ok")]
    if not fails:
        return False
    if available and len(fails) >= len(available):
        return True
    providers = {a.get("provider") for a in fails}
    return (len(fails) >= policy.get("min_real_attempts", 3)
            and len(providers) >= policy.get("min_providers", 2))


def _env_seconds(env, name):
    """A FA_DISPATCH_* env override in seconds. Unset -> None; set-but-invalid raises
    ValueError NAMING the variable (a silent fallthrough would run the wrong timeouts)."""
    raw = env.get(name)
    if raw is None or raw == "":
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name}={raw!r} is not a number of seconds") from None
    if not v > 0:
        raise ValueError(f"{name}={raw!r} must be a positive number of seconds")
    return v


def resolve_policy(env, prefs):
    """DEFAULT_PAID_FALLBACK <- prefs["paid_fallback"] <- the active timeout tier
    (FA_DISPATCH_TIMEOUT_TIER; a non-balanced tier overrides the three timeout keys)
    <- FA_DISPATCH_* env overrides (env wins)."""
    policy: dict = dict(DEFAULT_PAID_FALLBACK, **(prefs.get("paid_fallback") or {}))
    tiers = prefs.get("timeout_tiers") or DEFAULT_TIMEOUT_TIERS
    tier = env.get("FA_DISPATCH_TIMEOUT_TIER") or "balanced"
    if tier not in tiers:
        raise ValueError(f"FA_DISPATCH_TIMEOUT_TIER={tier!r} is not a known tier "
                         f"(known: {', '.join(sorted(tiers))})")
    if tier != "balanced":
        for k in ("wall_clock_cap_s", "attempt_max_s", "attempt_stall_s"):
            if k in tiers[tier]:
                policy[k] = tiers[tier][k]
    for name, key in (("FA_DISPATCH_WALL_S", "wall_clock_cap_s"),
                      ("FA_DISPATCH_ATTEMPT_TIMEOUT_S", "attempt_max_s"),
                      ("FA_DISPATCH_STALL_S", "attempt_stall_s")):
        v = _env_seconds(env, name)
        if v is not None:
            policy[key] = v
    cap_flags = []
    for name, key in (("FA_DISPATCH_WALL_S", "wall_clock_cap_s"),
                      ("FA_DISPATCH_ATTEMPT_TIMEOUT_S", "attempt_max_s"),
                      ("FA_DISPATCH_STALL_S", "attempt_stall_s")):
        v = _env_seconds(env, name)
        if v is not None:
            tier_v = tiers[tier].get(key)
            if tier_v is None:
                tier_v = DEFAULT_PAID_FALLBACK.get(key)
            if tier_v is not None and v < tier_v:
                cap_flags.append({"name": name, "caller": v, "tier": tier, "tier_v": tier_v})
    policy["_cap_flags"] = cap_flags
    policy["_tier"] = tier
    policy["_tiers"] = tiers
    # 2026-11-18 (QC review): persist override provenance so a --resume in a fresh shell (env var
    # gone) does not re-apply the min_attempt_s floor to a caller-set bound.
    policy["_attempt_max_s_overridden"] = "FA_DISPATCH_ATTEMPT_TIMEOUT_S" in env
    policy["_attempt_stall_s_overridden"] = "FA_DISPATCH_STALL_S" in env
    return policy


def _error_class(msg) -> str:
    """FA_STATUS error class from a failure message: http-429 | transient | payment | quota |
    timeout | conn | stall | error. The provider's own category tags ([transient]/[payment]/
    [quota]) win; bare HTTP codes are word-bounded so token counts never misclassify."""
    m = str(msg).lower()
    if "[429]" in m or re.search(r"\b429\b", m):
        return "http-429"
    if "[transient]" in m or re.search(r"\b5\d\d\b", m):
        return "transient"
    if "[payment]" in m or re.search(r"\b402\b", m):
        return "payment"
    if "[quota]" in m:
        return "quota"
    # before "stall": the RAM preflight's refusal prose says "unrecoverable stall" (2026-12-11).
    # Anchored on the refusal VERDICT — the pass line ("✅ RAM preflight: … Clear.") must not excuse
    # a lane that then really failed (QC 2026-12-11).
    if re.search(r"not launching .*ram preflight", m):
        return "host-capacity"
    if "timed out" in m or "timeout" in m:
        return "timeout"
    if "refused" in m or "connection" in m:
        return "conn"
    if "stall" in m:
        return "stall"
    return "error"


def _failed_reason(status: str) -> str:
    """FA_STATUS: FAILED reason — only the documented values (see --help)."""
    return {"failed": "all-lanes-failed", "decision_needed": "wall-clock-cap"}.get(status, status)


def build_plan(order, env):
    """Flatten entries + usable alternates into the deterministic attempt plan: each entry,
    then its smoke-tested alternates (same model on another KEYED provider — tried before the
    next entry; a 429/timeout on the primary moves straight to its alternate), then the next
    entry. Untested alternates are skipped unless FA_DISPATCH_INCLUDE_UNTESTED=1; an alternate
    on a provider without a key is skipped (it could never run)."""
    include_untested = env.get("FA_DISPATCH_INCLUDE_UNTESTED") == "1"
    plan = []
    for e in order:
        plan.append(e)
        if e.get("kind") != "remote":
            continue
        for alt in e.get("alternates") or []:
            if not alt.get("smoke_tested") and not include_untested:
                continue
            if not _has_key(alt["provider"], env):
                continue
            plan.append({"id": f"{e['id']}@{alt['provider']}", "kind": "remote",
                         "provider": alt["provider"], "model": alt["model"],
                         "display": alt.get("display") or f"{e.get('display', e['id'])} @ {alt['provider']}",
                         "max_tokens": e.get("max_tokens", 16384),
                         "reasoning_effort": e.get("reasoning_effort"),
                         "timeout": e.get("timeout"), "family": e.get("family"),
                         "paid": e.get("paid"),  # an alternate of a paid model bills too
                         "alternate_of": e["id"]})
    return plan


def execute_plan(plan, full_prompt, env, policy, *, role=None, start_index=0,
                 elapsed_base=0.0, wall_cap_s=None, prior_attempts=None, result_extra=None,
                 shown_role=None, shown_avoid=None, note=None, on_event=None):
    """Run the flattened plan in order until one attempt succeeds, the wall-clock cap passes,
    or the plan is exhausted. Returns (status, result, attempts, remaining):
    "ok" (result set) | "failed" (every attempt failed) | "decision_needed" (cap hit with
    `remaining` attempts untried). note(msg) gets the human stderr lines; on_event(rec) gets
    one dict per attempt (background mode appends them to events.jsonl).

    The cap is measured on time.monotonic() (tests fake fat.time wholesale); a resumed
    --background run passes elapsed_base = wall seconds since its creation, and wall_cap_s
    carries any --extend addition."""
    note = note or (lambda msg: None)
    result_extra = result_extra or {}
    attempts = list(prior_attempts or [])
    cap = policy["wall_clock_cap_s"] if wall_cap_s is None else wall_cap_s
    started = time.monotonic()
    i = start_index
    while i < len(plan):
        entry = plan[i]
        elapsed = elapsed_base + (time.monotonic() - started)   # ONE clock read per attempt: gate and budget agree
        if elapsed > cap:
            note(f"free-agents: wall-clock cap ({cap:g}s) reached — "
                 f"{entry['id']} and the remaining preferences are not attempted")
            return "decision_needed", None, attempts, len(plan) - i
        attempt_cap = policy["attempt_max_s"]
        attempt_stall = policy["attempt_stall_s"]
        # 2026-11-18: an explicit FA_DISPATCH_ATTEMPT_TIMEOUT_S / FA_DISPATCH_STALL_S override is a
        # caller's deliberate bound — never raise it to min_attempt_s (that silently turned a
        # requested 45s into 180s). Provenance comes from the persisted policy on resume (the env
        # var may be gone in the fresh shell), falling back to live env presence.
        overridden = {"attempt_max_s": policy.get("_attempt_max_s_overridden")
                      or "FA_DISPATCH_ATTEMPT_TIMEOUT_S" in env,
                      "attempt_stall_s": policy.get("_attempt_stall_s_overridden")
                      or "FA_DISPATCH_STALL_S" in env}
        if entry.get("provider") in bucketed_providers() and load_detected(entry.get("provider"), env):
            patient = (policy.get("_tiers") or DEFAULT_TIMEOUT_TIERS).get("patient") or {}
            p_cap, p_stall = patient.get("attempt_max_s"), patient.get("attempt_stall_s")
            if p_cap is not None and not overridden["attempt_max_s"]:
                attempt_cap = max(attempt_cap, float(p_cap))
            if p_stall is not None and not overridden["attempt_stall_s"]:
                attempt_stall = max(attempt_stall, float(p_stall))
            note(f"free-agents: rate limiter in an active cooldown — {entry['id']} gets the "
                 f"patient timeout (budget {attempt_cap:g}s, stall {attempt_stall:g}s)")
        floor = 0.0 if overridden["attempt_max_s"] else policy["min_attempt_s"]
        budget = max(min(cap - elapsed, attempt_cap), floor)
        if overridden["attempt_max_s"]:
            note(f"free-agents: attempt budget {budget:g}s is the caller's "
                 f"FA_DISPATCH_ATTEMPT_TIMEOUT_S override (floor not applied)")
        if overridden["attempt_stall_s"] and attempt_stall < policy["min_attempt_s"]:
            note(f"free-agents: stall bound {attempt_stall:g}s is the caller's override, below "
                 f"min_attempt_s — honoured as requested")
        resolved_thinking, think_effort, think_overridden, think_note = resolve_thinking(entry, role)
        note(f"free-agents: offloading to {entry.get('display', entry['id'])} "
             f"({route_of(entry)}{', role ' + shown_role if shown_role else ''}"
             f"{', not ' + shown_avoid if shown_avoid else ''}"
             f"{'; thinking ' + resolved_thinking if resolved_thinking == 'on' or think_overridden or think_note else ''})")
        if think_note:
            # Any constraint note discloses on stderr, not only overrides: a GLM OFF with no
            # explicit effort sends reasoning_effort low, and the human watching the dispatch
            # gets the same fact the session banner shows (review finding 6, 2026-10-25).
            note(f"free-agents: thinking note: {think_note}")
        rec = {"i": i, "id": entry["id"], "provider": entry.get("provider") or route_of(entry),
               "model": entry.get("model")}
        # 0.62.0 C6: the dispatch's EFFORT level resolves through the same choke point as
        # sessions (remote dispatch -> remote_api_session lane).
        lane = "remote_api_session" if entry.get("kind") == "remote" else "local_session"
        try:
            import effort_resolve
            rec["effort"], rec["effort_provenance"] = effort_resolve.resolve(
                lane, alias=entry.get("id"))
        except Exception:
            rec["effort"], rec["effort_provenance"] = None, "provider-default"
        # 0.62.3 review fix: the resolved effort level now reaches the wire — but only when
        # thinking is on and not model-overridden (Nemotron takes no reasoning_effort at all).
        effort_arg = (rec["effort"]
                      if (resolved_thinking == "on" and think_effort is not None
                          and not think_overridden)
                      else None)
        try:
            text = dispatch_entry(entry, full_prompt, env, thinking_effort=think_effort,
                                  timeout_s=budget, stall_s=attempt_stall, effort=effort_arg)
        except DispatchFailed as err:
            cls = _error_class(str(err))
            rec.update(ok=False, error=str(err))
            attempts.append({k: rec[k] for k in ("id", "provider", "model", "ok", "error")})
            note(f"free-agents: {entry['id']} failed ({err}) — trying the next preference")
            note(f"FA_STATUS: LANE_FAILED {entry['id']} {cls}")
            flag_for = {"timeout": "FA_DISPATCH_ATTEMPT_TIMEOUT_S",
                        "stall": "FA_DISPATCH_STALL_S"}.get(cls)
            if flag_for:
                for f in policy.get("_cap_flags") or []:
                    if f["name"] == flag_for:
                        note(f"free-agents: cut at caller cap {f['caller']:g}s; "
                             f"tier {f['tier']} allows {f['tier_v']:g}s")
            # only lane-caused failures write last_fail — a transient 429/5xx/402/quota, a
            # conn error, a full host (RAM preflight refusal), or a timeout cut by a caller cap
            # must NOT write the lane off in --list (recreates shapes A/B)
            cap_cut = bool(flag_for) and any(f["name"] == flag_for
                                             for f in policy.get("_cap_flags") or [])
            if (cls not in ("http-429", "conn", "transient", "payment", "quota", "host-capacity")
                    and not cap_cut):
                record_verification(env, entry["id"], ok=False,
                                    payload_bytes=len(full_prompt.encode("utf-8", "replace")))
            if on_event:
                on_event(rec)
            i += 1
            continue
        rec.update(ok=True)
        attempts.append({k: rec[k] for k in ("id", "provider", "model", "ok")})
        note(f"FA_STATUS: DONE {entry['id']} {entry.get('pool', 'curated')}")
        record_verification(env, entry["id"], ok=True,
                            payload_bytes=len(full_prompt.encode("utf-8", "replace")))
        if on_event:
            on_event(rec)
        result = {"content": text, "model_used": entry["id"],
                  "paid": paid_lane_policy.is_paid(entry),
                  "display": entry.get("display", entry["id"]), "route": route_of(entry),
                  "pool": entry.get("pool", "curated"),
                  "family": entry.get("family"), "alternate_of": entry.get("alternate_of"),
                  "thinking": resolved_thinking, "thinking_overridden": think_overridden,
                  "thinking_note": think_note, "attempts": attempts}
        result.update(result_extra)
        return "ok", result, attempts, 0
    return "failed", None, attempts, 0


def _lanes_error(prefs, lanes):
    """Validate a pinned "lanes" list against the roster: None when fine, else the error
    message. A lane name that matches nothing would silently dispatch unpinned (the same
    trap as avoid_family, 2026-10-29): refuse and name the known ids. Shared by run() and
    run_background() — a pinned background dispatch must face the SAME pool boundary
    (2026-12-14, waypoint free-agent-dispatch-ladder: --background used to ignore lanes
    entirely and always appended the unvetted local pool, so a pinned-but-exhausted
    validator dispatch was silently served by an unvetted local)."""
    if not lanes:
        return None
    known = {e.get("id") for e in prefs.get("order", [])}
    excluded = {x.get("id") for x in prefs.get("exclusions") or []}
    bad_excluded = [lane for lane in lanes if lane in excluded]
    if bad_excluded:
        return (f"lanes {bad_excluded} are excluded from the dispatch ladder "
                "(prefs.exclusions) — not pinnable")
    unknown = [lane for lane in lanes if lane not in known]
    if unknown:
        return (f"lanes {unknown} match no curated dispatch entry "
                f"(known: {', '.join(sorted(known)) or 'none'}) — run free-agent-tool.py --list")
    return None


def run(input_data, env, out_path=None) -> int:
    prompt = input_data.get("prompt", "")
    if not prompt:
        print(json.dumps({"error": "prompt is required"}), file=sys.stderr)
        return 1
    lifetime = input_data.get("server", "once")
    if lifetime not in SERVER_LIFETIMES:
        print(json.dumps({"error": f"server must be one of {', '.join(SERVER_LIFETIMES)} "
                                   f"(got {lifetime!r})"}), file=sys.stderr)
        return 1
    env = {**env, "FA_DISPATCH_SERVER": lifetime}
    description = input_data.get("description", "")
    full_prompt, missing, attachments = attach_files(
        f"{description}\n\n{prompt}" if description else prompt, input_data.get("files"))
    if attachment_problems(missing, attachments):
        return 2
    prefs = load_preferences(env)
    try:
        role = request_role(input_data)
    except UnknownRole as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    avoid = input_data.get("avoid_family")
    families = {e["family"] for e in prefs.get("order", []) if e.get("family")}
    if avoid and prefs.get("order") and avoid not in families:
        # An unknown name is a caller typo (measured 2026-10-29: "zai" for "zhipu"): it matches
        # no entry, so the filter would silently skip nothing and the family being avoided is
        # exactly what runs. Refuse instead of dispatching wrong; a KNOWN family that leaves
        # nothing available still degrades, in degraded_candidates() below.
        print(json.dumps({"error": f"avoid_family {avoid!r} matches no family in the dispatch roster "
                                   f"(known families: {', '.join(sorted(families)) or 'none'}) — run "
                                   "free-agent-tool.py --list; a name that matches nothing skips "
                                   "nothing, so the family you meant to avoid is what runs"}),
              file=sys.stderr)
        return 1
    lanes = input_data.get("lanes")
    lanes_err = _lanes_error(prefs, lanes)
    if lanes_err:
        print(json.dumps({"error": lanes_err}), file=sys.stderr)
        return 1
    pinned = bool(lanes)
    allow_unvetted = env.get("FA_DISPATCH_ALLOW_UNVETTED") == "1"
    order, role_matched, family_avoided = degraded_candidates(
        prefs, env, role=role, avoid_family=avoid,
        # 0.56.14: the auto-generated local fallback list rides after the curated order on
        # every UNPINNED dispatch; a pinned caller (lanes) reaches the unvetted pool only with
        # FA_DISPATCH_ALLOW_UNVETTED=1 — otherwise it ends at the pool boundary instead of
        # being silently served by a local (2026-12-08 dispatch guards, shape C)
        local_fallback=(allow_unvetted or not pinned), lanes=lanes)
    # (the 0.56.14 opt-in 'agents_local_only' filter lives in candidates(), so every caller gets it)
    if not order:
        print(json.dumps({"error": "no dispatch model is available (no keys, no local weights) — "
                                   "run free-agent-tool.py --list"}), file=sys.stderr)
        return 1
    announce_order(order, role)   # obs 0162: resolved order is visible before the first attempt
    if avoid and not family_avoided:
        print(f"free-agents: only the {avoid} model family is available, so this review comes from the "
              "same family as the work it checks. A second family catches more: add one, e.g. an API "
              "key in csl -> API keys.", file=sys.stderr)
    if role and not role_matched:
        print(f"free-agents: no available model is listed for the {role} role, so the first available "
              "model runs instead. Add one that fills it, e.g. an API key in csl -> API keys.",
              file=sys.stderr)
    shown_avoid = avoid if family_avoided else None
    shown_role = role if role_matched else None
    try:
        policy = resolve_policy(env, prefs)
    except ValueError as err:
        msg = f"invalid dispatch env: {err}"
        print(f"free-agents: {msg}", file=sys.stderr)
        print(json.dumps({"error": msg}), file=sys.stderr)
        return 2
    cap_flags = policy.get("_cap_flags") or []
    cap_note = None
    if cap_flags:
        cap_note = "; ".join(f"{f['name']}={f['caller']:g}s < tier {f['tier']} {f['tier_v']:g}s"
                             for f in cap_flags)
        for f in cap_flags:
            print(f"free-agents: caller cap {f['name']}={f['caller']:g}s is tighter than tier "
                  f"{f['tier']} ({f['tier_v']:g}s) — a timeout here means the cap cut it, not the lane",
                  file=sys.stderr)
    plan = build_plan(order, env)
    status, result, attempts, _remaining = execute_plan(
        plan, full_prompt, env, policy, role=role,
        result_extra={"role": role, "attachments": attachments,
                      "role_matched": role_matched if role else None,
                      "family_avoided": family_avoided if avoid else None},
        shown_role=shown_role, shown_avoid=shown_avoid,
        note=lambda msg: print(msg, file=sys.stderr))
    if status == "ok" and result is not None:
        # execute_plan returns result=None only on non-ok statuses, so this guard is
        # behavior-identical — it narrows the tuple type for Pyright
        # (reportOptionalMemberAccess on result.get(...), waypoint free-agents-hygiene-pre)
        if cap_note:
            result["cap_note"] = cap_note
        result["requested"] = lanes
        result["served_by"] = result.get("model_used")
        result["pool"] = result.get("pool", "curated")
        result["substituted"] = (result["pool"] == "unvetted"
                                 or bool(pinned and lanes and result.get("model_used") not in lanes))
        line = json.dumps(result)
        print(line)
        print(f"free-agents: ANSWERED BY {result.get('display') or result.get('model_used') or '?'}"
              f" [{result.get('route', '?')}]", file=sys.stderr)   # user 2026-11-06 (obs 0088/0092)
        return 0 if _persist(out_path, line) else 1
    allowed = exhausted(attempts, plan, policy)
    err_obj = {"error": "every dispatch preference failed", "attempts": attempts,
               "paid_fallback_allowed": allowed}
    if cap_note:
        err_obj["cap_note"] = cap_note
    err_obj["requested"] = lanes
    if allowed:
        err_obj["paid_fallback_note"] = ("allowed only when the task's OWN free route is exhausted "
                                         "AND the agent states a reason — exhaustion alone never "
                                         "permits paid (2026-11-08 route-watcher, Task 2 wording)")
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
        if sid:
            try:
                fa_fallback_mark.write_mark(sid, attempts)
            except OSError as err:
                print(f"free-agents: could not write the paid-fallback mark ({err})", file=sys.stderr)
    line = json.dumps(err_obj)
    print(line, file=sys.stderr)
    reason = _failed_reason(status)
    if pinned and not allow_unvetted and status == "failed":
        reason = "pool-boundary"    # a pinned dispatch ends here instead of crossing pools
    print(f"FA_STATUS: FAILED {reason}", file=sys.stderr)
    if status == "decision_needed":
        for f in cap_flags:
            if f["name"] == "FA_DISPATCH_WALL_S":
                print(f"free-agents: cut at caller cap {f['caller']:g}s; tier "
                      f"{f['tier']} allows {f['tier_v']:g}s", file=sys.stderr)
    reasons = "; ".join(f"{a.get('provider', '?')}/{a.get('id') or a.get('model', '?')}: "
                        f"{str(a.get('error', 'failed'))[:100]}"
                        for a in attempts if not a.get("ok")) or "no attempts recorded"
    print(f"free-agents: NO ANSWER — {reasons[:500]}", file=sys.stderr)   # per-lane causes, obs 0092
    _persist(out_path, line)      # exit stays 1 either way; a failed write is named, never silent
    return 1


VERIFICATION_STALE_DAYS = 7


def _verification_state_path(env) -> Path:
    base = env.get("LA_USER_STATE_DIR") or os.environ.get("LA_USER_STATE_DIR")
    base = Path(base) if base else Path.home() / ".local" / "state" / "free-agents"
    return base / "dispatch-verification.json"


def load_verification(env) -> dict:
    try:
        return json.loads(_verification_state_path(env).read_text())
    except (OSError, ValueError):
        return {}


def record_verification(env, entry_id, *, ok, payload_bytes):
    """Best-effort machine-local record of a REAL attempt — never in the repo, never fails a
    dispatch. last_payload_bytes is a MAX: a lane counts as verified only up to the largest
    payload it has actually succeeded on."""
    path = _verification_state_path(env)
    data = load_verification(env)
    rec = dict(data.get(entry_id) or {})
    now = time.time()
    import datetime as _dt
    # datetime, not time.strftime: some tests fake fat.time wholesale (FakeTime has no strftime)
    day = _dt.date.fromtimestamp(now).isoformat()
    if ok:
        rec["last_ok"] = day
        rec["last_ok_ts"] = now
        rec["last_payload_bytes"] = max(int(rec.get("last_payload_bytes") or 0), payload_bytes)
    else:
        rec["last_fail"] = day
        rec["last_fail_ts"] = now
    data[entry_id] = rec
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp, path)
    except OSError:
        pass


def verification_text(env, entry_id) -> str:
    rec = load_verification(env).get(entry_id)
    if not rec:
        return "unverified (no real dispatch recorded)"
    last_fail = rec.get("last_fail_ts") or 0
    last_ok = rec.get("last_ok_ts") or 0
    if last_fail and last_fail > last_ok:
        return f"failed since {rec.get('last_fail')} (last ok {rec.get('last_ok')})"
    if not last_ok:
        return "unverified (no successful dispatch recorded)"
    age_days = (time.time() - last_ok) / 86400
    kb = (rec.get("last_payload_bytes") or 0) / 1024
    if age_days > VERIFICATION_STALE_DAYS:
        return f"unverified since {rec.get('last_ok')} (> {VERIFICATION_STALE_DAYS}d)"
    return f"verified {rec.get('last_ok')} ≤ {kb:.1f}KB"


def list_order(env) -> int:
    """The order run() will try, from the SAME candidates() call run() makes (2026-12-06: this
    used to print the raw preference file, which the run did not follow)."""
    prefs = load_preferences(env)
    order = candidates(prefs, env, local_fallback=True)
    curated = {e.get("id") for e in prefs.get("order", [])}
    shown = [e for e in order if e.get("id") in curated]
    fallbacks = len(order) - len(shown)
    print("free-agents dispatch order (first available runs; failures fall over to the next):")
    for n, e in enumerate(shown, 1):
        print(f"  {n}. {e.get('display', e['id']):<42} ✓ available"
              f"   [{route_of(e)}; {e.get('family', '?')}; {'/'.join(e.get('roles', [])) or 'all roles'}]"
              f" · {verification_text(env, e.get('id'))}")
    if fallbacks:
        print(f"  +{fallbacks} csl-registered local fallbacks (tried last)")
    excluded = {x.get("id"): x.get("reason", "") for x in prefs.get("exclusions") or []}
    for e in prefs.get("order", []):
        if e.get("id") in excluded:
            print(f"  ✖ {e.get('display', e['id']):<42} excluded: {excluded[e['id']]}")
            continue
        why = availability(e, env)
        if why:
            print(f"  ○ {e.get('display', e['id']):<42} {why}")
    print("  (remote entries may swap places by provider headroom; locals never move)")
    return 0


def run_by_role(input_data, out_path=None) -> int:
    """Legacy routing (FA_DISPATCH_ROUTING=role): council-router.sh picks by role."""
    prompt = input_data.get("prompt", "")
    description = input_data.get("description", "")
    full_prompt = f"{description}\n\n{prompt}" if description else prompt
    try:
        role = resolve_role(input_data.get("subagent_type", "general-purpose"))
        alias = select_model(role)
        serve, spoof, subdir, repo = get_model_endpoint(alias)
        print(f"free-agents: offloading to {alias} (role {role}, backend {serve})", file=sys.stderr)
        if serve in ("rapid", "vllm", "mlx_lm", "llama_cpp", "omlx"):
            result = execute_local_dispatch(alias, full_prompt, spoof,
                                            server=input_data.get("server", "once")
                                            if input_data.get("server") in SERVER_LIFETIMES else "once")
        elif serve == "api":
            result = execute_api_dispatch(alias, full_prompt, subdir, repo)
        elif serve == "litellm":
            result = execute_litellm_dispatch(alias, full_prompt, repo)
        else:
            raise RuntimeError(f"Unknown serve backend: {serve}")
        line = json.dumps({"content": result, "model_used": alias, "role": role, "backend": serve})
        print(line)
        return 0 if _persist(out_path, line) else 1
    except Exception as e:
        line = json.dumps({"error": str(e)})
        print(line, file=sys.stderr)
        _persist(out_path, line)
        return 1


USAGE = ("usage: free-agent-tool.py [--out FILE] [--background RUN_DIR | --resume RUN_DIR "
         "[--extend DUR]] < task.json   |   free-agent-tool.py --list   |   "
         "free-agent-tool.py --release PORT   |   free-agent-tool.py --help")


class ParseResult(tuple):
    """parse_args result: a plain 3-tuple (out_path, mode, err) — existing callers compare
    against (None, "run", None) etc. — carrying the background/resume extras as attributes."""
    run_dir = None
    extend = None
    port = None

    def __new__(cls, out_path, mode, err, run_dir=None, extend=None, port=None):
        self = super().__new__(cls, (out_path, mode, err))
        self.run_dir = run_dir
        self.extend = extend
        self.port = port
        return self


def parse_args(args):
    """Parse argv (after the program name) BEFORE anything reads stdin or dispatches.

    Returns a ParseResult: a 3-tuple (out_path, mode, err) plus .run_dir/.extend attributes.
    mode is "run" | "list" | "help" | "background" | "resume"; err is set when the arguments
    are invalid (the caller prints it with the usage line and exits 2). --out takes a FILE
    value; --background/--resume take a RUN_DIR and stand alone (no --out/--list/--help);
    --extend takes a DURATION and only with --resume."""
    out_path = None
    mode = None
    run_dir = None
    extend = None
    release_port = None
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            if mode is not None or out_path is not None:
                return ParseResult(None, None, f"{a} cannot be combined with other arguments\n{USAGE}")
            mode = "help"
        elif a == "--list":
            if mode is not None or out_path is not None:
                return ParseResult(None, None, f"--list cannot be combined with other arguments\n{USAGE}")
            mode = "list"
        elif a == "--out":
            if mode is not None:
                return ParseResult(None, None, f"--out cannot be combined with {mode!r}\n{USAGE}")
            # A value that looks like a flag is a missing value, not a filename: accepting it
            # would dispatch and then write an envelope to a file literally named "--list".
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                return ParseResult(None, None, f"--out requires a FILE value\n{USAGE}")
            out_path = args[i + 1]
            i += 1
        elif a in ("--background", "--resume"):
            if mode is not None or out_path is not None:
                return ParseResult(None, None, f"{a} cannot be combined with other arguments\n{USAGE}")
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                return ParseResult(None, None, f"{a} requires a RUN_DIR value\n{USAGE}")
            mode = a[2:]
            run_dir = args[i + 1]
            i += 1
        elif a == "--release":
            if mode is not None or out_path is not None:
                return ParseResult(None, None, f"--release cannot be combined with other arguments\n{USAGE}")
            if i + 1 >= len(args) or not args[i + 1].isdigit():
                return ParseResult(None, None, f"--release requires a PORT number\n{USAGE}")
            mode = "release"
            release_port = int(args[i + 1])
            i += 1
        elif a == "--extend":
            if mode != "resume":
                return ParseResult(None, None, f"--extend only makes sense with --resume\n{USAGE}")
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                return ParseResult(None, None, f"--extend requires a DURATION value\n{USAGE}")
            extend = args[i + 1]
            i += 1
        else:
            return ParseResult(None, None, f"unknown argument {a!r} (see --help)\n{USAGE}")
        i += 1
    return ParseResult(out_path, (mode or "run"), None, run_dir=run_dir, extend=extend,
                       port=release_port)


def write_envelope(out_path: str, line: str) -> None:
    """Write `line` (the exact result JSON the tool prints) to out_path ATOMICALLY: a tmp file
    in the SAME directory, fsync, then os.replace, so a reader never sees a half-written file.
    Raises OSError on failure; the caller reports it naming out_path and exits 1 (a failed
    write never silently succeeds). The tmp file is removed on failure."""
    p = Path(out_path).expanduser()
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _persist(out_path, line) -> bool:
    """Write the result line to out_path when --out was given. True on success (or no --out);
    on failure a stderr line names PATH and False is returned."""
    if out_path is None:
        return True
    try:
        write_envelope(out_path, line)
        return True
    except OSError as err:
        print(f"free-agent-tool.py: --out write failed for {out_path}: {err}", file=sys.stderr)
        return False


def _parse_dur(text):
    """'90s' / '30m' / '4h' / plain seconds -> seconds. Raises ValueError on garbage."""
    m = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([smh]?)\s*", str(text).lower())
    if not m:
        raise ValueError(f"{text!r} is not a duration like 90s / 30m / 4h")
    return float(m.group(1)) * {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0}[m.group(2)]


def run_background(input_data, env, run_dir, resume=False, extend=None):
    """--background RUN_DIR / --resume RUN_DIR [--extend DUR] (plan 2026-11-08 route-watcher
    Task 3): run the same deterministic ladder, write RUN_DIR/plan.json + events.jsonl (one
    JSON per attempt, provider+model named) + result.json, and print exactly ONE outcome line.

    exit 0 success · 5 every route failed · 6 DECISION_NEEDED — the wall-clock deadline passed
    with attempts still untried; the outcome line then carries the exact
    `free-agent-tool.py --resume RUN_DIR --extend 30m` command, and --resume continues from the
    first untried attempt in the same order."""
    rd = Path(run_dir)
    plan_path, events_path, result_path = rd / "plan.json", rd / "events.jsonl", rd / "result.json"
    try:
        if resume:
            doc = json.loads(plan_path.read_text(encoding="utf-8"))
            plan, full_prompt = doc["plan"], doc["prompt"]
            attachments = doc.get("attachments") or []
            policy, input_data, role = doc["policy"], doc.get("input") or {}, None
            done = []
            if events_path.exists():
                done = [json.loads(ln) for ln in
                        events_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            start_index = len(done)
            # Plan A Task 6 (D6): --resume reloads plan.json and never calls candidates(), so the
            # paid gate is re-applied here to the UNTRIED tail (the tried prefix must keep its
            # indexes, which events.jsonl counts). A paid entry the caller did not pin is skipped
            # unless the opt-in is ON now — a hand-edited plan.json cannot buy a paid request.
            pins = set((input_data or {}).get("lanes") or [])
            paid_ok = paid_lane_policy.paid_fallback_enabled(env)
            plan = plan[:start_index] + [
                e for e in plan[start_index:]
                if not paid_lane_policy.is_paid(e) or paid_ok
                or e.get("id") in pins or e.get("alternate_of") in pins]
            elapsed_base = max(0.0, time.time() - float(doc.get("created") or time.time()))
            wall_cap_s = policy["wall_clock_cap_s"] + (_parse_dur(extend) if extend else 0.0)
            prior = []
            for e in done:
                rec = {k: e[k] for k in ("id", "provider", "model", "ok") if k in e}
                if e.get("ok") is False:
                    rec["error"] = e.get("error", "")
                prior.append(rec)
        else:
            prompt = (input_data or {}).get("prompt", "")
            if not prompt:
                print(json.dumps({"error": "prompt is required"}), file=sys.stderr)
                return 2
            prefs = load_preferences(env)
            policy = resolve_policy(env, prefs)
            description = (input_data or {}).get("description", "")
            full_prompt, missing, attachments = attach_files(
                f"{description}\n\n{prompt}" if description else prompt,
                (input_data or {}).get("files"))
            if attachment_problems(missing, attachments):
                return 2
            try:
                role = request_role(input_data or {})
            except UnknownRole as exc:
                print(json.dumps({"error": str(exc)}), file=sys.stderr)
                return 2
            avoid = (input_data or {}).get("avoid_family")
            lanes = (input_data or {}).get("lanes")
            lanes_err = _lanes_error(prefs, lanes)
            if lanes_err:
                print(json.dumps({"error": lanes_err}), file=sys.stderr)
                return 2
            pinned = bool(lanes)
            allow_unvetted = env.get("FA_DISPATCH_ALLOW_UNVETTED") == "1"
            order, _role_matched, _family_avoided = degraded_candidates(
                prefs, env, role=role, avoid_family=avoid,
                # the same ladder run() builds (free-agent-dispatch-ladder, 2026-12-14):
                # unpinned background dispatches keep the local fallback list (train-2 E3,
                # 2026-11-29), but a PINNED dispatch ends at the pool boundary instead of
                # being silently served by an unvetted local, unless
                # FA_DISPATCH_ALLOW_UNVETTED=1 explicitly opts in
                local_fallback=(allow_unvetted or not pinned), lanes=lanes)
            if not order:
                print(json.dumps({"error": "no dispatch model is available (no keys, no local "
                                           "weights) — run free-agent-tool.py --list"}),
                      file=sys.stderr)
                return 2
            plan = build_plan(order, env)
            rd.mkdir(parents=True, exist_ok=True)
            write_envelope(str(plan_path),
                           json.dumps({"plan": plan, "prompt": full_prompt, "policy": policy,
                                       "input": input_data, "created": time.time(),
                                       "attachments": attachments}))
            start_index, prior = 0, []
            elapsed_base, wall_cap_s = 0.0, None
    except (OSError, ValueError, KeyError) as err:
        print(json.dumps({"error": f"background run cannot start: {err}"}), file=sys.stderr)
        return 2
    # resume reloads input_data from the plan doc, so derive the pin AFTER the branch
    lanes = (input_data or {}).get("lanes")
    pinned = bool(lanes)
    allow_unvetted = env.get("FA_DISPATCH_ALLOW_UNVETTED") == "1"
    events_fh = open(events_path, "a", encoding="utf-8")

    def on_event(rec):
        events_fh.write(json.dumps(rec) + "\n")
        events_fh.flush()

    status, result, attempts, remaining = execute_plan(
        plan, full_prompt, env, policy, role=role, start_index=start_index,
        elapsed_base=elapsed_base, wall_cap_s=wall_cap_s, prior_attempts=prior,
        note=lambda msg: print(msg, file=sys.stderr), on_event=on_event)
    events_fh.close()
    if status == "ok" and result is not None:
        result["status"] = "ok"
        # the same substitution fields run() emits, so a silent pool crossing cannot hide
        # in a background run either (free-agent-dispatch-ladder, 2026-12-14)
        result["requested"] = lanes
        result["served_by"] = result.get("model_used")
        result.setdefault("pool", "curated")
        result["substituted"] = (result["pool"] == "unvetted"
                                 or bool(pinned and lanes and result.get("model_used") not in lanes))
    elif status == "decision_needed":
        result = {"status": "decision_needed", "remaining": remaining, "attempts": attempts,
                  "resume": f"free-agent-tool.py --resume {rd} --extend 30m"}
    else:
        result = {"error": "every dispatch preference failed", "status": "failed",
                  "attempts": attempts}
        # free-agent-dispatch-ladder (2026-12-14): a pinned background dispatch that
        # exhausts its lanes ends at the pool boundary and says so — never a silent
        # unvetted fallback (the plan above already excludes the pool unless opted in)
        if pinned and not allow_unvetted:
            result["reason"] = "pool-boundary"
            print("FA_STATUS: FAILED pool-boundary", file=sys.stderr)
    result["attachments"] = attachments
    allowed = exhausted(attempts, plan, policy)
    result["paid_fallback_allowed"] = allowed
    if allowed:
        result["paid_fallback_note"] = ("allowed only when the task's OWN free route is exhausted "
                                        "AND the agent states a reason — exhaustion alone never "
                                        "permits paid")
    write_envelope(str(result_path), json.dumps(result))
    print(json.dumps(result))
    return {"ok": 0, "failed": 5, "decision_needed": 6}[status]


def _limiter_kind_env() -> None:
    """A dispatch is `dispatch` kind in the NVIDIA limiter ladder (the 600 s stream watchdog
    kills a stalled dispatch and loses all its work): within tier 0 it ranks ahead of
    interactive requests, never above aged tiers or manual lanes."""
    os.environ.setdefault("LA_LIMITER_KIND", "dispatch")


def main():
    _limiter_kind_env()
    res = parse_args(sys.argv[1:])
    out_path, mode, err = res
    if err:
        print(f"free-agent-tool.py: {err}", file=sys.stderr)
        return 2
    if mode == "help":
        print((__doc__ or "").strip())
        return 0
    if mode == "list":
        return list_order(os.environ)
    if mode == "release":
        return release_run_server(res.port, os.environ.get("CLAUDE_CODE_SESSION_ID"))
    if mode == "resume":
        return run_background(None, os.environ, res.run_dir, resume=True, extend=res.extend)
    if out_path is not None:
        parent = Path(out_path).expanduser().parent
        if not parent.is_dir():
            # Explicit overrides fail loudly: a FILE in a missing directory aborts with exit 2
            # BEFORE stdin is read or any dispatch is attempted.
            print(f"free-agent-tool.py: --out {out_path}: directory does not exist: {parent}\n{USAGE}",
                  file=sys.stderr)
            return 2
    try:
        input_data = json.loads(sys.stdin.read())
    except json.JSONDecodeError as e:
        print(json.dumps({"error": f"Invalid JSON input: {e}"}), file=sys.stderr)
        return 1
    if os.environ.get("FA_DISPATCH_ROUTING") == "role":
        return run_by_role(input_data, out_path=out_path)
    if mode == "background":
        return run_background(input_data, os.environ, res.run_dir)
    return run(input_data, os.environ, out_path=out_path)


if __name__ == "__main__":
    sys.exit(main())
