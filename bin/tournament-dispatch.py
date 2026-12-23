#!/usr/bin/env python3
"""tournament-dispatch.py — T3-1 Stage-A dispatch tournament for the local stack.

Direct-API smoke test of every on-disk model, one at a time, to rank them for the
operator / architect / reviewer / utility roles WITHOUT touching the verified operator
config. Dispatch = plain HTTP; no Claude Code, no interactive session — so this runs from
ANY shell (even a gateway session) as long as it can reach localhost.

WHAT IT DOES per model (Stage A, from Action Plan Part 1 §16 + Part 3 parser research):
  1. serve it (reuse if already up on --operator-port; else launch on --scratch-port)
  2. /v1/models identity
  3. plain "reply hello"  -> latency, output tokens, stop_reason, verbatim content
  4. forced tool call     -> does it emit STRUCTURED tool_calls? valid JSON args? (agent viability)
  5. streaming            -> does SSE deltas actually stream?
  6. 2nd turn             -> basic multi-turn continuation
  7. records load time + a memory snapshot
Then it KILLS what it launched (never the operator) and moves on.

SAFETY (safe to run unattended, watchable via CC Live):
  - memory preflight before each launch; ABORTS a load if free RAM < size + headroom.
  - bounded readiness (READY_TIMEOUT) and per-probe HTTP timeouts — never hangs.
  - large models (> LARGE_GB) are SKIPPED unless --include-large (Devstral-123B 66G / Scout 57G
    are both large AND parser-limited: Devstral needs upstream #631 [ARGS] which is ABSENT in
    our HEAD, so its tool probe is expected to degrade; Scout is dispatch-only via mlx_lm.server).
  - only kills PIDs it launched on --scratch-port; leaves the operator on --operator-port alone.
  - one model resident at a time on the scratch port (plus the untouched operator).

USAGE:
  tournament-dispatch.py                     # safe subset (<=LARGE_GB), reuse operator on 8000
  tournament-dispatch.py --only kat-coder    # one model
BACKENDS (per-candidate "serve" field): vllm (vllm-mlx), mlx_lm, rapid (Rapid-MLX —
  the primary session backend, version resolved live via _machine_rapid_bin), omlx (oMLX, Homebrew). The same weights may be entered twice
  under different aliases to A/B backends (qwen-3.6-operator vs qwen-3.6-operator-rapid).
  The engines do NOT share a serve contract: rapid takes a positional model ID resolved
  under an env-isolated HOME (no --model-dir), oMLX takes --model-dir + paged/hot cache
  flags. Each launch function mirrors its launcher's real invocation.
  tournament-dispatch.py --include-large      # also Devstral-123B + Scout (SUPERVISED — heavy)
  tournament-dispatch.py --scratch-port 8002  # where to launch non-operator models

Results -> ~/.claude/logs/tournament-<UTCdate>/results.{json,md}
Parser vocab (verified): auto,mistral,qwen,qwen3_coder,llama,hermes,harmony,gpt-oss,deepseek,
  kimi,granite,nemotron,xlam,functionary,gemma4,glm47,minimax.
"""
import argparse, json, os, re, shutil, signal, subprocess, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import fa_tls  # 0.54.0: one TLS choke point for every remote caller
import tournament_suite  # Stage B (--suite): frozen graded tasks + perf probe

HOME = os.path.expanduser("~")
VENV = f"{HOME}/.local-llm/bin"
MODELS_DIR = f"{HOME}/.models"
CONFIG_DIR = f"{HOME}/.claude/config"
LOG_BASE = f"{HOME}/.claude/logs/vllm"
READY_TIMEOUT = int(os.environ.get("TOURNEY_READY_TIMEOUT", "480"))
LARGE_GB = float(os.environ.get("TOURNEY_LARGE_GB", "40"))
HEADROOM_GB = 10.0  # required free RAM above a model's on-disk size before we launch it

# --- Model registry (dir, parsers, thinking, role hypothesis). serve: "vllm" | "mlx_lm" -------
# tool_parser / reasoning_parser choices come from Part 3's parser research; they are TEST
# CANDIDATES to confirm against raw output, not settled facts.
# The launcher's own MTP registration for Qwen3.8 (config.example.sh), so its tok/s is comparable
QWEN38_MTP = {"method": "mtp", "model": f"{HOME}/.models/Qwen3.8-27B-MTP-4bit", "num_speculative_tokens": 3,
              "disable_auto_k": False, "continuous_batching": False, "allow_dynamic_membership": False}

