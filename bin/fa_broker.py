#!/usr/bin/env python3
"""Broker CLI and LiteLLM callback wiring for the Increment 2 Desktop broker
(plan 2026-12-15-increment-2-desktop-broker-PLAN).

Subcommands: start [--port N] [--strict-free] [--default FILE], stop, status,
render-entry --out FILE [--base-url URL] [--default FILE], run (same flags as start),
install-agent [--dry-run], uninstall-agent [--dry-run], agent-status,
install-profile [--dry-run].

install-profile writes the broker as its OWN Desktop profile, "Free routes (broker)": the entry's
own <id>.json plus, when new, one row in _meta.json. Default and appliedId are never touched, so
switching back to Default always restores the unaltered paid setup. It refuses while Desktop runs
(FA_BROKER_DESKTOP_PROCESS: the executable path suffix to look for, default
Claude.app/Contents/MacOS/Claude), backs every changed
file up as <file>.bak-<UTC>, and prints no credential. The entry has no model list: Desktop
discovers the models from the broker's GET /v1/models at launch, so it is written once.

run is start in the foreground: it starts the broker (or adopts one that is already running),
then stays up while the broker lives. It exits 1 when the broker dies on its own, 0 after
`fa-broker stop` or SIGTERM. It is what the keep-alive LaunchAgent runs. install-agent writes
that agent (com.haiggoh.free-agents.broker, KeepAlive only on a non-zero exit, RunAtLoad) and a
stable runner script that resolves the CURRENT plugin at launch, then loads it with launchctl.
It is opt-in and never installed implicitly. uninstall-agent unloads and removes both;
a broker the agent started stops with it.

start binds 127.0.0.1 only, on the fixed port 4135 by default (so an installed Desktop
entry keeps its base-url across restarts; --port 0 picks a free one outside the 4141-4190
live-session band, which is always refused). It waits until the proxy answers
/health/liveliness (FA_BROKER_READY_S) and fails — killing only its own child — if the
proxy exits, never becomes ready, or the port is already in use.

Default entry: the paid routes need the Default entry's gateway URL. It is taken from
--default FILE, else FA_BROKER_DEFAULT_ENTRY, else the entry named "Default" in Desktop's
configLibrary (read-only; FA_BROKER_CONFIG_LIBRARY overrides the directory). An explicit
value that is unusable aborts naming it; it never falls back. An entry without a usable
inferenceGatewayBaseUrl (https, or http on loopback) is refused: an empty one would send
the JoyIA key to api.anthropic.com.

Broker key: state/broker.key is created mode 600 on first use and REUSED on every later
start, because an installed Desktop entry embeds it. A key that is not 32+ characters of
A-Za-z0-9_- is refused. Rotation = delete broker.key, restart, re-render the entry.

Process control is ALWAYS by the recorded pid + procStart (ps lstart, the
server_holders.py:63 recipe) - never by name or port band. State dir (mode 700):
$FA_BROKER_STATE_DIR (default ~/.local/state/free-agents/broker).

Env vars: FA_BROKER_STATE_DIR, FA_BROKER_LITELLM_CMD (test stub), FA_BROKER_HOTSWAP
(local-route preparation script), FA_BROKER_CATALOG, FA_BROKER_DEFAULT_ENTRY,
FA_BROKER_CONFIG_LIBRARY, FA_BROKER_PORT_MIN / FA_BROKER_PORT_MAX (forbidden band, default
4141/4190), FA_BROKER_KEY_TTL_S (paid-lane key cache, default 60, 5-300; invalid aborts with exit 2), FA_BROKER_KEYSWITCH
(joyia-keyswitch for rotate-and-retry; set but not executable aborts with exit 2), FA_BROKER_HELPER (credential helper, default joyia-keyswitch-helper; a missing
or failing helper aborts start with exit 2), FA_BROKER_READY_S (seconds start waits for the
proxy, default 180; invalid aborts with exit 2), FA_BROKER_STOP_GRACE_S (seconds stop waits
after SIGTERM before SIGKILL, default 5; invalid aborts with exit 2), LA_API_KEYS_DIR
(provider key directory, default ~/.api_keys), FA_BROKER_LAUNCHAGENTS_DIR (where install-agent
writes the plist, default ~/Library/LaunchAgents; set but not a directory aborts with exit 2),
FA_BROKER_LAUNCHCTL (launchctl binary; set but not executable aborts with exit 2).

Exit codes: 0 ok, 1 refused/failed at runtime (a broker already running, port in use, the
proxy died or never became ready, a process survived SIGKILL), 2 usage or configuration
error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict
from pathlib import Path
from typing import Mapping, Optional

BIN = Path(__file__).resolve().parent
if __package__ in (None, ""):
    sys.path.insert(0, str(BIN))

from fa_broker_admission import admit, count_tokens_reply  # noqa: E402
from fa_broker_binding import Binder  # noqa: E402
import fa_broker_paid as fbp  # noqa: E402
import fa_tls  # noqa: E402
from fa_broker_ledger import record  # noqa: E402
from fa_broker_routes import DEFAULT_PAID_NAMES, Route, build_routes, offered_routes, provider_limits, route_name  # noqa: E402
import fa_broker_local  # noqa: E402
from fa_broker_security import check_inbound  # noqa: E402

FORBIDDEN_MIN = int(os.environ.get("FA_BROKER_PORT_MIN", "4141"))
FORBIDDEN_MAX = int(os.environ.get("FA_BROKER_PORT_MAX", "4190"))
MAX_BODY = 64 * 1024 * 1024
# Fixed, so an installed Desktop entry (which pins the base-url) keeps working across restarts; outside the 4141-4190 band.
DEFAULT_PORT = 4135
_KEY_RE = re.compile(r"[A-Za-z0-9_-]{32,}")
_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


class ConfigError(RuntimeError):
    """An input the broker cannot safely use. The CLI prints it and exits 2 — never a traceback."""


def state_dir() -> Path:
    return Path(os.environ.get("FA_BROKER_STATE_DIR", str(Path.home() / ".local/state/free-agents/broker")))


def proc_start(pid: int) -> str:
    """ps lstart of a pid, locale-stable and whitespace-normalized (handover-verify.sh:107 recipe)."""
    # LC_ALL=C: ps prints lstart in the CALLER's locale ("So._20_Dez." vs "Sun_Dec_20"), so a record made under launchd (no locale)
    # never matched a `status`/`stop` run from a German shell (measured 2026-12-20: `status` said "stale" for a healthy broker)
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"}).stdout
    return re.sub(r"\s+", "_", out.strip())


# --- local-proxy descriptor (0.105.34) -----------------------------------------------------------
# A neutral contract, not a free-agents API: any loopback proxy may write
# ${XDG_STATE_HOME:-~/.local/state}/llm-proxies/<port>.json so a cost tracker can tell which gateway
# and key a session on that port really pays with. Never a key value, never a helper path.
# proc_start = `LC_ALL=C ps -o lstart= -p <pid>`, whitespace runs replaced by "_" (proc_start() above).

def proxy_descriptor_dir() -> Path:
    env = _env_explicit("FA_PROXY_DESCRIPTOR_DIR")  # set-but-empty aborts too
    if env is not None:  # an explicit override that is set but invalid aborts, never falls through to the default
        if not Path(env).is_dir():
            raise ConfigError(f"FA_PROXY_DESCRIPTOR_DIR={env} is not a directory")
        return Path(env)
    return Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local/state")) / "llm-proxies"


def proxy_descriptor(port: int, pid: int, start: str, paid_base: str, helper_argv: list, free_models: list) -> dict:
    profile = helper_argv[-1] if len(helper_argv) == 2 and re.fullmatch(r"[A-Za-z][\w-]*", str(helper_argv[-1])) else None
    return {"schema": 1, "name": "free-agents broker", "port": int(port), "pid": int(pid), "proc_start": start,
            "upstream": {"base_url": paid_base},
            "credential": {"kind": "keyswitch", "profile": profile} if profile else {"kind": "unknown"},
            "free_models": list(free_models)}


def write_proxy_descriptor(desc: dict) -> Path:
    d = proxy_descriptor_dir()
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{desc['port']}.json"
    tmp = d / f".{desc['port']}.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(desc, indent=2) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, f)  # atomic: a reader never sees half a file
    return f


def _publish_descriptor(state: Path, rec: Mapping) -> None:
    """Write the descriptor for the RUNNING front (its pid/proc_start); a failure is a warning, never fatal:
    the broker serves fine without it, only cost attribution degrades to "key unknown"."""
    try:
        rt = json.loads((state / "runtime.json").read_text(encoding="utf-8"))
        free = [r["name"] for r in rt.get("routes", []) if r.get("kind") == "free"]
        write_proxy_descriptor(proxy_descriptor(rec["port"], rec["pid"], rec["proc_start"],
                                                rt.get("paid_base_url") or "", rt.get("helper") or [], free))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ConfigError) as exc:  # incl. non-object JSON
        print(f"fa-broker: warning: local-proxy descriptor not written ({exc.__class__.__name__})", file=sys.stderr)


def remove_proxy_descriptor(port: int, pid: int) -> None:
    """Only OUR file: a newer broker on the same port may already have replaced it."""
    try:
        f = proxy_descriptor_dir() / f"{int(port)}.json"
        d = json.loads(f.read_text())
        if isinstance(d, dict) and d.get("pid") == int(pid):
            f.unlink()
    except (OSError, ValueError, ConfigError):
        pass


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a dead CHILD of this process is a zombie that still answers kill(pid, 0): reap it (`run` supervises its own broker)
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    except ChildProcessError:
        pass  # not our child
    return True


def free_port_outside_band() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    if FORBIDDEN_MIN <= port <= FORBIDDEN_MAX:
        return free_port_outside_band()
    return port


def _prepare_local_routes(catalog: Mapping, routes: list[Route]) -> list[str]:
    """Local (on-disk) catalog entries are landed via the hotswap script, which prints
    SUCCESS_PORT=/DISPATCH_MODEL= without launching any claude engine. Returns warnings."""
    warnings: list[str] = []
    hotswap = os.environ.get("FA_BROKER_HOTSWAP")
    for entry in catalog.get("order", []):
        if not isinstance(entry, Mapping) or entry.get("kind") != "local":
            continue
        model = str(entry.get("model") or entry.get("id") or "")
        if not hotswap or not model:
            warnings.append(f"local entry {model!r} skipped (no FA_BROKER_HOTSWAP)")
            continue
        proc = subprocess.run([hotswap, model], capture_output=True, text=True, timeout=120)
        m = re.search(r"SUCCESS_PORT=(\d+)", proc.stdout)
        if not m:
            warnings.append(f"local entry {model!r}: hotswap failed: {proc.stderr.strip()[:120]}")
            continue
        port = int(m.group(1))
        routes.append(Route(
            name=route_name(str(entry.get("id") or model)),
            label=str(entry.get("display") or entry.get("id") or model),
            kind="free",
            upstream=f"http://127.0.0.1:{port}",
            window=entry.get("context_window"),
        ))
    return warnings


def _registry_providers() -> Mapping[str, Mapping]:
    """providers table of the generated config/remote-registry.json ({} if unreadable: callers fall back to provider-id naming)."""
    try:
        provs = json.loads((BIN.parent / "config" / "remote-registry.json").read_text(encoding="utf-8")).get("providers", {})
    except OSError as e:
        print(f"fa_broker: registry unreadable ({e}); falling back to provider-id naming", file=sys.stderr)
        return {}
    except ValueError as e:
        print(f"fa_broker: registry malformed ({e}); falling back to provider-id naming", file=sys.stderr)
        return {}
    except AttributeError:
        # valid JSON that is not an object (e.g. a list) — fall back like an unreadable registry
        print("fa_broker: registry is not an object; falling back to provider-id naming", file=sys.stderr)
        return {}
    if not isinstance(provs, dict):
        # the providers VALUE can be a non-object too (e.g. {"providers": []}) — fall back likewise
        print("fa_broker: registry providers is not an object; falling back to provider-id naming", file=sys.stderr)
        return {}
    return provs


def _free_timeout_lines() -> list[str]:
    """The free-lane bounds a free session uses (remote-session.sh), per LiteLLM deployment:
    stream_timeout = LA_STREAM_TIMEOUT (default 1200 s, 0 disables) is the upstream READ timeout,
    timeout = LA_REMOTE_API_TIMEOUT_MS (default 1800000 ms) caps the whole call. Without them an upstream
    call outlives its abandoned client for hours (live 12-27: 63 open NVIDIA calls after 8 h). An override
    that is set but invalid aborts, naming it."""
    out = []
    raw = os.environ.get("LA_STREAM_TIMEOUT", "1200")
    try:
        stream = float(raw)
        if stream < 0:
            raise ValueError
    except ValueError:
        raise ConfigError(f"LA_STREAM_TIMEOUT must be a number of seconds (0 disables; default 1200), got {raw!r}")
    if stream:
        out.append(f"      stream_timeout: {stream:g}")
    raw = os.environ.get("LA_REMOTE_API_TIMEOUT_MS", "1800000")
    try:
        total_ms = float(raw)
        if total_ms <= 0:
            raise ValueError
    except ValueError:
        raise ConfigError(f"LA_REMOTE_API_TIMEOUT_MS must be a positive number of milliseconds (default 1800000), got {raw!r}")
    out.append(f"      timeout: {total_ms / 1000:g}")
    return out


def _deployment_lines(r: Route, registry: Mapping, timeouts: list, env: Mapping) -> list:
    """One free route's LiteLLM deployment. Raises ConfigError when it cannot be written without sending a key
    to the wrong host (no Cloudflare account id; an openai prefix with no api_base)."""
    lines: list = []
    lines.append(f"  - model_name: {r.name}")
    lines.append("    litellm_params:")
    lines += timeouts
    if r.kind == "free" and r.upstream.startswith("http"):
        # a hotswap-prepared local server: loopback Anthropic-Messages endpoint
        lines.append("      model: anthropic/local")
        lines.append(f"      api_base: {r.upstream}")
        lines.append("      api_key: local-no-key")
    elif r.kind == "free":
        # the registry's litellm_prefix/key_env/base_url are the truth: a provider id is NOT always
        # LiteLLM's provider name (nvidia -> nvidia_nim; extensa -> openai + a static api_base)
        pid, _, model = r.upstream.partition("/")
        prov = registry.get(pid, {})
        if not isinstance(prov, dict):  # a provider entry that is not an object falls back per-provider
            prov = {}
        prefix = prov.get("litellm_prefix") or pid
        if model:
            lines.append(f"      model: {prefix}/{model}")
        else:
            # a slash-less upstream cannot be split: write it verbatim (old behaviour)
            lines.append(f"      model: {r.upstream}")
        lines.append(f"      api_key: os.environ/{prov.get('key_env') or pid.upper() + '_API_KEY'}")
        mode = prov.get("api_base_mode")
        if mode == "static" and prov.get("base_url"):
            lines.append(f"      api_base: {prov['base_url']}")
        elif mode == "cloudflare":
            # Cloudflare's OpenAI-compatible endpoint is per-account and is NOT in the
            # registry (it embeds {CLOUDFLARE_ACCOUNT_ID}). Fill it from the env; refuse
            # to write a config that would send the Cloudflare token to api.openai.com.
            account_id = env.get("CLOUDFLARE_ACCOUNT_ID", "")
            # a plain id only: an inner newline would add a second api_base line to the YAML
            # (last key wins) and send the token to another host
            if not _ID_RE.fullmatch(account_id):
                raise ConfigError(
                    f"route {r.name}: cloudflare provider needs CLOUDFLARE_ACCOUNT_ID set to "
                    f"your Cloudflare account id (letters, digits, - and _ only); refusing to "
                    f"forward the Cloudflare token elsewhere")
            lines.append(f"      api_base: https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1")
        elif prefix == "openai":
            # a generic openai prefix with no api_base sends the provider key to LiteLLM's
            # default endpoint (api.openai.com). Every real registry row has a static
            # base_url or a known mode, so this is a registry error: refuse, never warn.
            # nvidia's nvidia_nim prefix is a real LiteLLM provider and never reaches here.
            raise ConfigError(
                f"route {r.name}: registry prefix 'openai' without an api_base "
                f"(api_base_mode {mode!r}); refusing to send the {pid} key to api.openai.com")
    return lines


def _safe_routes(routes: list[Route], env: Optional[Mapping] = None) -> tuple:
    """(kept, dropped): a free route whose deployment cannot be written safely is dropped with its reason, so one
    provider's missing setting never takes the whole broker down (live 12-27: 0.105.28 looped under launchd)."""
    env = os.environ if env is None else env
    registry = _registry_providers()
    kept, dropped = [], []
    for r in routes:
        if r.kind == "free" and not r.upstream.startswith("local:"):
            try:
                _deployment_lines(r, registry, [], env)
            except ConfigError as exc:
                dropped.append((r.name, str(exc)))
                continue
        kept.append(r)
    return kept, dropped


