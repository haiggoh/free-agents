#!/usr/bin/env python3
"""session_picker.py — the Textual front end of the Free Agents session picker.

Renders session_picker_model screens and forwards keys to them; all behaviour (which rows
exist, what a key does, what argv a launch uses) lives in the model, so the tests there are
the contract. This file owns only terminal concerns:

  * arrows move the highlight; Enter/Right on a group header expands it (closing the
    previous one), Left collapses; Enter on a row activates it;
  * a child program (a session, the key wizard, the runtime manager, the downloader) gets
    the NORMAL terminal via App.suspend() and the picker resumes the SAME screen, with the
    same selection and settings, when the child exits — success or failure alike;
  * mouse clicks select/activate rows when the terminal reports them (optional; the
    keyboard is always sufficient).

Invoked through the bin/session-picker wrapper (never by typing a python path):
  session-picker [home|local|remote|lowkey|download|rate-limiter] [--include-trials]
                 [--exclude-trials] [--local-capable-shown] [--show-old] [--help]
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))

import emoji_constants as ec  # noqa: E402
import session_menu_state as sms  # noqa: E402
import cloud_session_env as cse  # noqa: E402
import session_picker_model as m  # noqa: E402

try:
    from rich.cells import cell_len
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Vertical
    from textual.message import Message
    from textual.screen import ModalScreen
    from textual.widgets import Input, OptionList, Static
    from textual.widgets.option_list import Option
except ImportError:  # pragma: no cover - the wrapper checks first; keep a clear message anyway
    sys.stderr.write("session-picker: the UI needs its venv — run install/setup-session-picker.sh\n")
    sys.exit(3)

from textual.css.query import NoMatches

# Apple Terminal compatibility: suppress DECRQM 2048 query that causes stray 'p'
# Only activates when TERM_PROGRAM=Apple_Terminal on Unix-like systems
try:
    from session_picker_terminal import get_driver_class
    _DRIVER_CLASS = get_driver_class()
except ImportError:
    _DRIVER_CLASS = None

# Loading indicator delay threshold (200ms) - applies to LAZY LOADING operations only
# (e.g., model list loading). Startup shows loading immediately with NO delay.
LOADING_INDICATOR_DELAY_S = 0.2

# Loading animation frames/dots/label live in the MODEL (session_picker_model) since 0.50.8 —
# the per-group catalog placeholder renders there and must share this exact animation.
# Aliased here so the app's own labels (status line, startup policy) keep one source.
LOADING_FRAMES = m.LOADING_FRAMES
# One beat = 0.4 s: the hourglass flips every 2 beats (0.8 s) and the dots grow . .. ... every
# beat. At 0.15 s the two hourglass glyphs (nearly identical at terminal size) blurred into
# one, so the animation looked static (measured: frames did alternate; user saw no motion).
LOADING_INTERVAL = 0.4
LOADING_DOTS = m.LOADING_DOTS
loading_label = m.loading_label

REPO = BIN.parent
NO_COLOR = bool(os.environ.get("NO_COLOR"))

# Import emoji constants from config/emoji.sh (single source of truth)
import emoji_constants as ec

# --- inventories (read-only; never eval shell) ---------------------------------------------
def _run(cmd, timeout=60, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)


def load_local_models() -> list[m.LocalModel]:
    # The on-disk registry (csl --inventory) is the model list. 0.23.0 replaced it with
    # load-profile-models.py, which holds only a few hand-declared profiles, maps every one of
    # them to the first "operator" alias, and was run under bash (so it always failed into this
    # path anyway). Profile-aware discovery is tracked as its own work item, not done here.
    csl = os.environ.get("CSL_SELF") or str(BIN / "csl")
    r = _run(["bash", csl, "--inventory"])
    models = []
    missing = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if parts and parts[0] == "#missing":
            # Registered, weights gone (csl reports "#missing<TAB>alias<TAB>subdir"): not
            # launchable, collected for the once-per-session cleanup offer.
            if len(parts) >= 2 and parts[1] and parts[1] not in missing:
                missing.append(parts[1])
            continue
        if len(parts) >= 4 and parts[0]:
            auto = parts[3] == "auto-scanned"
            models.append(m.LocalModel(alias=parts[0], backend=parts[1], effort=parts[2],
                                       roles=parts[3], family=parts[4] if len(parts) > 4 else "",
                                       auto_scanned=auto,
                                       folder=(parts[4] if auto and len(parts) > 4 else ""),
                                       # 2026-11-22 hotfix: columns 6-7; absent on older csl
                                       context=(int(parts[5]) if len(parts) > 6 and parts[5].isdigit() else None),
                                       subdir=(parts[6] if len(parts) > 6 else "")))
    # REPLACE, never append: the inventory is loaded more than once per picker run (startup
    # prefetch, then again after a registration), and appending double-counted every model.
    MISSING_MODELS[:] = missing
    return models


# Filled by load_local_models() from the "#missing" inventory rows; read once by the picker.
MISSING_MODELS: list[str] = []


def auto_sync_registry(models) -> str:
    """Local screen's "auto-sync" ON: register every on-disk unregistered model and move
    every registered-but-missing one to the removed list, without asking (OFF = the panels).

    Uses the same csl subcommands as the panels (each backs the registry up first). Returns the
    status note to show, "" when there was nothing to do. Runs in the loader thread."""
    csl = os.environ.get("CSL_SELF") or str(BIN / "csl")
    new = [x for x in models if x.auto_scanned]
    gone = list(MISSING_MODELS)
    if not new and not gone:
        return ""
    # 0.50.1: ONE batched call — the per-model loop spawned a full bash+config+python per
    # model (the same class as the 2026-10-29 roster fix: ~255 spawns, ~9 s).
    registered, failed = 0, []
    if new:
        r = _run([csl, "--register-models", *[x.folder or x.alias for x in new]])
        if r.returncode == 0:
            registered = len(new)
        else:
            failed = [x.alias for x in new]
    moved = 0
    if gone:
        r = _run([csl, "--unregister-models", *gone])
        if r.returncode == 0:
            moved = len(gone)
        else:
            failed += gone
    note = f"auto-synced the registry: registered {registered}, moved {moved} missing"
    return note + (f"; failed: {', '.join(failed)}" if failed else "")


def load_remote_agents() -> list[m.RemoteAgent]:
    rs = os.environ.get("CSL_REMOTE_LAUNCHER") or str(BIN / "remote-session.sh")
    r = _run(["bash", rs, "--inventory"])
    agents = []
    for line in r.stdout.splitlines():
        p = line.split("\t")
        if len(p) in (6, 7, 8):  # 7th column (broken) arrived with 0.21.9, 8th (model id) with 0.37.0
            agents.append(m.RemoteAgent(p[0], p[1], p[2], p[3], local_capable=p[4] == "1",
                                        has_key=p[5] == "1", broken=len(p) >= 7 and p[6] == "1",
                                        model_id=p[7] if len(p) == 8 else ""))
    # 0.62.0 C8/C10: attach the provider-limits facts (context / max_output) to each row
    _attach_limits_facts(agents)
    return agents


def _attach_limits_facts(agents) -> None:
    """Attach context / max_output to each roster row from Limits.model() — snapshot plus the
    RUNTIME layers (HF cache, roster window). Cache-only: a render never waits on the network.
    Re-run after a roster warm-up so the filter and infobox see the freshly fetched facts."""
    try:
        import provider_limits as _pl
        _limits = _pl.load()
        for a in agents:
            f = _limits.model(a.provider, a.model_id) if a.model_id else None
            if f is not None:
                a.context = f.context
                a.max_output = f.max_output
    except Exception:
        pass                                    # facts are an aid, never a launch blocker


def _roster_warm_groups(agents) -> dict:
    """{provider: [model ids]} for the roster rows' HF warm-up (fix/runtime-model-facts, F4: the
    warm-up used to run only when a provider's live CATALOG was opened, so the roster aliases
    people actually launch never gained context). HF-shaped ids only ("owner/name"), each once,
    roster order kept."""
    groups: dict = {}
    for a in agents:
        mid = getattr(a, "model_id", "") or ""
        prov = getattr(a, "provider", "") or ""
        if "/" not in mid or not prov:
            continue
        ids = groups.setdefault(prov, [])
        if mid not in ids:
            ids.append(mid)
    return groups


_FOOTPRINT = None


def _footprint():
    global _FOOTPRINT
    if _FOOTPRINT is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("estimate_model_footprint",
                                                      BIN / "estimate-model-footprint.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FOOTPRINT = mod
    return _FOOTPRINT


_VERDICT_MEMO: dict = {}


def _memoized_verdict(name, model_id, compute):
    """One verdict per (kind, model id) per session.

    The estimator reads its cache files from disk on EVERY call, and a regroup asks for
    every row of every loaded provider — the eager warm-up plus each live-filter keystroke
    re-read thousands of files on the UI thread (measured 2026-10-28: 0.3s per regroup for
    one 4000-row provider, multi-second stalls in total). The verdicts depend only on the
    id, the cache the loader warmed BEFORE the row renders, and the device — session-stable
    inputs — so one dict is exact enough and a fresh csl re-derives everything."""
    key = (name, model_id)
    if key not in _VERDICT_MEMO:
        _VERDICT_MEMO[key] = compute()
    return _VERDICT_MEMO[key]


def catalog_local_capable(provider, model_id):
    """True when a live-catalog row is in the LOCAL capability class of THIS device (the
    "Locally-runnable models" filter hides it by default).

    WHY THIS FILTER EXISTS — the user's reasoning, settled 2026-11-23; do NOT relitigate it:
      * There is a capability GAP between models this hardware can run locally and the much
        larger models reachable over a remote API. A remote session should not accidentally
        pick a model on the same level as the local ones: such a model is usually less capable
        than the larger remote models, so the larger ones are preferred for the remote lane,
        unless the user explicitly opts out of the filter (toggle "Locally-runnable models").
      * It is a CAPABILITY-CLASS line, not an availability check. Whether a local build of THIS
        model exists (an MLX build on a Mac, GGUF/AWQ on CUDA) does NOT matter: even if that
        particular model cannot be obtained locally, it is still local-class. Do not add a
        build/format/download-existence check.
      * The line comes from the DETECTED hardware (bin/la-hw-detect.sh via
        estimate-model-footprint's device budget): memory x the usable share — 75% of unified
        RAM (Mac/mlx: 128 GB detected -> 96 GB usable; the rest holds macOS, the GPU working set
        and the KV cache) or 90% of VRAM (cuda/rocm). A model whose >=4-bit weights fit that
        budget is local-class. Never a hardcoded size.
      * GREY ZONE (intended exception): models near the line that MAY run locally but not
        reliably stay VISIBLE — 2/3-bit-only fits, and remote models matched to the local
        acquisition catalogue ("potentially-local-capable") — because where reliable local
        operation ends has not been pinned down. That uncertainty, not "the weights are not on
        disk", is the reason they stay visible.
    Runs while the accordion regroups, so it must never wait on the network: it reads the Hugging
    Face count only from the warmed cache, then falls back to the count in the id. An unknown
    verdict stays visible (fail-open)."""
    def compute():
        try:
            # 0.52.1: the count comes from model_param_count FIRST (PARAM_COUNT_OVERRIDES +
            # id parse + HF cache). The estimator's own id-parse misses vendor-documented
            # ids and its HF rung needs the warmed cache, so going through estimate() alone
            # left those models "unknown" — never hidden, in practice.
            total = model_param_count(provider, model_id)
            if total:
                return _footprint().fits_with_total(total)
            return _footprint().estimate(model_id, use_hf=True, hf_offline=True)["suggested"] == "local-capable"
        except Exception:
            return False
    return _memoized_verdict("cap", model_id, compute)


# Vendor-documented totals for ids whose numbers the estimator cannot parse (user
# 2026-10-30): mistral-large-4-1t-a52b = 1.05T total / 52B active ("Le Chonk", Mistral
# 2026-10-06); Nemotron/Laguna totals from the roster notes.
PARAM_COUNT_OVERRIDES = {
    "mistral-large-4-1t-a52b": 1050.0,
    "nemotron-3-ultra-550b-a55b": 550.0,
    "nemotron-3-super-120b-a12b": 120.0,
    "nemotron-3.5-lightning-30b-a3b": 30.0,
    "laguna-xs-2.1": 33.0,
    # 0.50.8 (user: parameter size in every nvidia row name): the named models below. HF
    # resolves most via the warmed cache; the gated/unmapped ones come from NVIDIA docs.
    # Sources verified 2026-11-03 — HF repo safetensors for the first six:
    "glm-5.3-flash": 321.3,            # zai-org/GLM-5.3-Flash: 321,323,031,390
    "deepseek-v4.1-flash": 763.2,      # deepseek-ai/DeepSeek-V4.1-Flash: 763,205,315,794
    "kimi-k2.6": 1026.9,               # moonshotai/Kimi-K2.6: 1,026,879,376,368
    "arctic-embed-l": 0.3,             # Snowflake/snowflake-arctic-embed-l: 334,092,288
    # NVIDIA build card / vendor docs for the gated or unmapped ids:
    "yi-large": 102.6,                 # 01-ai/yi-large: 102.6 B MoE (InferenceBench 2024-05-13)
    "kosmos-2": 1.7,                   # build.nvidia.com card: Parameters 1,664,485,376
    "minimax-m3.1": 428.0,             # MiniMax M3.1 Flash: 428 B total / 23 B active (open weights)
    "mistral-large-2411": 123.0,       # Mistral Large 2 (Nov 2024): 123 B
    "mistral-small-2503": 24.0,        # Mistral Small 3 (Jan 2025): 24 B
    # 0.54.0 Task 3: FULL model ids (contain "/") so each key matches exactly one catalog id —
    # the substring patterns above are pre-existing and left alone. All nine below are HF-gated
    # (HF API answers 401, verified 2026-11-04) and sized from the vendor's own page, fetched
    # 2026-11-04: "# <id>: <count> — <source URL>, fetched 2026-11-04 (HF API 401)".
    "ai21labs/jamba-1.5-large-instruct": 398.0,   # docs.ai21.com/docs/jamba-foundation-models: Jamba Large 398B total / 94B active
    "mistralai/mistral-large": 123.0,             # mistral.ai/news/mistral-large-2407: "123 billion parameters"
    "mistralai/mistral-large-2-instruct": 123.0,  # Mistral Large 2 (2411) 123B — docs.mistral.ai/models
    "nvidia/nemotron-parse-2.0": 0.905,           # build.nvidia.com/nvidia/nemotron-parse-2.0/modelcard: "Number of model parameters: 905M"
    "nvidia/nemotron-parse": 1.0,                 # build.nvidia.com/nvidia/nemotron-parse/modelcard: "Number of Parameters: <1B" (upper bound)
    "nvidia/ai-synthetic-video-detector": 0.172,  # build.nvidia.com/nvidia/synthetic-video-detector/modelcard: "1.72 * 10^8"
}

# 0.54.0 Task 3: HF-gated NVIDIA ids with NO public parameter count — each entry names >= 2
# sources checked and their result. Marking an id unknown is legitimate only after both were
# actually fetched (2026-11-04). model_param_count returns None for these (sorts last).
PARAM_COUNT_UNKNOWN = {
    "nvidia/embed-qa-4": (
        "no public parameter count found — HF API 401 (gated, 2026-11-04); "
        "docs.api.nvidia.com/nim/reference/nvidia-embed-qa-4 fetched 2026-11-04: no count stated; "
        "build.nvidia.com/nvidia/embed-qa-4/modelcard is JS-only"),
    "nvidia/nvclip": (
        "no public parameter count found — HF API 401 (gated, 2026-11-04); "
        "docs.api.nvidia.com/nim/reference/nvidia-nvclip fetched 2026-11-04: no count stated; "
        "build.nvidia.com/nvidia/nvclip/modelcard empty"),
    "nvidia/vila": (
        "no public count for the NIM vila variant — HF API 401 (gated, 2026-11-04); "
        "docs.api.nvidia.com/nim/reference/nvidia-vila fetched 2026-11-04: no count stated; "
        "NVlabs/VILA GitHub lists family sizes 3B/8B/13B/40B but not which the NIM id serves"),
}


def model_param_count(provider, model_id):
    """Parameter count in billions for the per-provider size sort, or None when unknown.

    Overrides first, then the count in the id (the estimator's parser); when the id states
    none, the Hugging Face count ONLY if already cached — same offline rule as the
    local-capable verdict: a render never waits on the network. None sorts after the sized
    rows."""
    def compute():
        try:
            for pat, b in PARAM_COUNT_OVERRIDES.items():
                if "/" in pat:
                    # 0.54.0: full-id keys match EXACTLY (a prefix key like
                    # "mistralai/mistral-large" would also match mistral-large-2-instruct)
                    if pat == model_id:
                        return float(b)
                elif pat in (model_id or ""):
                    return float(b)          # pre-existing substring keys, unchanged
            fp = _footprint()
            total = fp.parse_params(model_id)["total_b"]
            if total is None:
                total, _repo = fp.hf_total_params(model_id, offline=True, lane="remote")
                total = round(total / 1e9, 1) if total else None   # HF counts raw params
            return float(total) if total else None
        except Exception:
            return None
    return _memoized_verdict("params", model_id, compute)


def model_context_window(provider, model_id):
    """Context window in tokens, or None when unknown (2026-11-22 hotfix).

    Same offline rule as model_param_count: the HF cache ONLY — a render never waits on the
    network. Provider-independent: any provider's id that resolves to the same HF repo shares
    the answer (hf_context is keyed by model id)."""
    def compute():
        try:
            return _footprint().hf_context(model_id)
        except Exception:
            return None
    return _memoized_verdict("ctx", model_id, compute)


def catalog_model_old(provider, model_id):
    """True when a live-catalog row predates the age cutoff (the filter hides it).

    The cutoff is LA_REMOTE_MAX_MODEL_AGE_MONTHS months (default 18) before today; the
    date is the row's Hugging Face createdAt, read from the cache the loader thread
    warmed — never fetched at render time. No cached date means NOT old (fail-open)."""
    def compute():
        try:
            created = _footprint().hf_created(model_id)
        except Exception:
            return False
        return m.created_before_cutoff(created, m.max_model_age_months())
    return _memoized_verdict("old", model_id, compute)


def _warm_order(provider: str, ids: list) -> list:
    """0.55.8 Task 2 (0541 plan Item A): unsized ids first — ids whose name states no
    parameter count go to the front; catalog order is kept within each half."""
    unsized, sized = [], []
    for mid in ids:
        try:
            if model_param_count(provider, mid) is None:
                unsized.append(mid)
            else:
                sized.append(mid)
        except Exception:
            unsized.append(mid)
    return unsized + sized


def _hf_warm_workers() -> int:
    """LA_PICKER_HF_WARM_WORKERS, int 1-8, default 4. A SET but invalid value shows one error
    status line and falls back to serial — never a silent default."""
    raw = os.environ.get("LA_PICKER_HF_WARM_WORKERS", "4")
    try:
        n = int(raw)
    except ValueError:
        n = 0
    if not 1 <= n <= 8:
        print(f"session-picker: LA_PICKER_HF_WARM_WORKERS={raw!r} invalid (want int 1-8); "
              "warming serially", file=sys.stderr)
        return 1
    return n


def _warm_hf_cache(provider, model_ids, stop=None):
    """Fill the HF cache (parameter count + createdAt date) for catalog ids.

    0.55.8 Task 2 (0541 plan Item A): unsized ids first (_warm_order), a bounded worker
    pool (HF_WARM_WORKERS), and the ids NOT yet attempted when `stop` is set are RETURNED
    so the exit hand-off can spawn the finisher for them (R2/R5)."""
    try:
        fp = _footprint()
    except Exception:
        return list(model_ids)
    ids = _warm_order(provider, list(model_ids))
    attempted = set()
    lock = threading.Lock()
    if stop is None:
        stop = threading.Event()

    def work(mid):
        with lock:
            attempted.add(mid)
        if stop.is_set():
            return
        try:
            fp.hf_total_params(mid, timeout=4.0, lane="remote")
        except Exception:
            pass
        try:
            # 2026-11-22 hotfix: warm the context window with the same entry (config.json fetch)
            fp.hf_total_params(mid, timeout=4.0, lane="remote")
        except Exception:
            pass
        # A verdict computed while the cache was still cold (fail-open) must not outlive
        # the warm-up (review finding 1, 2026-10-28).
        for k in ("old", "cap", "params", "ctx"):
            _VERDICT_MEMO.pop((k, mid), None)

    workers = min(_hf_warm_workers(), max(1, len(ids)))
    if workers <= 1:
        for mid in ids:
            if stop.is_set():
                break
            work(mid)
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(work, mid) for mid in ids]
            for f in futures:
                if stop.is_set():
                    break
                try:
                    f.result(timeout=0.1)
                except Exception:
                    pass
    return [mid for mid in ids if mid not in attempted]


def warm_status_line():
    """R7: the last finisher's outcome file, as ONE status line — only when it failed or
    left ids unsized (a clean outcome stays silent)."""
    try:
        fp = _footprint()
        p = Path(fp._hf_cache_path()).parent / "hf-warm-last.json"
        if not p.exists():
            return None
        out = json.loads(p.read_text())
        remaining = out.get("remaining") or []
        if out.get("error") or remaining:
            tail = f" ({out['error']})" if out.get("error") else ""
            return (f"  HF size warm-up unfinished: {len(remaining)} id(s) handed to the "
                    f"background finisher{tail}")
    except Exception:
        return None
    return None


def _spawn_warm_finisher(remaining) -> bool:
    """0.55.8 Task 2 (0541 plan Item A, R2/R6): hand the unattempted ids to a bounded
    DETACHED finisher (own session — survives the picker's exit). Writes the id list to
    <cache dir>/hf-warm-pending.json and starts
    [sys.executable, estimate-model-footprint.py, --hf-warm, <file>, --max-seconds, 120,
     --hf-cache, <the picker's RESOLVED cache path>] with the same path in its env,
    stdout/stderr to <cache dir>/hf-warm.log. Returns False when warm-up is disabled
    (LA_PICKER_HF_LOOKUP=0) or nothing remains."""
    import subprocess
    if os.environ.get("LA_PICKER_HF_LOOKUP", "1") == "0" or not remaining:
        return False
    try:
        fp = _footprint()
        cache_path = Path(fp._hf_cache_path()).resolve()
    except Exception:
        return False
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    pending = cache_path.parent / "hf-warm-pending.json"
    pending.write_text(json.dumps(list(remaining)))
    log = open(cache_path.parent / "hf-warm.log", "ab")
    try:
        subprocess.Popen(
            [sys.executable, str(BIN / "estimate-model-footprint.py"),
             "--hf-warm", str(pending), "--max-seconds", "120",
             "--hf-cache", str(cache_path)],
            start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=log, stderr=log,
            env={**os.environ, "LA_HF_PARAMS_CACHE": str(cache_path)})
        return True
    except Exception:
        return False
    finally:
        log.close()


def load_remote_catalog(kind):
    """`rcat:<alias>` -> that provider's live chat/tool catalog as m.CatalogModel rows.

    Runs `remote-session.sh --models <alias>` (one catalog GET, no generation). Raises on
    failure so the picker shows an error row instead of a silently empty group."""
    alias = kind.split(":", 1)[1]
    rs = os.environ.get("CSL_REMOTE_LAUNCHER") or str(BIN / "remote-session.sh")
    r = _run(["bash", rs, "--include-trials", "--models", alias])
    if r.returncode != 0:
        msg = (r.stderr or "").strip().splitlines()
        raise RuntimeError(msg[-1] if msg else f"catalog exited {r.returncode}")
    rows = [m.CatalogModel.from_line(ln) for ln in r.stdout.splitlines() if "\t" in ln]
    # 0.50.8: the HF size/age warm-up NO LONGER runs here — it was serial (up to
    # HF_WARM_LIMIT ids x 4 s timeout each) and ran BEFORE the rows were returned, so a
    # provider's group stayed on its placeholder for minutes. The app now delivers these
    # rows first and warms in a background thread (_warm_catalog_bg).
    return rows


# A catalog can list hundreds of ids; the first lookups cost ~0.3 s each, so cap the cold
# warm-up per provider. Later opens read the 30-day cache instantly. The cap must exceed a
# provider's full catalog (NVIDIA lists 85 models, 2026-10-31) or the tail rows never get a
# size/age verdict and the picker shows them unsized — user 2026-10-31: every NVIDIA group
# model should display its parameter size.
HF_WARM_LIMIT = int(os.environ.get("LA_PICKER_HF_WARM_LIMIT", "200"))


def load_catalog():
    dl = os.environ.get("LA_DOWNLOADER") or str(REPO / "install/download-models.sh")
    r = _run(["bash", dl, "--inventory"])
    entries, free, headroom = [], 0.0, 100.0
    for line in r.stdout.splitlines():
        p = line.split("\t")
        if p[0] == "#disk" and len(p) == 3:
            free, headroom = float(p[1] or 0), float(p[2] or 100)
        elif len(p) == 5:
            try:
                size = float(p[2])
            except ValueError:
                size = 0.0
            entries.append(m.CatalogEntry(p[0], p[1], size, p[3], p[4]))
    return entries, free, headroom


# --- child commands ---------------------------------------------------------------------------
def command_for(req: m.LaunchRequest) -> list[str]:
    # Use req.lane to determine the command type, not argv[0]
    # This allows API keys wizard to have argv starting with python3 while lane="keys"
    lane = req.lane
    # csl's collected claude flags (resume passthrough): appended to the ONE
    # launch they were collected for, then popped — a second pick from the same
    # picker is a plain new session.
    resume_args = []
    if "CSL_CLAUDE_ARGS" in os.environ:
        try:
            parsed = json.loads(os.environ["CSL_CLAUDE_ARGS"])
            if isinstance(parsed, list) and all(isinstance(a, str) for a in parsed):
                resume_args = parsed
        except ValueError:
            pass
        os.environ.pop("CSL_CLAUDE_ARGS", None)
    if lane == "local":
        # Through csl, so the session profile and the watcher (following csl's pid, which the
        # launcher inherits via exec) behave exactly as before.
        return [os.environ.get("CSL_SELF") or str(BIN / "csl"), "--picker-launch", *req.argv[1:], *resume_args]
    if lane == "remote":
        # When running as a child of csl (HOME_OWNED), pass --csl-owner and --csl-nav-file
        # so remote-session.sh returns via nav file instead of exec'ing claude directly.
        base = os.environ.get("CSL_REMOTE_LAUNCHER") or str(BIN / "remote-session.sh")
        if getattr(req, "owner", "direct_root") == "home_owned":
            import tempfile
            navfile = os.path.join(tempfile.gettempdir(), f"_csl_nav.{os.getpid()}")
            return [base, "--csl-owner", "--csl-nav-file", navfile, *req.argv[1:], *resume_args]
        return [base, *req.argv[1:], *resume_args]
    if lane == "lowkey":
        return [sys.executable if os.environ.get("LOWKEY_USE_PICKER_PY") else "python3",
                str(BIN / "lowkey-cli.py"), *req.argv[1:]]
    if lane == "download":
        return [os.environ.get("LA_DOWNLOADER") or str(REPO / "install/download-models.sh"), *req.argv[1:]]
    if lane == "keys":
        # API keys setup wizard - runs setup-api-keys.py with provider slug
        return req.argv
    raise ValueError(f"Unknown lane: {lane}")


def _mb(backend: str, *args: str) -> list[str]:
    # LA_MANAGE_BACKEND: an executable standing in for manage-backend.py (demos, like LA_DOWNLOADER).
    exe = os.environ.get("LA_MANAGE_BACKEND")
    head = [exe] if exe else ["python3", str(REPO / "install/manage-backend.py")]
    return [*head, "--backend", backend, *args]


def load_versions(kind: str) -> list[m.VersionEntry]:
    """kind = "versions:<backend>:installed|releases" -> the list a VersionsScreen picks from,
    read from manage-backend.py's own text output (never a second source of truth)."""
    _, backend, source = kind.split(":", 2)
    inst = _run(_mb(backend, "installed"))
    installed = [m.VersionEntry(p[0], p[1], pinned=(len(p) >= 3 and p[2] == "pinned"))
                 for p in (ln.split() for ln in inst.stdout.splitlines())
                 if len(p) >= 2 and p[0][:1].isdigit()]
    if source == "installed":
        if inst.returncode != 0:
            raise RuntimeError((inst.stderr or inst.stdout).strip() or f"exit {inst.returncode}")
        return installed
    rel = _run(_mb(backend, "releases", "--pre", "--limit", "30"))
    if rel.returncode != 0:
        raise RuntimeError((rel.stderr or rel.stdout).strip() or f"exit {rel.returncode}")
    have = {e.version for e in installed}
    return [m.VersionEntry(v, "installed" if v in have else "")
            for v in (ln.strip() for ln in rel.stdout.splitlines()) if v]


PROVIDER_SIGNUP_URLS = m.PROVIDER_SIGNUP_URLS   # one table: install/setup-api-keys.py

TOOLS = {
    "tool:keys": lambda: ["python3", str(REPO / "install/setup-api-keys.py")],
    "tool:rl-status": lambda: ["python3", str(BIN / "rate_limiter.py"), "status"],
    "tool:rl-lane": lambda: ["python3", str(BIN / "rate_limiter.py"), "lane-toggle",
                             "--user-approved"],
    "tool:report": lambda: ["bash", str(BIN / "local-capable-filter.sh"), "--report",
                            str(REPO / "config/local-capable-remote-models.psv"), "--roster",
                            str(REPO / "config/remote-agents.sh")],
    # Backend manager (install/manage-backend.py): backend -> argv. Version-taking operations
    # (install/validate/info/snapshot/promote/remove) go through VersionsScreen.argv_for. "tool:rl-reset" is
    # the RATE LIMITER state reset; it is handled as a typed-confirm prompt, never run directly.
    "tool:rt-releases": lambda b: _mb(b, "releases", "--pre"),
    "tool:rt-launchd-status": lambda b: _mb(b, "launchd", "status"),
    "tool:rt-launchd-run-once": lambda b: _mb(b, "launchd", "run-once"),
    "tool:rt-launchd-install": lambda b: _mb(b, "launchd", "install"),
    "tool:rt-launchd-uninstall": lambda b: _mb(b, "launchd", "uninstall"),
    "tool:keys:add": lambda slug: ["python3", str(REPO / "install/setup-api-keys.py"), slug],
}


class PromptInput(Input):
    """The inline prompt. With submit_on_paste set (API keys), a paste replaces the field and
    submits at once, like the old wizard's bracketed-paste reader: a key can never be pasted
    twice into one value, and no extra Enter is needed."""
    submit_on_paste = False

    def _on_paste(self, event):
        if self.submit_on_paste and event.text:
            # prevent_default: Textual also runs Input._on_paste (MRO dispatch), which would
            # insert the raw first line into the field; stop() alone only halts bubbling.
            event.prevent_default()
            event.stop()
            # A key never contains whitespace, so drop ALL of it: trailing newline, stray
            # spaces, or a key wrapped across lines would otherwise be saved as-is (or cut off).
            key = "".join(event.text.split())
            if not key:
                return                      # whitespace-only paste: keep waiting
            removed = len(event.text) - len(key)
            if removed and len(event.text.strip()) != len(key):
                self.app.state_notices.append(
                    f"removed {removed} whitespace character(s) from the pasted key")
            self.value = key
            self.post_message(self.Submitted(self, self.value))
        # Other prompts: no call to super() — Textual dispatches Input._on_paste itself, and
        # calling it here too inserted every paste twice.


MODEL_LIST_SCREENS = (m.LocalScreen, m.RemoteScreen, m.LowkeyScreen)   # 0.54.0 (D3): lowkey's list has the live filter too


class SearchInput(Input):
    """The live model filter at the top of the choose-model list (user, 2026-10-21): always
    typing, never a prompt round-trip — every character narrows the list at once, from the
    first one, with no Enter needed. Up/Down move the list's highlight (the caret stays in
    the box), Enter launches the highlighted model; a character typed with focus on the
    LIST lands in the box too (App.on_key routes it), so the filter accepts input no matter
    where the highlight is."""
    BINDINGS = [
        Binding("up", "filter_arrow_up", show=False),
        Binding("down", "filter_arrow_down", show=False),
    ]

    def action_filter_arrow_up(self):
        self.app._filter_arrow(-1)

    def action_filter_arrow_down(self):
        self.app._filter_arrow(1)


class ConfirmPanel(ModalScreen):
    """The picker's one confirmation idiom (user 2026-10-16): the QUESTION is the first line at
    full emphasis, the explanation sits under it, and the answers are selectable rows —
    arrows + Enter or a click, never a typed yes/no. `items` (optional) are pre-ticked
    checkboxes for a per-item choice, drawn as monochrome `[x]` / `[ ]` like the downloader's
    queue (SelectionList's green half-block toggles appeared nowhere else; user 2026-10-16);
    Space, Enter or a click toggles one. Escape always means the safe answer: dismiss(None).
    Dismisses with (choice_id, [ticked item ids])."""

    DEFAULT_CSS = """
    ConfirmPanel { align: center middle; background: ansi_default 0%; }
    #cp-box { width: 90; height: auto; max-height: 90%; border: heavy ansi_yellow;
              padding: 0 1; background: ansi_default; }
    #cp-question { text-style: bold; color: ansi_default; padding: 0 0 1 0; }
    #cp-detail { color: ansi_default; padding: 0 0 1 0; }
    #cp-pick { height: auto; max-height: 12; border: none; background: ansi_default; color: ansi_default; }
    #cp-choices { height: auto; border: none; background: ansi_default; margin-top: 1; }
    """

    def __init__(self, question: str, detail: str, choices: list[tuple[str, str]],
                 items: list[str] | None = None, ticked: list[str] | None = None):
        super().__init__()
        self.question, self.detail, self.choices = question, detail, choices
        self.items = items or []
        self.ticked = set(self.items if ticked is None else ticked)

    def _box(self, item: str) -> str:
        return f"{'[x]' if item in self.ticked else '[ ]'} {item}"

    def compose(self) -> ComposeResult:
        with Vertical(id="cp-box"):
            yield Static(self.question, id="cp-question")
            yield Static(self.detail, id="cp-detail")
            # Text, not str: a str prompt is parsed as markup, and "[x]" is a valid tag (eaten).
            pick = OptionList(*(Option(Text(self._box(i)), id=i) for i in self.items), id="cp-pick")
            pick.display = bool(self.items)
            yield pick
            yield OptionList(*(Option(label, id=cid) for cid, label in self.choices), id="cp-choices")

    def on_mount(self):
        choices = self.query_one("#cp-choices", OptionList)
        choices.highlighted = 0        # Enter answers the first (default) choice at once
        choices.focus()

    def _toggle(self, index: int):
        pick = self.query_one("#cp-pick", OptionList)
        item = pick.get_option_at_index(index).id
        self.ticked ^= {item}
        pick.replace_option_prompt_at_index(index, Text(self._box(item)))

    def on_option_list_option_selected(self, event):
        event.stop()                   # never let it bubble into the picker's own handler
        if event.option_list.id == "cp-pick":
            self._toggle(event.option_index)
            return
        self.dismiss((event.option.id, [i for i in self.items if i in self.ticked]))

    def on_key(self, event):
        pick = self.query_one("#cp-pick", OptionList)
        if event.key == "space" and self.focused is pick and pick.highlighted is not None:
            event.stop()
            self._toggle(pick.highlighted)
            return
        # Escape = the safe answer. Handled HERE and stopped: a screen BINDING fires but the key
        # still bubbles on to App.on_key, which read it as the lane's Escape (= Quit).
        if event.key == "escape":
            event.stop()
            self.dismiss(None)


def _glyph_cols(text):
    """Display columns of the cycle glyphs (emoji_constants.CYCLE_LEFT/RIGHT) within a cycle
    row's label. The hit test must run on DISPLAY widths (rich.cell_len), not character
    indexes: a wide emoji prefix is one character but two columns, which puts the hit test
    a column off the drawn glyph."""
    return (cell_len(text[:text.index(ec.CYCLE_LEFT)]),
            cell_len(text[:text.rindex(ec.CYCLE_RIGHT)]))


def _is_binary(action) -> bool:
    """Same rule as the nicegui adapter (fa_gui/app.py): exactly two choices, both boolean-ish."""
    choices = list(action.choices or ())
    return len(choices) == 2 and set(choices) <= {False, True, 0, 1, None}


def _knob_shows_filled(state: str, on: bool) -> bool:
    """Resolve a KNOB_SEQUENCE row's SHOWS column for a toggle switching TO `on`: "new" = the
    state after the toggle, "old" = the state before it, "filled" = filled either way."""
    if state == "filled":
        return True
    if state in ("new", "old"):
        return on if state == "new" else not on
    raise ValueError(f"KNOB_SEQUENCE: unknown SHOWS value {state!r}")


def _knob_text(pos: int, filled: bool, size: str = "full", colour: str | None = None) -> Text:
    """One frame of the toggle knob: the knob at column `pos` (0 = OFF end, KNOB_CELLS-1 = ON
    end) on a KNOB_CELLS-wide track. `filled` is the state the knob SHOWS — ON = filled knob in
    plain colour, OFF = hollow knob, dim. `size` picks the glyph from ec.KNOB_SIZES; `colour`
    paints only the knob (a span colour overrides the row's hover blue). Frames come from
    ec.KNOB_SEQUENCE via Picker._knob_frame."""
    track = ec.KNOB_TRACK_ON if filled else ec.KNOB_TRACK_OFF
    knob = ec.KNOB_SIZES[size][1 if filled else 0]
    base = None if filled else "dim"
    out = Text(track * pos, style=base)
    out.append(knob, style=colour or base)
    out.append(track * (ec.KNOB_CELLS - 1 - pos), style=base)
    return out


# ---- pointing-hand pointer over clickables (user 2026-11-30) ---------------------------
# "I often don't notice I can click with the mouse." Terminals that speak OSC 22 (Ghostty,
# kitty, foot, ...) show a pointing hand when the app asks for one; Apple Terminal ignores the
# sequence silently (verified by hand 2026-11-30: no finger, no stray characters), so the
# soft-blue hover stays the cue there. Textual >= 7.4 does this natively (CSS `pointer`); the
# pinned 3.7.1 does not, so the App emits it: MouseMove/Enter/Leave BUBBLE to the App in 3.7.1,
# after the widget under the mouse updated its hover state. Finger only on an enabled option
# row (every enabled row acts on click, see HoverOptionList._on_click); separators, disabled
# rows, the info box and blank space keep the normal pointer. Unmount (before the driver
# closes) restores it, so a finger never sticks in the shell. Same code as get-haiggoh's
# get_haiggoh_tui/screens.py (which ported its list from here).
OSC22 = "\x1b]22;{}\x07"  # kitty pointer-shape protocol; BEL terminator as Textual 8 uses


def wants_pointer(widget) -> bool:
    """True when a click on `widget` (the widget under the mouse) would do something."""
    node = widget
    while node is not None:
        if getattr(node, "disabled", False):
            return False
        if isinstance(node, OptionList):
            idx = node._mouse_hovering_over  # private in 3.7.1; pinned by test_picker_pointer
            if idx is None or not 0 <= idx < node.option_count:
                return False
            option = node.get_option_at_index(idx)
            if option.disabled:
                return False
            check = getattr(node, "pointer_for_option", None)
            return True if check is None else bool(check(option))
        node = node.parent
    return False


class PointerShapeMixin:
    """Mix into the App (before `App`). One escape per shape CHANGE, never per mouse move."""

    pointer_shape = "default"

    def sync_pointer(self) -> None:
        over = self.mouse_over
        self._send_pointer("pointer" if over is not None and wants_pointer(over) else "default")

    def _send_pointer(self, shape: str) -> None:
        if shape == self.pointer_shape:
            return
        self.pointer_shape = shape
        # LA_PICKER_POINTER=0 disables the OSC 22 writes entirely (e.g. Apple Terminal,
        # which supports no cursor-shape protocol — the escapes are parsed and dropped,
        # and if that ever proves costly on a real terminal this switch isolates it).
        if self._driver is not None and os.environ.get("LA_PICKER_POINTER", "1") != "0":
            self._driver.write(OSC22.format(shape))

    def on_mouse_move(self, event) -> None:
        self.sync_pointer()

    def on_enter(self, event) -> None:
        self.sync_pointer()

    def on_leave(self, event) -> None:
        self.sync_pointer()

    def on_unmount(self, event) -> None:
        self._send_pointer("default")


class HoverOptionList(OptionList):
    """OptionList that reports which row the mouse is over, so the info box can follow the
    pointer as well as the keyboard highlight. Textual tracks hover only for styling."""

    class Hovered(Message):
        def __init__(self, index: int | None, option_list: "HoverOptionList | None" = None):
            super().__init__()
            self.index = index
            self.option_list = option_list   # 0.56.2: the quit-icon hover swap reads event.option_list.id

    def _on_mouse_move(self, event):
        before = self._mouse_hovering_over
        super()._on_mouse_move(event)
        if self._mouse_hovering_over != before:
            self.post_message(self.Hovered(self._mouse_hovering_over, self))
        if self.id == "actions":
            self._update_arrow_hover(event)

    def _update_arrow_hover(self, event):
        """Hover over a cycle glyph highlights only that glyph (0.55.2): recompute the hovered
        glyph and re-render if it changed. The row itself keeps the native soft-blue hover
        (0.55.4); the glyph adds a reverse highlight on top. Glyph columns are DISPLAY
        columns (see _glyph_cols)."""
        app = self.app
        hover = None
        idx = self._mouse_hovering_over
        if idx is not None:
            try:
                opt = self.get_option_at_index(idx)
                text = str(opt.prompt)
                oid = opt.id
            except Exception:
                text, oid = "", None
            if oid and ec.CYCLE_LEFT in text and ec.CYCLE_RIGHT in text:
                col = event.screen_x - self.scrollable_content_region.x
                lcol, rcol = _glyph_cols(text)
                if abs(col - lcol) <= 1:
                    hover = (oid, -1)
                elif abs(col - rcol) <= 1:
                    hover = (oid, +1)
        if getattr(app, "_arrow_hover", None) != hover:
            app._arrow_hover = hover
            app.render_model()

    def _on_leave(self, event):
        super()._on_leave(event)
        self.post_message(self.Hovered(None, self))

    def _on_mouse_down(self, event):
        self._drag_start = (event.x, event.y)
        super()._on_mouse_down(event)

    async def _on_click(self, event):
        # NOTE: Textual's MRO dispatch calls EVERY class's _on_click, so never call
        # super()._on_click here — replicate OptionList._on_click and prevent_default().
        # Cycle-indicator plan: a click on a cycle row's ◀/▶ glyph steps it (±1) like the
        # Left/Right keys instead of activating the row.
        event.prevent_default()
        idx = event.style.meta.get("option") if event.style is not None else None
        if idx is None or self._options[idx].disabled:
            return
        if self.id == "actions":
            try:
                text = str(self.get_option_at_index(idx).prompt)
            except Exception:
                text = ""
            if ec.CYCLE_LEFT in text and ec.CYCLE_RIGHT in text:
                # Click x is screen-relative: compare against the content region's
                # absolute screen x (list has padding 0 1, no border). The spaces around
                # each glyph count as part of the arrow (user 2026-11-06: bigger hit target);
                # glyph positions are DISPLAY columns (user 2026-11-07, see _glyph_cols).
                col = event.screen_x - self.scrollable_content_region.x
                lcol, rcol = _glyph_cols(text)
                if abs(col - lcol) <= 1:
                    self.app._click_indicator(idx, -1)
                    event.stop()
                    return
                if abs(col - rcol) <= 1:
                    self.app._click_indicator(idx, +1)
                    event.stop()
                    return
        self.highlighted = idx
        self.action_select()

    def _on_mouse_up(self, event):
        # 0.51.0 (user): right-click (button 3) copies the hovered row's text; a plain left
        # click still activates the entry as before. 0.54.0: drag-select copy moved to the
        # app-level on_mouse_up (copy-on-select for EVERY widget) — ONE copy path, one
        # indicator (Picker._show_copied).
        if event.button == 3:
            idx = self._mouse_hovering_over
            if idx is not None:
                try:
                    opt = self.get_option_at_index(idx)
                    label = str(getattr(opt, "prompt", opt))
                except Exception:
                    label = ""
                if label:
                    self.app.copy_and_indicate(label)
                    event.stop()
                    return
        super()._on_mouse_up(event)


class _HW(tuple):
    """The detection's pinned 5-tuple (os, distro, hardware, ram_gb, gpu) plus .vram_gb — an
    attribute, not a 6th field, so every 5-tuple caller and test stays unchanged."""
    vram_gb = ""


def _hw(os_name, distro, hardware, ram, gpu, vram=""):
    h = _HW((os_name, distro, hardware, ram, gpu))
    h.vram_gb = vram or ""
    return h


_HW_EXPORTED: dict = {}


def _export_hw_env(hw):
    """Hand THIS detection to the footprint estimator: its _canonical_hw() takes LA_HARDWARE /
    LA_SYSTEM_RAM_GB / LA_VRAM_GB from the env before sourcing la-hw-detect.sh in a bash child
    of its own — a duplicate 1-2 s detection since 0.62.2. A launcher's own export wins; the
    picker's earlier (cache-seeded) export is replaced by the fresh background run."""
    if not hw or not hw[2]:
        return
    if os.environ.get("LA_HARDWARE") and not _HW_EXPORTED:
        return
    vals = {"LA_HARDWARE": hw[2], "LA_SYSTEM_RAM_GB": str(hw[3] or ""),
            "LA_VRAM_GB": str(getattr(hw, "vram_gb", "") or "")}
    _HW_EXPORTED.update(vals)
    os.environ.update(vals)


def _detect_hw():
    """One-shot OS/distro/hardware detection through the repo's canonical script
    (bin/la-hw-detect.sh, which exports LA_OS / LA_DISTRO / LA_HARDWARE). Env wins when
    the launcher already exported them; any failure returns Nones and the model falls
    back to platform.system(). Runs once per picker start, never per render."""
    import os
    import subprocess
    from pathlib import Path
    if os.environ.get("LA_OS") and os.environ.get("LA_HARDWARE"):
        ram = None
        try:
            ram = float(os.environ.get("LA_SYSTEM_RAM_GB") or "") or None
        except ValueError:
            pass
        return _hw(os.environ.get("LA_OS"),
                   os.environ.get("LA_DISTRO_PRETTY_NAME") or os.environ.get("LA_DISTRO") or "",
                   os.environ.get("LA_HARDWARE"), ram, os.environ.get("LA_GPU_MODEL") or "",
                   os.environ.get("LA_VRAM_GB", ""))
    try:
        script = Path(__file__).resolve().parent / "la-hw-detect.sh"
        out = subprocess.run(
            ["bash", "-c", f'. "{script}"; printf "%s\\n%s\\n%s\\n%s\\n%s\\n%s" "$LA_OS" "$LA_DISTRO_PRETTY_NAME" "$LA_HARDWARE" "$LA_SYSTEM_RAM_GB" "$LA_GPU_MODEL" "$LA_VRAM_GB"'],
            capture_output=True, text=True, timeout=8)
        if out.returncode == 0:
            parts = out.stdout.splitlines()
            if len(parts) >= 3:
                ram = None
                try:
                    ram = float(parts[3]) if len(parts) > 3 and parts[3] else None
                except ValueError:
                    pass
                return _hw((parts[0] or None), parts[1], (parts[2] or None), ram,
                           (parts[4] if len(parts) > 4 else "") or "",
                           parts[5] if len(parts) > 5 else "")
    except Exception:
        pass
    return None, "", None, None, ""


def _hw_cache_path():
    """Where the last detection result lives, so launch 2+ needs no subprocess at all
    (user 2026-10-29: cache it; only the very first launch shows the generic placeholder)."""
    try:
        return m.catalog_cache_dir() / "hw-detect.env"
    except Exception:
        return None


def _read_hw_cache():
    import shlex
    p = _hw_cache_path()
    if p is None or not p.exists():
        return None
    try:
        vals = {}
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                vals[k] = shlex.split(v)[0] if shlex.split(v) else ""
        if vals.get("LA_OS") and vals.get("LA_HARDWARE"):
            ram = None
            try:
                ram = float(vals.get("LA_SYSTEM_RAM_GB") or "") or None
            except ValueError:
                pass
            return _hw(vals["LA_OS"], vals.get("LA_DISTRO_PRETTY_NAME", ""), vals["LA_HARDWARE"],
                       ram, vals.get("LA_GPU_MODEL", ""), vals.get("LA_VRAM_GB", ""))
    except Exception:
        pass
    return None


def _write_hw_cache(hw):
    p = _hw_cache_path()
    if p is None:
        return
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(f'LA_OS="{hw[0] or ""}"\nLA_DISTRO_PRETTY_NAME="{hw[1]}"\nLA_HARDWARE="{hw[2] or ""}"\n'
                       f'LA_SYSTEM_RAM_GB="{hw[3] or ""}"\nLA_GPU_MODEL="{hw[4]}"\n'
                       f'LA_VRAM_GB="{getattr(hw, "vram_gb", "")}"\n',
                       encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass


class Picker(PointerShapeMixin, App):
    # R5: no painted background. The `textual-ansi` theme maps background/foreground to the
    # terminal's own defaults (ANSI 39/49) and ansi_color=True keeps them ANSI instead of
    # converting to truecolor, so light, dark and custom terminal themes all show through.
    # R9: the Remote policy line is neutral (muted), not the orange warning colour.
    CSS = """
    Screen { layout: vertical; background: ansi_default; color: ansi_default; }
    #title { text-style: bold; padding: 0 1; }
    #policy { color: @SUBHEADLINE_CYAN@; padding: 0 1 1 1; }  /* subheadline = identity line (cyan since 0.47.7); blank line after it (user 2026-10-30) */
    #version { color: ansi_black; text-style: italic; padding: 1 0; }  /* version footer: flush at the very bottom (blank line only BEFORE it), dimmer+italic than the status line so neither over-emphasizes (user 2026-10-30) */
    #actions { height: auto; padding: 0 1; }
    #rows { height: 1fr; display: none; margin-top: 1; }   /* a blank line before the model list */
    #rows.visible { display: block; }
    #spacer { height: 0; }
    /* Status + version are pinned to the very bottom on EVERY screen: when the model
       list is hidden, the spacer takes the flex space, so the nav line never jumps up
       when switching home <-> lane <-> lowkey (user 2026-10-30). */
    #layout.no-rows #spacer { height: 1fr; }
    /* Backend manager (0.51.0, user 2026-11-03): the chooser hugs its rows; exactly TWO blank
       rows (#gap) separate it from the menu items, which must NOT be pinned to the window
       bottom — the spacer takes the remaining flex space instead. */
    #gap { height: 0; }
    #layout.compact-rows #rows { height: auto; }
    #layout.compact-rows #gap { height: 2; }
    #layout.compact-rows #spacer { height: 1fr; }
    /* Secondary text is grey (ANSI bright-black): readable on light AND dark terminals.
       Only background and main text are the terminal's own defaults. */
    /* Remote info box: model notes for the hovered/highlighted row, framed like a tooltip. */
    #info { height: auto; display: none; border: round ansi_bright_black; padding: 0 1; margin: 0 1; color: ansi_default; }
    #status { height: auto; padding: 0 1; color: ansi_bright_black; }
    #prompt { display: none; }
    /* The live model filter: hidden until the remote choose-model list opens (render_model). */
    #search { display: none; height: auto; padding: 0 1; margin-top: 1; color: ansi_default; }
    /* 0.54.0 copy indicator: the information toast is BLUE (the toast's own class is
       `Toast.-information` — textual/widgets/_toast.py). */
    Toast.-information, Toast.-information .toast--title { color: #4da3ff; border-left: outer #4da3ff; }
    /* 0.55.4 (user 2026-11-07): the copy indicator is ONE line — Textual's default padding
       (1 1) made it a 3-line block with three stacked border pipes — and the rack sits 3
       rows above the bottom edge so it never overlaps the remote info box. */
    Toast { padding: 0 1; }
    ToastRack { margin-bottom: 3; }
    OptionList { background: ansi_default; color: ansi_default; border: none; }
    OptionList:focus { background: ansi_default; color: ansi_default; border: none; }
    /* Highlight and hover never paint a block: soft-blue text (ANSI bright-blue, which every
       light/dark terminal theme tunes to be readable) on the terminal's own background. */
    OptionList { background-tint: ansi_default 0%; }
    OptionList > .option-list--option-highlighted { background: ansi_default; color: @CYCLE_HOVER@; text-style: none; }
    OptionList:focus > .option-list--option-highlighted { background: ansi_default; color: @CYCLE_HOVER@; text-style: bold; }
    OptionList > .option-list--option-hover { background: ansi_default; color: @CYCLE_HOVER@; }
    /* 0.55.4 (user 2026-11-07): mouse hover must be visible in EVERY menu — 0.55.2 removed
       the actions-row hover entirely (arrow-only), which read as "no hover reaction at all"
       outside the screens whose rows live in the #rows list (API keys setup). The generic
       soft-blue rule above covers #actions again; hovering a ❮/❯ glyph still adds a
       glyph-only reverse highlight on top (HoverOptionList._on_mouse_move). */
    /* Every text input (the live filter, the inline prompts): a SYMMETRIC rounded frame.
       Textual's default `tall` border draws barbs on the left that the right side has not
       (user 2026-10-22), so inputs looked lopsided; `round` matches the info box's frame. */
    Input { background: ansi_default; color: ansi_default; border: round ansi_bright_black; }
    Static { background: ansi_default; color: ansi_default; }
    """.replace("@CYCLE_HOVER@", ec.CYCLE_HOVER_CSS).replace("@SUBHEADLINE_CYAN@", ec.SUBHEADLINE_CYAN_CSS)
    # Ctrl+C copies the mouse selection when there is one and quits otherwise; Cmd+C (super+c,
    # where the terminal forwards it) always copies. Title/subheadline/status are selectable
    # Static text, and the terminal's own selection (Option-drag in Terminal.app) still works.
    BINDINGS = [Binding("ctrl+c", "copy_or_quit", "Copy / Quit", show=False, priority=True),
                Binding("super+c", "copy_selection", "Copy", show=False, priority=True)]

    def __init__(self, start: str, flags: argparse.Namespace):
        self._warm_pending = set()          # 0.55.8 Task 2: catalog ids a warm thread was given
        self._warm_run_start = time.time()  # entries older than this are not "fresh" (R5)
        self._warm_finisher_started = False # R2: the hand-off runs at most once
        # Through the constructor, never a class attribute: Textual 3.7.1's App.__init__ does
        # `self.driver_class = driver_class or self.get_driver_class()`, which overwrote the
        # class attribute 786d487 set, so Apple Terminal still got LinuxDriver (stray `p`).
        # None = let Textual pick its default driver.
        super().__init__(driver_class=_DRIVER_CLASS, ansi_color=True)
        self._bg_stop = None       # 0.53.0: set in on_mount; see stop_background()
        self._bg_threads = []
        self.theme = "textual-ansi"
        # The verdict memo is per picker session: a fresh app must not inherit another
        # app's fit/age/param verdicts (measured 2026-10-28: the full suite's age-filter
        # tests share one process, and a cached cutoff from an earlier test leaked).
        _VERDICT_MEMO.clear()
        state = sms.load(sms.config_dir())
        self.state_warnings = list(state.warnings)
        # 0.50.0 F4: informational notes (cleanups, paste fixes) are NOT warnings — they get
        # the info emoji, not ⚠️ (which is reserved for problems).
        self.state_notices = []
        # A security-review override left behind while the plugin is not active is removed, and the
        # removal is SHOWN (0.42.0): the row is hidden then, so a kept override would be stale state.
        try:
            removed = cse.clear_stale_override()
        except (OSError, ValueError) as exc:
            removed = []
            self.state_warnings.append(f"could not clear a leftover security-review setting: {exc}")
        if removed:
            self.state_notices.append(
                f"removed {', '.join(removed)} from ~/.claude/settings.json: the security-guidance "
                "plugin is not active, so the setting did nothing")
        cloud = cse.load()      # read-only; reflects ~/.claude/settings.json + installed plugins
        self.settings = m.Settings(
            local_effort=state.effort["local_session"],
            remote_effort=state.effort["remote_api_session"],
            lowkey_effort=state.effort["lowkey"],
            local_temperature=state.temperature.get("local_session", sms.DEFAULT_TEMPERATURE["local_session"]),
            remote_temperature=state.temperature.get("remote_api_session", sms.DEFAULT_TEMPERATURE["remote_api_session"]),
            lowkey_temperature=state.temperature.get("lowkey", sms.DEFAULT_TEMPERATURE["lowkey"]),
            thinking_session=state.thinking_session,
            auto_takeover=state.auto_takeover,
            rate_limiter=dict(state.rate_limiter),
            memguard=dict(state.memguard),
            local_registry=dict(state.local_registry),   # 0.55.8 Task 8: the migrated section
            remote_filters=dict(state.remote_filters),   # 0.62.0 C9: schema-11 section
            auto_mode=int(os.environ.get("CSL_AUTO_MODE_STATE", "0") or 0) % 3,
            telemetry=os.environ.get("CSL_TELEMETRY", "0") == "1",
            stop_hook=os.environ.get("CSL_STOP_HOOK", "0") == "1",   # OFF by default (0.22.3)
            watcher=os.environ.get("CSL_WATCH", "0") == "1",
            enable_mcp=os.environ.get("LA_ENABLE_MCP", "1") == "1",   # default ON (user 2026-10-15); explicit env wins
            include_trials=not flags.exclude_trials,
            # 0.75.1: default SHOWN; an explicit CSL_LOCAL_CAPABLE=0 hides (manual value kept
            # when the default changes); --local-capable-shown forces shown
            local_capable_shown=flags.local_capable_shown
                                or os.environ.get("CSL_LOCAL_CAPABLE", "1") != "0",
            show_old=getattr(flags, "show_old", False),
            on_effort_saved=self._save_effort,
            on_temperature_saved=self._save_temperature,
            on_thinking_saved=self._save_thinking,
            on_auto_takeover_saved=self._save_auto_takeover,
            hidden_providers=list(state.hidden_providers),
            on_hidden_providers_saved=self._save_hidden_providers,
            lowkey_remote_filters=bool(state.lowkey_filters.get("remote_filters", False)),
            on_lowkey_filters_saved=self._save_lowkey_filters,
            on_flash=lambda msg: self.notify(msg, severity="information", timeout=2.5),
            security_review=cloud["security_review"],
            security_review_custom=cloud["custom_model"],
            security_review_offered=cloud["plugin_active"],
            routes={p: cse.route(p) for p in cse.ROUTE_PATHS},
            on_cloud_saved=self._save_cloud,
            on_local_registry_saved=self._save_lr,
            # "Go last": restored from the store; written when a launch request is made.
            last_launched_model={"local_session": None, "remote_api_session": None, "lowkey": None,
                                 **state.last_launched},
            last_launched_tier=dict(state.last_launched_tier),
            last_launched_mode=dict(state.last_launched_mode),
            on_last_launched=self._save_last_launched,
            catalog_local_capable=catalog_local_capable,
            model_param_count=model_param_count,
            model_context_window=model_context_window,
            catalog_model_old=catalog_model_old)
        self.start = start
        self.nav_stack: list = []          # callers of sub-screens (Back returns to them)
        self.screen_model: m.Screen | None = None
        self.cache: dict = {}
        self.pending_prompt = None
        # Loading indicator state
        self._pending_op_timer: float | None = None
        self._pending_op_id: int = 0
        self._loading_frame: int = 0
        self._startup_loading: bool = True  # Show loading immediately on startup

    # --- persistence -----------------------------------------------------------------------
    def _config_dir(self):
        return sms.config_dir()

    def _save_effort(self, lane, value):
        warning = sms.save_effort(self._config_dir(), lane, value)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_hidden_providers(self, providers):
        warning = sms.save_hidden_providers(self._config_dir(), providers)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_lowkey_filters(self, key, value):
        warning = sms.save_lowkey_filters(self._config_dir(), key, value)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_temperature(self, lane, value):
        warning = sms.save_temperature(self._config_dir(), lane, value)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_thinking(self, value):
        warning = sms.save_thinking_session(self._config_dir(), value)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_auto_takeover(self, value):
        warning = m.save_auto_takeover_with_watch(self._config_dir(), value)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_cloud(self, values):
        # Written to ~/.claude/settings.json env, which every cloud session applies (any login, any
        # launcher). A failed write is shown, never swallowed: an unsaved toggle would look applied
        # while the next session ignores it.
        try:
            if "route" in values:
                path, mode = values["route"]
                cse.save_route(path, mode)
            if "timeout_tier" in values:
                cse.save_timeout_tier(values["timeout_tier"])
            if "security_review" in values:
                cse.save(values["security_review"])
        except (OSError, ValueError) as exc:
            warning = f"cloud setting not saved: {exc}"
            if warning not in self.state_warnings:
                self.state_warnings.append(warning)

    def _save_last_launched(self, lane, alias, tier, mode=None):
        try:
            warning = sms.save_last_launched(self._config_dir(), lane, alias, tier, mode)
        except ValueError as exc:          # an alias the store refuses: never block the launch
            warning = f"{exc}; Go last not remembered"
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_rl(self, values):
        warning = sms.save_rate_limiter(self._config_dir(), values)
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_mg(self, values):
        try:
            warning = sms.save_memguard(self._config_dir(), values)
        except ValueError as exc:              # the screen never offers one; never crash on it
            warning = f"{exc}; not saved"
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    def _save_lr(self, values):
        """0.55.8 Task 8: the local_registry section's save path (same warning flow)."""
        try:
            warning = sms.save_local_registry(self._config_dir(), values)
        except ValueError as exc:
            warning = f"{exc}; not saved"
        if warning and warning not in self.state_warnings:
            self.state_warnings.append(warning)

    # --- loading indicator with animation ---------------------------------------------------------------------
    def _start_pending_op(self) -> int:
        """Start a pending operation timer. Returns operation ID."""
        self._pending_op_id += 1
        self._pending_op_timer = time.perf_counter()
        self._loading_frame = 0
        return self._pending_op_id

    def _check_pending_op(self, op_id: int) -> bool:
        """Check if pending operation has exceeded delay threshold.
        Returns True if should show loading indicator."""
        if self._pending_op_timer is None or self._pending_op_id != op_id:
            return False
        elapsed = time.perf_counter() - self._pending_op_timer
        return elapsed >= LOADING_INDICATOR_DELAY_S

    def _clear_pending_op(self, op_id: int) -> None:
        """Clear pending operation timer."""
        if self._pending_op_id == op_id:
            self._pending_op_timer = None

    def _update_loading_animation(self) -> str:
        """Get the next loading animation frame."""
        if self._pending_op_timer is None:
            return ""
        elapsed = time.perf_counter() - self._pending_op_timer
        if elapsed < LOADING_INDICATOR_DELAY_S:
            return ""
        # After 200ms, show animated loading indicator
        frame_idx = int((elapsed - LOADING_INDICATOR_DELAY_S) / LOADING_INTERVAL) % len(LOADING_FRAMES)
        return LOADING_FRAMES[frame_idx] + " "

    def _get_loading_text(self) -> str:
        """Get loading text - shows immediately on startup, then after delay for lazy operations."""
        if self._startup_loading:
            # On startup, show loading immediately
            return LOADING_FRAMES[0] + " "
        if self._pending_op_timer is None:
            return ""
        elapsed = time.perf_counter() - self._pending_op_timer
        if elapsed < LOADING_INDICATOR_DELAY_S:
            return ""
        frame_idx = int((elapsed - LOADING_INDICATOR_DELAY_S) / LOADING_INTERVAL) % len(LOADING_FRAMES)
        return LOADING_FRAMES[frame_idx] + " "

    # --- layout ----------------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        with Vertical(id="layout"):
            yield Static("", id="title")
            yield Static("", id="policy")
            yield HoverOptionList(id="actions")   # cycle-indicator glyph clicks (◀/▶)
            yield SearchInput(id="search")
            yield HoverOptionList(id="rows")
            yield Static("", id="gap")
            yield Static("", id="spacer")
            yield Static("", id="info")
            yield PromptInput(id="prompt")
            yield Static("", id="version")
            yield Static("", id="status")    # status/nav line is ALWAYS the very bottom row (user 2026-10-30)

    def on_mount(self):
        # OS/distro/hardware detection through the repo's canonical script
        # (bin/la-hw-detect.sh); the model's subheadlines read these from Settings.
        # Cache first (instant on every launch after the first), then detect in the
        # BACKGROUND and load last — the first paint never waits on it; a missing cache
        # shows the generic platform line until detection lands (user 2026-10-29).
        cached = _read_hw_cache()
        if cached:
            (self.settings.hw_os, self.settings.hw_distro, self.settings.hw_hardware,
             self.settings.hw_ram_gb, self.settings.hw_gpu) = cached
        _export_hw_env(cached)          # 0.67.10: the estimator reuses it, no bash child of its own
        self.goto(m.Nav(self.start, m.DIRECT_ROOT))
        # csl's resume flow: Home opens with the resume banner, then the confirm
        # question lands as soon as the lane rows are readable. A model csl cannot
        # launch never fails the resume (the question degrades to Pick / Cancel).
        _resume_info_json = os.environ.get("CSL_RESUME_INFO")
        _resume_banner = bool(os.environ.get("CSL_RESUME_BANNER"))
        if _resume_info_json or _resume_banner:
            self.call_after_refresh(self._resume_start, _resume_info_json, _resume_banner)
        # Menu first, then warm the model lists in the background (plan R13/R14): by the time
        # the user presses `c` the slow remote inventory (~1-6 s) is usually already cached.
        self.call_after_refresh(self._prefetch, ("local", "remote"))
        self.set_interval(LOADING_INTERVAL, self._tick_loading)
        import threading
        # 0.53.0: track the daemon background threads and give them a stop event, so
        # stop_background() can join them before a test's temp dirs are removed
        # (flake-pre-existing-pty-picker: Errno 66 rmtree race with _gather_stats_async).
        self._bg_stop = threading.Event()
        self._bg_threads = []
        for target in (self._detect_hw_async, self._gather_stats_async, self._takeover_state_async,
                       self._orphan_poll_async):
            t = threading.Thread(target=target, daemon=True)
            self._bg_threads.append(t)
            t.start()

    def _resume_start(self, info_json, banner):
        info = None
        if info_json:
            try:
                info = json.loads(info_json)
                if not isinstance(info, dict):
                    info = None
            except ValueError:
                info = None
        if info:
            title = info.get("title") or "the session"
            disp = info.get("display") or "the last model"
            eff = info.get("effort")
            self.state_notices.append(f'↻ Resuming "{title}" · last ran on {disp}'
                                      + (f" @ {eff}" if eff else ""))
        elif banner:
            self.state_notices.append(
                "↻ Resuming — pick a model (claude will list the sessions)")
        if info:
            self._resume_info = info
            offer = m.resume_offer(info, self._resume_launchable)
            self.push_screen(
                ConfirmPanel(offer.question, offer.detail, offer.choices),
                lambda ans: self._resume_answer(offer, ans))

    def _resume_launchable(self, lane, alias):
        # Same availability data the lists render: a local alias is on disk and
        # registered (not auto-scanned); a remote alias has a key, is not broken
        # and its provider is not hidden. Any failure preselects nothing — the
        # question still works, with only Pick / Cancel.
        try:
            if lane == "local":
                rows = self.cache.get("local")
                if rows is None:
                    rows = globals()["load_local_models"]()
                return any(getattr(r, "alias", None) == alias
                           and not getattr(r, "auto_scanned", False) for r in rows)
            if lane == "remote":
                rows = self.cache.get("remote")
                if rows is None:
                    rows = globals()["load_remote_agents"]()
                return any(getattr(r, "alias", None) == alias
                           and getattr(r, "has_key", False)
                           and not getattr(r, "broken", False)
                           and not m.is_provider_hidden(self.settings, getattr(r, "provider", ""))
                           for r in rows)
        except Exception:
            return False
        return False

    def _resume_answer(self, offer, answer):
        cid = answer[0] if isinstance(answer, (tuple, list)) else answer
        if not answer or cid == "cancel":
            # Cancel exits csl with nothing launched (spec §3). Clear the resume
            # state first: a leftover CSL_CLAUDE_ARGS would otherwise append
            # --resume <old-id> to the next launch from this process.
            os.environ.pop("CSL_CLAUDE_ARGS", None)
            os.environ.pop("CSL_RESUME_INFO", None)
            os.environ.pop("CSL_RESUME_BANNER", None)
            self.state_notices = [n for n in self.state_notices
                                  if not n.startswith("↻")]
            self.exit()
            return
        if cid == "relaunch" and offer.alias:
            self._resume_launch(offer)
        else:                               # Pick: open the session's lane with the
            self._resume_preselect()        # row selected, or Home when it is unknown

    def _resume_launch(self, offer):
        lane, alias, effort = offer.lane or "remote", offer.alias, offer.effort
        self.call_after_refresh(self._do_resume_launch, lane, alias, effort)

    def _do_resume_launch(self, lane, alias, effort):
        if lane == "local":
            argv = ["local", alias] + ([effort] if effort else [])
        else:
            argv = ["remote"] + (["--effort", effort] if effort else []) + [alias]
        req = m.LaunchRequest(lane=lane, argv=argv, env={}, selected_id=alias)
        self.run_child(command_for(req), pause=True)

    def _resume_preselect(self):
        info = getattr(self, "_resume_info", None) or {}
        lane = (info.get("lane") or "home")
        lane = lane if lane in ("local", "remote") else "home"
        self.goto(m.Nav(lane, m.HOME_OWNED))
        # "Pick another" opens the lane's MODEL list, not only its header rows
        # (RemoteScreen hides the list until chosen; local shows it already).
        sm = self.screen_model
        if hasattr(sm, "_toggle_choose_model") and not getattr(sm, "_choose_model_visible", False):
            sm._toggle_choose_model()
            self._sync_screen_from_cache(sm)
            self._rerender_keep_focus()
        self._resume_highlight_pending = True    # until the row is highlighted
        self.call_after_refresh(self._resume_highlight)

    def _resume_highlight(self):
        info = getattr(self, "_resume_info", None) or {}
        alias = info.get("model_alias")
        try:
            option_list = self.screen.query_one("#rows", OptionList)
        except Exception:
            return
        for i, option in enumerate(option_list.options):
            if option.id in (f"i:{alias}", f"g:{alias}"):
                option_list.highlighted = i
                self._resume_highlight_pending = False   # landed: stop re-asserting
                break

    def _handoff_warm_finisher(self):
        """0.55.8 Task 2 (R2/R5): ONE idempotent hand-off, registered for the quit action,
        atexit, SIGHUP and SIGTERM. Stops the warm pool, then hands every tracked catalog id
        with NO cache entry to the detached finisher (R5: re-derived from the cache, so
        in-flight writes that landed count as done). Never joins a network call (R4)."""
        if self._warm_finisher_started:
            return
        self._warm_finisher_started = True
        if os.environ.get("LA_PICKER_HF_LOOKUP", "1") == "0":
            return                               # warm-up disabled: spawn nothing
        try:
            if self._bg_stop is not None:
                self._bg_stop.set()
            deadline = time.monotonic() + 0.8      # R4: the hand-off never waits on network
            for t in getattr(self, "_bg_threads", []):
                if t.is_alive():
                    try:
                        t.join(timeout=max(0.0, deadline - time.monotonic()))
                    except Exception:
                        pass
            try:
                fp = _footprint()
                cache_path = Path(fp._hf_cache_path())
                on_disk = json.loads(cache_path.read_text()) if cache_path.exists() else {}
            except Exception:
                on_disk = {}
            remaining = [mid for mid in self._warm_pending if mid.lower() not in on_disk]
            _spawn_warm_finisher(remaining)
        except Exception:
            pass

    def _maybe_warm_status(self):
        """R7: one status line when the last finisher outcome was a failure or left ids."""
        note = warm_status_line()
        if note:
            self.state_notices.append(note)
            self.render_model()

    def stop_background(self, timeout: float = 5.0):
        """0.53.0: signal and join the daemon background threads (About stats, hw detect,
        prefetch, catalog warm-up). Call after run_test() exits, BEFORE any temp-dir cleanup —
        a still-running stats thread calling call_from_thread on a closed loop is what raced
        the TemporaryDirectory cleanup (Errno 66).
        0.57.3 (waypoint recurring-pty-gate-flakes): the join timeout now scales with the
        1-minute load average (same mapping as tests/loadscale: clamp(load/2, 1, 8)) — under
        gate load a fixed 5 s left threads alive, and their late call_from_thread on the
        closed loop surfaced as the teardown CancelledError flake family. A thread that STILL
        does not finish is reported loudly on stderr and recorded on _bg_stragglers (never
        silent): a teardown that leaves a live thread must be visible, not swallowed."""
        try:
            load = os.getloadavg()[0]
            scale = max(1.0, min(8.0, load / 2.0))
        except (OSError, AttributeError):
            scale = 1.0
        ev = getattr(self, "_bg_stop", None)
        if ev is not None:
            ev.set()
        self._bg_stragglers = []
        for t in getattr(self, "_bg_threads", []):
            if t.is_alive():
                t.join(timeout * scale)
                if t.is_alive():
                    self._bg_stragglers.append(t.name)
                    # no emoji literal here: test_no_emoji_literals_in_picker_source scans
                    # this file's CODE lines and fails on any (emojis live in config/emoji.sh)
                    print(f"WARNING stop_background: thread {t.name!r} still alive after "
                          f"{timeout * scale:.1f}s (load {load:.1f})", file=sys.stderr)

    def _gather_stats_async(self):
        """About-screen usage stats, gathered in the background (never blocks the first
        paint; re-renders only if About is on screen when they land)."""
        import subprocess
        st = {}
        try:
            # one line per REGISTERED backend family (Task 9b): real health from the managers,
            # the pin from the LIVE config — never a bare ~/.venvs glob (that listed the user's
            # own hf-py312), never backend-pin.txt (a file no code writes, so no pin ever showed).
            st["backends"] = m.about_backend_lines(Path.home(), REPO) or ["none"]
        except Exception:
            pass
        # 0.50.0 F4: the prefetch runs concurrently with this gather — wait for the caches
        # so the About counts are real, never a false 0 from an empty-not-yet-loaded cache.
        import time as _time
        for _ in range(40):
            if self._bg_stop is not None and self._bg_stop.is_set():
                return                      # 0.53.0: stopping — never touch the closed loop
            if self.cache.get("local") is not None and self.cache.get("remote") is not None:
                break
            _time.sleep(0.1)
        try:
            models = self.cache.get("local") or []
            st["local_models"] = len([x for x in models if not getattr(x, "auto_scanned", False)])
            try:
                out = subprocess.run(["du", "-sm", str(Path.home() / ".models")],
                                     capture_output=True, text=True, timeout=8)
                if out.returncode == 0 and out.stdout.strip():
                    st["local_gb"] = float(out.stdout.split()[0]) / 1024.0
            except Exception:
                pass
        except Exception:
            pass
        try:
            agents = self.cache.get("remote") or []
            provs = sorted({a.provider for a in agents if a.has_key})
            st["providers"] = ", ".join(provs) if provs else "none"
            if agents:
                lane = m.RemoteScreen(self.settings, agents)
                # 0.50.8: About counts through the ONE shared function the RemoteScreen
                # subheadline uses, over the SAME data — roster + the catalogs the remote
                # screen would see (disk cache + this session's fetches). Counts the rows
                # that have landed, so parity holds even mid-load.
                lane.load_cached_catalogs()
                for prov, rows in getattr(self, "catalog_rows", {}).items():
                    if rows:
                        lane.catalogs[prov] = list(rows)
                st["remote_visible"], st["remote_hidden"] = m.remote_visibility_counts(
                    self.settings, lane.agents, lane.catalogs)
        except Exception:
            pass
        rl = getattr(self.settings, "rate_limiter", None) or {}
        if rl:
            st["rate_limiter"] = ", ".join(f"{k}={v}" for k, v in sorted(rl.items()))

        def apply():
            self.settings.stats = st
            if isinstance(self.screen_model, m.AboutScreen):
                self.render_model()
        try:
            self._from_thread(apply)
        except RuntimeError:
            pass    # 0.53.0: loop already closed during shutdown — the flake's warning source

    ORPHAN_POLL_S = 15

    def _orphan_poll_async(self):
        """Home's orphan count, re-measured every ORPHAN_POLL_S seconds off the UI thread: the
        clean-up row greys out at zero and becomes clickable again when a new orphan appears.
        LA_ORPHAN_POLL=0 opts out (the test harness: a picker start may not call la-evict)."""
        if os.environ.get("LA_ORPHAN_POLL", "1") == "0":
            return
        while not self._bg_stop.is_set():
            self._apply_orphan_count(m.count_orphans())
            self._bg_stop.wait(self.ORPHAN_POLL_S)

    def _apply_orphan_count(self, n):
        if n is None or self._bg_stop.is_set():
            return                       # could not tell: keep the last known state
        def apply():
            self._orphan_count = n
            sm = self.screen_model
            if isinstance(sm, m.HomeScreen) and sm.orphan_count != n:
                sm.orphan_count = n
                if not getattr(self, "pending_prompt", None):
                    self._rerender_keep_focus()
        try:
            self._from_thread(apply)
        except Exception:
            pass    # loop closed during shutdown, as _detect_hw_async

    def _start_evict(self, mode, argv):
        t = threading.Thread(target=self._evict_async, args=(mode, argv), daemon=True)
        self._bg_threads.append(t)
        t.start()
        self._rerender_keep_focus()      # the rows show "working…" and ignore a second press

    def _evict_async(self, mode, argv):
        """Runs la-evict.sh off the UI thread (a SIGTERM wait can take seconds), then reports
        its RESULT line as a toast and re-measures the orphans."""
        try:
            r = _run(["bash", str(m.EVICT_SH), *argv], timeout=120)
            rc = r.returncode
            lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("RESULT:")]
            msg = (lines[-1] if lines else (r.stderr or "la-evict.sh printed no RESULT").strip())[:300]
        except (OSError, subprocess.SubprocessError) as exc:
            rc, msg = 1, f"la-evict.sh failed: {exc}"
        n = m.count_orphans()
        def apply():
            sm = self.screen_model
            if isinstance(sm, m.HomeScreen):
                sm.note_evict_done(mode, rc)
                if n is not None:
                    sm.orphan_count = n
                    self._orphan_count = n
                self._rerender_keep_focus()
            self.notify(msg, severity="information" if rc == 0 else "warning", timeout=8)
        try:
            self._from_thread(apply)
        except Exception:
            pass

    def _takeover_state_async(self):
        """0.67.11: the takeover watch agent's state (`launchctl list`) is read here, off the UI
        thread — the settings row used to run it on every render; repaint once it lands."""
        m.refresh_takeover_watch_state()
        if self._bg_stop is not None and self._bg_stop.is_set():
            return

        def apply():
            if not getattr(self, "pending_prompt", None):
                self._rerender_keep_focus()
        try:
            self._from_thread(apply)
        except Exception:
            pass    # loop closed/cancelled during shutdown, as _detect_hw_async

    def _detect_hw_async(self):
        """Background hardware detection: runs after the menu is already painted, caches
        the result, and re-renders only if the values actually changed."""
        hw = _detect_hw()
        if self._bg_stop is not None and self._bg_stop.is_set():
            return                      # 0.53.0: stopping — never touch the closed loop
        _write_hw_cache(hw)
        _export_hw_env(hw)              # fresh values replace the cache-seeded export

        def apply():
            sm = self.screen_model
            before = getattr(sm, "policy", "") if sm is not None else ""
            (self.settings.hw_os, self.settings.hw_distro, self.settings.hw_hardware,
             self.settings.hw_ram_gb, self.settings.hw_gpu) = hw
            after = getattr(sm, "policy", "") if sm is not None else ""
            # Re-render only when the visible subheadline actually changes (e.g. generic
            # "Linux PC" -> "Ubuntu … PC" on first launch); on macOS the platform fallback
            # already produced the same line, so no mid-interaction redraw (flaky arrow
            # keys, 2026-10-29).
            if before != after:
                self.render_model()
        try:
            self._from_thread(apply)
        except Exception:
            pass    # 0.53.0: loop closed/cancelled during shutdown (RuntimeError, CancelledError)

    # --- background inventory ----------------------------------------------------------------
    LOADERS = {"local": "load_local_models", "remote": "load_remote_agents", "catalog": "load_catalog"}

    def _prefetch(self, kinds):
        import threading
        if not hasattr(self, "_loading"):
            self._loading = set()
        for kind in kinds:
            if kind in self.cache or kind in self._loading:
                continue                      # cached, or a load is already running (coalesce)
            self._loading.add(kind)
            t = threading.Thread(target=self._load_in_thread, args=(kind,), daemon=True)
            self._bg_threads.append(t)      # 0.53.0: tracked for stop_background()
            t.start()

    def _load_in_thread(self, kind):
        try:
            if kind.startswith("versions:"):
                data, err = load_versions(kind), None
            elif kind.startswith("rcat:"):
                data, err = load_remote_catalog(kind), None
            else:
                data, err = globals()[self.LOADERS[kind]](), None
                if kind == "local" and self.settings.local_registry.get("auto_sync"):
                    note = auto_sync_registry(data)
                    if note:
                        data = load_local_models()         # the registry changed: read it again
                        try:
                            self._from_thread(self._warn_here, note)
                        except RuntimeError:
                            pass    # 0.53.0: loop closed during shutdown
        except Exception as exc:              # surfaced as a status warning, never swallowed
            # A versions screen shows its own failure in place of "nothing to choose" (_loaded).
            data, err = [], (str(exc) if kind.startswith("versions:")
                             else f"{kind} model list failed to load: {exc}")
        if kind == "remote" and data:
            # 0.51.0: pinned inventory rows get the SAME local-capable verdict as catalog
            # rows, so the remote picker can filter them (default) / sort them last (shown) —
            # before this only catalog rows were ever judged, so Laguna XS & co. showed.
            # 0.67.10: judged HERE, in the loader thread — the first verdict reads the device
            # budget (estimator + hardware detection), which inside _loaded froze the UI
            # thread for 1-2 s as the roster landed (hover and clicks dead).
            for a in data:
                if not a.local_capable:
                    try:
                        a.local_capable = bool(catalog_local_capable(a.provider, a.model_id or a.alias))
                    except Exception:
                        pass
            m._anthropic_base_providers()   # 0.67.11: its one-time registry parse, here not in a render
        try:
            self._from_thread(self._loaded, kind, data, err)
        except RuntimeError:
            pass    # 0.53.0: loop closed during shutdown
        # 0.50.8: deliver the rows FIRST (above), then warm the HF cache in the background —
        # the warm-up must never delay a provider's rows (it used to run inside
        # load_remote_catalog, serially, before the rows were returned).
        if (kind.startswith("rcat:") and data and not err
                and os.environ.get("LA_PICKER_HF_LOOKUP", "1") != "0"):
            ids = [c.model_id for c in data][:HF_WARM_LIMIT]
            import threading
            prov = kind.split(":", 1)[1] if kind.startswith("rcat:") else "remote"
            t = threading.Thread(target=self._warm_catalog_bg, args=(prov, ids), daemon=True)
            self._bg_threads.append(t)      # 0.53.0: tracked for stop_background()
            t.start()
        # fix/runtime-model-facts (F4): the ROSTER rows warm too — same background warm-up, same
        # kill switch, after the rows were delivered.
        if (kind == "remote" and data and not err
                and os.environ.get("LA_PICKER_HF_LOOKUP", "1") != "0"):
            import threading
            for prov, ids in _roster_warm_groups(data).items():
                t = threading.Thread(target=self._warm_catalog_bg, args=(prov, ids[:HF_WARM_LIMIT]),
                                     daemon=True)
                self._bg_threads.append(t)
                t.start()

    def _warm_catalog_bg(self, provider, model_ids):
        """HF size/age warm-up for a landed catalog, in the background (0.50.8; 0.55.8 Task 2:
        unsized first, bounded pool, and the ids are tracked in _warm_pending so the exit
        hand-off can finish what this run did not attempt). Re-renders when it finishes."""
        self._warm_pending.update(model_ids)
        try:
            _warm_hf_cache(provider, model_ids, stop=self._bg_stop)
        except Exception:
            return

        def apply():
            sm = self.screen_model
            # fix/runtime-model-facts: roster rows carry facts attached at load time; refresh
            # them from the now-warm cache before the rebuild reads them.
            _attach_limits_facts((getattr(self, "cache", {}) or {}).get("remote") or [])
            # 0.54.0 Task 3: after the warm-up, REBUILD the groups — the size suffix is baked
            # into the Item label at regroup/catalog-build time, so a bare render_model never
            # painted the sizes. Remote (list open) and Lowkey's API groups both.
            if isinstance(sm, m.RemoteScreen) and getattr(sm, "_choose_model_visible", False):
                sm._refresh_keep_open()
                self.render_model()
            elif isinstance(sm, m.LowkeyScreen) and getattr(sm, "_choose_model_visible", False):
                sm.refresh_keep_open()             # 0.55.8 Task 3: keep the open group
                self.render_model()
        try:
            self._from_thread(apply)
        except RuntimeError:
            pass    # 0.53.0: loop closed during shutdown

    def _loaded(self, kind, data, err):
        self._loading.discard(kind)
        if not self._loading & self.STARTUP_KINDS:
            self._startup_loading = False     # startup prefetch done: drop the label even if no re-render follows
            if self.screen_model is not None:
                self._set_policy(getattr(self.screen_model, "policy", ""))
                self.query_one("#version", Static).update(getattr(self.screen_model, "version_line", ""))
        self.cache[kind] = data             # remote rows arrive already judged (_load_in_thread)
        if err and err not in self.state_warnings and not kind.startswith("versions:"):
            self.state_warnings.append(err)
        sm = self.screen_model
        # 0.54.0 Task 5: the three per-kind fill branches above are gone — ONE idempotent
        # cache→screen sync does it, whatever the order of load vs screen build.
        if self._sync_screen_from_cache(sm):
            self._rerender_keep_focus()
        # The resume "Pick" preselection survives the arrival of the list: a rebuild
        # resets OptionList.highlighted (memory textual-optionlist-highlight-reset).
        if getattr(self, "_resume_highlight_pending", False):
            self._resume_highlight()
        if kind == "remote":
            # Eager warm-up: fetch every keyed provider's catalog once this session, so the
            # counts and the model lists are real from the first paint (user decision
            # 2026-10-27, waypoint csl-remote-provider-catalogs).
            kinds = self._eager_catalog_kinds()
            if kinds:
                self._prefetch(tuple(kinds))
        if kind.startswith("rcat:"):
            prov = next((a.provider for a in (self.cache.get("remote") or [])
                         if a.alias == kind.split(":", 1)[1]), None)
            if prov is not None and not err and data:
                # Keep what landed even when no remote screen is showing (the eager fetch
                # lands on the home screen): counts feed the home row, rows hydrate a
                # remote screen built later. An empty success is INCONCLUSIVE (rate-limited
                # providers answer empty): recording it would pin the provider pinned-only
                # and block the disk cache (review finding 5).
                if not hasattr(self, "catalog_rows"):
                    self.catalog_rows = {}
                self.catalog_rows[prov] = list(data)
                if not hasattr(self, "catalog_counts"):
                    self.catalog_counts = {}
                self.catalog_counts[prov] = len(data)
            if isinstance(sm, m.HomeScreen):
                sm.catalog_total = self._home_catalog_total()   # the sum grows as fetches land
            if isinstance(sm, m.RemoteScreen):
                sm.set_catalog(kind.split(":", 1)[1], data, err)
                self._sync_screen_from_cache(sm)   # 0.54.0: a late catalog paints without a keystroke
            if err in self.state_warnings:
                self.state_warnings.remove(err)    # shown as the group's own error row instead
            self.cache.pop(kind, None)             # the screen keeps it; a failed load can be retried
        if isinstance(sm, m.VersionsScreen) and kind == sm.inventory_kind:
            sm.set_entries(data)
            sm.load_error = err
            if not getattr(self, "pending_prompt", None):
                self.render_model()
                self.query_one("#rows", OptionList).focus()   # arrows move through versions at once
            return
        elif isinstance(sm, m.DownloadScreen) and kind == "catalog" and not sm.entries:
            entries, free, head = data if data else ([], 0.0, 100.0)
            self.screen_model = m.DownloadScreen(self.settings, entries, free, head, sm.owner)
        elif isinstance(sm, m.HomeScreen) and kind in ("local", "remote"):
            if kind == "local":
                sm.local_count = len(data)
            else:
                sm.remote_count = len(data)
                sm.catalog_total = self._home_catalog_total()
        if not getattr(self, "pending_prompt", None):
            self._rerender_keep_focus()

    STARTUP_KINDS = {"local", "remote"}

    def _startup_pending(self):
        """True while the startup prefetch is still running (drives the subtitle's loading label)."""
        if not self._startup_loading:
            return False
        loading = getattr(self, "_loading", None)
        return loading is None or bool(loading & self.STARTUP_KINDS)   # None: prefetch not started yet

    def _from_thread(self, fn, *args):
        """call_from_thread for every background thread here: the callback is dropped once the
        app is closing. Teardown empties the screen stack while the loop still runs, so a late
        loader's query_one('#policy') raised NoMatches (user report 2026-12-04); callers keep
        their own `except` for the later closed-loop RuntimeError."""
        return self.call_from_thread(self._unless_closing, fn, *args)

    def _unless_closing(self, fn, *args):
        # Runs ON the UI thread, so the check and the callback cannot be split by teardown.
        if getattr(self, "_closing", False) or not self.is_running:
            return None
        return fn(*args)

    def _set_policy(self, text):
        pol = self.query_one("#policy", Static)
        pol.update(text)
        # About uses a styled multi-line readout in the default color, not the cyan
        # subheadline (user 2026-10-30); every other screen keeps the cyan identity line.
        pol.styles.color = "ansi_default" if isinstance(self.screen_model, m.AboutScreen) else ec.SUBHEADLINE_CYAN_CSS

    def _startup_policy(self):
        # The label rides the subtitle's FIRST line; the version footer is a separate widget.
        p = getattr(self.screen_model, "policy", "")
        if not isinstance(p, str):
            p = p.plain
        head, sep, rest = p.partition("\n")
        return head + "  " + loading_label(self._loading_frame) + sep + rest

    def _startup_tick(self):
        """Animate the subtitle's startup label: hourglass flips and dots step, like the status line."""
        if not self._startup_pending():
            return False
        self._set_policy(self._startup_policy())
        self.query_one("#version", Static).update(getattr(self.screen_model, "version_line", ""))
        return True

    def _waiting_for(self):
        """The inventory the visible screen is waiting on, if any (drives the loading line)."""
        sm = self.screen_model
        loading = getattr(self, "_loading", set())
        if isinstance(sm, m.RemoteScreen) and sm._choose_model_visible and (
                "remote" in loading or getattr(sm, "_catalog_pending", None)
                or any(k.startswith("rcat:") for k in loading)):
            return "remote"      # 0.50.8: per-provider catalog fetches animate too, not only the roster
        if isinstance(sm, (m.LocalScreen, m.LowkeyScreen)) and getattr(sm, "_choose_model_visible", True) and "local" in loading:
            return "local"
        if isinstance(sm, m.DownloadScreen) and "catalog" in loading:
            return "catalog"
        if isinstance(sm, m.VersionsScreen) and sm.inventory_kind in loading:
            return "versions"
        return None

    def _tick_loading(self):
        waiting = self._waiting_for()
        if waiting or self._startup_pending():
            self._loading_frame += 1          # one shared beat, so the two labels stay in step
        if waiting:
            what = "loading versions" if waiting == "versions" else "loading models"
            # The loader animates in the list it is filling, never in the bottom #status row
            # (0.56.14 rule, user 2026-11-13: a bottom-pinned loader is easily overlooked).
            try:
                rows = self.query_one("#rows", OptionList)
            except NoMatches:
                rows = None
            if rows is not None and rows.option_count == 1 and \
                    getattr(rows.get_option_at_index(0), "id", None) == "empty":
                rows.replace_option_prompt_at_index(
                    0, Text("  " + loading_label(self._loading_frame, what), style="dim"))
        self._startup_tick()                  # independent of the status line: both can be animating

    def _rerender_keep_focus(self):
        actions_list = self.query_one("#actions", OptionList)
        idx = actions_list.highlighted
        if self.focused is actions_list and idx is not None and idx < len(getattr(self, "action_ids", [])):
            self._rerender_keep_action(idx)
        else:
            self.render_model(keep=(lambda h: f"{'g' if h[0] == 'group' else 'i'}:{h[1]}" if h else None)(self._highlighted()))

    # --- navigation ------------------------------------------------------------------------
    def build(self, nav: m.Nav) -> m.Screen:
        s = self.settings
        if nav.target == "home":
            # Pass counts as None initially; they'll be loaded lazily
            return m.HomeScreen(s, local_count=None, remote_count=None, owner=nav.owner)
        if nav.target == "about":
            return m.AboutScreen(s, nav.owner)
        if nav.target == "local":
            return m.LocalScreen(s, models=None, owner=nav.owner)
        if nav.target == "remote":
            return m.RemoteScreen(s, agents=None, owner=nav.owner)
        if nav.target == "lowkey":
            return m.LowkeyScreen(s, models=None, owner=nav.owner,
                                  api_agents=self.cache.get("remote") or [])   # 0.50.1: API chooser
        if nav.target == "download":
            return m.DownloadScreen(s, entries=None, free_gb=None, headroom_gb=None, owner=nav.owner)
        if nav.target == "rate_limiter":
            return m.RateLimiterScreen(s, nav.owner, on_save=self._save_rl)
        if nav.target == "memguard":
            return m.MemoryGuardScreen(s, nav.owner, on_save=self._save_mg)
        if nav.target == "runtime_manager":
            return m.RuntimeManagerScreen(s, nav.owner)
        if nav.target == "api_keys":
            return m.APIKeysScreen(s, nav.owner)
        if nav.target == "cloud_config":
            return m.CloudConfigScreen(s, nav.owner)
        raise ValueError(nav.target)

    def _warn_here(self, msg: str):
        """A warning about THIS screen's action: shown here, dropped on the next screen change
        (user 2026-10-16: the cleanup result followed them to Home and Remote)."""
        self.state_warnings.append(msg)
        self._screen_warnings = getattr(self, "_screen_warnings", set()) | {msg}

    def goto(self, nav: m.Nav):
        scoped = getattr(self, "_screen_warnings", set())
        if scoped:
            self.state_warnings = [w for w in self.state_warnings if w not in scoped]
            self._screen_warnings = set()
        # Build screen WITHOUT loading inventory (lazy loading)
        # Inventory will be loaded on-demand when user toggles "Choose model"
        s = self.settings
        if nav.target == "home":
            local = self.cache.get("local")
            remote = self.cache.get("remote")
            self.screen_model = m.HomeScreen(s, len(local) if local else None, len(remote) if remote else None,
                                             self._home_catalog_total(), nav.owner)
            self.screen_model.on_evict = self._start_evict
            self.screen_model.orphan_count = getattr(self, "_orphan_count", None)
        elif nav.target == "about":
            self.screen_model = m.AboutScreen(s, nav.owner)
        elif nav.target == "local":
            # Pass models only if already cached; otherwise pass None for lazy loading
            local = self.cache.get("local")
            self.screen_model = m.LocalScreen(s, local, nav.owner)
            if local is not None:
                self.screen_model.set_models(local, MISSING_MODELS)
        elif nav.target == "remote":
            remote = self.cache.get("remote")
            self.screen_model = m.RemoteScreen(s, remote, nav.owner)
            if remote is not None:
                self._hydrate_catalogs(self.screen_model)   # cached lists paint at once
            if remote:                       # R5 Task 3: the startup sweep (worker thread)
                threading.Thread(
                    target=m.run_sweeper,
                    args=([(a.alias, a.provider, a.model_id) for a in remote],),
                    daemon=True, name="csl-r5-sweeper").start()
        elif nav.target == "lowkey":
            local = self.cache.get("local")
            self.screen_model = m.LowkeyScreen(s, local, nav.owner,
                                               api_agents=self.cache.get("remote") or [])
        elif nav.target == "download":
            # 0.22.3's background loading dropped the catalog load, so this screen always
            # opened empty. It now loads like local/remote and fills in via _loaded().
            catalog_data = self.cache.get("catalog")
            if catalog_data:
                entries, free, head = catalog_data
            else:
                entries, free, head = [], 0.0, 100.0
                self._prefetch(("catalog",))
            self.screen_model = m.DownloadScreen(s, entries, free, head, nav.owner)
        elif nav.target == "rate_limiter":
            self.screen_model = m.RateLimiterScreen(s, nav.owner, on_save=self._save_rl)
        elif nav.target == "memguard":
            self.screen_model = m.MemoryGuardScreen(s, nav.owner, on_save=self._save_mg)
        elif nav.target == "runtime_manager":
            self.screen_model = m.RuntimeManagerScreen(s, nav.owner)
        elif nav.target == "runtime":
            self.screen_model = m.RuntimeScreen(s, nav.owner)
        elif nav.target == "runtime_launchd":
            self.screen_model = m.LaunchdScreen(s, nav.owner)
        elif nav.target == "api_keys":
            self.screen_model = m.APIKeysScreen(s, nav.owner)
        elif nav.target.startswith("runtime_versions:"):
            # Always a fresh list: an install/remove a moment ago changes what is there.
            sm = m.VersionsScreen(s, nav.target.split(":", 1)[1], owner=m.SUB)
            self.cache.pop(sm.inventory_kind, None)
            self._prefetch((sm.inventory_kind,))
            self.screen_model = sm
        elif nav.target == "remote_filters":
            self.screen_model = m.RemoteFiltersScreen(s, nav.owner)
        elif nav.target == "tool:tournament":
            self.screen_model = m.TournamentScreen(s, nav.owner)
        elif nav.target == "cloud_config":
            self.screen_model = m.CloudConfigScreen(s, nav.owner)
        elif nav.target == "theme_config":
            self.screen_model = m.ThemeConfigScreen(s, nav.owner)
        else:
            raise ValueError(nav.target)

        self.nav = nav
        self.render_model()

    def render_model(self, keep: str | None = None):
        sm = self.screen_model
        self.query_one("#title", Static).update(Text(sm.title, style="bold"))
        # Startup: the label shows at once and animates (_startup_tick) until the prefetch lands.
        # It used to be drawn on the first render only and never updated, so it looked frozen.
        policy = self._startup_policy() if self._startup_pending() else getattr(sm, "policy", "")
        self._set_policy(policy)
        self.query_one("#version", Static).update(getattr(sm, "version_line", ""))
        rows = self.query_one("#rows", OptionList)
        rows.clear_options()
        self.row_ids = []

        # 0.54.0 Task 5: ONE idempotent cache→screen sync at every render — the former
        # race-dependent fill sites (the render-time lowkey fill below, _handle_lazy_load's
        # inline fills, _loaded's per-kind branches) are replaced by this single call.
        self._sync_screen_from_cache(sm)
        # Handle lazy loading when "Choose model" is toggled (triggering only; filling is the sync)
        self._handle_lazy_load()
        # An open remote provider group fetches its live catalog once, in the background. Every
        # way a group opens (Enter, Right, the automatic first group) passes through here.
        if isinstance(sm, m.RemoteScreen) and sm._choose_model_visible:
            kind = sm.catalog_kind_needed()
            if kind:
                self._prefetch((kind,))

        # Conditionally show model list based on _choose_model_visible
        show_models = True
        if isinstance(sm, (m.LocalScreen, m.RemoteScreen, m.LowkeyScreen)):
            show_models = getattr(sm, '_choose_model_visible', False)

        # Show/hide the rows container
        rows.display = show_models
        # flex spacer keeps status+version at the bottom when no model list is shown
        self.query_one("#layout", Vertical).set_class(not show_models, "no-rows")
        # 0.51.0 (user 2026-11-03): on the backend manager the chooser hugs its rows and the
        # menu items follow after exactly two blank rows — not pinned to the window bottom.
        # 0.56.5 (user): API keys gets the same compact-rows layout as the backend manager —
        # Back follows the provider accordion after exactly two blank rows, not window-bottom.
        # 0.56.5 (user): API keys gets the same compact-rows layout as the backend manager —
        # Back follows the provider accordion after exactly two blank rows, not window-bottom.
        self.query_one("#layout", Vertical).set_class(
            isinstance(sm, (m.RuntimeManagerScreen, m.APIKeysScreen)), "compact-rows")
        # 0.51.0 (user): on the remote model list, one less empty line before the first provider.
        rows.styles.margin_top = 0 if isinstance(sm, m.RemoteScreen) else 1
        # No input box unless a prompt is actually pending (user 2026-10-30: About and
        # other plain menus must not show an empty textbox at the bottom).
        if not getattr(self, "pending_prompt", None):
            self.query_one("#prompt", Input).display = False

        # The live model filter (user, 2026-10-21; the Local list too since 2026-10-22): the
        # box sits at the top of the open model list, seeded with any filter still active,
        # and takes focus the moment the list opens so typing filters from the very first
        # character — no prompt, no Enter. Tracked per SCREEN, so switching Local <-> Remote
        # with the list open seeds and focuses the box for the new screen.
        search = self.query_one("#search", Input)
        was_open = getattr(self, "_search_owner", None) is sm
        search.display = isinstance(sm, MODEL_LIST_SCREENS) and show_models
        if search.display and not was_open:
            search.value = sm.search
            search.placeholder = "type to filter models — results narrow from the first character"
            search.focus()
        self._search_owner = sm if search.display else None

        # 0.50.8: hand the remote screen the current animation tick and the providers whose
        # catalog fetch is in flight right now, so every pending group renders its own
        # animated placeholder (stable row id — a per-tick id would be a DuplicateID).
        if isinstance(sm, m.RemoteScreen):
            sm.loading_frame = self._loading_frame
            sm._fetch_in_flight = {a.provider for a in (self.cache.get("remote") or [])
                                   if f"rcat:{a.alias}" in getattr(self, "_loading", set())}
        # (the LowkeyScreen render-time fill that lived here is gone — _sync_screen_from_cache
        # at the top of this render does it, idempotently, 0.54.0 Task 5)

        # Check if screen has accordion with groups (RuntimeManagerScreen has accordion but no groups)
        has_groups = hasattr(sm, 'accordion') and sm.accordion is not None and len(sm.accordion.groups) > 0

        if show_models and has_groups:
            for kind, obj in sm.accordion.rows():
                if kind == "group":
                    # Separator/blank groups (id "__…" with an empty label): render as blank
                    # disabled row, but keep row_ids aligned by appending None so UI index
                    # matches row_ids index. (0.56.5 adds __sp1__/__sp2__ spacing rows.)
                    if not obj.label and obj.id.startswith("__"):
                        rows.add_option(Option("", id=f"sep:{obj.id}", disabled=True))   # unique per blank row
                        self.row_ids.append(None)
                        continue
                    if getattr(obj, "style", ""):         # an action header, not a fold
                        rows.add_option(Option(Text(obj.label, style=obj.style), id=f"g:{obj.id}"))
                        self.row_ids.append(("group", obj.id))
                        continue
                    mark = "▾" if sm.accordion.is_open(obj.id) else "▸"
                    rows.add_option(Option(f"{mark} {obj.label}", id=f"g:{obj.id}"))
                    self.row_ids.append(("group", obj.id))
                else:
                    queued = isinstance(sm, m.DownloadScreen) and obj.id in sm.queue
                    box = "[x] " if queued else ("[ ] " if isinstance(sm, m.DownloadScreen) else "")
                    # Text whenever a box is drawn: a str "[x]" is markup and renders as nothing.
                    label = f"    {box}{obj.label}"
                    style = getattr(obj, "style", "")
                    rows.add_option(Option(Text(label, style=style) if (style or box) else label,
                                           id=f"i:{obj.id}"))
                    self.row_ids.append(("item", obj.id))

        # The "(nothing to show here yet)" placeholder only makes sense on model-list
        # screens (empty while loading). Plain menus (About, settings sub-screens, …)
        # get no placeholder row at all (user 2026-10-30).
        # 0.56.14 rule (user 2026-11-13): a loader sits WHERE the content it loads will appear —
        # so EVERY screen waiting on a list (versions, download catalog, model lists) animates
        # here, as the list's first row, and never in the bottom-pinned #status row.
        waiting = self._waiting_for() if not self.row_ids else None
        if waiting:
            what = "loading versions" if waiting == "versions" else "loading models"
            rows.add_option(Option(f"  {loading_label(self._loading_frame, what)}", id="empty", disabled=True))
        elif not self.row_ids and isinstance(sm, (m.LocalScreen, m.RemoteScreen, m.LowkeyScreen)):
            rows.add_option(Option("  (nothing to show here yet)", id="empty", disabled=True))
        target = keep or (f"i:{sm.accordion.selected_id}" if sm.accordion and sm.accordion.selected_id else None)
        if target:
            for idx in range(rows.option_count):
                if rows.get_option_at_index(idx).id == target:
                    rows.highlighted = idx
                    break

        # Build actions list in the actions OptionList. Lane pickers fold their settings
        # rows under one collapsed group header (user 2026-10-29, waypoint
        # picker-collapsed-settings-group): launch/choose-model and all non-settings rows
        # stay top-level; the folded rows remain reachable by their hotkeys.
        actions_list = self.query_one("#actions", OptionList)
        actions_list.clear_options()
        self.action_ids = []  # Track action IDs for keyboard navigation
        rendered, self._collapsed_actions = m.rendered_actions(sm)
        collapsed = bool(self._collapsed_actions)
        # Cycle-indicator placement (user 2026-11-06, nicegui parity): arrows flank the VALUE,
        # not the whole row — "KEY) name: ❮ value ❯". 0.55.4 (user): the value is CENTERED in
        # a per-row column sized to the row's own widest choice label, so an ON/OFF toggle
        # stays narrow while ❯ still never jumps when a cycled value changes width (lesson
        # from the nicegui ON/OFF chip min-width fix).
        def _plain(a):
            return a.label.plain if isinstance(a.label, Text) else str(a.label)

        def _split_value(a):
            """(head, value) for a cycle row: an explicit Action.head wins (0.55.5 — the
            classifier's values contain ": " themselves, so the last-colon guess would
            mangle them); otherwise head ends at the last ': ' (or the typed name); value is
            the choice label when the row is typed, else the text after the colon."""
            lbl = a.label
            plain = lbl.plain if isinstance(lbl, Text) else str(lbl)
            explicit_head = getattr(a, "head", None)
            if explicit_head:
                i = len(explicit_head)
                if isinstance(lbl, Text):
                    return lbl[:i], lbl[i:]
                return plain[:i], plain[i:]
            choice_label = getattr(a, "choice_label", None)
            value_fn = getattr(a, "value", None)
            if choice_label is not None and value_fn is not None:
                try:
                    v = choice_label(value_fn())
                except Exception:
                    v = None
                if v is not None:
                    name = getattr(a, "name", "")
                    head = name if name else (plain.rsplit(": ", 1)[0] + ": " if ": " in plain else plain)
                    return head, str(v)
            if ": " in plain:
                i = plain.rindex(": ")
                j = i + 1
                while j < len(plain) and plain[j] == " ":    # keep the lane pad in the head so
                    j += 1                                     # both rows' values align (swatch col)
                if isinstance(lbl, Text):
                    return lbl[:j], lbl[j:]                    # keep swatch/color spans in the value
                return plain[:j], plain[j:]
            return plain, ""
        cycle_rows = [a for a in rendered
                      if a.step is not None and a not in (m.SETTINGS_GROUP, m.MODEL_GROUP)]
        cycle_vals = {id(a): _split_value(a) for a in cycle_rows}
        # 0.55.6 (user): screens that opt in (ThemeConfigScreen) share ONE centered value
        # column — heads padded to the widest head so ❮ lines up, one value-cell width (the
        # widest label across the rows) so ❯ does too. Other screens keep per-row widths.
        align = bool(getattr(sm, "align_cycle_values", False))
        align_head_w = 0
        align_value_w = 0
        if align:
            align_head_w = max((cell_len(h.plain if isinstance(h, Text) else str(h))
                                for h, _ in cycle_vals.values()), default=0)
            row_widths = []
            for a in cycle_rows:
                if a.labels:
                    row_widths.append(max(cell_len(x) for x in a.labels))
                elif a.choices:
                    row_widths.append(max(cell_len(str(c)) for c in a.choices))
                else:
                    row_widths.append(0)
            align_value_w = max(row_widths, default=0)
        # A nav-ONLY actions pane on a screen WITH rows (API keys setup) renders BELOW the rows,
        # so Back is the last row on screen like every other submenu (user 2026-10-31: it used
        # to sit at the very top because the pane is mounted above #rows). Nav-only screens
        # WITHOUT rows (About) must NOT move — an empty 1fr #rows would push Back under a blank
        # gap (out-of-family review finding 2). Screens with real actions keep the pane on top —
        # EXCEPT the backend manager (user 2026-11-03): its "Choose backend" chooser goes AHEAD
        # of all the menu options, so its pane moves below the rows too.
        layout = self.query_one("#layout")
        if show_models and has_groups and rendered and (
                all(a.section == "nav" for a in rendered)
                or isinstance(sm, m.RuntimeManagerScreen)):
            rows_node = self.query_one("#rows")
            already_below = list(layout.children).index(actions_list) > list(layout.children).index(rows_node)
            layout.move_child(actions_list, after=self.query_one("#gap"))
            # The pane moved below the rows: rows take focus and a valid highlight, so arrow
            # navigation starts in the content. (Before, the pane on top held focus and the
            # first Down handed it over — that hand-over assumed actions-on-top.)
            rows_w = self.query_one("#rows", OptionList)
            if rows_w.display and rows_w.option_count:
                if rows_w.highlighted is None:
                    rows_w.highlighted = 0
                # Only when the pane has JUST moved: a redraw after a row in the moved pane was
                # used (the API Keys paid toggle, 2026-12-04) must leave focus on that row.
                if self.focused is actions_list and not already_below:
                    rows_w.focus()
        else:
            layout.move_child(actions_list, before=self.query_one("#search"))
        prev_section = None
        for a in rendered:
            # Store action object reference
            self.action_ids.append(a)
            # Blank separator row only before MAJOR top-level groups (tools/nav/appearance) —
            # universal rule (user 2026-10-30): never between launch and choose-model, never
            # between a harmonica group header and its contents, never between the two
            # groups. Sentinels carry their group's section so no separator fires around them.
            if (prev_section is not None and a.section != prev_section
                    and a.section in ("tools", "nav", "appearance")
                    and a not in (m.SETTINGS_GROUP, m.MODEL_GROUP)):
                actions_list.add_option(Option(Text(""), id=f"sep:{len(self.action_ids)}", disabled=True))
            prev_section = a.section
            if a in (m.SETTINGS_GROUP, m.MODEL_GROUP):
                is_model = a is m.MODEL_GROUP
                is_collapsed = sm.model_collapsed if is_model else sm.settings_collapsed
                arrow = "▸" if is_collapsed else "▾"
                emoji = ec.EMOJI_BOLT_STR if is_model else ec.EMOJI_TOOLBOX_STR   # 🔩 model settings, 🛠️ advanced — not 🔧 (backend manager) nor lane emojis (user 2026-10-30)
                name = "Model settings" if is_model else "Advanced"
                # convention: the open/close triangle comes BEFORE the menu text (user 2026-10-30)
                actions_list.add_option(Option(Text(f"  {ec.gap(emoji)} {arrow} {name}"),
                                               id=f"a:{len(self.action_ids)-1}"))
                continue
            enabled_str = "" if a.enabled else "  —"
            # Display shortcut as uppercase per R8 requirement. Rich labels (the theme
            # rows) must reach the Option as Text: an f-string here calls str() on the
            # label and flattens every style — the 0.35.0 swatch/hex-colour bug
            # (user 2026-10-15; the f-string predates the theme work entirely).
            prompt = Text(f"  {a.key.upper()}) ")
            if a.step is not None and _is_binary(a):
                # binary toggle (nicegui parity): "<name>: ON  ━━━●" — fixed-width value chip,
                # then a sliding knob, no ❮ ❯ (a click anywhere on the row toggles it)
                head, val = cycle_vals[id(a)]
                val_plain = val.plain if isinstance(val, Text) else str(val)
                on = self._binary_on(a, val)
                if isinstance(head, Text):
                    prompt += head
                else:
                    prompt.append(str(head))
                if getattr(a, "value_prefix", None) is not None:
                    prompt += a.value_prefix if isinstance(a.value_prefix, Text) else Text(str(a.value_prefix))
                chip_w = max([3, cell_len(val_plain)] + [cell_len(x) for x in a.labels])
                if isinstance(val, Text):
                    prompt += val
                else:
                    prompt.append(val_plain)
                prompt.append(" " * (chip_w - cell_len(val_plain) + 1))
                prompt += _knob_text(*self._knob_frame((type(sm).__name__, a.key), on))
                if getattr(a, "value_suffix", None) is not None:
                    prompt += a.value_suffix if isinstance(a.value_suffix, Text) else Text(str(a.value_suffix))
            elif a.step is not None:         # cycle row: arrows flank the VALUE (nicegui parity)
                head, val = cycle_vals[id(a)]
                oid = f"a:{len(self.action_ids)-1}"
                hover = getattr(self, "_arrow_hover", None)
                # 0.55.5 (user): the glyphs are PLAIN text by default — the same terminal
                # default colour as every other character in the row, no bold — and turn
                # light blue on hover, colour only (never a reverse/background block). The
                # colour comes from ec.CYCLE_HOVER (rich style names here — the spans go
                # through rich's parser, not Textual CSS), quantized to its ANSI family
                # under the app's ansi_color driver.
                left_style = ec.CYCLE_HOVER if hover == (oid, -1) else None
                right_style = ec.CYCLE_HOVER if hover == (oid, +1) else None
                if isinstance(head, Text):
                    prompt += head
                else:
                    prompt.append(str(head))
                if align:
                    head_plain = head.plain if isinstance(head, Text) else str(head)
                    prompt.append(" " * max(0, align_head_w - cell_len(head_plain)))
                if getattr(a, "value_prefix", None) is not None:   # 0.55.5: outside the glyphs
                    if isinstance(a.value_prefix, Text):
                        prompt += a.value_prefix
                    else:
                        prompt.append(str(a.value_prefix))
                val_plain = val.plain if isinstance(val, Text) else str(val)
                # 0.55.4 (user): the value cell is only as wide as the row's OWN widest choice
                # label (an ON/OFF toggle fits "OFF" plus one space each side) — 0.55.2 padded
                # every row to the widest value anywhere. The value sits centered between the
                # glyphs; one space is guaranteed on each side.
                if align:
                    row_w = align_value_w
                elif a.labels:
                    row_w = max(cell_len(x) for x in a.labels)
                elif a.choices:
                    row_w = max(cell_len(str(c)) for c in a.choices)
                else:
                    row_w = cell_len(val_plain)
                pad = max(0, row_w - cell_len(val_plain))
                # 0.55.5 (user): TWO nudges, one space each, never stacked. (1) Odd padding
                # goes in FRONT of the value, not behind — plain centering left "ON" hugging
                # ❮ in a 3-wide cell while "OFF" filled it; the extra space now leads, so a
                # short value sits less off-center. (2) A trailing "°" reads left-heavy —
                # hue values get one extra leading space to balance the thin sign.
                lead = pad // 2 + (1 if val_plain.endswith("°") else pad % 2)
                trail = max(0, pad - lead)
                prompt.append(f"{ec.CYCLE_LEFT} " + " " * lead, style=left_style)    # accent: arrows are the buttons
                if isinstance(val, Text):
                    prompt += val
                else:
                    prompt.append(val_plain)
                prompt.append(" " * trail + f" {ec.CYCLE_RIGHT}", style=right_style)
                if getattr(a, "value_suffix", None) is not None:   # 0.55.5: outside the glyphs
                    if isinstance(a.value_suffix, Text):
                        prompt += a.value_suffix
                    else:
                        prompt.append(str(a.value_suffix))
            elif isinstance(a.label, Text):
                prompt += a.label            # rich Text + Text keeps the spans
            else:
                prompt.append(str(a.label))
            if enabled_str:
                prompt.append(enabled_str)
            if not a.enabled:
                prompt.stylize("dim")
            actions_list.add_option(Option(prompt, id=f"a:{len(self.action_ids)-1}"))

        # Focus/highlight contract (user 2026-10-15, measured): the actions list must show a
        # highlighted row as soon as it renders — rebuilding options resets Textual's
        # highlight to None, and with none set, left/right/enter do nothing until the user
        # presses down first. That is why the theme screen's arrows were dead on arrival.
        if actions_list.option_count and actions_list.highlighted is None:
            actions_list.highlighted = 0

        status = m.status_line(sm)   # single source of truth for the nav line on every screen
        # While a list loads, #status keeps the nav line: the loader is drawn IN the list (above).
        waiting = self._waiting_for() if hasattr(self, "_loading") else None
        if waiting:
            pass
        elif isinstance(sm, m.VersionsScreen) and sm.load_error:
            status = ("  could not load " + ("releases" if sm.OPS[sm.op][1] == "releases"
                                            else f"installed {sm.backend} versions") + ": " + sm.load_error)
        elif isinstance(sm, m.VersionsScreen) and sm.entries == []:
            status = "  nothing to choose: " + ("no releases found" if sm.OPS[sm.op][1] == "releases"
                                               else f"no installed {sm.backend} versions")
        if isinstance(sm, m.DownloadScreen):
            status = "  ↑↓ move · Space/Enter queue · c review"
        if isinstance(sm, m.RemoteScreen) and sm._choose_model_visible and sm._models_loaded and not waiting:
            status = "  type to filter · ↑↓ move · Enter launch · ←→ fold · Esc close list"
        if self.state_warnings:
            # 0.50.0 F4: ⚠️ is reserved for problems; padding via ec.gap() (emoji = 2 cols,
            # U+FE0F adds zero — no extra space).
            status += f"\n  {ec.gap(ec.EMOJI_WARNING_STR)}" + self.state_warnings[-1]
        if getattr(self, "state_notices", None):
            status += f"\n  {ec.gap(ec.EMOJI_INFO_STR)}" + self.state_notices[-1]
        self.query_one("#status", Static).update(status)
        self._update_info()

    def _update_info(self, item_id: str | None = None, from_hover: bool = False):
        """Show the info box while a model list (Remote, or Local since 0.41.0) is open; it
        describes the hovered row (mouse) or else the highlighted one (keyboard)."""
        info = self.query_one("#info", Static)
        sm = self.screen_model
        model_list = (isinstance(sm, MODEL_LIST_SCREENS) and sm._choose_model_visible
                      and sm._models_loaded)
        # Any other screen opts in by defining info_text (API Keys: the provider's requirements).
        if not (model_list or (not isinstance(sm, MODEL_LIST_SCREENS) and hasattr(sm, "info_text"))):
            info.display = False
            return
        if not from_hover:
            h = self._highlighted()
            item_id = h[1] if h and h[0] == "item" else None
        info.update(sm.info_text(item_id))
        info.display = True

    def _show_action_info(self, olist, index) -> bool:
        """Home (any actions-only screen): the info box follows the hovered/highlighted ACTION
        row. row_ids covers #rows only — empty on Home — so without this hop an actions hover
        always fell back to the screen header (user 2026-12-21). Returns True when it routed:
        the caller must then stop, or the row_ids fallback below clobbers the action's info.
        Gate: only screens that declare HOME_ROW_INFO understand action keys — lane screens'
        info_text takes model ids, and their actions hover keeps the old highlight fallback."""
        sm = self.screen_model
        if index is None or not 0 <= index < olist.option_count or getattr(sm, "HOME_ROW_INFO", None) is None:
            return False
        oid = olist.get_option_at_index(index).id or ""
        if not oid.startswith("a:"):
            return False
        ai = int(oid[2:])
        if ai >= len(getattr(self, "action_ids", [])):
            return False
        self._update_info(self.action_ids[ai].key, from_hover=True)
        return True

    def on_hover_option_list_hovered(self, event):
        # 0.56.2: the actions-pane swap must run BEFORE the row_ids guard — row_ids covers
        # #rows only (empty on Home), so an actions index would otherwise always bail out.
        olist = getattr(event, "option_list", None)   # synthetic Hovered(index) has no list
        if olist is not None and olist.id == "actions":
            self._swap_quit_icon(event.index)    # user 2026-11-09: ⏻ -> ⏼ on hover
            if self._show_action_info(olist, event.index):
                return
        if event.index is None or event.index >= len(self.row_ids):
            self._update_info()                  # pointer left: fall back to the highlight
            return
        row = self.row_ids[event.index]
        self._update_info(row[1] if row and row[0] == "item" else None, from_hover=True)

    def _swap_quit_icon(self, index):
        """Swap the hovered Quit action's icon to the hover variant (and restore the previous
        row's). The glyphs come from emoji_constants (config/emoji.sh) — no literals here."""
        actions_list = self.query_one("#actions", OptionList)
        prev = getattr(self, "_quit_hover_idx", None)
        if prev is not None:
            self._quit_hover_idx = None
            if prev < actions_list.option_count and getattr(self, "_quit_hover_prompt", None) is not None:
                try:
                    actions_list.replace_option_prompt_at_index(prev, self._quit_hover_prompt)
                except Exception:
                    pass
            self._quit_hover_prompt = None
        if index is None or index >= actions_list.option_count:
            return
        oid = actions_list.get_option_at_index(index).id
        if not oid.startswith("a:"):
            return
        ai = int(oid[2:])
        if ai >= len(self.action_ids) or self.action_ids[ai].key != "q":
            return
        opt = actions_list.get_option_at_index(index)
        prompt = opt.prompt
        text = prompt.plain if hasattr(prompt, "plain") else str(prompt)
        if ec.EMOJI_QUIT_STR not in text:
            return
        self._quit_hover_idx = index
        self._quit_hover_prompt = prompt
        actions_list.replace_option_prompt_at_index(
            index, Text(text.replace(ec.EMOJI_QUIT_STR, ec.EMOJI_QUIT_HOVER_STR)))

    # --- keys ------------------------------------------------------------------------------
    def _highlighted(self):
        rows = self.query_one("#rows", OptionList)
        idx = rows.highlighted
        if idx is None or idx >= len(self.row_ids):
            return None
        return self.row_ids[idx]

    def on_option_list_option_highlighted(self, event):
        # Handle both rows and actions highlighting
        if event.option_list.id == "rows":
            h = self._highlighted()
            if h and h[0] == "item":
                self.screen_model.accordion.selected_id = h[1]
            self._update_info()
        elif event.option_list.id == "actions":
            self._show_action_info(event.option_list, event.option_index)  # not .index: that is Hovered's field

    def on_option_list_option_selected(self, event):
        if event.option_list.id == "rows":
            self.enter()
        elif event.option_list.id == "actions":
            self._activate_action(event.option_index)

    def _activate_action(self, option_index: int):
        """Activate an action from the actions list. option_index is a row in the
        OptionList; the option's id carries the index into action_ids (separators
        use a non-"a:" id and are never selectable)."""
        actions_list = self.query_one("#actions", OptionList)
        if not hasattr(self, 'action_ids') or option_index >= actions_list.option_count:
            return
        oid = actions_list.get_option_at_index(option_index).id
        if not oid.startswith("a:"):
            return
        action_index = int(oid[2:])
        action = self.action_ids[action_index]
        if not action.enabled:
            return
        if action is m.SETTINGS_GROUP:
            self.screen_model.toggle_settings()
            self._rerender_keep_action(action_index)
            return
        if action is m.MODEL_GROUP:
            self.screen_model.toggle_model_group()
            self._rerender_keep_action(action_index)
            return
        if action.step is not None and action.run is not None:
            # Enter/click on a cycle row runs the row's activation: for plain settings
            # run() == step(+1) (identical to Right); the theme hue rows deliberately use
            # ±20° here while ◀/▶/arrows step ±5° (cycle-indicator plan 2026-11-04)
            result = action.run()
        elif action.step is not None:
            self._step_action(action_index, +1)
            return
        else:
            result = action.run()
        if result:
            self.dispatch(result, None)
        else:
            self._rerender_keep_action(action_index)

    def _click_indicator(self, option_index: int, direction: int):
        """◀/▶ glyph click: step the row like the Left/Right keys (never run/activate)."""
        actions_list = self.query_one("#actions", OptionList)
        if option_index >= actions_list.option_count:
            return
        oid = actions_list.get_option_at_index(option_index).id
        if not oid.startswith("a:"):
            return
        action_index = int(oid[2:])
        if action_index < len(self.action_ids) and self.action_ids[action_index].step is not None:
            self._step_action(action_index, direction)

    def _step_action(self, action_index: int, direction: int):
        action = self.action_ids[action_index]
        if not action.enabled or action.step is None:
            return
        action.step(direction)
        self._rerender_keep_action(action_index)

    @staticmethod
    def _binary_on(a, val) -> bool:
        """ON state of a binary toggle row — the row's OWN value first (Action.value +
        choices + labels, filled by setting()); the label text only as a fallback. A
        suffix like "(agent: loaded)" contains ": " and the last-colon value split would
        otherwise misread the chip and park the knob in the wrong state (2026-12-15
        auto-launch row: label ON, knob OFF)."""
        v_fn = getattr(a, "value", None)
        if v_fn is not None and getattr(a, "choices", ()) and getattr(a, "labels", ()):
            try:
                v = v_fn()
            except Exception:
                v = None
            if v is not None:
                try:
                    lab = a.labels[list(a.choices).index(v)]
                except ValueError:
                    lab = str(v)
                return str(lab).upper() in ec.KNOB_ON_WORDS
        plain = val.plain if isinstance(val, Text) else str(val)
        words = plain.split()
        return bool(words) and words[0].upper() in ec.KNOB_ON_WORDS

    def _knob_frame(self, kkey, on: bool) -> tuple:
        """(pos, filled, size, colour) for a binary row's knob on THIS render — the arguments of
        _knob_text. The render is the choke point every route passes (click, Enter, ←/→,
        hotkey), so the animation starts here: when a row's value differs from the one last
        drawn, it plays ec.KNOB_SEQUENCE from the old end, one ec.KNOB_TICK_S tick at a time.
        Keyed by (screen class, hotkey) — option ids repeat across screens.
        Animation state per row: {"start", "dir", "row", "left"} — the table row being shown and
        its remaining ticks. "old" rows show `not on`, "new" rows show `on`."""
        if not hasattr(self, "_knob_last"):
            self._knob_last, self._knob_anim, self._knob_timer = {}, {}, None
        end = ec.KNOB_CELLS - 1
        start = 0 if on else end
        last = self._knob_last.get(kkey)
        self._knob_last[kkey] = on
        anim = self._knob_anim.get(kkey)
        if anim is not None and anim["start"] != start:
            # flipped again mid-animation: replay toward the new end from where the knob is,
            # skipping the rows that would move it backwards
            here = self._knob_pos_of(anim)
            moved = abs(here - start)
            row = next((i for i, r in enumerate(ec.KNOB_SEQUENCE) if r[0] >= moved),
                       len(ec.KNOB_SEQUENCE) - 1)
            anim = self._knob_anim[kkey] = {"start": start, "dir": 1 if on else -1,
                                            "row": row, "left": ec.KNOB_SEQUENCE[row][4]}
        elif anim is None and last is not None and last != on and ec.KNOB_SEQUENCE:
            anim = self._knob_anim[kkey] = {"start": start, "dir": 1 if on else -1,
                                            "row": 0, "left": ec.KNOB_SEQUENCE[0][4]}
        if anim is not None and self._knob_timer is None:
            self._knob_timer = self.set_interval(ec.KNOB_TICK_S, self._knob_tick)
        if anim is None:
            return (end if on else 0), on, "full", None
        _, size, state, colour, _ = ec.KNOB_SEQUENCE[anim["row"]]
        return self._knob_pos_of(anim), _knob_shows_filled(state, on), size, colour

    @staticmethod
    def _knob_pos_of(anim) -> int:
        return anim["start"] + anim["dir"] * ec.KNOB_SEQUENCE[anim["row"]][0]

    def _knob_tick(self) -> None:
        for kkey, anim in list(self._knob_anim.items()):
            anim["left"] -= 1
            if anim["left"] > 0:
                continue
            anim["row"] += 1
            if anim["row"] >= len(ec.KNOB_SEQUENCE):
                del self._knob_anim[kkey]          # done: rests at full size, normal colour
            else:
                anim["left"] = ec.KNOB_SEQUENCE[anim["row"]][4]
        if not self._knob_anim and self._knob_timer is not None:
            self._knob_timer.stop()
            self._knob_timer = None
        self._knob_redraw()

    def _knob_redraw(self) -> None:
        # redraw the frame; the option count is unchanged, so the highlight index stays valid
        actions_list = self.query_one("#actions", OptionList)
        hl = actions_list.highlighted
        self.render_model()
        if hl is not None and hl < actions_list.option_count:
            actions_list.highlighted = hl

    def _rerender_keep_action(self, action_index: int):
        """Redraw with the highlight left on the same action row (settings change in place)."""
        actions_list = self.query_one("#actions", OptionList)
        self.render_model()
        want = f"a:{action_index}"
        for i in range(actions_list.option_count):
            if actions_list.get_option_at_index(i).id == want:
                actions_list.highlighted = i
                return

    def _maybe_load_inventory(self, screen_type: str) -> None:
        """Never blocks the UI: a cache miss starts (or joins) the background load, and
        _loaded() fills the list when it lands while the loading line animates."""
        kind = "remote" if screen_type == "remote" else "local"
        if kind not in self.cache:
            self._prefetch((kind,))

    def _handle_lazy_load(self) -> bool:
        """Cache-miss TRIGGER only: starts (or joins) the background load. Filling the screen is
        _sync_screen_from_cache's job (0.54.0 Task 5) — this used to fill inline with
        race-dependent `not _models_loaded` guards that a flag set on an empty roster defeated.
        Returns True if a load was triggered."""
        sm = self.screen_model
        if not getattr(sm, '_choose_model_visible', False):
            return False
        if isinstance(sm, m.RemoteScreen):
            self._maybe_load_inventory("remote")
            return True
        if isinstance(sm, m.LocalScreen):
            self._maybe_load_inventory("local")
            return True
        if isinstance(sm, m.LowkeyScreen):
            self._maybe_load_inventory("local")
            self._maybe_load_inventory("remote")
            return True
        return False

    def _hydrate_catalogs(self, sm):
        """Paint a remote screen's provider catalogs from this session's fetches and the
        disk cache — never the network. The goto path built the screen from a warm roster
        but never read the cache back, so every group opened pinned-only ("nvidia always
        starts with only 9 models") while the cached full list sat unused (2026-10-27).
        Disk-cached providers still owe one live revision (_catalog_stale)."""
        if not hasattr(self, "catalog_rows"):
            self.catalog_rows = {}     # this session's fetch results, keyed by provider
        changed = False
        for prov in dict.fromkeys(a.provider for a in sm.agents):
            # 0.54.0 Task 5: an EMPTY live reply ([] in catalogs) is INCONCLUSIVE — fall through
            # to the disk cache instead of pinning the provider pinned-only.
            cat = sm.catalogs.get(prov)
            if (isinstance(cat, list) and cat) or isinstance(cat, str) or prov in sm._catalog_pending:
                continue
            rows = self.catalog_rows.get(prov) or None   # an empty LIVE reply is inconclusive: fall through to disk
            from_disk = rows is None
            if from_disk:
                rows = m.read_catalog_cache(prov)
            if rows:
                sm.catalogs[prov] = rows
                if from_disk:
                    sm._catalog_stale.add(prov)          # disk-cached: still owes one live revision
                    # 0.54.0 Task 3: a DISK-hydrated catalog also triggers the HF warm-up —
                    # before, only a live `rcat:` load did, so every disk-cache-only start
                    # (the common one!) showed sizes only after an unrelated live fetch.
                    # Once per provider per picker session; honours LA_PICKER_HF_LOOKUP.
                    if (os.environ.get("LA_PICKER_HF_LOOKUP", "1") != "0"
                            and not hasattr(self, "_warmed_providers")):
                        self._warmed_providers = set()
                    if (os.environ.get("LA_PICKER_HF_LOOKUP", "1") != "0"
                            and prov not in self._warmed_providers):
                        self._warmed_providers.add(prov)
                        import threading
                        ids = [c.model_id for c in rows][:HF_WARM_LIMIT]
                        t = threading.Thread(target=self._warm_catalog_bg, args=(prov, ids), daemon=True)
                        self._bg_threads.append(t)
                        t.start()
                changed = True
        if changed:
            # The groups on the screen were built BEFORE hydration: without a regroup the
            # accordion still carries the pinned-only labels and rows (review finding 13's
            # coverage test pinned this hole — the store updated but the render never saw it).
            sm._refresh_keep_open()
        return changed

    def _sync_screen_from_cache(self, sm) -> bool:
        """0.54.0 Task 5: ONE idempotent cache→screen sync. Derives the screen's rows from
        self.cache + self.catalog_rows + the disk catalog cache on EVERY call. It holds NO
        'already loaded' guard of its own — the per-screen flags did, and a flag set on an
        EMPTY roster (constructor with models=None) is exactly what made late data never
        paint — so calling it from _loaded AND from every render is safe and order-independent.
        Returns True when the screen's rows changed."""
        changed = False
        if isinstance(sm, m.RemoteScreen):
            remote = self.cache.get("remote")
            if remote is not None and getattr(sm, "_sync_src", None) is not remote:
                sm.agents = remote
                sm._regroup()
                sm._sync_src = remote
                changed = True
            changed = self._hydrate_catalogs(sm) or changed
        elif isinstance(sm, m.LocalScreen):
            local = self.cache.get("local")
            if local is not None and getattr(sm, "_sync_src", None) is not local:
                sm.set_models(local, MISSING_MODELS)
                sm._models_loaded = True
                sm._sync_src = local
                changed = True
        elif isinstance(sm, m.LowkeyScreen):
            local = self.cache.get("local")
            remote = self.cache.get("remote")
            if getattr(sm, "_sync_src_local", None) is not local and local is not None:
                sm._sync_src_local = local
                changed = True
            if getattr(sm, "_sync_src_remote", None) is not remote and remote is not None:
                # 0.54.0: raw roster in; set_models filters via visible_agents (one home)
                sm.api_agents = list(remote)
                sm._sync_src_remote = remote
                changed = True
            # 0.54.0 Task 2 (D3): feed lowkey the provider catalogs from this session's fetches
            # and the disk cache (never the network) — same sources the Remote screen hydrates.
            cats = {}
            for prov in dict.fromkeys(a.provider for a in (remote or [])):
                if m.is_provider_hidden(sm.settings, prov):
                    continue
                rows = self.catalog_rows.get(prov) if hasattr(self, "catalog_rows") else None
                if not rows:
                    rows = m.read_catalog_cache(prov)
                if rows:
                    cats[prov] = rows
            if cats and cats != getattr(sm, "api_catalogs", None):
                sm.set_api_catalogs(cats)
                changed = True
            if changed:
                sm.refresh_keep_open(local if local is not None else None)   # 0.55.8 Task 3
        return changed

    def _home_catalog_total(self):
        """The home row's honest number: the catalog-model sum over the providers the user
        has keys for; None while no roster has landed ("?"), 0 when none has a key."""
        roster = self.cache.get("remote")
        if roster is None:
            return None
        keyed = [a for a in roster if a.has_key]
        if not keyed:
            return 0                       # a keyless user: an honest zero, not a stale count
        if not getattr(self, "catalog_counts", None):
            return None                    # nothing known yet ("?") — never claim zero
        return sum(self.catalog_counts.get(a.provider, 0) for a in keyed)

    def _eager_catalog_kinds(self):
        """`rcat:` kinds for every keyed provider not yet fetched this session, with counts
        seeded from the disk cache so the home row is honest before the fetches land.
        LA_EAGER_CATALOGS=0 opts out (the test harness sets it: a dozen contract tests
        assert what a picker start is allowed to call, and the warm-up IS calls)."""
        if os.environ.get("LA_EAGER_CATALOGS", "1") == "0":
            return []
        if not hasattr(self, "catalog_counts"):
            self.catalog_counts = {}
        if not hasattr(self, "catalog_rows"):
            self.catalog_rows = {}
        kinds = []
        for a in self.cache.get("remote") or []:
            if (not a.has_key or a.provider in self.catalog_rows
                    or f"rcat:{a.alias}" in getattr(self, "_loading", set())):
                continue
            # 0.50.1: a fresh disk cache means NO live GET this session — seed from it.
            fresh = m.catalog_cache_fresh(a.provider, float(os.environ.get("LA_CATALOG_CACHE_MAX_AGE_H", "6")))
            if fresh:
                self.catalog_rows[a.provider] = list(fresh)
                self.catalog_counts[a.provider] = len(fresh)
                continue
            self.catalog_counts.setdefault(a.provider, len(m.read_catalog_cache(a.provider) or []))
            kinds.append(f"rcat:{a.alias}")
        return kinds

    def enter(self):
        h = self._highlighted()
        if not h:
            return
        acc = self.screen_model.accordion
        if h == ("group", m.NEW_MODELS_GROUP):
            self._open_register_panel()
            return
        # 0.54.0 (D1): HOME_ROW_GROUP is gone — Back is a real actions-pane item everywhere.
        if h[0] == "group":
            if acc.is_open(h[1]):
                acc.collapse(h[1])
            else:
                acc.expand(h[1])
            self.render_model(keep=f"g:{h[1]}")
            return
        acc.select(h[1])
        if isinstance(self.screen_model, m.DownloadScreen):
            self.screen_model.toggle_selected()
            self.render_model(keep=f"i:{h[1]}")
            return
        req = self.screen_model.activate_selected()
        if isinstance(req, m.Nav):      # API Keys "Add key" -> inline prompt via run_tool
            self.dispatch(req)
        elif req:
            self.launch(req)
        elif isinstance(self.screen_model, m.LowkeyScreen):
            # 0.48.0: in Lowkey, Enter/click on a model row only SELECTS it (re-render so
            # the selection is visible); launching is the explicit `p`/`g` action.
            self.render_model(keep=f"i:{h[1]}")
        elif isinstance(self.screen_model, m.RuntimeManagerScreen):
            # 0.50.0 item 5: choosing a backend in the harmonica chooser re-renders, so the
            # "← current" marker and the per-backend op rows update.
            self.render_model(keep=f"i:{h[1]}")
        else:
            # 0.51.0 (user: the hide/show toggle "doesn't reveal its state"): activate_selected()
            # returning None means the screen mutated in place (the API-keys hide/show toggle
            # rebuilt its accordion) — re-render so the new state is actually VISIBLE in the
            # rows, not only present in the model.
            self.render_model(keep=f"i:{h[1]}")

    def on_key(self, event):
        if isinstance(self.screen, ConfirmPanel):   # the panel owns every key while it is open
            return
        prompt = self.query_one("#prompt", Input)
        if prompt.display:
            if event.key == "escape":
                self._close_prompt()
                self._pending_secondary = None   # the pasted key dies with a cancelled flow
                event.stop()
            return
        key = event.key
        sm = self.screen_model
        # The downloader's status line promises "Space/Enter queue"; Space was never wired.
        if key == "space" and isinstance(sm, m.DownloadScreen):
            h = self._highlighted()
            if h and h[0] == "item":
                sm.accordion.select(h[1])
                sm.toggle_selected()
                self.render_model(keep=f"i:{h[1]}")
            event.stop()
            return
        # Seamless navigation between actions and rows
        if key == "down" or key == "up":
            actions_list = self.query_one("#actions", OptionList)
            rows_list = self.query_one("#rows", OptionList)
            actions_count = actions_list.option_count
            rows_count = rows_list.option_count

            # The actions pane can render BELOW the rows (nav-only sub-screens, user 2026-10-31),
            # so arrow transitions follow the actual DOM order, not an assumed actions-on-top
            # (out-of-family review finding 1: hardcoding it inverted Up/Down there).
            layout = self.query_one("#layout", Vertical)
            actions_below = layout.children.index(actions_list) > layout.children.index(rows_list)
            # Check if actions list is focused
            if self.focused is actions_list:
                if key == "down" and not actions_below and actions_list.highlighted == actions_count - 1:
                    # Move from last action to first row (if rows visible)
                    if rows_count > 0 and rows_list.display:
                        rows_list.focus()
                        rows_list.highlighted = 0
                        event.stop()
                        return
                elif key == "up" and actions_below and actions_list.highlighted == 0:
                    # Pane below rows: Up from the top action wraps to the last row
                    if rows_count > 0 and rows_list.display:
                        rows_list.focus()
                        rows_list.highlighted = rows_count - 1
                        event.stop()
                        return
                elif key == "down" and actions_below and actions_list.highlighted == actions_count - 1:
                    # Pane below rows: Down from the last action wraps to the first row
                    if rows_count > 0 and rows_list.display:
                        rows_list.focus()
                        rows_list.highlighted = 0
                        event.stop()
                        return
                elif key == "up" and actions_list.highlighted == 0:
                    # At top of actions, could wrap or stay - let default handle
                    pass
            # Check if rows list is focused
            elif self.focused is rows_list:
                if key == "up" and not actions_below and rows_list.highlighted == 0:
                    # Move from first row to last action
                    if actions_count > 0:
                        actions_list.focus()
                        actions_list.highlighted = actions_count - 1
                        event.stop()
                        return
                elif key == "down" and actions_below and rows_list.highlighted == rows_count - 1:
                    # Pane below rows: Down from the last row wraps to the first action
                    if actions_count > 0:
                        actions_list.focus()
                        actions_list.highlighted = 0
                        event.stop()
                        return
                elif key == "down" and rows_list.highlighted == rows_count - 1:
                    # At bottom of rows, could wrap or stay - let default handle
                    pass

        if key in ("left", "right"):
            actions_list = self.query_one("#actions", OptionList)
            if self.focused is actions_list and actions_list.highlighted is not None:
                oid = actions_list.get_option_at_index(actions_list.highlighted).id
                if oid.startswith("a:"):
                    ai = int(oid[2:])
                    if ai < len(self.action_ids) and self.action_ids[ai].step is not None:
                        self._step_action(ai, +1 if key == "right" else -1)
                        event.stop()
                        return
            # Handle group expand/collapse when on a group row (only when rows list is focused)
            rows_list = self.query_one("#rows", OptionList)
            if self.focused is rows_list:
                h = self._highlighted()
                if h and h[0] == "group" and sm.accordion is not None:
                    if key == "right":
                        sm.accordion.expand(h[1])
                        self.render_model(keep=f"g:{h[1]}")
                        event.stop()
                        return
                    elif key == "left":
                        sm.accordion.collapse(h[1])
                        self.render_model(keep=f"g:{h[1]}")
                        event.stop()
                        return
                elif h and h[0] == "item" and sm.accordion is not None:
                    # Left arrow on an item collapses ITS group (under a search several are open)
                    g = sm.accordion._group_of(h[1])
                    if key == "left" and g and sm.accordion.is_open(g):
                        sm.accordion.collapse(g)
                        self.render_model(keep=f"g:{g}")
                        event.stop()
                        return

        # The live filter owns typing while a choose-model list is open (user, 2026-10-21;
        # Local too since 2026-10-22). Escape closes the list first — a second press leaves the screen as
        # before. A printable character typed with focus on the LIST lands in the filter
        # box, which re-filters from the first character; letters no longer fire action
        # hotkeys in this state. Focus on the ACTIONS list keeps letter hotkeys, so the
        # settings rows stay reachable by arrowing up from the list.
        model_list_open = isinstance(sm, MODEL_LIST_SCREENS) and sm._choose_model_visible
        if model_list_open and key == "escape":
            sm._choose_model_visible = False
            self.dispatch(None)
            event.stop()
            return
        if model_list_open and self.focused is self.query_one("#rows", OptionList):
            ch = " " if key == "space" else (key if len(key) == 1 and key.isprintable() else None)
            if ch:
                search = self.query_one("#search", Input)
                search.value += ch
                search.focus()
                event.stop()
                return

        if key == "escape" or (len(key) == 1 and key.isalpha()):
            # 0.54.0 Task 12: shift+letter runs the SAME action as the letter (labels render
            # the key uppercase, but dispatch used islower() so Shift+letter did nothing).
            # Normalised HERE, at the one dispatch point — and only AFTER the search-input
            # branch above, so uppercase still types into the live filter / prompt inputs.
            if len(key) == 1:
                key = key.lower()
        elif key.startswith("shift+"):
            rest = key[len("shift+"):]
            if len(rest) == 1 and rest.isalpha():
                # Textual reports Shift+letter as 'shift+z'; normalize to the lowercase
                # letter so Shift+letter dispatches the same action as the letter
                # (Task 12 rule, only after the search-input branch above).
                key = rest.lower()
        keep = self._highlighted()
        idx = next((i for i, a in enumerate(getattr(self, "action_ids", [])) if a.key == key), None)
        if idx is None:
            # A hotkey of a collapsed settings row still works: folded, not gone.
            hidden = next((a for a in getattr(self, "_collapsed_actions", []) if a.key == key), None)
            if hidden is not None:
                event.stop()
                if hidden.step is not None:
                    hidden.step(+1)
                else:
                    r = hidden.run()
                    if r:
                        self.dispatch(r, keep)
                        return
                self.render_model()
                return
        result = sm.handle_key(key)
        event.stop()
        if result is None and idx is not None:
            self._rerender_keep_action(idx)
            return
        self.dispatch(result, keep)

    def dispatch(self, result, keep=None):
        keep_id = f"{'g' if keep and keep[0] == 'group' else 'i'}:{keep[1]}" if keep else None
        if result is None:
            self.render_model(keep=keep_id)
            return
        if result == m.QUIT:
            self.exit(0)
            return
        if isinstance(result, m.LaunchRequest):     # a shortcut that launches (Go last `g`)
            self.launch(result)
            return
        target = result.target
        if target.startswith("tool:"):
            self.run_tool(target)
            return
        if target.startswith("prompt:"):
            self._open_prompt(target)
            return
        if target.startswith("confirm:missing:"):     # a red (weights-missing) row was selected
            self._open_cleanup_panel(clicked=target.split(":", 2)[2])
            return
        if target.startswith("warn:"):
            self.state_warnings.append(target[5:])
            self.render_model(keep=keep_id)
            return
        if result is m.BACK or target == "back":
            self._go_back()
            return
        owner = result.owner
        # Tool/settings screens are sub-screens of whatever opened them: Back returns there
        # (Home or the exact lane), never Quit — even when the lane itself was a direct root.
        if target in self.SUB_TARGETS or target.startswith("runtime_versions:"):
            self.nav_stack.append(self.nav)
            caller = self.screen_model
            self.goto(m.Nav(target, m.SUB))
            self.screen_model.back_label = (
                f"{ec.EMOJI_HOME_STR} Back to Home" if isinstance(caller, m.HomeScreen)
                else f"{ec.EMOJI_BACK_STR}  Back to " + (caller.title.split(" ", 1)[-1] if getattr(caller, "title", "") else "previous"))
            self.render_model()
            return
        if target == "home":
            self.goto(m.Nav("home", m.DIRECT_ROOT))
            return
        self.goto(m.Nav(target, owner))

    SUB_TARGETS = ("rate_limiter", "memguard", "runtime_manager", "runtime", "api_keys", "runtime_launchd",
                   "remote_filters")   # Filter settings… returns to Remote, never Quit

    def _go_back(self):
        prev = self.nav_stack.pop() if self.nav_stack else m.Nav("home", m.DIRECT_ROOT)
        self.goto(prev)

    def run_tool(self, target):
        if target == "tool:download":
            self.goto(m.Nav("download", m.HOME_OWNED if isinstance(self.screen_model, m.HomeScreen) else self.nav.owner))
            return
        if target == "tool:lowkey":
            self.goto(m.Nav("lowkey", m.HOME_OWNED))
            return
        if target == "tool:tournament":
            self.goto(m.Nav("tool:tournament", m.HOME_OWNED))
            return
        if target == "tool:rl-reset":
            self._open_prompt("prompt:rl-reset")
            return
        if target.startswith("tool:rt-op:"):
            _, _, op, version = target.split(":", 3)
            sm = self.screen_model
            self.run_child(_mb(sm.backend, *sm.argv_for(version)), pause=True)
            self.cache.pop(sm.inventory_kind, None)          # install/remove changed the list
            if op in ("install", "remove", "snapshot"):
                self._prefetch((sm.inventory_kind,))
            return
        if target.startswith("tool:rt-"):
            self.run_child(TOOLS[target](self.settings.runtime_backend), pause=True)
            return
        if target.startswith("tool:keys:open:"):
            # Open specific provider's signup page
            slug = target.split(":", 3)[3]
            url = PROVIDER_SIGNUP_URLS.get(slug)
            if url:
                m.open_url(url)
            return
        if target.startswith("tool:keys:wizard:"):
            # Open inline prompt for API key entry
            slug = target.split(":", 3)[3]
            self._pending_provider = slug
            # Find provider name for the prompt
            self._open_prompt("prompt:keys:key")
            return
        if target.startswith("tool:keys:delete:"):
            # T3 (harmonica plan): double-confirmed delete of a provider's saved keys
            self._open_delete_panel(target.split(":", 3)[3])
            return
        if target.startswith("tool:keys:login:"):
            # Plan A Task 4: hand the real terminal to the sign-in command (agy opens the
            # browser itself), then rebuild the screen so the status label re-reads.
            slug = target.split(":", 3)[3]
            # M2 review: run the agy the status row checked (AGY_BIN, else PATH), then drop the
            # cached usage answer — the pre-login render cached it, and a rebuild alone re-read it.
            import agy_client
            try:
                argv = agy_client.login_argv(dict(os.environ))
            except ValueError as exc:
                self.state_warnings.append(f"cannot sign in: {exc}")
                self.render_model()
                return
            self.run_child(argv)
            agy_client.forget_cached(dict(os.environ))
            if isinstance(self.screen_model, m.APIKeysScreen):
                fresh = m.APIKeysScreen(self.settings, self.screen_model.owner)
                fresh.back_label = self.screen_model.back_label
                fresh.accordion.open_group = slug
                self.screen_model = fresh
            self.render_model()
            return
        if target.startswith("tool:keys:"):
            # API keys with specific provider (tool:keys:add:<slug>)
            slug = target.split(":", 3)[3] if target.count(":") >= 3 else target.split(":", 2)[2]
            self.run_child(TOOLS["tool:keys:add"](slug), pause=True)
            return
        if target == "tool:tournament-results":
            self._show_tournament_results()
            return
        if target == "tool:tournament-docs":
            docs = Path(__file__).resolve().parents[1] / "docs" / "tournament-battery.md"
            if not docs.is_file():
                self.state_warnings.append(f"docs not found: {docs}")
                self.render_model()
                return
            m.open_url(str(docs))   # LA_URL_OPENER-aware: tests record, never a real window
            return
        self.run_child(TOOLS[target](), pause=True)

    # --- inline prompts (text entry, confirmations) ------------------------------------------
    PROMPTS = {"prompt:session": "Set session name (letters, digits, - _; empty = ephemeral):",
               "prompt:oneshot": "One-shot prompt:",
               "prompt:tournament-model": "Model id for the battery exam (e.g. claude-sonnet on the fa-broker):",
               "prompt:keys:add": "Provider slug to add key for (gemini, groq, nvidia, etc.):",
               "prompt:keys:key": "API key/token for {provider} (hidden; paste advances automatically, or type it and press Enter; empty Enter skips):",
               "prompt:keys:secondary": "Additional key label for {provider} — saved as <provider>-<label>, the primary key stays active (empty Enter cancels):"}

    # Yes/no questions are ConfirmPanels, never typed (user 2026-10-16: ONE confirmation idiom).
    # The FIRST choice is what Enter answers: the action for harmless ones, the safe answer for
    # anything that deletes. Escape is always the safe answer.
    CONFIRMS = ("prompt:download-review", "prompt:rl-reset", "prompt:rt-remove",
                "prompt:rt-remove-sure", "prompt:rt-launchd-install",
                "prompt:rt-launchd-uninstall", "prompt:register", "prompt:paid-fallback",
                "prompt:meta-ai-guest")

    def _confirm(self, kind):
        sm = self.screen_model
        if kind == "prompt:download-review":
            rv = sm.review()
            fit = ("fits the disk reserve" if rv.fits
                   else "BREACHES the disk reserve — the downloader will refuse")
            q, d = (f"Download {len(rv.aliases)} model(s), ~{rv.total_gb:g} GB?",
                    f"{', '.join(rv.aliases)} · {fit}.")
            choices = [("yes", "Download now"), ("no", "Cancel (Esc)")]
        elif kind == "prompt:rl-reset":
            q, d = ("Delete the shared rate-limiter state file?",
                    "Every free-API lane forgets its recorded request history and cooldowns.")
            choices = [("no", "Cancel (Esc)"), ("yes", "Delete the state file")]
        elif kind == "prompt:rt-remove":
            v = sm.accordion.selected_id
            q, d = (f"Remove Rapid-MLX {v}?", "You are asked once more before anything is deleted.")
            choices = [("no", "Cancel (Esc)"), ("yes", f"Remove {v}")]
        elif kind == "prompt:rt-remove-sure":
            v = sm.accordion.selected_id
            q, d = (f"Are you sure? {v} is deleted permanently.", "This cannot be undone from the picker.")
            choices = [("no", "Cancel (Esc)"), ("yes", f"Yes, delete {v}")]
        elif kind == "prompt:paid-fallback":
            # Plan A Task 7: the consent copy has ONE source (paid_lane_policy.consent_text): its
            # first line is the question, its last line the answer row, the middle the detail.
            import paid_lane_policy
            lines = paid_lane_policy.consent_text().split("\n")
            q, d = lines[0], "\n".join(lines[1:-1]).strip("\n")
            choices = [("no", "No"), ("yes", "Yes, allow paid fallback")]   # Enter = No: it spends
        elif kind == "prompt:meta-ai-guest":
            # Plan B Task 6: the consent copy has ONE source (meta_ai_policy.warning_text).
            import meta_ai_policy as _mag
            lines = _mag.warning_text().split("\n")
            q, d = lines[0], "\n".join(lines[1:-1]).strip("\n")
            choices = [("no", "No"), ("yes", "Yes, turn on the meta.ai guest lane")]
        elif kind in ("prompt:rt-launchd-install", "prompt:rt-launchd-uninstall"):
            verb = "Install" if kind.endswith("-install") else "Remove"
            q, d = (f"{verb} the weekly LaunchAgent update check?",
                    "A per-user launchd job that checks for backend updates once a week.")
            choices = ([("yes", "Install it"), ("no", "Cancel (Esc)")] if verb == "Install"
                       else [("no", "Cancel (Esc)"), ("yes", "Remove it")])
        else:  # prompt:register
            req = self._pending_launch
            mdl = getattr(sm, "models", {}).get(req.selected_id)
            backend = (mdl.backend if mdl else "").replace(" (auto)", "") or "rapid"
            q, d = (f"{req.selected_id} is on disk but not registered.",
                    f"Register it (backend: {backend}) and launch it now?")
            choices = [("yes", "Register and launch"), ("no", "Cancel (Esc)")]
        self.push_screen(ConfirmPanel(q, d, choices), lambda ans: self._confirmed(kind, ans))

    def _confirmed(self, kind, answer):
        self.query_one("#rows", OptionList).focus()
        yes = bool(answer) and answer[0] == "yes"
        sm = self.screen_model
        if kind == "prompt:download-review":
            req = sm.confirm(yes)
            if req:
                self.run_child(command_for(req), pause=True)
                self.goto(m.Nav("download", self.nav.owner))
            else:
                self.state_warnings.append("download cancelled — nothing was started")
                self.render_model()
        elif kind == "prompt:rl-reset":
            if yes:
                self.run_child(["python3", "-c",
                                "import rate_limiter as r,os;p=r.DEFAULT_STATE if not os.environ.get('LA_NVIDIA_THROTTLE_STATE') else r.Path(os.environ['LA_NVIDIA_THROTTLE_STATE']);p.unlink(missing_ok=True);print('state file reset')"],
                               pause=True, cwd=str(BIN))
            else:
                self.state_warnings.append("limiter state unchanged — nothing was deleted")
                self.render_model()
        elif kind in ("prompt:rt-remove", "prompt:rt-remove-sure"):
            # Select, yes, then an "are you sure" yes: the highlighted row names the version.
            v = sm.accordion.selected_id if isinstance(sm, m.VersionsScreen) else None
            if not (v and yes):
                self.state_warnings.append("removal cancelled — nothing was deleted")
                self.render_model()
            elif kind == "prompt:rt-remove":
                self._confirm("prompt:rt-remove-sure")
            else:
                self.run_tool(f"tool:rt-op:remove:{v}")
        elif kind == "prompt:paid-fallback":
            import paid_lane_policy
            err = paid_lane_policy.set_enabled(True) if yes else None
            if not yes:
                self.state_warnings.append("paid fallback stays OFF — nothing was saved")
            elif err:
                self.state_warnings.append(f"paid fallback NOT saved: {err}")
            self.render_model()
        elif kind == "prompt:meta-ai-guest":
            # Plan B Task 6: on Yes, save the opt-in and (when the browser venv is missing)
            # install Playwright into it through the same suspend/run path as agy sign-in.
            import meta_ai_policy as _mag
            from pathlib import Path
            REPO = Path(__file__).resolve().parent.parent
            if not yes:
                self.state_warnings.append("meta.ai guest lane stays OFF — nothing was saved")
            else:
                err = _mag.set_enabled(os.environ, True)
                if err:
                    self.state_warnings.append(f"meta.ai guest lane NOT saved: {err}")
                elif _mag.venv_python(os.environ) is None:
                    self.run_child(["bash", str(REPO / "install" / "setup-meta-ai-browser.sh")],
                                   pause=True)
            self.render_model()
        elif kind in ("prompt:rt-launchd-install", "prompt:rt-launchd-uninstall"):
            if yes:
                self.run_child(TOOLS["tool:" + kind.split(":", 1)[1]](self.settings.runtime_backend), pause=True)
            else:
                self.state_warnings.append("launchd unchanged — nothing was run")
                self.render_model()
        elif kind == "prompt:register":
            req, self._pending_launch = self._pending_launch, None
            if not yes:
                self.state_warnings.append(f"{req.selected_id} not registered — nothing launched")
                self.render_model()
                return
            csl = os.environ.get("CSL_SELF") or str(BIN / "csl")
            r = subprocess.run([csl, "--register-model", req.register_folder],
                               capture_output=True, text=True)
            if r.returncode != 0:
                msg = (r.stderr or r.stdout).strip().splitlines()
                self.state_warnings.append(f"could not register {req.selected_id}: "
                                           + (msg[-1] if msg else f"exit {r.returncode}"))
                self.render_model()
                return
            self.cache.pop("local", None)          # the registry changed: reload on next view
            self._prefetch(("local",))
            req.needs_register = False
            self.launch(req)

    def _open_prompt(self, kind):
        if kind in self.CONFIRMS:
            self._confirm(kind)
            return
        self.pending_prompt = kind
        prompt = self.query_one("#prompt", Input)
        label = self.PROMPTS[kind]
        if kind in ("prompt:keys:key", "prompt:keys:secondary"):
            # Replace {provider} placeholder with actual provider name
            slug = getattr(self, '_pending_provider', 'unknown')
            label = label.format(provider=next((name for s_, name, *_ in m.APIKeysScreen.PROVIDERS if s_ == slug), slug))
            # The provider's setup steps sit right above the key field: account requirements such as
            # Vercel's credit card are only useful BEFORE the key is saved.
            steps = next((p.steps for p in m.KEY_PROVIDERS if p.slug == slug), "")
            if steps and kind == "prompt:keys:key":
                label = steps + "\n  " + label
            prompt.password = kind == "prompt:keys:key"  # hidden: the key, never the label
            prompt.submit_on_paste = kind == "prompt:keys:key"
        prompt.placeholder = ""   # the label is shown once, in #status below the input
        prompt.value = ""
        prompt.display = True
        self.query_one("#status", Static).update("  " + label)
        prompt.focus()

    def _close_prompt(self):
        prompt = self.query_one("#prompt", Input)
        prompt.display = False
        prompt.password = False
        prompt.submit_on_paste = False
        self.pending_prompt = None
        self.query_one("#rows", OptionList).focus()
        self.render_model()

    def _filter_arrow(self, delta: int):
        """The filter box's Up/Down move the model list's highlight (SearchInput bindings);
        the caret stays in the box, so typing can resume mid-navigation. At the first row,
        Up continues into the actions list — the same seamless hand-off the list itself has."""
        rows = self.query_one("#rows", OptionList)
        if not rows.display:
            return
        h = rows.highlighted
        if h is None:
            rows.highlighted = 0 if delta > 0 else rows.option_count - 1
            return
        if delta < 0 and h == 0:
            actions = self.query_one("#actions", OptionList)
            # The hand-off to the actions list only makes sense when the pane is ABOVE the
            # rows; with the pane below, Up at the first row just stays (DOM order).
            layout = self.query_one("#layout", Vertical)
            actions_below = layout.children.index(actions) > layout.children.index(rows)
            if not actions_below and actions.option_count:
                actions.highlighted = actions.option_count - 1
                actions.focus()
            return
        if delta > 0 and h >= rows.option_count - 1:
            rows.highlighted = 0                # the list's own Down wraps at the bottom; so does the box's
            return
        rows.highlighted = max(0, min(rows.option_count - 1, h + delta))

    def on_input_changed(self, event):
        """The live model filter: every character re-filters the list at once, no Enter
        (user, 2026-10-21). The #prompt modal's changes are not ours to act on."""
        if getattr(event.input, "id", None) != "search":
            return
        sm = self.screen_model
        if isinstance(sm, MODEL_LIST_SCREENS):
            sm.set_search(event.value)
            self.render_model()

    def on_input_submitted(self, event):
        if getattr(event.input, "id", None) == "search":
            # Enter from the live filter: exactly the list's own Enter — launch the
            # highlighted model, or fold/unfold the highlighted group header.
            self.enter()
            return
        kind, value = self.pending_prompt, event.value.strip()
        self._close_prompt()
        sm = self.screen_model
        if kind == "prompt:session":
            import re
            if value and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
                self.state_warnings.append("session name rejected: use letters, digits, - or _")
            else:
                sm.session_name = value
            self.render_model()
        elif kind == "prompt:oneshot":
            req = sm.one_shot(value)
            if req:
                self.run_child(command_for(req), pause=True)
        elif kind == "prompt:tournament-model":
            if value:
                from datetime import datetime, timezone
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                out = Path.home() / ".claude" / "logs" / f"tournament-{stamp}"
                self.run_child(["python3", str(BIN / "harness/tournament/run_battery.py"),
                                "--model", value, "--out", str(out)], pause=True)
            else:
                self.state_warnings.append("model id required")
                self.render_model()
        elif kind == "prompt:keys:add":
            if value:
                self.run_child(TOOLS["tool:keys:add"](value), pause=True)
            else:
                self.state_warnings.append("provider slug required")
                self.render_model()
        elif kind == "prompt:keys:key":
            if value:
                provider = getattr(self, '_pending_provider', None)
                if provider:
                    self._save_api_key(provider, value)
                    if isinstance(sm, m.APIKeysScreen):   # refresh the Saved/Missing labels
                        fresh = m.APIKeysScreen(self.settings, sm.owner)
                        fresh.back_label, fresh.accordion.open_group = sm.back_label, provider
                        self.screen_model = fresh
                else:
                    self.state_warnings.append("no provider selected")
                self.render_model()
            else:
                self.state_warnings.append("skipped — no key saved")
                self.render_model()
        elif kind == "prompt:keys:secondary":
            pending = getattr(self, '_pending_secondary', None)
            self._pending_secondary = None
            if not pending:
                self.render_model()
            elif not value:
                self.state_warnings.append("skipped — an additional key needs a label")
                self.render_model()
            else:
                self._save_secondary_key(pending[0], value, pending[1])

    # --- launches ------------------------------------------------------------------------------
    def launch(self, req):
        """Start a session. An unregistered (auto-scanned) model is offered for registration first;
        a launch that FAILS keeps its output on screen until Enter instead of being painted over
        (user 2026-10-15: deepseek-v4 bounced back to the menu with no message at all)."""
        if getattr(req, "needs_register", False):
            self._pending_launch = req
            self._open_prompt("prompt:register")
            return
        # Every launch carries the picker's own version, so a running session can always
        # answer which free-agents launched it (user request 2026-10-28).
        env = dict(req.env or {})
        env["LA_FREE_AGENTS_VERSION"] = m.plugin_version()
        # Lowkey launches INLINE and the menu stays put until Enter (user 2026-10-30).
        self.run_child(command_for(req), env=env,
                       pause=(req.lane == "lowkey"), pause_on_error=True)

    def _open_cleanup_panel(self, clicked: str | None = None):
        """The missing-models question as a ConfirmPanel. `clicked` = the red row the user
        selected: the panel then leads with WHY it will not launch, and ticks only that model."""
        names = list(MISSING_MODELS)
        if not names:
            return
        if clicked:
            question = f"{clicked} cannot launch: its weights are missing from disk."
            ticked = [clicked]
        else:
            question = f"{len(names)} registered model(s) are missing from disk."
            ticked = names
        detail = ("Their registry entries still point at deleted weights, so they can never "
                  "launch. Remove the ticked ones from the list? They move to the removed-models "
                  "list (csl --unregister-model, with a backup) and can be re-registered later.")
        choices = [("remove", "Remove selected from the list"),
                   ("keep", "Keep them for now (Esc)")]
        self.push_screen(ConfirmPanel(question, detail, choices, items=names, ticked=ticked),
                         self._cleanup_answered)

    def _open_register_panel(self):
        """Every on-disk, unregistered model in one ConfirmPanel, all ticked: register the ticked
        ones (csl --register-model per folder) without launching any of them."""
        new = list(getattr(self.screen_model, "unregistered", []) or [])
        if not new:
            return
        self._register_folders = {x.alias: (x.folder or x.alias) for x in new}
        names = [x.alias for x in new]
        self.push_screen(ConfirmPanel(
            f"{len(names)} new model(s) found on disk, not registered yet.",
            "Registering adds each ticked model to your local registry (config.local.sh, with a "
            "backup) so it can be launched from this list. Nothing is launched now.",
            [("register", "Register selected"), ("keep", "Not now (Esc)")],
            items=names), self._register_answered)

    def _register_answered(self, answer):
        self.query_one("#rows", OptionList).focus()
        choice, picked = answer if answer else ("keep", [])
        if choice != "register" or not picked:
            self._warn_here("no models registered")
            self.render_model()
            return
        csl = os.environ.get("CSL_SELF") or str(BIN / "csl")
        failed = []
        for alias in picked:
            r = subprocess.run([csl, "--register-model", self._register_folders[alias]],
                               capture_output=True, text=True)
            if r.returncode != 0:
                msg = (r.stderr or r.stdout).strip().splitlines()
                failed.append(f"{alias} ({msg[-1] if msg else f'exit {r.returncode}'})")
        done = len(picked) - len(failed)
        self._warn_here(f"registered {done} model(s)" + (f"; failed: {', '.join(failed)}" if failed else ""))
        self.cache.pop("local", None)                  # the registry changed: reload the list
        sm = self.screen_model
        if isinstance(sm, m.LocalScreen):
            sm._models_loaded = False
        self._prefetch(("local",))
        self.render_model()

    def _cleanup_answered(self, answer):
        self.query_one("#rows", OptionList).focus()   # as _close_prompt: back to the list
        choice, picked = answer if answer else ("keep", [])
        names = list(MISSING_MODELS)
        if choice != "remove" or not picked:
            self._warn_here(f"kept {len(names)} missing model(s) in the registry")
            self.render_model()
            return
        csl = os.environ.get("CSL_SELF") or str(BIN / "csl")
        r = subprocess.run([csl, "--unregister-model", *picked], capture_output=True, text=True)
        if r.returncode == 0:
            MISSING_MODELS[:] = [n for n in MISSING_MODELS if n not in picked]
            self._warn_here(f"moved {len(picked)} missing model(s) to the removed-models list")
            sm = self.screen_model
            if isinstance(sm, m.LocalScreen) and sm._models_loaded:
                sm.set_models(list(sm.models.values()), MISSING_MODELS)   # red rows go at once
        else:
            msg = (r.stderr or r.stdout).strip().splitlines()
            self.state_warnings.append("cleanup failed: " + (msg[-1] if msg else f"exit {r.returncode}"))
        self.render_model()

    # --- children ------------------------------------------------------------------------------
    def _show_tournament_results(self):
        """Print the latest battery receipt summary line."""
        import json as _json
        root = Path.home() / ".claude" / "logs"
        if not root.is_dir():
            self.state_warnings.append("no tournament receipts yet")
            self.render_model()
            return
        receipts = sorted(list(root.glob("tournament-*/results-*.json")) +
                          list(root.glob("tournament-*/results.json")),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        if not receipts:
            self.state_warnings.append("no tournament receipts yet")
            self.render_model()
            return
        try:
            res = _json.loads(receipts[0].read_text())
        except (OSError, _json.JSONDecodeError):
            self.state_warnings.append(f"unreadable receipt: {receipts[0]}")
            self.render_model()
            return
        parts = []
        for r in res.get("tasks", []):
            if r.get("score") is not None:
                parts.append(f"{r['id']}={r['score']}")
        self.state_warnings.append(f"{receipts[0].parent.name}: " + " ".join(parts)
                                   + f"  sha {res.get('suite_sha','?')[:8]}")
        self.render_model()

    def run_child(self, cmd, env=None, pause=False, cwd=None, pause_on_error=False):
        """Hand the real terminal to `cmd`, then resume this exact screen."""
        full_env = dict(os.environ)
        full_env.update(env or {})
        full_env.pop("TEXTUAL", None)
        keep = self._highlighted()
        with self.suspend():
            try:
                rc = subprocess.call(cmd, env=full_env, cwd=cwd)
            except (OSError, KeyboardInterrupt) as exc:
                rc = getattr(exc, "errno", 130) or 130
                print(f"\n[picker] could not run {Path(cmd[0]).name}: {exc}")
            if pause or (pause_on_error and rc not in (0, None)):
                try:
                    input(f"\n[picker] finished (exit {rc}). Press Enter to return…")
                except (EOFError, KeyboardInterrupt):
                    pass
        self.state_warnings = [w for w in self.state_warnings if not w.startswith("last child")]
        if rc not in (0, None):
            self.state_warnings.append(f"last child exited {rc}")
        if isinstance(self.screen_model, m.DownloadScreen):   # a download changes what is on disk
            self.cache.pop("local", None)
            self.cache.pop("catalog", None)
        self.render_model(keep=(f"{'g' if keep[0] == 'group' else 'i'}:{keep[1]}" if keep else None))

    def _save_api_key(self, provider: str, key: str, mode: str = "auto") -> None:
        """Save API key for a provider using the Store class."""
        import sys
        REPO = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(REPO / "install"))
        try:
            # The module file is install/setup-api-keys.py (hyphenated), so a plain import fails
            import importlib.util
            spec = importlib.util.spec_from_file_location("setup_api_keys", REPO / "install/setup-api-keys.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            Store, validate_value, StoreError, PROVIDERS = mod.Store, mod.validate_value, mod.StoreError, mod.PROVIDERS
        except (ImportError, OSError, AttributeError):
            self.state_warnings.append("Could not load install/setup-api-keys.py")
            return

        api_keys_dir = Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()

        try:
            with Store(api_keys_dir) as store:
                # Find provider to get required files
                provider_obj = None
                for p in PROVIDERS:
                    if p.slug == provider:
                        provider_obj = p
                        break

                if not provider_obj:
                    self.state_warnings.append(f"Unknown provider: {provider}")
                    return

                missing = [n for n in provider_obj.files if store.state(n) == "missing"]
                if not missing:
                    if mode != "auto":
                        self.state_warnings.append(f"{provider_obj.name}: key already saved")
                        return
                    # T2 (harmonica plan): every file is saved — offer overwrite /
                    # additional / cancel instead of the bare refusal. The old warning
                    # text stays as the question's prefix so log-greps keep meaning.
                    states = [(n, store.state(n)) for n in provider_obj.files]
                    protected = [n for n, s in states if s == "protected"]
                    detail = "\n".join(f"{n}: {s}" for n, s in states)
                    if protected:
                        choices = [("cancel", "Cancel")]
                        detail += ("\n\nA protected file (wrong mode/owner, symlink) cannot "
                                   "be overwritten or replaced from here.")
                        # the question must not offer what the choices do not
                        q = f"{provider_obj.name}: key already saved"
                    else:
                        choices = [("overwrite", "Overwrite (double-confirm; not reversible)"),
                                   ("additional", "Add as additional key (old key stays primary)"),
                                   ("cancel", "Cancel")]
                        q = f"{provider_obj.name}: key already saved — overwrite, add as additional, or cancel?"
                    self.push_screen(ConfirmPanel(q, detail, choices),
                                     lambda ans, s=provider_obj.slug, n=provider_obj.name,
                                     k=key, p=protected: self._on_add_key_choice(s, n, k, ans, p))
                    return

                # One value per entry: a multi-file provider (Cloudflare: token + account id)
                # fills its next missing file each time "Add key" is used
                name = missing[0]
                try:
                    validate_value(name, key)
                    store.save_new(name, key)
                    rest = f"; add again for {', '.join(missing[1:])}" if missing[1:] else ""
                    self.state_warnings.append(f"Saved {name} for {provider_obj.name}{rest}")
                except StoreError as exc:
                    self.state_warnings.append(f"{name}: {exc}")
                except OSError:
                    self.state_warnings.append(f"Could not save {name}; check file status")

        except StoreError as exc:
            self.state_warnings.append(f"Store error: {exc}")
        except Exception as exc:
            self.state_warnings.append(f"Error saving key: {exc}")

    # --- harmonica T2: overwrite / additional-key flow (plan 2026-12-21-api-keys-harmonica-ux) ---

    @staticmethod
    def _keys_module():
        """The credential store module, loaded fresh (same loader _save_api_key uses)."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("setup_api_keys", REPO / "install/setup-api-keys.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _on_add_key_choice(self, slug, name, key, ans, protected):
        """Continuation of the overwrite/additional/cancel dialog (Escape = safe: nothing)."""
        self.query_one("#rows", OptionList).focus()
        if not ans or ans[0] == "cancel":
            self.state_warnings.append(f"{name}: kept the saved key")
            self.render_model()
            return
        if ans[0] == "overwrite":
            if protected:
                self.state_warnings.append(f"{name}: protected file — nothing changed")
                self.render_model()
                return
            try:
                target = next(p for p in self._keys_module().PROVIDERS if p.slug == slug).files[0]
            except (ImportError, OSError, AttributeError, StopIteration):
                self.state_warnings.append("Could not load install/setup-api-keys.py")
                self.render_model()
                return
            second = ConfirmPanel(
                f"{name}: overwrite {target}?",
                f"This is NOT reversible: the current {target} content is replaced by the "
                "newly pasted key. The wizard path (save_new) never replaces.",
                [("cancel", "Cancel (Esc)"), ("confirm", "Overwrite now")])  # Enter = safe
            self.push_screen(second,
                             lambda a2, s=slug, t=target, k=key, n=name:
                             self._on_overwrite_confirm(s, t, k, n, a2))
            return
        # additional: the label comes through the existing prompt modal (not a secret)
        self._pending_secondary = (slug, key)
        self._open_prompt("prompt:keys:secondary")

    def _on_overwrite_confirm(self, slug, target, key, name, ans):
        """Second confirm: only an explicit 'Overwrite now' touches the file."""
        self.query_one("#rows", OptionList).focus()
        if not ans or ans[0] != "confirm":
            self.state_warnings.append(f"{name}: kept the saved key")
            self.render_model()
            return
        api_keys_dir = Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
        try:
            with self._keys_module().Store(api_keys_dir) as store:
                store.save_replace(target, key)
            self.state_warnings.append(f"Replaced {target} for {name} (double-confirmed)")
        except Exception as exc:
            self.state_warnings.append(f"Could not replace {target}: {exc}")
        self.render_model()

    def _save_secondary_key(self, slug, label, key):
        """Save an ADDITIONAL key as <provider>-<label>; the primary key stays active."""
        api_keys_dir = Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
        try:
            with self._keys_module().Store(api_keys_dir) as store:
                store.save_secondary(slug, label, key)
            self.state_warnings.append(f"Saved additional key {slug}-{label} (primary kept)")
        except Exception as exc:
            self.state_warnings.append(f"Could not save additional key: {exc}")
        sm = self.screen_model
        if isinstance(sm, m.APIKeysScreen):   # refresh the Saved/Missing labels
            fresh = m.APIKeysScreen(self.settings, sm.owner)
            fresh.back_label, fresh.accordion.open_group = sm.back_label, slug
            self.screen_model = fresh
        self.render_model()

    # --- harmonica T3: delete-key flow (plan 2026-12-21-api-keys-harmonica-ux) ---

    def _open_delete_panel(self, slug):
        """The Delete-key question. Deletable files only (protected files are never
        offered); managed secondary keys appear as unticked checkboxes."""
        try:
            mod = self._keys_module()
        except (ImportError, OSError, AttributeError):
            self.state_warnings.append("Could not load install/setup-api-keys.py")
            self.render_model()
            return
        prov = next((p for p in mod.PROVIDERS if p.slug == slug), None)
        if prov is None:
            self.state_warnings.append(f"Unknown provider: {slug}")
            self.render_model()
            return
        api_keys_dir = Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
        try:
            with mod.Store(api_keys_dir) as store:
                primaries = [n for n in prov.files if store.state(n) in ("saved", "empty (kept)")]
                secondaries = [s for s in store.secondary_names(slug)
                               if store.state(s) in ("saved", "empty (kept)")]
                protected = [n for n in prov.files if store.state(n) == "protected"]
        except Exception as exc:
            self.state_warnings.append(f"Could not inspect {slug} keys: {exc}")
            self.render_model()
            return
        if not primaries and not secondaries:
            self.state_warnings.append(f"{prov.name}: nothing deletable")
            self.render_model()
            return
        detail = "\n".join([f"{n} (primary)" for n in primaries]
                           + [f"{s} (additional)" for s in secondaries])
        if protected:
            detail += ("\n\nProtected files are never deleted from here: "
                       + ", ".join(protected))
        # Checkboxes only where there is a real choice: one primary confirms as-is;
        # anything with a secondary (or secondary-only) lists every file to tick.
        items = primaries + secondaries if (len(primaries) + len(secondaries)) > 1 or not primaries else []
        panel = ConfirmPanel(
            f"Delete the saved key for {prov.name}? This is not reversible.",
            detail, [("delete", "Delete"), ("cancel", "Cancel")],
            items=items, ticked=primaries)
        self.push_screen(panel, lambda ans, s=slug, n=prov.name, single=not items:
                         self._on_delete_choice(s, n, ans, single))
        return

    def _on_delete_choice(self, slug, name, ans, single=False):
        """First confirm: Delete pushes the SECOND confirm (same idiom as T2); Escape/cancel
        changes nothing."""
        self.query_one("#rows", OptionList).focus()
        if not ans or ans[0] != "delete":
            self.state_warnings.append(f"{name}: kept the saved key")
            self.render_model()
            return
        api_keys_dir = Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
        try:
            with self._keys_module().Store(api_keys_dir) as store:
                prov = next(p for p in self._keys_module().PROVIDERS if p.slug == slug)
                # Only a no-checkbox panel (one primary) means "the primary"; with checkboxes,
                # an empty tick list means nothing.
                selected = [n for n in (prov.files if single else (ans[1] or []))
                            if store.state(n) in ("saved", "empty (kept)")]
        except Exception as exc:
            self.state_warnings.append(f"Could not inspect {slug} keys: {exc}")
            self.render_model()
            return
        if not selected:
            self.state_warnings.append(f"{name}: nothing ticked — nothing deleted")
            self.render_model()
            return
        panel = ConfirmPanel(
            f"Delete {', '.join(selected)}? This is NOT reversible.",
            "The file is removed from the credential directory. The wizard can create a "
            "new key later, but the deleted value is gone.",
            [("cancel", "Cancel (Esc)"), ("confirm", "Delete now")])  # Enter = safe
        self.push_screen(panel, lambda a2, s=slug, n=name, sel=selected:
                         self._on_delete_confirm(s, n, sel, a2))

    def _on_delete_confirm(self, slug, name, selected, ans):
        """Second confirm: only an explicit 'Delete now' removes files."""
        self.query_one("#rows", OptionList).focus()
        if not ans or ans[0] != "confirm":
            self.state_warnings.append(f"{name}: kept the saved key")
            self.render_model()
            return
        api_keys_dir = Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
        deleted, failed = [], []
        try:
            with self._keys_module().Store(api_keys_dir) as store:
                for n in selected:
                    try:
                        store.delete(n)
                        deleted.append(n)
                    except Exception as exc:
                        failed.append(f"{n} ({exc})")
        except Exception as exc:
            failed.append(f"store: {exc}")
        if deleted:
            self.state_warnings.append(f"Deleted {', '.join(deleted)} for {name} (double-confirmed)"
                                       + (f"; failed: {', '.join(failed)}" if failed else ""))
        elif failed:
            self.state_warnings.append(f"Could not delete: {', '.join(failed)}")
        sm = self.screen_model
        if isinstance(sm, m.APIKeysScreen):   # refresh the Saved/Missing labels + rows
            fresh = m.APIKeysScreen(self.settings, sm.owner)
            fresh.back_label, fresh.accordion.open_group = sm.back_label, slug
            self.screen_model = fresh
        self.render_model()

    def copy_to_clipboard(self, text: str) -> bool:
        # Textual copies via OSC 52, which macOS Terminal.app ignores (Textual's own docs say
        # so) — that is why copying silently did nothing. Also hand the text to the system
        # clipboard: pbcopy on macOS, wl-copy/xclip elsewhere when present. Never fatal.
        # 0.50.8: /usr/bin/pbcopy is an ABSOLUTE candidate too — a csl-launched child can run
        # with a stripped PATH where `which pbcopy` finds nothing, and then OSC 52 alone is
        # ignored by Terminal.app, i.e. copy silently blocked under csl.
        # 0.54.0: returns True only when a clipboard COMMAND exited 0 — OSC 52 alone does not
        # count (Terminal.app ignores it), so a False is reported as a failed copy, never as one.
        super().copy_to_clipboard(text)
        import shutil
        for cmd in (["pbcopy"], ["/usr/bin/pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
            if shutil.which(cmd[0]):
                try:
                    res = subprocess.run(cmd, input=text, text=True, timeout=3, check=False)
                except (OSError, subprocess.SubprocessError):
                    continue
                if res.returncode == 0:
                    return True
        return False

    def _show_copied(self, text: str) -> None:
        """0.54.0: ONE copy indicator for EVERY copy path (copy-on-select, right-click, super+c,
        ctrl+c on a selection). Exact text `copied {n} chars to clipboard` (Python characters,
        `1 char` singular, lowercase), blue info toast, bottom-right (Textual's notify default),
        ~3 s. Toast CSS class: `Toast.-information` (textual/widgets/_toast.py:53)."""
        n = len(text)
        self.notify(f"copied {n} char{'s' if n != 1 else ''} to clipboard",
                    severity="information", timeout=3)

    def _show_copy_failed(self) -> None:
        self.notify("copy failed — no clipboard command available", severity="error", timeout=3)

    def copy_and_indicate(self, text: str) -> bool:
        ok = self.copy_to_clipboard(text)
        if ok:
            self._show_copied(text)
        else:
            self._show_copy_failed()
        return ok

    def _highlighted_option_label(self) -> str:
        """The highlighted row's text in whichever list owns the highlight (rows or actions) —
        the same label source as the right-click copy path."""
        from textual.widgets import OptionList
        for sel in ("#rows", "#actions"):
            try:
                lst = self.query_one(sel, OptionList)
            except Exception:
                continue
            if lst.highlighted is not None and 0 <= lst.highlighted < lst.option_count:
                opt = lst.get_option_at_index(lst.highlighted)
                return str(getattr(opt, "prompt", opt))
        return ""

    def action_copy_selection(self):
        # 0.54.0 (D5 ⌘C): selection present → copy it (unchanged, highlight cleared); NO
        # selection → copy the highlighted row's text; nothing highlighted → the indicator
        # says so. Ctrl+C keeps its copy-or-quit behavior via action_copy_or_quit.
        text = self.screen.get_selected_text()
        if text:
            ok = self.copy_and_indicate(text)
            self.screen.clear_selection()
            return ok
        label = self._highlighted_option_label()
        if label:
            return self.copy_and_indicate(label)
        self.notify("nothing to copy", severity="information", timeout=3)
        return False

    def action_copy_or_quit(self):
        # Ctrl+C keeps its exact pre-0.54.0 behavior (D5): a selection copies, otherwise QUIT —
        # it must NOT fall through to the highlighted row (that is the ⌘C/super+c path).
        text = self.screen.get_selected_text()
        if text:
            self.copy_and_indicate(text)
            self.screen.clear_selection()
            return
        self.action_quit_now()

    def action_quit_now(self):
        self._handoff_warm_finisher()       # 0.55.8 Task 2 R2: hand off before exiting
        self.exit(130)

    # 0.54.0 copy-on-select: ONE app-level handler — a COMPLETED drag selection (mouse up
    # after a >=2-char drag, in ANY widget: menu rows, info box, About, any Static) copies the
    # selected text once and does NOT clear the selection. Fires on mouse-up only, never on
    # mouse-move, so one drag = one pbcopy. (Textual 3.7.1 has no selection-complete message;
    # screen.py:356 only pushes selection_updated per widget on every change.)
    def on_mouse_down(self, event):
        self._app_drag_start = (event.screen_x, event.screen_y)

    def on_mouse_up(self, event):
        start = getattr(self, "_app_drag_start", None)
        self._app_drag_start = None
        if start is None or not m._drag_selects(start, (event.screen_x, event.screen_y)):
            return
        text = self.screen.get_selected_text()
        if text:
            self.copy_and_indicate(text)


def _inject_os_truststore():
    """0.53.1: on TLS-inspecting networks (corporate wifi) every Python HTTPS call fails with
    CERTIFICATE_VERIFY_FAILED because certifi's bundle lacks the corporate CA while the macOS
    Keychain has it. The picker venv now ships truststore — inject the OS trust store so the HF
    warm-up (parameter sizes in the row names) actually works there. Old venv without
    truststore -> skip silently (fail-open, pre-0.53.1 behavior).
    K5a: the injection lives in the vendored tls kit (lib/tls/tls_trust.py), loaded by path
    once per process under free_agents_vendored_tls."""
    try:
        import importlib.util
        name = "free_agents_vendored_tls"
        mod = sys.modules.get(name)
        if mod is None:
            path = Path(__file__).resolve().parent.parent / "lib" / "tls" / "tls_trust.py"
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
        mod.inject()
    except Exception:
        pass


def main(argv):
    _inject_os_truststore()
    ap = argparse.ArgumentParser(prog="session-picker",
                                 description="Free Agents session picker (arrow keys, letter shortcuts).")
    ap.add_argument("screen", nargs="?", default="home",
                    choices=["home", "local", "remote", "lowkey", "download", "rate-limiter", "remote_filters", "cloud_config"])
    ap.add_argument("--include-trials", action="store_true", help="show trial rows (the default)")
    ap.add_argument("--exclude-trials", action="store_true", help="start with trial rows hidden")
    ap.add_argument("--local-capable-shown", action="store_true",
                    help="start with locally-runnable remote models shown")
    ap.add_argument("--show-old", action="store_true",
                    help="start with remote catalog models over the age cutoff shown "
                         "(LA_REMOTE_MAX_MODEL_AGE_MONTHS, default 18 months)")
    args = ap.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("session-picker: needs an interactive terminal (use a direct alias or --list instead)",
              file=sys.stderr)
        return 2
    start = "rate_limiter" if args.screen == "rate-limiter" else args.screen
    app = Picker(start, args)
    # 0.55.8 Task 2 (R2): every exit route hands the unfinished warm-up to the finisher —
    # quit key, window close (SIGHUP), SIGTERM, and plain atexit — idempotently.
    import atexit as _atexit
    import signal as _signal
    _atexit.register(app._handoff_warm_finisher)
    def _handoff_signal(signum, frame):
        app._handoff_warm_finisher()
        _signal.signal(signum, _signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    _signal.signal(_signal.SIGHUP, _handoff_signal)
    _signal.signal(_signal.SIGTERM, _handoff_signal)
    rc = app.run()
    return rc or 0


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    sys.exit(main(sys.argv[1:]))