MODELS = [
    dict(alias="qwen-3.6-operator", dir="Qwen3.6-27B-UD-MLX-4bit", serve="vllm",
         tool_parser="qwen", reasoning_parser=None, thinking="false", role="operator (incumbent)"),
    dict(alias="qwen-3.6-8bit", dir="Qwen3.6-27B-8bit", serve="vllm",
         tool_parser="qwen", reasoning_parser=None, thinking="false", role="operator quality tier"),
    dict(alias="kat-coder", dir="KAT-Coder-V2.5-Dev-OptiQ-4bit", serve="vllm",
         tool_parser="qwen3_coder", reasoning_parser="qwen3", thinking="false",
         role="operator challenger (coding-specialised; tokenizer declares qwen3_coder)"),
    dict(alias="deepseek-r1-architect", dir="DeepSeek-R1-Distill-Qwen-32B-4bit", serve="vllm",
         tool_parser="qwen", reasoning_parser="deepseek_r1", thinking="true",
         role="architect/validator (reasoning; no structured tool_calls expected)"),
    dict(alias="devstral-123b", dir="Devstral-2-123B-Instruct-2512-4bit", serve="vllm",
         tool_parser="mistral", reasoning_parser=None, thinking="false", large=True,
         role="large reviewer (tool probe expected to DEGRADE — upstream #631 [ARGS] ABSENT here)"),
    dict(alias="llama-scout", dir="Llama-4-Scout-17B-16E-Instruct-4bit", serve="mlx_lm",
         tool_parser=None, reasoning_parser=None, thinking=None, large=True,
         role="utility (dispatch-only via mlx_lm.server; served under model-dir id)"),
    dict(alias="laguna-fast", dir="laguna-s2.1-oq4e-fast", serve="omlx",
         tool_parser=None, reasoning_parser=None, thinking="true", large=True,
         role="strongest local contender so far (118B MoE / 8B active; suspected thinking — "
              "the API route shows stray think-tags; parsers UNKNOWN, probe raw output)"),
    dict(alias="laguna-fast-rapid", dir="laguna-s2.1-oq4e-fast", serve="rapid",
         tool_parser=None, reasoning_parser=None, thinking="true", large=True,
         role="same weights on Rapid-MLX — the oQ4e quant is oMLX-flavoured, so whether rapid "
              "loads it at all is an OPEN question; a failed load is a finding (runtime "
              "doctrine: rapid-first for MLX unless proven incompatible)"),
    dict(alias="qwen-3.6-operator-rapid", dir="Qwen3.6-27B-UD-MLX-4bit", serve="rapid", field="qwen",
         tool_parser=None, rapid_parser="qwen3_coder_xml", reasoning_parser=None,
         thinking="false",
         role="the incumbent operator's weights on the Rapid-MLX backend — the vllm-vs-rapid "
              "backend A/B (rapid is the primary session backend); rapid_parser is a TEST "
              "CANDIDATE, not a settled fact"),
    dict(alias="qwen4-35b-a3b-ad4", dir="Qwen4-35B-A3B-MLX-AD-4bit", serve="rapid", field="qwen",
         tool_parser=None, rapid_parser="qwen3_coder_xml", reasoning_parser=None,
         thinking="false",
         role="Qwen4 MoE challenger (35B / 3B active, 35.6G mixed-precision AD-4bit, vision "
              "tower off under --no-mllm) — loads on rapid and passed Stage A 2026-12-11 "
              "(structured tool call via qwen3_coder_xml)"),
    # --- Qwen-family tournament field (2026-12, plan docs/superpowers/plans/2026-12-11-qwen-
    # family-tournament.md). Every model runs NON-thinking once, and every model whose template
    # has an enable_thinking switch ALSO runs thinking (see NO_TOGGLE in tests/test_tournament_models.py). rapid_parser qwen3_coder_xml is a TEST CANDIDATE for all of them.
    *[dict(serve="rapid", field="qwen", tool_parser=None, reasoning_parser=None,
           **{"rapid_parser": "qwen3_coder_xml", **e}) for e in (
        dict(alias="qwen-3.6-27b-think", dir="Qwen3.6-27B-UD-MLX-4bit", thinking="true",
             role="Qwen3.6 27B dense, thinking mode (registered as qwen-3.6-thinking)"),
        dict(alias="qwen36-35b-a3b", dir="Qwen3.6-35B-A3B-4bit", thinking="false",
             role="Qwen3.6 35B-A3B MoE (3B active) — direct predecessor of Qwen4-35B-A3B"),
        dict(alias="qwen36-35b-a3b-text", dir="qwen36-35b-a3b-mlx4-text", thinking="false",
             role="Qwen3.6 35B-A3B text-only tower extraction — control vs the full checkpoint"),
        dict(alias="qwen38-27b", dir="Qwen3.8-27B-4bit", thinking="false", rapid_spec=QWEN38_MTP,
             role="Qwen3.8 27B dense + MTP draft — current operator (qwen-3.8-operator)"),
        dict(alias="qwen38-27b-think", dir="Qwen3.8-27B-4bit", thinking="true", rapid_spec=QWEN38_MTP,
             role="Qwen3.8 27B dense + MTP, thinking — current reasoner (qwen-3.8-thinking)"),
        dict(alias="qwen4-35b-a3b-ad4-think", dir="Qwen4-35B-A3B-MLX-AD-4bit", thinking="true",
             role="Qwen4 35B-A3B, thinking mode — reasoner challenger"),
        dict(alias="qwen-agentworld", dir="qwen-agentworld-4bit", thinking="false",
             role="Qwen AgentWorld 35B-A3B fine-tune (agentic/world-model)"),
        dict(alias="kat-coder-rapid", dir="KAT-Coder-V2.5-Dev-OptiQ-4bit", thinking="false",
             role="KAT-Coder V2.5 OptiQ-4bit (Qwen3.5-MoE coding fine-tune) — preferred session model"),
        dict(alias="kat-6bit-xl", dir="kat-v2.5-6bit-xl", thinking="false",
             role="KAT-Coder V2.5 6-bit XL — precision rung above the OptiQ-4bit"),
        dict(alias="ornith-1.5", dir="Ornith-1.5-35B-A3B-MLX-4bit", thinking="false",
             role="Ornith 1.5 35B-A3B (Qwen3.5-MoE fine-tune)"),
        dict(alias="agents-a1-kimi", dir="agents-a1-kimi-bf16", thinking="false",
             role="agents-a1 ~8B dense bf16 (Qwen3.5-text fine-tune) — small/fast control"),
        dict(alias="ternary-bonsai-27b", dir="Ternary-Bonsai-27B-mlx-2bit", thinking="false",
             role="Ternary Bonsai 27B 2-bit (Qwen3.5 dense) — extreme-quant control; a load "
                  "failure on rapid is a finding"),
        # thinking variants of every remaining toggleable model (template has enable_thinking): whether a
        # model does better with or without reasoning is measured per model, never assumed
        dict(alias="qwen36-35b-a3b-think", dir="Qwen3.6-35B-A3B-4bit", thinking="true",
             role="Qwen3.6 35B-A3B MoE, thinking mode"),
        dict(alias="qwen36-35b-a3b-text-think", dir="qwen36-35b-a3b-mlx4-text", thinking="true",
             role="Qwen3.6 35B-A3B text-only extraction, thinking mode"),
        dict(alias="qwen-agentworld-think", dir="qwen-agentworld-4bit", thinking="true",
             role="Qwen AgentWorld 35B-A3B fine-tune, thinking mode"),
        dict(alias="kat-coder-rapid-think", dir="KAT-Coder-V2.5-Dev-OptiQ-4bit", thinking="true",
             role="KAT-Coder V2.5 OptiQ-4bit, thinking mode"),
        dict(alias="kat-6bit-xl-think", dir="kat-v2.5-6bit-xl", thinking="true",
             role="KAT-Coder V2.5 6-bit XL, thinking mode"),
        dict(alias="ornith-1.5-think", dir="Ornith-1.5-35B-A3B-MLX-4bit", thinking="true",
             role="Ornith 1.5 35B-A3B, thinking mode"),
        dict(alias="agents-a1-kimi-think", dir="agents-a1-kimi-bf16", thinking="true",
             role="agents-a1 ~8B dense bf16, thinking mode (Rapid refuses this checkpoint: a load failure is the finding)"),
        dict(alias="ternary-bonsai-27b-think", dir="Ternary-Bonsai-27B-mlx-2bit", thinking="true",
             role="Ternary Bonsai 27B 2-bit, thinking mode"),
        dict(alias="qwen3-coder-next", dir="Qwen3-Coder-Next-4bit", thinking="false", large=True,
             rapid_mem_gb=72, role="Qwen3-Coder-Next 80B-A3B (2026-02) coding-agent specialist"),
        dict(alias="qwen3-next-80b-think", dir="Qwen3-Next-80B-A3B-Thinking-4bit", thinking="true",
             large=True, rapid_mem_gb=72,
             rapid_parser="qwen3",  # it writes <tool_call>{json}</tool_call>; qwen3_coder_xml recorded 0 calls (2026-12-17)
             role="Qwen3-Next 80B-A3B Thinking (2025-09) — the large, older reasoner"),
    )],
]