def _write_config(state: Path, routes: list[Route], env: Optional[Mapping] = None) -> Path:
    """LiteLLM's config carries the FREE routes only. Paid traffic goes through the broker's own passthrough
    (fa_broker_paid.py, 0.90.0): LiteLLM dropped Default's headers, fixed the JoyIA key at start (D8) and cannot
    retry, so a paid model name that reaches LiteLLM finds no deployment and fails closed — and the JoyIA key
    never enters the LiteLLM process at all."""
    env = os.environ if env is None else env
    cfg = state / "config.yaml"
    lines = ["model_list:"]
    registry = _registry_providers()  # read ONCE per config: a torn re-read mid-loop could mix naming styles
    timeouts = _free_timeout_lines()
    for r in routes:
        if r.kind != "free" or r.upstream.startswith("local:"):  # local routes are served by the front itself
            continue
        lines += _deployment_lines(r, registry, timeouts, env)
    lines += [
        "litellm_settings:",
        "  drop_params: true",
        "  callbacks: [fa_broker.broker_hooks]",
        "general_settings:",
        "  master_key: os.environ/FA_BROKER_KEY",
    ]
    # LiteLLM loads callback modules relative to the config file: link (never copy) this module,
    # so its sibling imports resolve through the REAL bin/ (same recipe as remote-session.sh:1553)
    link = state / "fa_broker.py"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(BIN / "fa_broker.py")
    cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cfg