def now(): return time.monotonic()
def utcstamp(): return datetime.now(timezone.utc).strftime("%Y%m%d")
def runstamp(): return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def results_dirname(suite: bool) -> str:
    """Time-carrying (a second same-day run must not overwrite the first run's results.json)."""
    return f"{HOME}/.claude/logs/tournament-{runstamp()}" + ("-suite" if suite else "")

def _machine_rapid_bin():
    """The machine's Rapid binary exactly as the launchers resolve it (live-config pin, else the
    newest HEALTHY install) — asked of config-lib.sh, never a version hardcoded here (this file
    defaulted to a dead rapid-mlx-0.16.1 until 0.49.0)."""
    lib = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "config", "config-lib.sh")
    out = subprocess.run(["bash", "-c", 'source "$1" >/dev/null 2>&1; la_load_config >/dev/null 2>&1; '
                          'printf %s "$LA_RAPID_BIN"', "_", lib], capture_output=True, text=True)
    if not out.stdout.strip():
        sys.exit("tournament-dispatch: no healthy Rapid-MLX found (set LA_TOURNEY_RAPID_BIN or install one)")
    return out.stdout.strip()

def free_ram_gb():
    """Approx free (free + inactive + speculative) RAM in GB via vm_stat."""
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = 4096
        m = re.search(r"page size of (\d+)", out)
        if m: page = int(m.group(1))
        def pages(label):
            mm = re.search(rf"{label}:\s+(\d+)", out)
            return int(mm.group(1)) if mm else 0
        free = (pages("Pages free") + pages("Pages inactive") + pages("Pages speculative")) * page
        return free / 1e9
    except Exception:
        return -1.0