def _provider_env(providers=()) -> dict:
    """Child env for LiteLLM: the FREE providers' keys. The JoyIA key is deliberately NOT here (0.90.0).
    Each provider a free route uses is resolved by remote-keys.sh --env, exactly as a free session resolves it
    (key file aliases, extra variables such as CLOUDFLARE_ACCOUNT_ID). Values go into the env only: never printed."""
    env = dict(os.environ)
    keys_dir = Path(os.environ.get("LA_API_KEYS_DIR") or Path.home() / ".api_keys")  # the repo-wide override
    for r_provider in ("NVIDIA", "GEMINI", "GROQ", "MISTRAL"):
        keyfile = keys_dir / r_provider.lower()
        if keyfile.exists():
            env[f"{r_provider}_API_KEY"] = keyfile.read_text().strip()
    for pid in providers:
        if not _ID_RE.fullmatch(pid):
            continue
        try:
            out = subprocess.run([str(BIN / "remote-keys.sh"), "--env", pid], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue  # no credentials resolvable: the route then fails at request time like a keyless session
        if out.returncode != 0:
            continue
        for line in out.stdout.splitlines():
            name, sep, value = line.partition("=")
            if sep and name.isidentifier() and name.isupper():
                env.setdefault(name, value)  # an explicit variable in the broker's own env wins
    return env


def _paid_helper(entry: Mapping) -> tuple:
    """(argv, source) of the paid lane's credential helper, first match wins: FA_BROKER_HELPER (explicit) >
    the key-rotation helper `joyia-keyswitch-helper` on PATH > the Default entry's OWN inferenceCredentialHelper +
    inferenceCredentialHelperArgs (exactly what Desktop runs, so a one-key install needs no extra tool)."""
    explicit = _env_explicit("FA_BROKER_HELPER")
    if explicit is not None:
        return [explicit, "desktop"], "FA_BROKER_HELPER"
    if shutil.which("joyia-keyswitch-helper"):
        return ["joyia-keyswitch-helper", "desktop"], "key-rotation-helper"
    own, args = entry.get("inferenceCredentialHelper"), entry.get("inferenceCredentialHelperArgs") or []
    if isinstance(own, str) and own.strip() and isinstance(args, list) and all(isinstance(a, str) for a in args):
        return [own, *args], "default-entry"
    raise ConfigError("no credential helper for the paid lane: set FA_BROKER_HELPER, install the key-rotation helper, "
                      "or give the Default entry an inferenceCredentialHelper")


def _check_paid_helper(argv: list) -> None:
    """Fail BEFORE anything is prepared when the credential helper cannot answer (its output is dropped, never
    printed or logged). The paid lane asks it again per request (PaidKey, 60 s cache)."""
    helper = argv[0]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"credential helper {helper!r} could not run ({exc.__class__.__name__}); set FA_BROKER_HELPER") from exc
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"credential helper {helper!r} failed (exit {proc.returncode}) or printed nothing")


def _key_ttl_s() -> float:
    raw = _env_explicit("FA_BROKER_KEY_TTL_S")
    if raw is None:
        return 60.0
    try:
        ttl = float(raw)
    except ValueError:
        ttl = float("nan")
    if not 5.0 <= ttl <= 300.0:
        raise ConfigError(f"FA_BROKER_KEY_TTL_S must be a number of seconds between 5 and 300, got {raw!r}")
    return ttl


def _keyswitch_bin():
    """joyia-keyswitch for the paid lane's rotate-and-retry: FA_BROKER_KEYSWITCH (set but not executable
    aborts), else PATH, else ~/.local/bin; None = no retry (a refusal then reaches Desktop unchanged)."""
    override = _env_explicit("FA_BROKER_KEYSWITCH")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            raise ConfigError(f"FA_BROKER_KEYSWITCH={override!r} is not an executable file")
        return override
    found = shutil.which("joyia-keyswitch")
    local = Path.home() / ".local" / "bin" / "joyia-keyswitch"
    return found or (str(local) if local.is_file() and os.access(local, os.X_OK) else None)


def _env_explicit(name: str):
    """None when unset, else the value. A variable that is SET but empty aborts: "" is falsy, so it used to fall back silently."""
    if name not in os.environ:
        return None
    value = os.environ[name]
    if not value.strip():
        raise ConfigError(f"{name} is set but empty; unset it or give it a value")
    return value


def config_library() -> Path:
    override = _env_explicit("FA_BROKER_CONFIG_LIBRARY")
    return Path(override) if override else Path.home() / "Library/Application Support/Claude-3p/configLibrary"


def ensure_state_dir() -> Path:
    state = state_dir()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(state, 0o700)  # holds the broker key, the ledger and the proxy log; also tightens a directory an older run left loose
    return state


def pick_port(requested) -> int:
    """None -> the fixed default; 0 -> a free ephemeral port outside the live-session band; N -> N."""
    if requested is None:
        return DEFAULT_PORT
    return requested or free_port_outside_band()


def port_in_use(port: int) -> bool:
    """True if something listens on the port OR holds it bound without listening (connect() alone misses the latter)."""
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return True
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


class StateError(RuntimeError):
    """state.json exists but cannot be used. The file is never deleted behind the user's back."""


def read_state(state_file: Path) -> dict:
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        int(state["pid"])
        state["port"]
        return state
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StateError(f"{state_file} is unreadable ({exc.__class__.__name__}); look for a stray broker with `ps`, then delete the file") from exc


def write_state(state_file: Path, state: dict) -> None:
    """Temp file + os.replace, so a concurrent reader never sees a torn file. Mode 600."""
    tmp = state_file.with_name(state_file.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (json.dumps(state, indent=2) + "\n").encode())
    finally:
        os.close(fd)
    os.replace(tmp, state_file)


def status_word(state: dict, alive: bool) -> str:
    if not alive:
        return "stale"
    return "starting" if state.get("ready", True) is False else "running"  # no flag = a record from before it existed


def recorded_port() -> int:
    """The port of the broker recorded in state.json (even a stale one), else the default."""
    try:
        return int(read_state(state_dir() / "state.json")["port"])
    except StateError:
        return DEFAULT_PORT


def _discover_default_entry() -> Path:
    """The entry named "Default" in Desktop's configLibrary — read-only, never written."""
    lib = config_library()
    try:
        meta = json.loads((lib / "_meta.json").read_text(encoding="utf-8"))
        entries = [e for e in meta.get("entries", []) if isinstance(e, dict) and e.get("name") == "Default" and e.get("id")]
    except (OSError, ValueError, AttributeError):
        entries = []
    if not entries:
        raise ConfigError(f"no Default entry found in {lib}; pass --default FILE or set FA_BROKER_DEFAULT_ENTRY to Desktop's Default entry file")
    entry_id = str(entries[0]["id"])
    if not _ID_RE.fullmatch(entry_id):  # the id becomes a file name: an absolute path or ".." would escape the directory
        raise ConfigError(f"invalid entry id {entry_id!r} in {lib / '_meta.json'}")
    return lib / f"{entry_id}.json"


def load_default_entry(flag):
    """(path, entry). --default > FA_BROKER_DEFAULT_ENTRY > the Default entry in Desktop's configLibrary.
    An explicit value that is unusable aborts naming it; it never falls through to discovery."""
    if flag is not None:
        if not flag.strip():
            raise ConfigError("--default is empty; pass Desktop's Default entry file or omit the flag")
        path, label = Path(flag), f"--default {flag}"
    elif "FA_BROKER_DEFAULT_ENTRY" in os.environ:
        value = _env_explicit("FA_BROKER_DEFAULT_ENTRY")
        path, label = Path(value), f"FA_BROKER_DEFAULT_ENTRY={value}"
    else:
        path = _discover_default_entry()
        label = f"the Default entry {path}"
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{label}: cannot read it as a JSON entry ({exc.__class__.__name__})") from exc
    if not isinstance(entry, dict):
        raise ConfigError(f"{label}: not a JSON object")
    return path, entry


def _own_version() -> Optional[str]:
    try:
        return (BIN.parent / "VERSION").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _paid_versions(helper_argv, paid_base: str, key_ttl: float):
    """The gateway's tier alias -> version map, read once at start with the paid key (in-process only). None, with one
    warning line, when it cannot be read; FA_BROKER_PAID_DISCOVERY=0 skips it (tests, or an offline gateway)."""
    if os.environ.get("FA_BROKER_PAID_DISCOVERY", "1") == "0":
        return None
    try:
        key = fbp.PaidKey(helper_argv, key_ttl).get()
        versions = fbp.discover_paid_versions(key, fetch=fbp.make_fetch(paid_base))
    except Exception as exc:  # the helper's own errors never carry its output
        versions = None
        print(f"fa-broker: paid model versions not read ({exc.__class__.__name__}); keeping Default's paid rows",
              file=sys.stderr)
    else:
        if versions is None:
            print("fa-broker: the paid gateway's model list could not be read; keeping Default's paid rows", file=sys.stderr)
    try:
        fbp.note_tier_moves(state_dir(), versions)
    except OSError:
        pass
    return versions


def paid_picker_rows(entry) -> list:
    """Default's inferenceModels rows for the broker's paid names (dict rows only; a bare string row keeps its name)."""
    rows = entry.get("inferenceModels") if isinstance(entry, dict) else None
    out = []
    for m in rows if isinstance(rows, list) else []:
        row = {"name": m} if isinstance(m, str) else m
        if isinstance(row, dict) and row.get("name") in DEFAULT_PAID_NAMES:
            out.append(dict(row))
    return out


def paid_gateway_url(entry) -> str:
    """The paid routes' upstream. An empty api_base would default to api.anthropic.com WITH the JoyIA key, so insist."""
    url = entry.get("inferenceGatewayBaseUrl")
    parsed = urllib.parse.urlparse(url) if isinstance(url, str) else None
    loopback = parsed is not None and parsed.hostname in ("127.0.0.1", "localhost")
    if not (parsed and parsed.hostname and (parsed.scheme == "https" or (parsed.scheme == "http" and loopback))):
        raise ConfigError("the Default entry has no usable inferenceGatewayBaseUrl (https, or http on loopback); without one the paid "
                          "routes would default to api.anthropic.com and send the JoyIA key there")
    return url


def load_or_create_key(state: Path):
    """(key_file, key). An existing key is REUSED (an installed Desktop entry embeds it) but must look like one."""
    key_file = state / "broker.key"
    existing = key_file.read_text(encoding="utf-8").strip() if key_file.exists() else ""
    if existing:
        if not _KEY_RE.fullmatch(existing):
            raise ConfigError(f"{key_file} is not a valid broker key (32+ characters of A-Za-z0-9_-); delete it to generate a new one (that is key rotation)")
        key = existing
    else:
        key = secrets.token_urlsafe(32)
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.write(fd, (key + "\n").encode())
        os.close(fd)
    os.chmod(key_file, 0o600)
    return key_file, key