def dir_size_gb(path):
    try:
        out = subprocess.run(["du", "-sk", path], capture_output=True, text=True, timeout=60).stdout
        return int(out.split()[0]) / 1e6
    except Exception:
        return 0.0

def http_json(url, payload=None, timeout=60, stream=False):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if data else "GET")
    t0 = now()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=fa_tls.client_context()) as r:
            if stream:
                chunks = 0
                for line in r:
                    if line.strip().startswith(b"data:"):
                        chunks += 1
                        if chunks >= 3:  # enough to prove streaming
                            break
                return {"_stream_chunks": chunks}, now() - t0
            body = r.read().decode(errors="ignore")
            return json.loads(body), now() - t0
    except urllib.error.HTTPError as e:
        return {"_http_error": e.code, "_body": e.read().decode(errors="ignore")[:300]}, now() - t0
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}"[:300]}, now() - t0

def models_up(port):
    d, _ = http_json(f"http://localhost:{port}/v1/models", timeout=4)
    if isinstance(d, dict) and "data" in d:
        return [m.get("id") for m in d["data"]]
    return None

def wait_ready(port, timeout, logf=None, proc=None):
    """Poll /v1/models until it answers. A launched server that has already EXITED (Rapid refuses
    a model with no loader within seconds) is not waited out: one last probe, then give up."""
    deadline = now() + timeout
    while now() < deadline:
        ids = models_up(port)
        if ids:
            return ids
        if proc is not None and proc.poll() is not None:
            return models_up(port) or None
        time.sleep(2)
    return None

def launch_vllm(m, port):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(LOG_BASE), exist_ok=True)
    cfg = f"{CONFIG_DIR}/tourney_{port}.yaml"
    mdir = f"{MODELS_DIR}/{m['dir']}"
    with open(cfg, "w") as f:
        f.write("manager:\n  memory_budget_gb: 48\nmodels:\n"
                f'  - name: "{m["alias"]}"\n    path: "{mdir}"\n'
                f"    max_model_len: 32768\n    kv_cache_quantization_level: 4\n")
    args = [f"{VENV}/vllm-mlx", "serve", "--models-config", cfg, "--port", str(port),
            "--enable-auto-tool-choice", "--tool-call-parser", m["tool_parser"]]
    if m.get("reasoning_parser"):
        args += ["--reasoning-parser", m["reasoning_parser"]]
    env = dict(os.environ, VLLM_MLX_SIMPLE_ENGINE_LOCK_ADMISSION="wait",
               VLLM_MLX_ENABLE_THINKING=str(m.get("thinking") or "false"))
    logf = f"{LOG_BASE}_tourney_{port}.log"
    with open(logf, "w") as lf:
        p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, env=env,
                             start_new_session=True)
    return p, logf

def launch_mlx_lm(m, port):
    os.makedirs(os.path.dirname(LOG_BASE), exist_ok=True)
    mdir = f"{MODELS_DIR}/{m['dir']}"
    args = [f"{VENV}/python", "-m", "mlx_lm", "server", "--model", mdir,
            "--host", "127.0.0.1", "--port", str(port), "--max-tokens", "4096"]
    logf = f"{LOG_BASE}_tourney_{port}.log"
    with open(logf, "w") as lf:
        p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
    return p, logf

RAPID_DEFAULT_TIMEOUT_S = 1800   # `rapid-mlx serve --timeout` default (verified in its --help, 1.1.8)