def wait_ready(proc, port: int, seconds: float):
    """None once the proxy answers /health/liveliness; else why not. The child must be alive AND answering — the
    real LiteLLM logs a bind error only AFTER "Application startup complete", seconds after it was spawned."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            return f"proxy exited (code {proc.returncode})"
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/liveliness", timeout=2) as reply:
                if reply.status == 200 and proc.poll() is None:
                    return None
        except (OSError, ValueError):
            pass
        time.sleep(0.25)
    return f"proxy not ready within {seconds:g} s"


def _abort_child(proc, state_file: Path) -> None:
    if proc.poll() is None:
        proc.kill()  # our own just-spawned child, never anything found by name
        proc.wait()
    try:
        if read_state(state_file).get("pid") == proc.pid:
            state_file.unlink(missing_ok=True)  # only OUR record: an interleaved stop+start may have written a newer broker's
    except StateError:
        pass  # gone or unreadable: nothing of ours to remove


FRONT = Path(__file__).resolve().parent / "fa_broker_front.py"
FRONT_READY_S = 30.0


def _abort_front(front, state_file: Path) -> None:
    """A start that fails after its front came up takes the front along, and hands the record back to LiteLLM's pid
    so _abort_child can tell the record is its own."""
    if front is None:
        return
    if front.poll() is None:
        front.kill()
    front.wait()
    try:
        rec = read_state(state_file)
        if rec.get("pid") == front.pid and isinstance(rec.get("litellm"), dict):
            rec.update(pid=rec["litellm"]["pid"], proc_start=rec["litellm"].get("proc_start"))
            write_state(state_file, rec)
    except StateError:
        pass


def _alive_as(rec) -> bool:
    """True when a recorded {pid, proc_start} is still that same process (pid 0 would mean our own group)."""
    return isinstance(rec, dict) and bool(rec.get("pid")) and pid_alive(int(rec["pid"])) \
        and proc_start(int(rec["pid"])) == rec.get("proc_start")


def _spawn_front(state: Path, port: int):
    """Start the stdlib PAID front on `port`: (proc, None) once it answers, else (None, why) with its child gone."""
    log_fd = os.open(state / "front.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(log_fd, 0o600)
    try:
        proc = subprocess.Popen([sys.executable, str(FRONT), "--port", str(port), "--state-dir", str(state)],
                                stdin=subprocess.DEVNULL, stdout=log_fd, stderr=log_fd)
    finally:
        os.close(log_fd)
    try:
        why = wait_ready(proc, port, FRONT_READY_S)
    except BaseException:  # interrupted while it boots: never leave it orphaned
        proc.kill()
        proc.wait()
        raise
    if why:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        return None, f"front: {why}"
    return proc, None


def _front_back(state_file: Path, rec: dict):
    """Only the front died: bring it back on the SAME port (Desktop's entry points at it), LiteLLM untouched.
    Updates `rec` and state.json on success; returns why it failed, else None."""
    port = int(rec["port"])
    # no port_in_use() probe here: its plain bind fails on the TIME_WAIT sockets the dead front's health checks left,
    # while the front binds with SO_REUSEADDR; a port really taken by someone else makes the front exit, reported below
    proc, why = _spawn_front(state_file.parent, port)
    if why or proc is None:
        return f"{why}; see {state_file.parent / 'front.log'}"
    try:  # QC a3: a `stop` may have finished while the front booted; never write its record back
        now = read_state(state_file)
    except StateError:
        now = None
    if now is None or now.get("stopping"):
        proc.kill()
        proc.wait()
        return "the broker was stopped while the front was starting"
    rec.update(pid=proc.pid, proc_start=proc_start(proc.pid), ready=True)
    write_state(state_file, rec)
    _publish_descriptor(state_file.parent, rec)  # the front's pid changed: the descriptor must follow it
    return None


def _reap(state_file: Path) -> None:
    """`run` may be LiteLLM's parent (its first start spawned it): poll it so a killed LiteLLM is reaped, not left a
    zombie that every other process still sees as alive."""
    try:
        lit = json.loads(state_file.read_text(encoding="utf-8")).get("litellm") or {}
        if lit.get("pid"):
            pid_alive(int(lit["pid"]))
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def _stop_as(rec, grace: float) -> str:
    """SIGTERM, then SIGKILL, a recorded process by identity: "gone" (nothing to stop), "stopped", "killed",
    or "survived" (it outlived SIGKILL)."""
    if not _alive_as(rec):
        return "gone"
    pid = int(rec["pid"])
    os.kill(pid, signal.SIGTERM)
    if _wait_dead(pid, grace):
        return "stopped"
    os.kill(pid, signal.SIGKILL)
    return "killed" if _wait_dead(pid, 2) else "survived"


def _catalog_path(flag) -> Path:
    if flag is not None:
        if not flag.strip():
            raise ConfigError("--catalog is empty; pass a catalog file or omit the flag")
        return Path(flag)
    value = _env_explicit("FA_BROKER_CATALOG")
    return Path(value) if value is not None else None  # None = the session roster (fa_broker_routes.build_routes)


def _load_catalog(flag):
    path = _catalog_path(flag)
    if path is None:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"catalog {path}: cannot read it as JSON ({exc.__class__.__name__})") from exc


def cmd_start(args: argparse.Namespace) -> int:
    try:  # an explicit override that is set but invalid aborts loudly, before anything is touched
        ready_s = float(os.environ.get("FA_BROKER_READY_S", "180"))
        if ready_s <= 0:
            raise ValueError
    except ValueError:
        print(f"fa-broker: FA_BROKER_READY_S must be a positive number of seconds, got {os.environ['FA_BROKER_READY_S']!r}", file=sys.stderr)
        return 2
    try:  # before the reuse-LiteLLM early return below: that path writes a descriptor too (M1 QC finding 2)
        proxy_descriptor_dir()
    except ConfigError as exc:
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 2
    existing = state_dir() / "state.json"
    if existing.exists():  # M-B finding 1: a second start used to overwrite this and orphan the first proxy
        try:
            prev = read_state(existing)
        except StateError as exc:  # cannot tell whether a broker is alive: refuse rather than risk an orphan
            print(f"fa-broker: {exc}", file=sys.stderr)
            return 1
        if pid_alive(int(prev["pid"])) and proc_start(int(prev["pid"])) == prev.get("proc_start"):
            print(f"fa-broker: already running (pid {prev['pid']}, port {prev['port']}); run `fa-broker stop` first", file=sys.stderr)
            return 1
        # QC a2: a front started now would be orphaned when that stop removes the record. Only while the stop can
        # still finish, though: a marker whose front AND LiteLLM are both dead is stale (its `stop` was killed
        # mid-way, live 12-27) and would block every start forever.
        if prev.get("stopping") and (_alive_as(prev) or _alive_as(prev.get("litellm"))):
            print("fa-broker: a stop is in progress; start again once it has finished", file=sys.stderr)
            return 1
        lit = prev.get("litellm")
        if _alive_as(lit) and (existing.parent / "runtime.json").exists():  # only the front died: LiteLLM keeps running
            why = _front_back(existing, prev)
            if why:
                print(f"fa-broker: start failed ({why})", file=sys.stderr)
                return 1
            print(json.dumps({"status": "started", "pid": prev["pid"], "port": prev["port"], "reused_litellm": lit["pid"]}))
            return 0
        if _stop_as(lit, 5) == "survived":  # its runtime is gone: a full start would orphan it
            print(f"fa-broker: the recorded LiteLLM (pid {lit['pid']}) survived SIGKILL; state kept", file=sys.stderr)
            return 1
    port = pick_port(args.port)
    if FORBIDDEN_MIN <= port <= FORBIDDEN_MAX:
        print(f"fa-broker: refusing port {port}: inside the live-session band {FORBIDDEN_MIN}-{FORBIDDEN_MAX}", file=sys.stderr)
        return 2
    if port_in_use(port):  # a clear error now beats LiteLLM's bind failure seconds later
        print(f"fa-broker: port {port} is already in use; stop what holds it or pass --port N", file=sys.stderr)
        return 1
    try:  # validate EVERYTHING before anything is prepared or written: no half-started broker, no leaked credential
        key_ttl = _key_ttl_s()
        _, default_entry = load_default_entry(args.default)
        helper_argv, helper_source = _paid_helper(default_entry)
        _check_paid_helper(helper_argv)
        keyswitch_bin = _keyswitch_bin()
        paid_base = paid_gateway_url(default_entry)
        paid_versions = _paid_versions(helper_argv, paid_base, key_ttl)
        catalog = _load_catalog(args.catalog)
        limits = provider_limits()
        routes = build_routes(catalog, limits)  # the roster run and the policy read can fail: exit 2 like any bad input
        child_env = _provider_env(sorted({r.upstream.partition("/")[0] for r in routes
                                          if r.kind == "free" and not r.upstream.startswith(("local:", "http"))}))
        local = None
        if any(r.upstream.startswith("local:") for r in routes):  # set-but-invalid FA_BROKER_HOTSWAP / _LOCAL_LOAD_S exit 2
            local = {"hotswap": fa_broker_local.hotswap_path(), "load_s": fa_broker_local.load_bound_s()}
        _free_timeout_lines()  # validated here so a bad LA_STREAM_TIMEOUT / LA_REMOTE_API_TIMEOUT_MS exits 2, not a traceback
        state = ensure_state_dir()
        key_file, broker_key = load_or_create_key(state)
    except (RuntimeError, ValueError) as exc:  # ConfigError; LimitsError (a set-but-invalid FA_PROVIDER_LIMITS)
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 2
    warnings = _prepare_local_routes(catalog or {}, routes)
    routes, dropped = _safe_routes(routes, child_env)
    warnings += [f"route {name} left out: {why}" for name, why in dropped]
    try:
        cfg = _write_config(state, routes, env=child_env)
    except ConfigError as exc:  # cloudflare without CLOUDFLARE_ACCOUNT_ID
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 2
    free_routes = [r for r in routes if r.kind == "free"]
    import fa_broker_allowlist  # Desktop greys out a free row its availableModels does not name (user 2026-12-29)
    note = fa_broker_allowlist.sync(fa_broker_allowlist.settings_path(os.environ),
                                    [r.name for r in offered_routes(routes) if r.kind == "free"], os.environ)
    if note:
        warnings.append(note)
    runtime = {
        "routes": [asdict(r) for r in routes],
        "strict_free": bool(args.strict_free),
        # never a local route: an aux request must not trigger a model load
        "aux_free_route": next((r.name for r in free_routes if not r.upstream.startswith("local:")), None),
        "local": local,
        # Default's own paid picker rows (read-only copy): GET /v1/models offers exactly these, with their real flags
        "paid_models": paid_picker_rows(default_entry),
        # what each paid tier alias serves right now (gateway /model/info at start), None = not known
        "paid_versions": paid_versions,
        # the plugin version this broker runs (GET /health "version"): fa-broker-restart.sh --if-stale compares it
        "version": _own_version(),
        "key_file": str(key_file),
        "ledger": str(state / "ledger.jsonl"),
        # the paid lane (fa_broker_paid.py): where paid requests go, how the key is fetched, who rotates it
        "paid_base_url": paid_base,
        "helper": helper_argv,
        "helper_source": helper_source,  # which source, never what it printed
        "key_ttl_s": key_ttl,
        "keyswitch_bin": keyswitch_bin,
        # Q4 option 3: LiteLLM serves FREE routes only, on an internal loopback port behind the stdlib front
        "internal_port": free_port_outside_band(),
    }
    internal = runtime["internal_port"]
    fd = os.open(state / "runtime.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, (json.dumps(runtime, indent=2) + "\n").encode())
    os.close(fd)
    litellm_cmd = os.environ.get("FA_BROKER_LITELLM_CMD", "litellm")
    argv = [litellm_cmd, "--config", str(cfg), "--port", str(internal), "--host", "127.0.0.1"]
    child_env["FA_BROKER_STATE_DIR"] = str(state)
    child_env["FA_BROKER_KEY"] = broker_key  # LiteLLM master_key: its own auth layer in front of the hook
    if port_in_use(port):  # again, right before the spawn: preparing local routes can take minutes
        print(f"fa-broker: port {port} is already in use; stop what holds it or pass --port N", file=sys.stderr)
        return 1
    log_fd = os.open(state / "litellm.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(log_fd, 0o600)  # a log left by an older run keeps its old mode otherwise
    try:
        proc = subprocess.Popen(argv, env=child_env, stdout=log_fd, stderr=log_fd)
    finally:
        os.close(log_fd)  # the child holds its own copy
    state_file = state / "state.json"  # written BEFORE the wait: if this CLI is killed outright, `stop` can still find the pid
    record_ = {
        "pid": proc.pid,
        "port": port,
        "proc_start": proc_start(proc.pid),
        "key_file": str(key_file),
        "started_at": time.time(),
        "strict_free": bool(args.strict_free),
        "warnings": warnings,
        "ready": False,  # `status` says "starting" until the proxy answers
        # until the front is up, "pid" is LiteLLM's too, so a `stop` racing this start still finds it
        "litellm": {"pid": proc.pid, "proc_start": proc_start(proc.pid), "port": internal},
    }
    write_state(state_file, record_)
    front = front_why = None
    try:
        # the paid front FIRST (about a second): paid traffic must not wait out LiteLLM's boot, which can take minutes
        front, front_why = _spawn_front(state, port)
        if front is not None:
            record_.update(pid=front.pid, proc_start=proc_start(front.pid))  # still ready=False: status says "starting"
            write_state(state_file, record_)
        why = front_why or wait_ready(proc, internal, ready_s)
    except KeyboardInterrupt:  # M-C F4: Ctrl-C is a clean abort, not a traceback
        _abort_front(front, state_file)
        _abort_child(proc, state_file)
        print("fa-broker: interrupted while waiting for the proxy; the proxy this start spawned was stopped", file=sys.stderr)
        return 1
    except BaseException:
        _abort_front(front, state_file)
        _abort_child(proc, state_file)
        raise
    if why:  # M-B finding 2 (verified with the real LiteLLM): never report a proxy that is dead or not serving as started
        print(f"fa-broker: start failed ({why}); see {state / ('front.log' if front_why else 'litellm.log')}", file=sys.stderr)
        _abort_front(front, state_file)
        _abort_child(proc, state_file)
        return 1
    assert front is not None
    record_["ready"] = True
    write_state(state_file, record_)
    _publish_descriptor(state, record_)
    print(json.dumps({"status": "started", "pid": front.pid, "port": port, "internal_port": internal,
                      "strict_free": bool(args.strict_free)}))
    return 0


def _wait_dead(pid: int, seconds: float) -> bool:
    deadline = time.time() + seconds
    while pid_alive(pid) and time.time() < deadline:
        time.sleep(0.1)
    return not pid_alive(pid)


def cmd_stop(args: argparse.Namespace) -> int:
    try:  # an explicit override that is set but invalid aborts loudly, before anything is touched
        grace = float(os.environ.get("FA_BROKER_STOP_GRACE_S", "5"))
        if grace < 0:
            raise ValueError
    except ValueError:
        print(f"fa-broker: FA_BROKER_STOP_GRACE_S must be a non-negative number, got {os.environ['FA_BROKER_STOP_GRACE_S']!r}", file=sys.stderr)
        return 2
    state_file = state_dir() / "state.json"
    if not state_file.exists():
        print(json.dumps({"status": "no-broker"}))
        return 0
    try:
        state = read_state(state_file)
    except StateError as exc:
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 1
    pid = int(state["pid"])
    lit = state.get("litellm")
    if not pid_alive(pid) or proc_start(pid) != state.get("proc_start"):
        # stale front: signal NOTHING by its pid (it may have been recycled); a LiteLLM still running by identity goes too
        state["stopping"] = True
        write_state(state_file, state)
        if _stop_as(lit, grace) == "survived":
            print(f"fa-broker: LiteLLM pid {lit['pid']} survived SIGKILL; state kept so `stop` can be retried", file=sys.stderr)
            return 1
        state_file.unlink()
        remove_proxy_descriptor(state["port"], pid)
        print(json.dumps({"status": "stale", "pid": pid, "signalled": False}))
        return 0
    state["stopping"] = True  # `run` reads this before respawning a front that just died
    write_state(state_file, state)
    os.kill(pid, signal.SIGTERM)
    status = "stopped"
    if not _wait_dead(pid, grace):
        # M-B finding 2: identity was verified above, so escalating is safe; never report a survivor as stopped
        os.kill(pid, signal.SIGKILL)
        status = "killed"
        if not _wait_dead(pid, 2):
            print(f"fa-broker: pid {pid} survived SIGKILL; state kept so `stop` can be retried", file=sys.stderr)
            return 1
    lit_end = _stop_as(lit, grace) if lit and lit.get("pid") != pid else "gone"
    if lit_end == "survived":
        print(f"fa-broker: LiteLLM pid {lit['pid']} survived SIGKILL; state kept so `stop` can be retried", file=sys.stderr)
        return 1
    if lit_end == "killed":  # report the worst of the two: a SIGTERM-deaf LiteLLM is news even when the front stopped cleanly
        status = "killed"
    state_file.unlink()
    remove_proxy_descriptor(state["port"], pid)
    print(json.dumps({"status": status, "pid": pid, "signalled": True}))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    state_file = state_dir() / "state.json"
    if not state_file.exists():
        print(json.dumps({"status": "no-broker"}))
        return 0
    try:
        state = read_state(state_file)
    except StateError as exc:
        print(json.dumps({"status": "unreadable"}))
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 1
    pid = int(state["pid"])
    word = status_word(state, pid_alive(pid) and proc_start(pid) == state.get("proc_start"))
    out = {"status": word, "pid": pid, "port": state["port"]}
    if "litellm" in state:  # free routes: a LiteLLM outage degrades them only, the paid front keeps serving
        out["free"] = "up" if _alive_as(state["litellm"]) else "down"
    print(json.dumps(out))
    return 0 if word == "running" else 1


def _live_broker(state_file: Path):
    """The recorded broker's (pid, proc_start) when it is alive and its identity matches, else None."""
    if not state_file.exists():
        return None
    state = read_state(state_file)  # StateError propagates: an unreadable record is never guessed at
    pid = int(state["pid"])
    if pid_alive(pid) and proc_start(pid) == state.get("proc_start"):
        return pid, state["proc_start"]
    return None


def cmd_run(args: argparse.Namespace) -> int:
    """`start` in the foreground, for launchd: adopt a running broker or start one, then supervise it.
    Exit 1 when the broker dies on its own (launchd restarts us); 0 after `fa-broker stop` or SIGTERM."""
    try:  # an explicit override that is set but invalid aborts loudly, before anything is started
        grace = float(os.environ.get("FA_BROKER_STOP_GRACE_S", "5"))
        if grace < 0:
            raise ValueError
    except ValueError:
        print(f"fa-broker: FA_BROKER_STOP_GRACE_S must be a non-negative number, got {os.environ['FA_BROKER_STOP_GRACE_S']!r}", file=sys.stderr)
        return 2
    state_file = state_dir() / "state.json"

    def _interrupt(*_):  # during start: the same clean abort Ctrl-C gets (kills only the proxy this start spawned)
        raise KeyboardInterrupt

    asked: list = []
    signal.signal(signal.SIGTERM, _interrupt)
    signal.signal(signal.SIGINT, _interrupt)
    try:  # EVERY step up to the switch to the flag handlers is covered: a signal in any gap must not orphan the broker
        try:
            live = _live_broker(state_file)
        except StateError as exc:
            print(f"fa-broker: {exc}", file=sys.stderr)
            return 1
        if live is None:
            rc = cmd_start(args)
            if rc != 0:
                return rc
            try:
                live = _live_broker(state_file)
            except StateError as exc:
                print(f"fa-broker: {exc}", file=sys.stderr)
                return 1
            if live is None:
                print("fa-broker: run: the broker it just started is not alive", file=sys.stderr)
                return 1
        pid, stamp = live
        signal.signal(signal.SIGTERM, lambda *_: asked.append("term"))
        signal.signal(signal.SIGINT, lambda *_: asked.append("int"))
    except KeyboardInterrupt:  # asked down while starting (a start still waiting for readiness already stopped its own proxy)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # a second signal must not interrupt the cleanup
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            still = _live_broker(state_file)
        except StateError:
            still = None
        if still is None:
            print("fa-broker: run: interrupted before the broker was up", file=sys.stderr)
            return 1
        rc = cmd_stop(argparse.Namespace())  # it came up in the gap: it is ours, take it down
        print(json.dumps({"status": "run-stopped", "reason": "interrupted-during-start"}))
        return rc
    while not asked:
        if not (pid_alive(pid) and proc_start(pid) == stamp):
            try:
                rec = read_state(state_file)
            except StateError:
                break  # removed by `stop` (or unreadable): decided below
            if rec.get("stopping") or "litellm" not in rec:
                break  # an intentional stop, or a pre-split record: decided below
            if _alive_as(rec):  # `start` (or the prompt hook) already brought a front back: adopt it
                pid, stamp = int(rec["pid"]), rec["proc_start"]
                continue
            why = _front_back(state_file, rec)  # LiteLLM keeps running, dead or alive: paid traffic needs only the front
            if why and not state_file.exists():
                break  # a stop finished meanwhile: decided below (exit 0)
            if why:
                print(json.dumps({"status": "run-ended", "reason": "front-died", "why": why}), file=sys.stderr)
                return 1
            pid, stamp = int(rec["pid"]), rec["proc_start"]
            print(json.dumps({"status": "front-respawned", "pid": pid}), flush=True)
            continue
        _reap(state_file)
        time.sleep(0.5)
    if asked:  # launchd (or Ctrl-C) wants us down: take our broker with us, by recorded identity
        rc = cmd_stop(argparse.Namespace())
        print(json.dumps({"status": "run-stopped", "reason": asked[0]}))
        return rc
    # `fa-broker stop` kills the broker FIRST and removes the record a moment later (up to its SIGTERM grace
    # plus the SIGKILL wait): give it that long before reading "dead but record present" as a crash.
    settle = time.time() + 2 * grace + 5  # QC a5: stop now takes down two processes, each up to grace + 2 s
    while time.time() < settle and state_file.exists():
        _reap(state_file)
        time.sleep(0.2)
    if not state_file.exists():  # an intentional stop: exit 0 so launchd (SuccessfulExit false) leaves it stopped
        print(json.dumps({"status": "run-ended", "reason": "stopped"}))
        return 0
    print(json.dumps({"status": "run-ended", "reason": "broker-died", "pid": pid}), file=sys.stderr)
    return 1


def cmd_install_profile(args: argparse.Namespace) -> int:
    import tempfile
    import fa_broker_profile as fp

    try:
        library = config_library()
        state = ensure_state_dir()
    except RuntimeError as exc:
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 2
    fd, tmp = tempfile.mkstemp(prefix=".install-entry-", dir=state)  # state dir is mode 700; never inside configLibrary
    os.close(fd)
    try:
        ns = argparse.Namespace(out=tmp, base_url=None, cred_kind="static", catalog=None, default=None, key_file=None,
                                with_model_list=False)
        if cmd_render_entry(ns) != 0:
            return 2
        entry = json.loads(Path(tmp).read_text(encoding="utf-8"))
        if args.dry_run:
            plan = fp.plan_install(library, entry, recorded=fp._read_record(state / "profile.json"))
            print(f"fa-broker: install-profile --dry-run: profile {plan['id']} ({'new' if plan['new'] else 'existing'}); "
                  f"would write: {', '.join(str(w) for w in plan['writes']) or 'nothing (already current)'}")
            return 0
        if args.when_closed:
            res = fp.install_when_closed(library, entry, pending=state / "profile-pending", lock_dir=state,
                                         record=state / "profile.json")
            if res is None:
                print(f"fa-broker: install-profile: Desktop is running; {fp.PROFILE_NAME!r} will be added the next time "
                      "Desktop is closed (nothing written)")
                return 0
        else:
            res = fp.install(library, entry, lock_dir=state, record=state / "profile.json")
    except fp.ProfileError as exc:
        print(f"fa-broker: install-profile: {exc}", file=sys.stderr)
        return 3
    except (OSError, ValueError) as exc:
        print(f"fa-broker: install-profile: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        Path(tmp).unlink(missing_ok=True)
    target = library / f"{res['id']}.json"
    print(f"fa-broker: profile {fp.PROFILE_NAME!r} {'added' if res['new'] else 'updated'}: {target} "
          f"({target.stat().st_size} bytes); {len(res['writes'])} file(s) written. Default and the applied profile are unchanged. "
          f"Open Desktop and pick {fp.PROFILE_NAME!r} to use the broker; pick Default to go back.")
    return 0


def cmd_render_entry(args: argparse.Namespace) -> int:
    from fa_broker_entry import main as entry_main

    try:
        default_path, _ = load_default_entry(args.default)
        state = ensure_state_dir()
        key_file = Path(args.key_file) if args.key_file else load_or_create_key(state)[0]
        catalog = _catalog_path(args.catalog)
        runtime = state / "runtime.json"
    except RuntimeError as exc:  # includes ConfigError
        print(f"fa-broker: {exc}", file=sys.stderr)
        return 2
    return entry_main([
        *(["--catalog", str(catalog)] if catalog is not None else
          ["--runtime", str(runtime)] if runtime.exists() else []),  # the routes the broker serves, not a fresh roster run
        "--default", str(default_path),
        "--base-url", args.base_url or f"http://127.0.0.1:{recorded_port()}",
        "--key-file", str(key_file),
        "--cred-kind", args.cred_kind,
        "--out", args.out,
        *(["--with-model-list"] if args.with_model_list else []),
    ])


def handle_request(headers: Mapping[str, str], body: Mapping, path: str, *, routes: dict, binder: Binder, strict_free: bool, broker_key: str, ledger_path: Path, credential_verified: bool = False) -> dict:
    """Compose the Phase-1 modules into one decision. Returns a JSON-able dict:
    {"action": "forward"|"refuse"|"count_tokens", "status", "body"?, "headers"?, "route", "reason"}."""
    raw_len = len(json.dumps(body))
    verdict = check_inbound(headers, broker_key, raw_len, MAX_BODY, credential_verified=credential_verified)
    if verdict is not None:
        status, text = verdict
        record(ledger_path, ts=time.time(), session_id=headers.get("x-claude-code-session-id"), model=str(body.get("model")), route="", kind="refused", served_by="", in_tokens=None, out_tokens=None, status=status)
        return {"action": "refuse", "status": status, "body": {"error": {"message": text}}, "route": "", "reason": "inbound"}
    session_id = headers.get("x-claude-code-session-id")
    model = str(body.get("model", ""))
    decision = binder.route_for(model, session_id, body, routes, strict_free)
    if decision.route is None:
        record(ledger_path, ts=time.time(), session_id=session_id, model=model, route="", kind="refused", served_by="", in_tokens=None, out_tokens=None, status=decision.status or 400)
        return {"action": "refuse", "status": decision.status or 400, "body": {"error": {"message": f"refused: {decision.reason}"}}, "route": "", "reason": decision.reason}
    if path.split("?")[0].endswith("/count_tokens") and decision.route.kind == "free":
        reply = count_tokens_reply(body)
        record(ledger_path, ts=time.time(), session_id=session_id, model=model, route=decision.route.name, kind=decision.route.kind, served_by=decision.route.upstream, in_tokens=reply["input_tokens"], out_tokens=None, status=200)
        return {"action": "count_tokens", "status": 200, "body": reply, "route": decision.route.name, "reason": decision.reason}
    fit = admit(decision.route, body, session_id)
    if fit is not None:
        status, text = fit
        record(ledger_path, ts=time.time(), session_id=session_id, model=model, route=decision.route.name, kind=decision.route.kind, served_by="", in_tokens=None, out_tokens=None, status=status)
        return {"action": "refuse", "status": status, "body": {"error": {"message": text}}, "route": decision.route.name, "reason": "admission"}
    # M-B finding 3: NOT recorded here. A forwarded request's row is written when the upstream has answered
    # (BrokerHooks.async_log_success_event / async_log_failure_event, or the count_tokens front), so its status
    # and usage are the outcome. These are the facts the later row needs; the hook stashes them in the request.
    # No client headers are forwarded at all: LiteLLM builds its own upstream request from the deployment config
    # (M-B finding 4's proposed fix would have FORWARDED them). The planted-key e2e test guards that.
    ctx = {"session_id": session_id, "model": model, "route": decision.route.name, "kind": decision.route.kind, "served_by": decision.route.upstream}
    return {"action": "forward", "status": 200, "route": decision.route.name, "reason": decision.reason, "ledger": ctx}


def _usage_of(response) -> tuple:
    """(input_tokens, output_tokens) from an Anthropic-shaped dict or a LiteLLM response object; None when absent."""
    usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)

    def pick(*names):
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return None

    return pick("input_tokens", "prompt_tokens"), pick("output_tokens", "completion_tokens")


try:  # litellm is only present inside the proxy venv; the CLI and tests run without it
    from litellm.integrations.custom_logger import CustomLogger
except Exception:  # pragma: no cover
    CustomLogger = object  # type: ignore


class BrokerHooks(CustomLogger):  # wired via callbacks: [fa_broker.broker_hooks] in config.yaml
    """LiteLLM callback: every request goes through handle_request().

    The runtime (routes, strict-free, key, ledger) is read lazily from runtime.json in
    $FA_BROKER_STATE_DIR, written by `fa-broker start`; ONE Binder lives for the process so
    session bindings persist across requests."""

    def __init__(self):
        if CustomLogger is not object:
            super().__init__()
        self._rt = None
        self._paid_rt = None
        self._binder = Binder()

    def _paid(self) -> dict:
        """The paid lane's runtime, built on first use INSIDE the serving event loop: the key cache, the one
        rotation lock, the HTTP client, and the rotator (None when no joyia-keyswitch was found at start)."""
        if self._paid_rt is None:
            import httpx

            rt = json.loads((state_dir() / "runtime.json").read_text(encoding="utf-8"))
            ks = rt.get("keyswitch_bin")
            self._paid_rt = {
                "key": fbp.PaidKey(rt["helper"], rt["key_ttl_s"]),
                "lock": asyncio.Lock(),
                # the repo's one TLS context (truststore when importable): the gateway sits behind corporate TLS
                # inspection, and httpx's own bundle would not trust it (policy test: test_fa_tls_0540)
                "client": httpx.AsyncClient(timeout=httpx.Timeout(None, connect=15.0), follow_redirects=False,
                                            verify=fa_tls.client_context()),
                "rotate": (lambda text: fbp.rotate_via_keyswitch(ks, text)) if ks else None,
                "base": str(rt["paid_base_url"]).rstrip("/"),
            }
        return self._paid_rt

    def _runtime(self):
        if self._rt is None:
            rt = json.loads((state_dir() / "runtime.json").read_text(encoding="utf-8"))
            routes = {r["name"]: Route(**r) for r in rt["routes"]}
            aux = routes.get(rt["aux_free_route"]) if rt.get("aux_free_route") else None
            self._binder = Binder(aux_free_route=aux)
            key = Path(rt["key_file"]).read_text(encoding="utf-8").strip()
            self._rt = (routes, bool(rt["strict_free"]), key, Path(rt["ledger"]))
        return self._rt

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):  # signature: litellm/proxy/utils.py:3965
        routes, strict_free, key, ledger = self._runtime()
        request = data.get("proxy_server_request") or {}
        headers = {str(k).lower(): str(v) for k, v in (request.get("headers") or {}).items()}
        body = {k: data[k] for k in ("model", "messages", "max_tokens", "stream", "tools", "input", "instructions") if k in data}
        # LiteLLM's master_key layer (FA_BROKER_KEY) authenticated this request before the hook runs
        result = handle_request(headers, body, str(request.get("url", "")), routes=routes, binder=self._binder,
                                strict_free=strict_free, broker_key=key, ledger_path=ledger, credential_verified=True)
        if result["action"] == "refuse":
            from fastapi import HTTPException

            raise HTTPException(status_code=result["status"], detail=result["body"]["error"]["message"])
        data["model"] = result["route"]  # a bound session's paid name is rewritten to its free route
        # read back by the outcome hooks below. For /v1/messages LiteLLM keeps ITS bookkeeping in "litellm_metadata"
        # (litellm_pre_call_utils.py: LITELLM_METADATA_ROUTES); plain "metadata" is the provider-facing field, so a
        # stash there would never reach the callbacks and could be forwarded upstream as the provider's `metadata`.
        data.setdefault("litellm_metadata", {})["fa_broker"] = result["ledger"]
        return data

    def _record_outcome(self, kwargs, status, response) -> None:
        """M-B finding 3: the ONE ledger row of a forwarded request, written once the upstream has answered."""
        params = kwargs.get("litellm_params") or {}
        ctx = None
        for holder in (params.get("litellm_metadata"), params.get("metadata"), kwargs.get("litellm_metadata"), kwargs.get("metadata")):
            if isinstance(holder, dict) and holder.get("fa_broker"):
                ctx = holder["fa_broker"]
                break
        if not ctx:
            return  # not a forwarded request of ours (a refusal was already ledgered before the call)
        tokens_in, tokens_out = _usage_of(response)
        record(self._runtime()[3], ts=time.time(), status=status, in_tokens=tokens_in, out_tokens=tokens_out, **ctx)

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._record_outcome(kwargs, 200, response_obj)

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        status = getattr(kwargs.get("exception") or response_obj, "status_code", None)
        self._record_outcome(kwargs, status if isinstance(status, int) else 500, None)