def launch_rapid(m, port, request_timeout_s=None):
    """Rapid-MLX (the primary session backend). OWN serve CLI — positional model ID
    resolved under an env-isolated HOME with a symlinked view, NOT --model-dir (the oMLX
    flags do not exist here). Mirrors launch-claude-agent-rapid-auto.sh's invocation with
    the launcher's cache defaults: 16384 MB prefix cache / 8 hybrid entries / 32 GB resident
    (raised to 48 to match the vllm memory budget — models here are bigger than the
    classifier). --no-reasoning-parser is passed ALWAYS so reasoning stays in the visible
    content — the tournament OBSERVES raw reasoning rather than parsing it away. Caveat
    carried from the local stack: --cache-memory-mb does not bound Metal pressure."""
    rbin = os.environ.get("LA_TOURNEY_RAPID_BIN") or _machine_rapid_bin()
    # 0.49.0: the env override gets the same health gate as every other binary route — a
    # set-but-dead LA_TOURNEY_RAPID_BIN must abort naming it, never launch and stall at readiness
    lib = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "config", "config-lib.sh")
    chk = subprocess.run(["bash", "-c", 'source "$1" >/dev/null 2>&1; la_backend_bin_health "$2"',
                          "_", lib, rbin], capture_output=True, text=True)
    if chk.returncode != 0:
        sys.exit(f"tournament-dispatch: LA_TOURNEY_RAPID_BIN={rbin} cannot run "
                 f"({(chk.stderr or '').strip()}); unset it or repair the venv")
    mdir = os.path.realpath(f"{MODELS_DIR}/{m['dir']}")
    runtime = f"{CONFIG_DIR}/tourney_{port}_rapid"
    serve_root = f"{runtime}/serve"
    for d in (serve_root, f"{runtime}/hf", f"{runtime}/tmp"):
        os.makedirs(d, exist_ok=True)
    view = f"{serve_root}/{m['alias']}"
    if not os.path.lexists(view):
        os.symlink(mdir, view)
    args = [rbin, "--no-telemetry", "serve", m["alias"],
            "--served-model-name", m["alias"],
            "--host", "127.0.0.1", "--port", str(port), "--log-level", "INFO",
            "--max-num-seqs", "2", "--max-concurrent-requests", "2",
            "--enable-prefix-cache", "--prefix-cache-index", "radix",
            "--cache-memory-mb", "16384",
            "--hybrid-cache-entries", "8",
            "--idle-cache-clear-seconds", "0", "--response-cache-entries", "0",
            # per-entry overrides: an 80B (44.9G weights) does not fit a 48G resident budget,
            # and an MTP-drafted model must be timed WITH its draft, as the launcher serves it
            "--resident-memory-limit-gb", str(m.get("rapid_mem_gb", 48)),
            "--no-mllm", "--pflash", "off",
            "--pin-system-prompt", "--relocate-mid-conversation-system"]
    args += (["--speculative-config", json.dumps(m["rapid_spec"])] if m.get("rapid_spec")
             else ["--no-spec-decode"])
    if m.get("rapid_parser"):
        args += ["--enable-auto-tool-choice", "--tool-call-parser", m["rapid_parser"]]
    if m.get("thinking") != "true":
        args += ["--no-thinking"]
    args += ["--no-reasoning-parser"]
    # Rapid answers HTTP 504 at ITS OWN request timeout whatever the client allows (3 long-thinking tasks died at
    # exactly 1800 s with a 3600 s client timeout): a caller that needs longer asks for it; never shorten the default.
    if request_timeout_s and request_timeout_s > RAPID_DEFAULT_TIMEOUT_S:
        args += ["--timeout", str(int(request_timeout_s))]
    env = dict(os.environ, HOME=runtime, XDG_CACHE_HOME=f"{runtime}/.cache",
               HF_HOME=f"{runtime}/hf", TMPDIR=f"{runtime}/tmp",
               PYTHONUNBUFFERED="1", RAPID_MLX_TELEMETRY="0",
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    logf = f"{LOG_BASE}_tourney_{port}.log"
    with open(logf, "w") as lf:
        p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, env=env,
                             start_new_session=True, cwd=serve_root)
    return p, logf