broker_hooks = BrokerHooks()


async def _paid_forward(hooks: BrokerHooks, request, raw: bytes, headers: dict):
    """Carry one PAID request to JoyIA (fa_broker_paid.forward_paid). Raises PaidKeyError / transport errors."""
    rt = hooks._paid()
    url = rt["base"] + request.url.path + (f"?{request.url.query}" if request.url.query else "")

    async def send(method, target, hdrs, data):
        req = rt["client"].build_request(method, target, headers=hdrs, content=data)
        return await rt["client"].send(req, stream=True)

    return await fbp.forward_paid(send, url=url, inbound_headers=headers, body=raw, key=rt["key"],
                                  rotate=rt["rotate"], lock=rt["lock"])


def _paid_response(res, on_done=None):  # pragma: no cover - needs starlette
    """The client's response. `on_done(head, tail)` fires once when a streamed body ends (usage for the ledger)."""
    from fastapi.responses import Response, StreamingResponse
    from starlette.background import BackgroundTask

    if res.stream is not None:
        # always tapped: even with no usage callback the tap's finally is what closes the upstream on a disconnect
        body = fbp.tapped(res.stream, on_done or (lambda head, tail: None), res.close)
        return StreamingResponse(body, status_code=res.status, headers=res.headers, background=BackgroundTask(res.close))
    return Response(content=res.body, status_code=res.status, headers=res.headers)