def launch_omlx(m, port):
    """oMLX (Homebrew binary; own CLI: --model-dir + paged/hot cache + --base-path runtime
    root). Minimal scratch configuration — engine defaults for cache sizing, isolated
    runtime root + scratch paged-SSD cache so tournament runs never touch the operator's
    100 GB shared cache ceiling. Mirrors launch-claude-agent-omlx.sh's invocation."""
    obin = os.environ.get("LA_TOURNEY_OMLX_BIN", "/opt/homebrew/bin/omlx")
    mdir = os.path.realpath(f"{MODELS_DIR}/{m['dir']}")
    runtime = f"{CONFIG_DIR}/tourney_{port}_omlx"
    base = f"{runtime}/base"
    cache = f"{runtime}/paged-ssd"
    for d in (base, cache):
        os.makedirs(d, exist_ok=True)
    args = [obin, "serve",
            "--base-path", base,
            "--model-dir", mdir,
            "--no-hf-cache",
            "--host", "127.0.0.1", "--port", str(port),
            "--log-level", "info",
            "--max-concurrent-requests", "2",
            "--memory-guard", "balanced",
            "--paged-ssd-cache-dir", cache,
            "--initial-cache-blocks", "256"]
    logf = f"{LOG_BASE}_tourney_{port}.log"
    with open(logf, "w") as lf:
        p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT,
                             start_new_session=True)
    return p, logf

def _meta_dir():
    d = os.environ.get("FA_HOTSWAP_META_DIR") or os.path.expanduser(
        "~/.claude/logs/local-agents-configs")
    os.makedirs(d, exist_ok=True)
    return d


def write_server_meta(port, pid):
    """R3.6: record the launched server's pid where server_holders.py reclaim/stop look for
    it, so a SIGKILLed tournament's server is still reclaimable by recorded pid."""
    with open(os.path.join(_meta_dir(), f"server_{port}.meta"), "w") as f:
        f.write(f"backend=tournament\npid={pid}\n")


def kill_port(port):
    try:
        out = subprocess.run(["lsof", "-t", f"-i:{port}", "-sTCP:LISTEN"],
                             capture_output=True, text=True, timeout=8).stdout.split()
        for pid in out:
            try: os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
            except Exception:
                try: os.kill(int(pid), signal.SIGKILL)
                except Exception: pass
    except Exception:
        pass

def probe_model(alias, port, model_id, is_reasoner=False):
    """Run the Stage-A probe suite against a served model. Returns a result dict."""
    r = {"identity": model_id}
    # 3. plain hello
    d, lat = http_json(f"http://localhost:{port}/v1/chat/completions", {
        "model": model_id, "max_tokens": 64,
        "messages": [{"role": "user", "content": "Reply with only the single word: hello"}]}, timeout=120)
    if "choices" in d:
        ch = d["choices"][0]
        r["hello"] = {"latency_s": round(lat, 2),
                      "out_tokens": d.get("usage", {}).get("completion_tokens"),
                      "stop_reason": ch.get("finish_reason"),
                      "content": (ch["message"].get("content") or "")[:120]}
    else:
        r["hello"] = {"latency_s": round(lat, 2), "error": d}
    # 4. forced tool call
    d, lat = http_json(f"http://localhost:{port}/v1/chat/completions", {
        "model": model_id, "max_tokens": 256,
        "messages": [{"role": "user", "content": "What is 17*23? Use the multiply tool."}],
        "tools": [{"type": "function", "function": {"name": "multiply",
                   "parameters": {"type": "object", "properties": {
                       "a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]}}}],
        "tool_choice": "auto"}, timeout=120)
    tc = {"latency_s": round(lat, 2)}
    if "choices" in d:
        ch = d["choices"][0]
        calls = (ch.get("message") or {}).get("tool_calls")
        tc["finish_reason"] = ch.get("finish_reason")
        if calls:
            fn = calls[0].get("function", {})
            args_ok = False
            try: args_ok = isinstance(json.loads(fn.get("arguments") or "{}"), dict)
            except Exception: pass
            tc["structured_tool_call"] = True
            tc["fn_name"] = fn.get("name")
            tc["args_valid_json"] = args_ok
            tc["args"] = (fn.get("arguments") or "")[:80]
        else:
            tc["structured_tool_call"] = False
            tc["content_leak"] = (ch.get("message", {}).get("content") or "")[:120]
    else:
        tc["error"] = d
    r["tool_call"] = tc
    # 5. streaming
    d, lat = http_json(f"http://localhost:{port}/v1/chat/completions", {
        "model": model_id, "max_tokens": 32, "stream": True,
        "messages": [{"role": "user", "content": "Count: one two three"}]}, timeout=60, stream=True)
    r["streaming"] = {"streamed_chunks": d.get("_stream_chunks") if isinstance(d, dict) else None,
                      "ok": bool(isinstance(d, dict) and d.get("_stream_chunks"))}
    # 6. 2nd turn
    d, lat = http_json(f"http://localhost:{port}/v1/chat/completions", {
        "model": model_id, "max_tokens": 64,
        "messages": [{"role": "user", "content": "My name is Sam."},
                     {"role": "assistant", "content": "Hi Sam."},
                     {"role": "user", "content": "What is my name? One word."}]}, timeout=120)
    if "choices" in d:
        r["turn2"] = {"latency_s": round(lat, 2),
                      "content": (d["choices"][0]["message"].get("content") or "")[:80]}
    else:
        r["turn2"] = {"error": d}
    return r

SUITE_TASKS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "config",
                           "tournament-suite", "tasks.json")


def run_one(m, operator_port, scratch_port, suite=False, perf_runs=3, rerun=None, tasks_path=SUITE_TASKS):
    res = {"alias": m["alias"], "dir": m["dir"], "role": m["role"],
           "tool_parser": m["tool_parser"], "reasoning_parser": m.get("reasoning_parser")}
    mdir = f"{MODELS_DIR}/{m['dir']}"
    if not os.path.isdir(mdir):
        res["status"] = "MISSING_ON_DISK"; return res
    # reuse operator if it's the one already up on operator_port
    op_ids = models_up(operator_port)
    reuse = op_ids and (m["alias"] in op_ids)
    if reuse:
        res["status"] = "reused_operator_port"; res["port"] = operator_port
        res["mem_free_gb_before"] = round(free_ram_gb(), 1)
        res.update(probe_model(m["alias"], operator_port, m["alias"]))
        return res
    # memory preflight
    size = dir_size_gb(mdir)
    free = free_ram_gb()
    res["size_gb"] = round(size, 1); res["mem_free_gb_before"] = round(free, 1)
    if free >= 0 and free < size + HEADROOM_GB:
        res["status"] = f"SKIPPED_low_memory (free {free:.0f}G < need {size + HEADROOM_GB:.0f}G)"
        return res
    kill_port(scratch_port); time.sleep(1)
    t0 = now()
    try:
        if m["serve"] == "mlx_lm":
            p, logf = launch_mlx_lm(m, scratch_port)
            expect_id = mdir
        elif m["serve"] == "rapid":
            p, logf = (launch_rapid(m, scratch_port, request_timeout_s=rerun["timeout_s"]) if rerun
                       else launch_rapid(m, scratch_port))
            expect_id = m["alias"]
        elif m["serve"] == "omlx":
            p, logf = launch_omlx(m, scratch_port)
            expect_id = m["alias"]
        else:
            p, logf = launch_vllm(m, scratch_port)
            expect_id = m["alias"]
        write_server_meta(scratch_port, p.pid)   # R3.6: reclaimable by recorded pid after a crash
        ids = wait_ready(scratch_port, READY_TIMEOUT, logf, p)
        res["load_time_s"] = round(now() - t0, 1)
        if not ids:
            res["status"] = "FAILED_to_start"
            try: res["log_tail"] = open(logf).read()[-600:]
            except Exception: pass
            kill_port(scratch_port); return res
        res["status"] = "tested"; res["port"] = scratch_port; res["served_ids"] = ids
        model_id = expect_id if expect_id in ids else ids[0]
        res.update(probe_model(m["alias"], scratch_port, model_id,
                               is_reasoner=bool(m.get("reasoning_parser"))))
        if suite and rerun:  # targeted re-run of budget cut-offs: named tasks only, the bigger budget, no perf
            res["suite"] = tournament_suite.run_suite(scratch_port, model_id, tasks_path, max_tokens=rerun["max_tokens"],
                                                      timeout_s=rerun["timeout_s"], only=rerun["tasks"])
            res["rerun_budget"] = {"max_tokens": rerun["max_tokens"], "timeout_s": rerun["timeout_s"]}
        elif suite:  # Stage B while the server is still up; a thinking run needs room to finish thinking
            res["suite"] = tournament_suite.run_suite(
                scratch_port, model_id, tasks_path,
                max_tokens=16384 if m.get("thinking") == "true" else 4096,
                timeout_s=1200 if m.get("thinking") == "true" else 300)  # 16K tokens at ~15 tok/s must fit
            res["perf"] = tournament_suite.perf_probe_repeated(scratch_port, model_id, p.pid, runs=perf_runs)
    finally:
        kill_port(scratch_port); time.sleep(2)
    return res

def verdict(res):
    """One-line human verdict from the probe results."""
    if res.get("status", "").startswith(("SKIPPED", "MISSING", "FAILED")):
        return res["status"]
    tc = res.get("tool_call", {})
    tv = "tools:OK" if tc.get("structured_tool_call") and tc.get("args_valid_json") else \
         ("tools:NONE" if tc.get("structured_tool_call") is False else "tools:?")
    hv = res.get("hello", {})
    hl = f'{hv.get("latency_s","?")}s/{hv.get("out_tokens","?")}tok' if "latency_s" in hv else "hello:err"
    sv = "stream:OK" if res.get("streaming", {}).get("ok") else "stream:?"
    line = f'{tv}  {hl}  {sv}  load {res.get("load_time_s","reuse")}s'
    if "suite" in res:
        cats = res["suite"]["by_category"]
        line += "  suite:" + " ".join(f"{c}={v:.2f}" for c, v in cats.items())
        ok = [r for r in res.get("perf", []) if r.get("decode_tok_s")]
        if ok:
            line += f"  {ok[0]['decode_tok_s']}tok/s@{ok[0]['ctx'] // 1024}K"
    return line

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="alias to run alone")
    ap.add_argument("--field", help="run only entries tagged with this field (e.g. qwen)")
    ap.add_argument("--include-large", action="store_true", help="also run >%.0fG models (supervised)" % LARGE_GB)
    ap.add_argument("--operator-port", type=int, default=8000)
    ap.add_argument("--scratch-port", type=int, default=8001)
    ap.add_argument("--suite", action="store_true",
                    help="also run Stage B: the frozen graded task set + perf probe (results dir gets -suite)")
    ap.add_argument("--perf-runs", type=int, default=3,
                    help="with --suite: repeat the perf probe N times per model, report median + range (default 3)")
    ap.add_argument("--tasks", help="with --suite: re-run ONLY these comma-separated task ids (budget cut-offs); "
                    "needs --rerun-max-tokens and --rerun-timeout, skips the perf probe")
    ap.add_argument("--rerun-max-tokens", type=int, help="max_tokens for a --tasks re-run (the original cut-off was 16384)")
    ap.add_argument("--rerun-timeout", type=int, help="per-request timeout seconds for a --tasks re-run")
    ap.add_argument("--tasks-file", help="run the suite from THIS frozen tasks file instead of the default "
                    "config/tournament-suite/tasks.json (e.g. suite v2); its sha256 becomes the run's suite identity")
    a = ap.parse_args()
    tasks_path = SUITE_TASKS
    if a.tasks_file:
        if not os.path.isfile(a.tasks_file):
            sys.exit(f"tournament-dispatch: --tasks-file does not exist: {a.tasks_file}")
        tasks_path = a.tasks_file
    rerun = None
    if a.tasks is not None:
        if not (a.suite and a.rerun_max_tokens and a.rerun_timeout):
            sys.exit("tournament-dispatch: --tasks needs --suite, --rerun-max-tokens and --rerun-timeout "
                     "(without a bigger budget it would just repeat the same cut-off)")
        ids = [t.strip() for t in a.tasks.split(",") if t.strip()]
        if not ids:
            sys.exit(f"tournament-dispatch: --tasks has no task ids ({a.tasks!r})")
        rerun = dict(tasks=set(ids), max_tokens=a.rerun_max_tokens, timeout_s=a.rerun_timeout)

    # R3.6: the tournament holds the scratch port for its whole run (`run`); a SIGKILLed
    # tournament leaves a dead holder that the next reclaim drops, stopping the server via
    # the meta pid written at each launch. Released at exit without --stop — kill_port in
    # run_one's finally already stopped the last candidate.
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import atexit as _atexit
    import server_holders as _sh
    _hold = _sh.add(a.scratch_port, "run", os.getpid())
    _atexit.register(_sh.release, a.scratch_port, _hold)

    outdir = results_dirname(a.suite)
    os.makedirs(outdir, exist_ok=True)
    sel = [m for m in MODELS if (not a.only or m["alias"] == a.only)]
    if a.field:
        sel = [m for m in sel if m.get("field") == a.field]
    if not a.include_large:
        sel = [m for m in sel if not m.get("large")]

    print(f"# Tournament (Stage A) — {datetime.now(timezone.utc).isoformat()}")
    print(f"  operator-port={a.operator_port} scratch-port={a.scratch_port} "
          f"large={'included' if a.include_large else 'skipped'}  free RAM {free_ram_gb():.0f}G")
    results = []
    for m in sel:
        print(f"\n--- {m['alias']} ({m['role']}) ---", flush=True)
        r = run_one(m, a.operator_port, a.scratch_port, suite=a.suite, perf_runs=a.perf_runs, rerun=rerun,
                    tasks_path=tasks_path)
        r["verdict"] = verdict(r)
        print(f"  => {r['verdict']}", flush=True)
        results.append(r)
        json.dump(results, open(f"{outdir}/results.json", "w"), indent=2)

    # markdown summary
    with open(f"{outdir}/results.md", "w") as f:
        f.write(f"# Local model tournament — Stage A ({utcstamp()} UTC)\n\n")
        f.write("| alias | role | verdict |\n|---|---|---|\n")
        for r in results:
            f.write(f"| {r['alias']} | {r['role']} | {r['verdict']} |\n")
        f.write("\n## Full probe detail\n```json\n")
        f.write(json.dumps(results, indent=2))
        f.write("\n```\n")
    print(f"\nResults: {outdir}/results.{{json,md}}")

if __name__ == "__main__":
    main()