def _install_messages_front(hooks: BrokerHooks) -> None:  # pragma: no cover - needs the litellm proxy
    """POST /v1/messages: PAID models go through the broker's own passthrough (fa_broker_paid), everything else
    is delegated to LiteLLM's own handler unchanged (its hooks fire there, so free routes behave as before).
    The passthrough sends Default's wire except host and credential, fetches the JoyIA key per request, and
    rotates + retries once on a budget refusal. A paid request that somehow reaches LiteLLM finds no
    deployment (the config holds free routes only) and fails closed."""
    from fastapi import Depends, HTTPException, Request, Response
    from fastapi.routing import APIRoute
    from litellm.proxy.anthropic_endpoints.endpoints import anthropic_response as litellm_messages
    from litellm.proxy.auth.user_api_key_auth import user_api_key_auth
    from litellm.proxy.proxy_server import app

    async def messages_front(request: Request, fastapi_response: Response, user_api_key_dict=Depends(user_api_key_auth)):
        routes, strict_free, key, ledger = hooks._runtime()
        raw = await request.body()  # Starlette caches it, so a delegate can still read it
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return await litellm_messages(request=request, fastapi_response=fastapi_response, user_api_key_dict=user_api_key_dict)
        headers = {k.lower(): v for k, v in request.headers.items()}
        result = handle_request(headers, body, request.url.path, routes=routes, binder=hooks._binder,
                                strict_free=strict_free, broker_key=key, ledger_path=ledger, credential_verified=True)
        if result["action"] == "refuse":
            raise HTTPException(status_code=result["status"], detail=result["body"]["error"]["message"])
        ctx = result["ledger"]
        if ctx["kind"] != "paid":
            return await litellm_messages(request=request, fastapi_response=fastapi_response, user_api_key_dict=user_api_key_dict)
        try:
            res = await _paid_forward(hooks, request, raw, headers)
        except fbp.PaidKeyError as exc:  # the message never carries the helper's output
            record(ledger, ts=time.time(), status=503, in_tokens=None, out_tokens=None, **ctx)
            raise HTTPException(status_code=503, detail=f"paid key unavailable: {exc}") from None
        except Exception as exc:
            record(ledger, ts=time.time(), status=502, in_tokens=None, out_tokens=None, **ctx)
            raise HTTPException(status_code=502, detail=f"paid upstream unavailable: {exc.__class__.__name__}") from None
        def write_row(head: bytes = b"", tail: bytes = b"") -> None:  # ONE row per request, once the answer is out
            tokens_in, tokens_out = fbp.usage_from(head, tail)
            record(ledger, ts=time.time(), status=res.status, in_tokens=tokens_in, out_tokens=tokens_out, retry=res.retry, **ctx)

        if res.stream is None:  # an error answer, already read: nothing more to wait for
            write_row()
            return _paid_response(res)
        return _paid_response(res, write_row)

    messages_front.__annotations__.update(request=Request, fastapi_response=Response)
    app.router.routes.insert(0, APIRoute("/v1/messages", messages_front, methods=["POST"]))


def _install_count_tokens_front(hooks: BrokerHooks) -> None:  # pragma: no cover - needs the litellm proxy
    """POST /v1/messages/count_tokens never runs LiteLLM's pre-call hooks (anthropic_endpoints/
    endpoints.py: _count_tokens goes straight to count_request_tokens), so a callback cannot answer
    it locally. Insert a route IN FRONT of LiteLLM's own: free routes are answered here from the
    local estimator, every other request is delegated to LiteLLM's handler unchanged."""
    from fastapi import Depends, HTTPException, Request, Response
    from fastapi.routing import APIRoute
    from litellm.proxy.anthropic_endpoints.endpoints import count_tokens as litellm_count_tokens
    from litellm.proxy.auth.user_api_key_auth import user_api_key_auth
    from litellm.proxy.proxy_server import app

    async def count_tokens_front(request: Request, fastapi_response: Response, user_api_key_dict=Depends(user_api_key_auth)):
        routes, strict_free, key, ledger = hooks._runtime()
        body = await request.json()  # Starlette caches the body, so the delegate can still read it
        headers = {k.lower(): v for k, v in request.headers.items()}
        result = handle_request(headers, body, request.url.path, routes=routes, binder=hooks._binder,
                                strict_free=strict_free, broker_key=key, ledger_path=ledger, credential_verified=True)
        if result["action"] == "refuse":
            raise HTTPException(status_code=result["status"], detail=result["body"]["error"]["message"])
        if result["action"] == "count_tokens":
            return result["body"]
        if result["ledger"]["kind"] == "paid":
            # Desktop asks ~60x per run: a failing count is worse than an estimate, so any failure or
            # non-200 from JoyIA degrades to the local estimate (ledgered as such)
            raw_body = await request.body()
            res = await fbp.paid_count_or_none(lambda: _paid_forward(hooks, request, raw_body, headers))
            if res is not None:
                record(ledger, ts=time.time(), status=200, in_tokens=None, out_tokens=None, retry=res.retry, **result["ledger"])
                return _paid_response(res)
            reply = count_tokens_reply(body)
            record(ledger, ts=time.time(), status=200, in_tokens=reply["input_tokens"], out_tokens=None,
                   **{**result["ledger"], "served_by": "local-estimate"})
            return reply
        # delegated to LiteLLM, whose hooks never fire for this endpoint: record the outcome here
        try:
            out = await litellm_count_tokens(request, fastapi_response, user_api_key_dict)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            record(ledger, ts=time.time(), status=status if isinstance(status, int) else 500, in_tokens=None, out_tokens=None, **result["ledger"])
            raise
        tokens = out.get("input_tokens") if isinstance(out, dict) else None
        record(ledger, ts=time.time(), status=200, in_tokens=tokens if isinstance(tokens, int) else None, out_tokens=None, **result["ledger"])
        return out

    # `from __future__ import annotations` made these strings that FastAPI cannot resolve from this
    # function's local imports (it then reads them as query params): bind the real classes
    count_tokens_front.__annotations__.update(request=Request, fastapi_response=Response)
    app.router.routes.insert(0, APIRoute("/v1/messages/count_tokens", count_tokens_front, methods=["POST"]))


if CustomLogger is not object and os.environ.get("FA_BROKER_STATE_DIR"):  # only inside the broker's proxy process
    # M-B finding 6: deliberately NO try/except. A front that failed to install would let count_tokens fall
    # through to LiteLLM's own handler and reach an upstream; a failure here aborts the proxy boot instead.
    _install_count_tokens_front(broker_hooks)
    _install_messages_front(broker_hooks)  # same rule: a front that failed to install must abort the boot


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="fa-broker",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="command", required=True)
    p_start = sub.add_parser("start", help="start the broker on 127.0.0.1 (port outside 4141-4190)")
    p_run = sub.add_parser("run", help="start (or adopt) the broker and stay in the foreground while it lives; what the keep-alive agent runs")
    for p_s in (p_start, p_run):
        p_s.add_argument("--port", type=int, default=None, help="port; default 4135 (fixed so an installed Desktop entry keeps its base-url across restarts); 0 = pick a free one outside the 4141-4190 band")
        p_s.add_argument("--strict-free", action="store_true", help="refuse unbound paid requests instead of sending them to JoyIA")
        p_s.add_argument("--catalog", default=None)
        p_s.add_argument("--default", default=None, help="Desktop's Default entry file; default: FA_BROKER_DEFAULT_ENTRY, else the entry named Default in the configLibrary")
    for name in ("install-agent", "uninstall-agent"):
        p_a = sub.add_parser(name, help=f"{name.split('-')[0]} the keep-alive LaunchAgent (opt-in; never done implicitly)")
        p_a.add_argument("--dry-run", action="store_true", help="print what would change; write nothing and call no launchctl")
    sub.add_parser("agent-status", help="print whether the keep-alive agent is installed and loaded")
    sub.add_parser("stop", help="stop the broker by its recorded pid + procStart only")
    sub.add_parser("status", help="print broker state")
    import fa_codex_provider
    fa_codex_provider.parser(sub)
    p_re = sub.add_parser("render-entry", help="render the configLibrary entry")
    p_re.add_argument("--out", required=True)
    p_re.add_argument("--base-url", default=None, help="the broker's loopback URL; default: the port recorded by the running broker, else 4135")
    p_re.add_argument("--cred-kind", default="static")
    p_re.add_argument("--catalog", default=None)
    p_re.add_argument("--default", default=None, help="Desktop's Default entry file; default: FA_BROKER_DEFAULT_ENTRY, else the entry named Default in the configLibrary")
    p_re.add_argument("--key-file", default=None)
    p_re.add_argument("--with-model-list", action="store_true",
                      help="write a static model list (old behaviour); default: none, Desktop discovers it from GET /v1/models")
    p_ip = sub.add_parser("install-profile", help="write the broker as its own Desktop profile (Default stays untouched)")
    p_ip.add_argument("--dry-run", action="store_true", help="print the files it would write; change nothing")
    p_ip.add_argument("--when-closed", action="store_true",
                      help="while Desktop runs, leave a pending marker and exit 0 instead of refusing (automatic setup)")
    args = ap.parse_args(argv)
    if args.command == "start":
        return cmd_start(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command in ("install-agent", "uninstall-agent", "agent-status"):
        import fa_broker_agent

        return fa_broker_agent.main(args.command, getattr(args, "dry_run", False))
    if args.command == "stop":
        return cmd_stop(args)
    if args.command == "codex":
        return fa_codex_provider.run(args, state_dir(), _live_broker)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "render-entry":
        return cmd_render_entry(args)
    if args.command == "install-profile":
        return cmd_install_profile(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())