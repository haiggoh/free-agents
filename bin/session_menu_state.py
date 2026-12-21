#!/usr/bin/env python3
"""session_menu_state.py — session picker preferences storage.

Stores ONLY confirmed menu choices (effort per lane, NVIDIA rate-limiter settings, the alias each
lane last STARTED) in a user-owned persistent location. No secrets, paths or history.

The config dir is resolved AT CALL TIME by config_dir() (0.63.3):
  1. $FREE_AGENTS_CONFIG_DIR (canonical developer override)
  2. $LA_SESSION_MENU_CONFIG_DIR (alias; both set must AGREE or abort loudly)
  3. ~/.claude/free-agents/session-menu/ (default persistent location)

Schema 2 (0.22.0) adds `last_launched`. A schema-1 file loads unchanged and is migrated only by
the next confirmed write, which keeps every validated effort and rate-limiter value. A file with
a section this version does not know is refused (warned, left untouched) rather than rewritten
without it.

Safety rules, each covered by tests/test_session_menu_state.py:
  * reading never writes (no file or lock appears on startup, --help or a direct launch);
  * an unreadable / invalid / future-schema / symlinked / non-regular file is WARNED about
    and left byte-for-byte untouched — defaults are used in memory instead;
  * writes take an advisory lock, re-read, change one field, then mkstemp + fchmod 0600 +
    fsync + os.replace in the same directory;
  * config dir is user-owned and persistent across plugin version updates.

CLI (used by the Bash entry points; read-only unless you call `set`):
  session_menu_state.py get <lane>            print the saved-or-default effort
  session_menu_state.py set <lane> <value>    persist one lane's effort
  session_menu_state.py show                  print the effective state as JSON
Lanes: local_session, remote_api_session, lowkey.
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_VERSION = 13
READABLE_SCHEMAS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13)
SECTIONS = ("schema_version", "effort", "rate_limiter", "last_launched", "last_launched_tier", "last_launched_mode", "temperature",
            "intercept_agents", "memguard", "thinking", "hidden_providers", "lowkey_filters",
            "local_registry", "remote_filters", "auto_takeover", "model_names")
# Roster tier of the last-launched REMOTE alias, so "Go last" can add --include-trials without a
# 5.7 s inventory call. Optional in schema 2; absent = unknown (treated as not a trial).
TIERS = ("local", "renewing_free", "trial", "paid", "consumer_web", "unknown",
         "paid_only")  # = remote_provider_core.TIER_CHOICES + the roster's paid_only
PREFS_NAME = "session-menu.local.json"
LOCK_NAME = "session-menu.local.lock"
MAX_BYTES = 16 * 1024

CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
PROVIDER_DEFAULT = "provider_default"
# 0.56.5 (user 2026-11-11): ONE effort template for every lane — local, remote and lowkey
# offer the same values in the same order ("not set" = provider default). Only the
# REMEMBERED value (DEFAULT_EFFORT / the saved per-lane effort) differs per lane.
EFFORT_TEMPLATE = CLAUDE_EFFORTS + (PROVIDER_DEFAULT,)

ALLOWED_EFFORT = {lane: EFFORT_TEMPLATE for lane in ("local_session", "remote_api_session", "lowkey")}
DEFAULT_EFFORT = {"local_session": "high", "remote_api_session": "max", "lowkey": "xhigh"}

# Temperature settings: same presets as main's bash menu (0.21.7). "" = leave it to the provider.
TEMPERATURES = ("", "0.0", "0.3", "0.7", "1.0", "1.5", "2.0")
ALLOWED_TEMPERATURE = {
    "local_session": TEMPERATURES,
    "remote_api_session": TEMPERATURES,
    "lowkey": TEMPERATURES,
}
DEFAULT_TEMPERATURE = {"local_session": "", "remote_api_session": "", "lowkey": ""}

RATE_LIMITER_MODES = ("sliding_window", "smooth_bucket")
# "cooldown" is the BASE cooldown of rate_limiter's 429 exponential backoff (0.20.11); the key
# keeps its pre-backoff name so files saved before the backoff still load unchanged.
_RL_NUMERIC = {"rpm": (1, 10000), "bucket_capacity": (1, 1000),
               "max_wait": (0, 3600), "cooldown": (0, 3600),
               "max_cooldown": (0, 3600), "backoff_multiplier": (1, 10), "max_retries": (0, 50),
               # fairness knobs (2026-11-20 design): every new threshold is a real saved
               # setting, validated here exactly like the eight above
               "tier1_seconds": (5, 600), "tier2_seconds": (10, 3600),
               "waiter_ttl_seconds": (5, 120), "waiter_poll_seconds": (0.5, 10),
               "deficit_rate": (0.1, 10), "deficit_cap_seconds": (30, 7200),
               "lane_share_cap": (0.05, 0.9)}
_RL_WHOLE = ("rpm", "bucket_capacity", "max_retries")
_RL_CHOICES = {"policy": ("aging", "deficit", "legacy"), "lane_approval": ("ask", "agent"),
               # 0.63.0: fast lane for agents/offloads (off = A/B control arm)
               "fast_lane": ("off", "agents", "all-noninteractive")}
_RL_BOOL = ("dispatch_boost",)
# What the picker shows when a key is unset; must match rate_limiter.py's defaults.
RATE_LIMITER_DEFAULTS = {"mode": "sliding_window", "rpm": 40, "bucket_capacity": 6,
                         "max_wait": 300, "cooldown": 30, "max_cooldown": 300,
                         "backoff_multiplier": 2.0, "max_retries": 5,
                         "policy": "aging", "tier1_seconds": 45, "tier2_seconds": 150,
                         "waiter_ttl_seconds": 15, "waiter_poll_seconds": 2,
                         "deficit_rate": 1.0, "deficit_cap_seconds": 600,
                         "lane_share_cap": 0.2, "dispatch_boost": True, "lane_approval": "ask",
                         "fast_lane": "off"}

# Memory guard (schema 5; kv_dtype grew it to 6 so pre-kv_dtype readers reject the file loudly on
# the VERSION, not on an unknown key). Booleans plus bounded numbers; the watchdog and the
# launchers read the effective values through `session_menu_state.py memguard-env` (explicit
# LA_MEMGUARD_* env wins).
#   enabled             the guard runs at all (LA_MEMGUARD)
#   tmux                local sessions start inside a private tmux session so /compact can be typed
#   soft_pct/hard_pct   RAM thresholds in percent; soft < hard
#   quiet_s             seconds of keyboard + screen quiet before typing into a session
#   auto_continue       after a memory-abort compact, type `continue` by itself
#   registry_auto_sync  register new on-disk models / move missing ones without asking (off = 0.36.2)
#   kv_dtype            per-model KV cache precision (Phase 4): {alias: auto|int8|int4}; empty =
#                       every model on the backend default. Per-model, so never in memguard-env:
#                       read it with `kv-get`.
DEFAULT_MEMGUARD = {"enabled": True, "tmux": True, "soft_pct": 85, "hard_pct": 93, "quiet_s": 3,
                    "auto_continue": True, "kv_dtype": {}}
_MG_BOOL = ("enabled", "tmux", "auto_continue")
# 0.55.8 Task 8 (0541 plan Item G): registry_auto_sync gets its OWN section — it was never a
# memory-guard setting and a memguard save should not carry it.
DEFAULT_LOCAL_REGISTRY = {"auto_sync": False}
_MG_NUMERIC = {"soft_pct": (50, 98), "hard_pct": (51, 99), "quiet_s": (0, 60)}
KV_CHOICES = ("auto", "int8", "int4")

# Intercept Agents toggle (Deny & Replace): 1 = ON (FreeAgent), 0 = OFF (Native Agent)
INTERCEPT_AGENTS_CHOICES = ("0", "1")
DEFAULT_INTERCEPT_AGENTS = "1"

# Session thinking toggle (schema 7; waypoint fa-thinking-toggle): True/False = a remembered
# choice the launchers apply to every session of both lanes via LA_THINKING_OVERRIDE; None (the
# key is absent) = the launch default, which is thinking ON for session launches. Per-model
# constraint overrides live in the launchers, not here.
THINKING_SECTION_DEFAULT: dict = {}          # {} = unset; {"session": bool} = chosen

# K6b: the model-names mode for remote sessions (schema 13 section model_names).
# "spoofed" (default, unchanged behaviour) launches under the spoofed claude-* ids;
# "real" launches and routes under the route's real provider model id, on top of the
# spoof entries (which stay in the proxy config).
MODEL_NAMES_CHOICES = ("real", "spoofed")
DEFAULT_MODEL_NAMES = "spoofed"


def _validate_thinking(values: dict) -> None:
    if not isinstance(values, dict):
        raise ValueError("thinking section must be a JSON object")
    for key, value in values.items():
        if key != "session":
            raise ValueError(f"unknown thinking setting {key!r}")
        if not isinstance(value, bool):
            raise ValueError("thinking session must be true or false")

# A launcher alias: what csl / remote-session.sh / lowkey accept as a model name.
_ALIAS_RE = __import__("re").compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}")

# Config-dir resolution (0.63.3, R1-A): ONE canonical name, resolved AT CALL TIME.
# Canonical: $FREE_AGENTS_CONFIG_DIR. Alias: $LA_SESSION_MENU_CONFIG_DIR (kept for
# compatibility; when BOTH are set they must resolve to the same path or abort loudly).
# The old split-brain — REPO_CONFIG_DIR fixed at import while rate_limiter/session_picker
# read the alias per call — is gone: every reader calls config_dir() at call time.
CONFIG_DIR_ENV = "FREE_AGENTS_CONFIG_DIR"
CONFIG_DIR_ENV_ALIAS = "LA_SESSION_MENU_CONFIG_DIR"


class ConfigDirConflict(RuntimeError):
    """Both config-dir env vars are set and resolve to different paths."""


def default_config_dir() -> Path:
    """User-owned persistent location (survives plugin updates)."""
    return Path.home() / ".claude" / "free-agents" / "session-menu"


def config_dir() -> Path:
    """Resolve the session-menu config dir at CALL time.

    Neither var set -> default_config_dir(). Exactly one set -> that dir.
    Both set -> must resolve to the same path, else ConfigDirConflict naming both.
    """
    canonical = os.environ.get(CONFIG_DIR_ENV)
    alias = os.environ.get(CONFIG_DIR_ENV_ALIAS)
    if canonical and alias:
        a, b = Path(canonical), Path(alias)
        if a.expanduser().resolve() != b.expanduser().resolve():
            raise ConfigDirConflict(
                f"{CONFIG_DIR_ENV}={canonical!r} and {CONFIG_DIR_ENV_ALIAS}={alias!r} "
                f"resolve to different paths ({a.resolve()} != {b.resolve()}); unset one")
        return a
    if canonical:
        return Path(canonical)
    if alias:
        return Path(alias)
    return default_config_dir()


# Backward-compatible import-time snapshot of the NAME only. Never read this in new
# code — call config_dir() at call time so launchers/tests that set the env after
# import are honored (the R1-A split-brain fix). A conflicting env pair does NOT abort
# the import; the conflict raises loudly at the first real config_dir() call.
try:
    REPO_CONFIG_DIR = config_dir()
except ConfigDirConflict:
    REPO_CONFIG_DIR = default_config_dir()
# Alias usable inside functions whose `config_dir` parameter shadows the function name.
_config_dir_calltime = config_dir


@dataclass
class State:
    effort: dict = field(default_factory=lambda: dict(DEFAULT_EFFORT))
    rate_limiter: dict = field(default_factory=dict)
    last_launched: dict = field(default_factory=dict)
    last_launched_tier: dict = field(default_factory=dict)
    last_launched_mode: dict = field(default_factory=dict)   # 0.56.13: lowkey convo/oneshot, stored as "<lane>:mode" keys inside last_launched
    temperature: dict = field(default_factory=lambda: dict(DEFAULT_TEMPERATURE))
    intercept_agents: str = DEFAULT_INTERCEPT_AGENTS
    # kv_dtype holds a mutable dict, so copy that one too — or every State would share (and be
    # able to mutate) the module-level default.
    memguard: dict = field(default_factory=lambda: {**DEFAULT_MEMGUARD,
                                                    "kv_dtype": dict(DEFAULT_MEMGUARD["kv_dtype"])})
    local_registry: dict = field(default_factory=lambda: dict(DEFAULT_LOCAL_REGISTRY))
    # None = the launch default (thinking ON for session launches); True/False = remembered choice.
    thinking_session: bool | None = None
    # 0.50.0 (api-keys-provider-hide-toggle): providers hidden from the choose-model
    # list. The key stays on disk; only the listing is hidden, reversible any time.
    hidden_providers: list = field(default_factory=list)
    # 0.54.0: lowkey picker toggles (e.g. remote_filters: apply the Remote screen's filters
    # to lowkey's API list) — opt-in, persisted like the other lowkey settings.
    lowkey_filters: dict = field(default_factory=dict)
    # 0.62.0 C9: Remote-screen filter toggles; large_context_only defaults ON (user 2026-11-22)
    remote_filters: dict = field(default_factory=lambda: {"large_context_only": True})
    # 0.64.0 R4 (D4): auto-launch a free successor after a budget wall — default ON (schema 12).
    auto_takeover: bool = True
    # K6b (schema 13): model-names mode for remote sessions — default "spoofed".
    model_names: str = DEFAULT_MODEL_NAMES
    warnings: list = field(default_factory=list)


def effort_arg(lane: str, value: str) -> str | None:
    """What to pass to the launcher: None means pass NO effort override at all."""
    return None if value == PROVIDER_DEFAULT else value


def _validate_effort(lane: str, value) -> None:
    if lane not in ALLOWED_EFFORT:
        raise ValueError(f"unknown lane {lane!r}")
    if value not in ALLOWED_EFFORT[lane]:
        raise ValueError(f"{lane} effort must be one of {', '.join(ALLOWED_EFFORT[lane])}")


def _validate_rate_limiter(values: dict, allow_none: bool = False) -> None:
    for key, value in values.items():
        if value is None and allow_none:
            continue
        if key == "mode":
            if value not in RATE_LIMITER_MODES:
                raise ValueError(f"mode must be one of {', '.join(RATE_LIMITER_MODES)}")
        elif key in _RL_CHOICES:
            if value not in _RL_CHOICES[key]:
                raise ValueError(f"{key} must be one of {', '.join(_RL_CHOICES[key])}")
        elif key in _RL_BOOL:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
        elif key in _RL_NUMERIC:
            lo, hi = _RL_NUMERIC[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
                raise ValueError(f"{key} must be a number in {lo}..{hi}")
            if key in _RL_WHOLE and not float(value).is_integer():
                raise ValueError(f"{key} must be a whole number")
        else:
            raise ValueError(f"unknown rate limiter setting {key!r}")


def _validate_last_launched(lane: str, alias) -> None:
    if lane not in ALLOWED_EFFORT:
        raise ValueError(f"unknown lane {lane!r}")
    if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
        raise ValueError(f"{lane} last launched alias is not a valid alias")


def _validate_memguard(values: dict, allow_none: bool = False, pair: bool = True) -> None:
    """Each key in range; with `pair`, soft < hard once merged over the defaults (None = default)."""
    for key, value in values.items():
        if value is None and allow_none:
            continue
        if key in _MG_BOOL:
            if not isinstance(value, bool):
                raise ValueError(f"memguard {key} must be true or false")
        elif key in _MG_NUMERIC:
            lo, hi = _MG_NUMERIC[key]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                raise ValueError(f"memguard {key} must be a whole number in {lo}..{hi}")
        elif key == "kv_dtype":
            if not isinstance(value, dict):
                raise ValueError("memguard kv_dtype must be an object of model -> auto|int8|int4")
            for alias, kv in value.items():
                if not isinstance(alias, str) or not _ALIAS_RE.fullmatch(alias):
                    raise ValueError(f"memguard kv_dtype model is not a valid alias: {alias!r}")
                if kv not in KV_CHOICES:
                    raise ValueError(f"memguard kv_dtype for {alias} must be one of {', '.join(KV_CHOICES)}")
        else:
            raise ValueError(f"unknown memguard setting {key!r}")
    full = {**DEFAULT_MEMGUARD, **{k: v for k, v in values.items() if v is not None}}
    if pair and full["soft_pct"] >= full["hard_pct"]:
        raise ValueError("memguard soft_pct must be below hard_pct")


def _validate_temperature(lane: str, value) -> None:
    if lane not in ALLOWED_TEMPERATURE:
        raise ValueError(f"unknown lane {lane!r}")
    if value not in ALLOWED_TEMPERATURE[lane]:
        raise ValueError(f"{lane} temperature must be one of {', '.join(ALLOWED_TEMPERATURE[lane])}")


def _unsafe_dir(config_dir: Path) -> str | None:
    # Check if trying to write to an installed plugin cache copy (bad)
    real = Path(os.path.realpath(config_dir))
    if "/.claude/plugins/cache/" in str(real) + "/":
        return "preferences are not stored in an installed plugin copy"
    return None


def _parse(raw: bytes) -> tuple:
    """Return (effort, rate_limiter, last_launched, temperature, intercept_agents, memguard,
    thinking) or raise ValueError with a short reason."""
    if len(raw) > MAX_BYTES:
        raise ValueError("preference file is too large")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("preference file is not valid JSON") from None
    if not isinstance(doc, dict):
        raise ValueError("preference file is not a JSON object")
    if doc.get("schema_version") not in READABLE_SCHEMAS:
        raise ValueError(f"unsupported schema_version {doc.get('schema_version')!r}")
    unknown = sorted(set(doc) - set(SECTIONS))
    if unknown:
        raise ValueError(f"unknown preference section(s) {', '.join(unknown)}")
    if doc["schema_version"] == 1 and "last_launched" in doc:
        raise ValueError("last_launched needs schema_version 2")
    if doc["schema_version"] < 5 and "memguard" in doc:
        raise ValueError("memguard needs schema_version 5")
    if doc["schema_version"] < 7 and "thinking" in doc:
        raise ValueError("thinking needs schema_version 7")
    if doc["schema_version"] < 8 and "hidden_providers" in doc:
        raise ValueError("hidden_providers needs schema_version 8")
    if doc["schema_version"] < 9 and "lowkey_filters" in doc:
        raise ValueError("lowkey_filters needs schema_version 9")
    if doc["schema_version"] < 10 and "local_registry" in doc:
        raise ValueError("local_registry needs schema_version 10")
    if doc["schema_version"] < 11 and "remote_filters" in doc:
        raise ValueError("remote_filters needs schema_version 11")
    if doc["schema_version"] < 12 and "auto_takeover" in doc:
        raise ValueError("auto_takeover needs schema_version 12")
    if doc["schema_version"] < 13 and "model_names" in doc:
        raise ValueError("model_names needs schema_version 13")
    memguard = doc.get("memguard", {})
    if not isinstance(memguard, dict):
        raise ValueError("preference sections must be JSON objects")
    # 0.55.8 Task 8: the migrated key is stripped from memguard BEFORE validation (at the
    # current schema it is not a memguard setting at all); its value seeds local_registry
    # when that section is absent. An EXPLICIT local_registry always wins (R19) and the
    # stale memguard copy is ignored — the next save drops it from the file.
    local_registry = doc.get("local_registry", {})
    if not isinstance(local_registry, dict):
        raise ValueError("preference sections must be JSON objects")
    if isinstance(memguard, dict) and "registry_auto_sync" in memguard:
        if not local_registry:
            local_registry = {"auto_sync": bool(memguard["registry_auto_sync"])}
        memguard.pop("registry_auto_sync", None)
    _validate_memguard(memguard)
    thinking = doc.get("thinking", {})
    _validate_thinking(thinking)
    hidden = doc.get("hidden_providers", [])
    if not isinstance(hidden, list) or not all(isinstance(x, str) for x in hidden):
        raise ValueError("hidden_providers must be a list of provider slugs")
    lowkey_filters = doc.get("lowkey_filters", {})
    if not isinstance(lowkey_filters, dict) or not all(isinstance(v, bool) for v in lowkey_filters.values()):
        raise ValueError("lowkey_filters must be a JSON object of booleans")
    # 0.62.0 C9: remote_filters migrated from v10 — the large-context filter defaults ON for
    # the remote lane (user, 2026-11-22); a v11+ file must carry the section explicitly.
    remote_filters = doc.get("remote_filters")
    if remote_filters is None and doc["schema_version"] < 11:
        remote_filters = {"large_context_only": True}
    if remote_filters is None:
        remote_filters = {}
    if not isinstance(remote_filters, dict) or not all(isinstance(v, bool) for v in remote_filters.values()):
        raise ValueError("remote_filters must be a JSON object of booleans")
    auto_takeover = doc.get("auto_takeover", True)
    if not isinstance(auto_takeover, bool):
        raise ValueError("auto_takeover must be true or false")
    model_names = doc.get("model_names", DEFAULT_MODEL_NAMES)
    if model_names not in MODEL_NAMES_CHOICES:
        raise ValueError(f"model_names must be one of {', '.join(MODEL_NAMES_CHOICES)}")
    effort = doc.get("effort", {})
    limiter = doc.get("rate_limiter", {})
    last = doc.get("last_launched", {})
    temperature = doc.get("temperature", {})
    intercept_agents = doc.get("intercept_agents", DEFAULT_INTERCEPT_AGENTS)
    if not all(isinstance(x, dict) for x in (effort, limiter, last, temperature)):
        raise ValueError("preference sections must be JSON objects")
    # 0.56.5: legacy lowkey effort values from the removed rapid-only set (LOWKEY_EFFORTS:
    # none/minimal) migrate to the nearest template value instead of failing the whole file.
    _LEGACY_LOWKEY_EFFORT = {"none": "low", "minimal": "low"}
    for lane, value in list(effort.items()):
        if lane == "lowkey" and value in _LEGACY_LOWKEY_EFFORT:
            effort[lane] = _LEGACY_LOWKEY_EFFORT[value]
    for lane, value in effort.items():
        _validate_effort(lane, value)
    _validate_rate_limiter(limiter)
    for lane, alias in last.items():
        _validate_last_launched(lane, alias)
    for lane, value in temperature.items():
        _validate_temperature(lane, value)
    if intercept_agents not in INTERCEPT_AGENTS_CHOICES:
        raise ValueError(f"intercept_agents must be one of {', '.join(INTERCEPT_AGENTS_CHOICES)}")
    tiers = doc.get("last_launched_tier", {})
    if not isinstance(tiers, dict):
        raise ValueError("preference sections must be JSON objects")
    for lane, tier in tiers.items():
        if lane not in ALLOWED_EFFORT or tier not in TIERS:
            raise ValueError(f"{lane} last launched tier is not valid")
    # Carried inside `last` under a reserved key so the (effort, limiter, last) shape is unchanged.
    for lane, tier in tiers.items():
        last[f"{lane}:tier"] = tier
    # 0.56.13: same reserved-key trick for the lowkey launch mode (convo|oneshot)
    modes = doc.get("last_launched_mode", {})
    if not isinstance(modes, dict):
        raise ValueError("preference sections must be JSON objects")
    for lane, mode in modes.items():
        if mode not in ("convo", "oneshot"):
            raise ValueError(f"{lane} last launched mode must be convo or oneshot")
        last[f"{lane}:mode"] = mode
    return (effort, limiter, last, temperature, intercept_agents, memguard, thinking, hidden,
            lowkey_filters, local_registry, remote_filters, auto_takeover, model_names)


def _read(path: Path) -> tuple | None:
    """None when absent; raises ValueError when present but unusable."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise ValueError("preference file is a symlink")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("preference file is not a regular file")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"preference file is unreadable ({errno.errorcode.get(exc.errno, exc.errno)})") from None
    return _parse(raw)


def load(config_dir: Path | str | None = None) -> State:
    """Read-only: never creates the file or the lock."""
    config_dir = Path(config_dir) if config_dir is not None else _config_dir_calltime()
    state = State()
    try:
        found = _read(config_dir / PREFS_NAME)
    except ValueError as exc:
        state.warnings.append(f"{exc}; using built-in defaults and leaving the file untouched")
        return state
    if found:
        (effort, limiter, last, temperature, intercept_agents, memguard, thinking, hidden,
         lowkey_filters, local_registry, remote_filters, auto_takeover, model_names) = found
        state.effort.update(effort)
        state.rate_limiter = dict(limiter)
        state.last_launched = {k: v for k, v in last.items() if ":" not in k}
        state.last_launched_tier = {k[:-5]: v for k, v in last.items() if k.endswith(":tier")}
        state.last_launched_mode = {k[:-5]: v for k, v in last.items() if k.endswith(":mode")}
        state.temperature.update(temperature)
        state.intercept_agents = intercept_agents
        state.memguard.update(memguard)
        state.thinking_session = thinking.get("session")
        state.hidden_providers = list(hidden)
        state.local_registry.update(local_registry)
        state.lowkey_filters.update(lowkey_filters)
        state.remote_filters.update(remote_filters)
        state.auto_takeover = auto_takeover
        state.model_names = model_names
    return state


def migrate_old_config() -> bool:
    """Migrate session-menu.local.json from old location to new persistent location.

    The old location was: ~/.claude/plugins/cache/haiggoh/free-agents/<version>/config/
    The new location is: ~/.claude/free-agents/session-menu/

    Returns True if migration happened, False otherwise.
    This function is called once on first load of the new code.
    """
    old_config = Path.home() / ".claude" / "plugins" / "cache" / "haiggoh" / "free-agents"
    if not old_config.is_dir():
        return False

    old_file = None
    for version_dir in sorted(old_config.iterdir(), key=lambda p: p.name):
        if version_dir.is_dir():
            candidate = version_dir / "config" / PREFS_NAME
            if candidate.is_file() and not candidate.is_symlink():
                old_file = candidate
                break

    if old_file is None:
        return False

    new_config_dir = _config_dir_calltime()
    new_file = new_config_dir / PREFS_NAME

    if new_file.exists():
        return False

    try:
        content = old_file.read_text()
        doc = json.loads(content)

        if doc.get("schema_version") not in READABLE_SCHEMAS:
            return False

        new_config_dir.mkdir(parents=True, exist_ok=True)

        with open(new_file, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, sort_keys=True)
            f.write("\n")

        os.chmod(new_file, 0o600)

        try:
            old_file.unlink()
        except OSError:
            pass

        return True
    except (ValueError, OSError, json.JSONDecodeError):
        return False


# Run migration on module load (result used for any future logging if needed)
migrate_old_config()


@contextmanager
def _locked(config_dir: Path):
    # Ensure the config directory exists before creating the lock file
    config_dir.mkdir(parents=True, exist_ok=True)
    lock_path = config_dir / LOCK_NAME
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _write(config_dir: Path, doc: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".session-menu.", suffix=".tmp", dir=config_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, config_dir / PREFS_NAME)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(config_dir, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _doc(effort, limiter, last, temperature, intercept_agents, memguard, thinking=None,
         hidden_providers=None, lowkey_filters=None, local_registry=None,
         remote_filters=None, auto_takeover=None, model_names=None) -> dict:
    doc = {"schema_version": SCHEMA_VERSION, "effort": effort, "rate_limiter": limiter,
           "last_launched": {k: v for k, v in last.items() if ":" not in k},
           "temperature": temperature,
           "intercept_agents": intercept_agents}
    tiers = {k[:-5]: v for k, v in last.items() if k.endswith(":tier")}
    if tiers:
        doc["last_launched_tier"] = tiers
    modes = {k[:-5]: v for k, v in last.items() if k.endswith(":mode")}
    if modes:
        doc["last_launched_mode"] = modes
    if memguard:
        doc["memguard"] = memguard
    if thinking:
        doc["thinking"] = thinking
    if hidden_providers:
        doc["hidden_providers"] = list(hidden_providers)
    if lowkey_filters:
        doc["lowkey_filters"] = dict(lowkey_filters)
    # 0.55.8 Task 8: the memguard section never carries registry_auto_sync again — the key
    # lives in local_registry (an old on-disk copy is dropped by this very write, R19).
    if local_registry:
        doc["local_registry"] = dict(local_registry)
    if remote_filters:
        doc["remote_filters"] = dict(remote_filters)
    if auto_takeover is not None:
        doc["auto_takeover"] = bool(auto_takeover)
    if model_names is not None:
        doc["model_names"] = model_names
    return doc


def save_remote_filters(config_dir: Path | str, key: str, value: bool) -> str | None:
    """Persist one Remote-screen filter toggle (0.62.0, schema 11 section remote_filters)."""
    if not isinstance(value, bool):
        raise ValueError("remote_filters toggles must be true or false")

    def mutate_remote_filters(filters):
        filters[key] = value
    return _update(config_dir, None, mutate_remote_filters=mutate_remote_filters)


def _update(config_dir: Path | str, mutate, mutate_memguard=None, mutate_thinking=None,
            mutate_hidden=None, mutate_lowkey_filters=None,
            mutate_local_registry=None, mutate_remote_filters=None,
            mutate_auto_takeover=None, mutate_model_names=None) -> str | None:
    """Apply `mutate(effort, limiter, last_launched, temperature)` (or one of the section hooks)
    under the lock. Returns a warning or None.

    Always writes the current schema, so a schema-1..7 file is migrated here (and only here),
    carrying every section it already had."""
    config_dir = Path(config_dir)
    reason = _unsafe_dir(config_dir)
    if reason:
        return f"{reason}; the choice applies to this run only"
    try:
        with _locked(config_dir):
            # Review Focus 5: the 0.54.0 reader REJECTS a schema-10 file entirely (recorded:
            # "unsupported schema_version 10", no data loss — it never writes). Back up the
            # pre-migration file ONCE so a downgrade user can restore their settings by hand.
            prefs = config_dir / PREFS_NAME
            try:
                if prefs.exists():
                    on_disk = json.loads(prefs.read_text())
                    if (on_disk.get("schema_version") == 9
                            and "registry_auto_sync" in on_disk.get("memguard", {})
                            and not Path(str(prefs) + ".v9.bak").exists()):
                        Path(str(prefs) + ".v9.bak").write_text(prefs.read_text())
            except (OSError, ValueError):
                pass
            found = _read(config_dir / PREFS_NAME)
            if found:
                effort, limiter, last, temperature, intercept_agents, memguard, thinking, hidden, lowkey_filters, local_registry, remote_filters, auto_takeover, model_names = found
            else:
                effort, limiter, last, temperature, intercept_agents, memguard, thinking, hidden, lowkey_filters, local_registry, remote_filters, auto_takeover, model_names = \
                    {}, {}, {}, {}, DEFAULT_INTERCEPT_AGENTS, {}, {}, [], {}, {}, {}, True, DEFAULT_MODEL_NAMES
            if mutate_hidden is not None:
                mutate_hidden(hidden)
            elif mutate_lowkey_filters is not None:
                mutate_lowkey_filters(lowkey_filters)
            elif mutate_remote_filters is not None:
                mutate_remote_filters(remote_filters)
            elif mutate_auto_takeover is not None:
                auto_takeover = mutate_auto_takeover(auto_takeover)
            elif mutate_model_names is not None:
                model_names = mutate_model_names(model_names)
            elif mutate_local_registry is not None:
                mutate_local_registry(local_registry)
            elif mutate_thinking is not None:
                mutate_thinking(thinking)
            elif mutate_memguard is not None:
                mutate_memguard(memguard)
            else:
                mutate(effort, limiter, last, temperature)
            doc = _doc(effort, limiter, last, temperature, intercept_agents, memguard, thinking, hidden, lowkey_filters, local_registry, remote_filters, auto_takeover=auto_takeover, model_names=model_names)
            _write(config_dir, doc)
    except ValueError as exc:
        return f"{exc}; not saved (file left untouched), the choice applies to this run only"
    except OSError as exc:
        code = errno.errorcode.get(exc.errno, "error") if exc.errno else "error"
        return f"could not save preferences ({code}); the choice applies to this run only"
    return None


def save_effort(config_dir: Path | str, lane: str, value: str) -> str | None:
    _validate_effort(lane, value)          # a programming/user error, raised not warned

    def mutate(effort, _limiter, _last, _temperature):
        effort[lane] = value
    return _update(config_dir, mutate)


def save_rate_limiter(config_dir: Path | str, values: dict) -> str | None:
    _validate_rate_limiter(values, allow_none=True)

    def mutate(_effort, limiter, _last, _temperature):
        for key, value in values.items():
            if value is None:
                limiter.pop(key, None)
            else:
                limiter[key] = value
    return _update(config_dir, mutate)


def save_memguard(config_dir: Path | str, values: dict) -> str | None:
    """Persist memory-guard settings; a None value drops the key back to its default."""
    _validate_memguard(values, allow_none=True, pair=False)   # ranges; the pair rule needs the merge
    merged = dict(load(config_dir).memguard)
    for key, value in values.items():
        merged[key] = DEFAULT_MEMGUARD[key] if value is None else value
    _validate_memguard(merged)                       # then the pair rule on what will be stored

    def mutate(mg):
        for key, value in values.items():
            if value is None:
                mg.pop(key, None)
            else:
                mg[key] = value
    return _update(config_dir, None, mutate_memguard=mutate)


def save_local_registry(config_dir: Path | str, values: dict) -> str | None:
    """0.55.8 Task 8: persist local_registry settings (auto_sync); a None value drops the
    key back to its default."""
    def mutate(lr):
        for key, value in values.items():
            if value is None:
                lr.pop(key, None)
            else:
                lr[key] = value
    return _update(config_dir, None, mutate_local_registry=mutate)


def memguard_env(state: State) -> dict:
    """The LA_MEMGUARD_* names the launchers and the watchdog read, from the saved settings."""
    mg = state.memguard
    return {"LA_MEMGUARD": "1" if mg["enabled"] else "0",
            "LA_MEMGUARD_TMUX": "1" if mg["tmux"] else "0",
            "LA_MEMGUARD_SOFT_PCT": str(mg["soft_pct"]),
            "LA_MEMGUARD_HARD_PCT": str(mg["hard_pct"]),
            "LA_MEMGUARD_QUIET_S": str(mg["quiet_s"]),
            "LA_MEMGUARD_AUTO_CONTINUE": "1" if mg["auto_continue"] else "0",
            "LA_REGISTRY_AUTO_SYNC": "1" if state.local_registry.get("auto_sync") else "0"}


def save_last_launched(config_dir: Path | str, lane: str, alias: str,
                       tier: str | None = None, mode: str | None = None) -> str | None:
    """Record the alias a lane last STARTED (child spawned), never a mere selection.

    `tier` (remote lane) and `mode` (lowkey: convo|oneshot, 0.56.13) are stored beside it as
    "<lane>:tier" / "<lane>:mode" keys inside the last_launched section; None clears a stale one."""
    _validate_last_launched(lane, alias)
    if tier is not None and tier not in TIERS:
        raise ValueError(f"{lane} last launched tier is not valid")
    if mode is not None and mode not in ("convo", "oneshot"):
        raise ValueError(f"{lane} last launched mode must be convo or oneshot")

    def mutate(_effort, _limiter, last, _temperature):
        last[lane] = alias
        if tier is None:
            last.pop(f"{lane}:tier", None)
        else:
            last[f"{lane}:tier"] = tier
        if mode is None:
            last.pop(f"{lane}:mode", None)
        else:
            last[f"{lane}:mode"] = mode
    return _update(config_dir, mutate)


def save_temperature(config_dir: Path | str, lane: str, value: str) -> str | None:
    _validate_temperature(lane, value)

    def mutate(_effort, _limiter, _last, temperature):
        temperature[lane] = value
    return _update(config_dir, mutate)


def save_thinking_session(config_dir: Path | str, value: bool | None) -> str | None:
    """Persist the session thinking toggle (both lanes). None = back to the launch default;
    the stored key is dropped so the file carries no thinking section at all."""
    if value is not None and not isinstance(value, bool):
        raise ValueError("thinking session must be true, false or None (the default)")

    def mutate_thinking(thinking):
        if value is None:
            thinking.pop("session", None)
        else:
            thinking["session"] = value
    return _update(config_dir, None, mutate_thinking=mutate_thinking)


def save_lowkey_filters(config_dir: Path | str, key: str, value: bool) -> str | None:
    """Persist one lowkey picker toggle (0.54.0, schema 9 section lowkey_filters)."""
    if not isinstance(value, bool):
        raise ValueError("lowkey filter toggles must be true or false")

    def mutate_lowkey_filters(filters):
        filters[key] = value
    return _update(config_dir, None, mutate_lowkey_filters=mutate_lowkey_filters)


def save_hidden_providers(config_dir: Path | str, providers: list) -> str | None:
    """Persist which providers are hidden from the choose-model list (0.50.0 api-keys
    hide toggle). The keys stay on disk; only the listing is hidden. Empty clears the
    section entirely so the file carries no hidden_providers key at all."""
    if not isinstance(providers, list) or not all(isinstance(p, str) for p in providers):
        raise ValueError("hidden_providers must be a list of provider slugs")

    def mutate_hidden(hidden):
        hidden.clear()
        hidden.extend(sorted(set(providers)))
    return _update(config_dir, None, mutate_hidden=mutate_hidden)


def save_intercept_agents(config_dir: Path | str, value: str) -> str | None:
    if value not in INTERCEPT_AGENTS_CHOICES:
        raise ValueError(f"intercept_agents must be one of {', '.join(INTERCEPT_AGENTS_CHOICES)}")

    def mutate(_effort, _limiter, _last, _temperature):
        # intercept_agents is handled specially in _update via the found value
        pass
    # We need to update the intercept_agents value directly
    config_dir = Path(config_dir)
    reason = _unsafe_dir(config_dir)
    if reason:
        return f"{reason}; the choice applies to this run only"
    try:
        with _locked(config_dir):
            found = _read(config_dir / PREFS_NAME)
            if found:
                effort, limiter, last, temperature, _, memguard, thinking, hidden, lowkey_filters, local_registry, remote_filters, auto_takeover, model_names = found
            else:
                effort, limiter, last, temperature, memguard, thinking, hidden, lowkey_filters, local_registry, remote_filters, auto_takeover, model_names = {}, {}, {}, {}, {}, {}, [], {}, {}, {}, True, DEFAULT_MODEL_NAMES
            _write(config_dir, _doc(effort, limiter, last, temperature, value, memguard, thinking, hidden, lowkey_filters, local_registry, remote_filters, auto_takeover=auto_takeover, model_names=model_names))
    except ValueError as exc:
        return f"{exc}; not saved (file left untouched), the choice applies to this run only"
    except OSError as exc:
        code = errno.errorcode.get(exc.errno, "error") if exc.errno else "error"
        return f"could not save preferences ({code}); the choice applies to this run only"
    return None


def save_auto_takeover(config_dir: Path | str, value: bool) -> str | None:
    """Persist the auto-takeover opt-out (0.64.0 R4 D4, schema 12 section auto_takeover)."""
    if not isinstance(value, bool):
        raise ValueError("auto_takeover must be true or false")
    return _update(config_dir, None, mutate_auto_takeover=lambda _cur: value)


def save_model_names(config_dir: Path | str, value: str) -> str | None:
    """Persist the model-names mode (K6b, schema 13 section model_names)."""
    if value not in MODEL_NAMES_CHOICES:
        raise ValueError(f"model_names must be one of {', '.join(MODEL_NAMES_CHOICES)}")
    return _update(config_dir, None, mutate_model_names=lambda _cur: value)


def stored_model_names(config_dir=None) -> str:
    """The stored model_names value; DEFAULT_MODEL_NAMES when the file or key is absent.

    STRICT about an invalid value (raises ValueError naming it): the launcher turns that
    into an abort, because an explicit-but-invalid setting must never silently fall
    through to the default mode. An absent or unreadable file fails OPEN to the default
    (the store's standing contract for every reader).
    """
    path = Path(config_dir if config_dir is not None else _config_dir_calltime()) / PREFS_NAME
    try:
        raw = path.read_bytes()
    except OSError:
        return DEFAULT_MODEL_NAMES
    try:
        doc = json.loads(raw)
    except ValueError:
        return DEFAULT_MODEL_NAMES
    if not isinstance(doc, dict):
        return DEFAULT_MODEL_NAMES
    if doc.get("schema_version", 0) < 13:
        if "model_names" in doc:
            raise ValueError("model_names needs schema_version 13")
        return DEFAULT_MODEL_NAMES
    value = doc.get("model_names", DEFAULT_MODEL_NAMES)
    if value not in MODEL_NAMES_CHOICES:
        raise ValueError(f"model_names must be one of {', '.join(MODEL_NAMES_CHOICES)}, got {value!r}")
    return value


# 0.71.0 Task 5: ONE label + key for the auto-handover opt-out row — read by csl's settings
# row, by takeover_watch.ensure_watcher's SessionStart notice, and by the README docs test.
AUTO_HANDOVER_KEY = "i"
AUTO_HANDOVER_LABEL = "Auto-launch a free successor after a budget wall"


def auto_takeover_enabled(env: "dict | None" = None, config_dir=REPO_CONFIG_DIR) -> bool:
    """FA_AUTO_TAKEOVER ("1"/"0") wins; any other set value raises loudly; else the stored
    value. An EMPTY value is unset (env -i passthrough), like the FA_NOTIFY_SINK rule."""
    raw = (os.environ if env is None else env).get("FA_AUTO_TAKEOVER")
    if raw is not None and raw != "":
        if raw == "1":
            return True
        if raw == "0":
            return False
        raise ValueError(f"FA_AUTO_TAKEOVER must be 0 or 1, got {raw!r}")
    return load(config_dir).auto_takeover


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="session_menu_state.py",
        description="Read or set the session picker's saved preferences "
                    "(config/session-menu.local.json).",
        epilog="Lanes: " + ", ".join(ALLOWED_EFFORT) + ". Reading never writes anything.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get", help="print the saved-or-default effort for a lane")
    g.add_argument("lane", choices=list(ALLOWED_EFFORT))
    s = sub.add_parser("set", help="persist one lane's effort")
    s.add_argument("lane", choices=list(ALLOWED_EFFORT))
    s.add_argument("value")
    gt = sub.add_parser("get-temp", help="print the saved-or-default temperature for a lane")
    gt.add_argument("lane", choices=list(ALLOWED_TEMPERATURE))
    st = sub.add_parser("set-temp", help="persist one lane's temperature")
    st.add_argument("lane", choices=list(ALLOWED_TEMPERATURE))
    st.add_argument("value")
    sub.add_parser("show", help="print the effective state as JSON")
    sub.add_parser("config-dir", help="print the resolved config dir (call-time resolution)")
    sub.add_parser("memguard-env", help="print the memory-guard settings as shell-safe "
                                        "NAME=value lines (the launchers source them)")
    ia = sub.add_parser("set-intercept", help="persist intercept agents toggle")
    ia.add_argument("value", choices=list(INTERCEPT_AGENTS_CHOICES))
    gt2 = sub.add_parser("get-thinking", help="print the session thinking toggle "
                                              "(default | true | false)")
    st2 = sub.add_parser("set-thinking", help="persist the session thinking toggle "
                                              "(true | false | default clears it)")
    st2.add_argument("value", choices=("true", "false", "default"))
    kg = sub.add_parser("kv-get", help="print the saved KV cache precision for a model (default auto)")
    kg.add_argument("alias")
    ks = sub.add_parser("kv-set", help="persist one model's KV cache precision (auto clears it)")
    ks.add_argument("alias")
    ks.add_argument("value", choices=list(KV_CHOICES))
    gmn = sub.add_parser("get-model-names", help="print the stored model-names mode (spoofed default); "
                        "exits 2 when the stored value is invalid")
    smn = sub.add_parser("set-model-names", help="persist the model-names mode (real|spoofed)")
    smn.add_argument("value", choices=list(MODEL_NAMES_CHOICES))
    args = parser.parse_args(argv)

    if args.cmd == "set":
        try:
            warning = save_effort(_config_dir_calltime(), args.lane, args.value)
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        if warning:
            print(f"session_menu_state: warning: {warning}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "set-temp":
        try:
            warning = save_temperature(_config_dir_calltime(), args.lane, args.value)
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        if warning:
            print(f"session_menu_state: warning: {warning}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "set-intercept":
        try:
            warning = save_intercept_agents(_config_dir_calltime(), args.value)
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        if warning:
            print(f"session_menu_state: warning: {warning}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "set-thinking":
        value = {"true": True, "false": False, "default": None}[args.value]
        try:
            warning = save_thinking_session(_config_dir_calltime(), value)
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        if warning:
            print(f"session_menu_state: warning: {warning}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "set-model-names":
        try:
            warning = save_model_names(_config_dir_calltime(), args.value)
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        if warning:
            print(f"session_menu_state: warning: {warning}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "get-model-names":
        # STRICT, unlike the fail-open getters: an invalid stored value must abort the
        # launch (exit 2), not silently default.
        try:
            print(stored_model_names(_config_dir_calltime()))
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "kv-set":
        try:
            current = dict(load(_config_dir_calltime()).memguard["kv_dtype"])
            if args.value == "auto":
                current.pop(args.alias, None)
            else:
                current[args.alias] = args.value
            warning = save_memguard(_config_dir_calltime(), {"kv_dtype": current})
        except ValueError as exc:
            print(f"session_menu_state: {exc}", file=sys.stderr)
            return 2
        if warning:
            print(f"session_menu_state: warning: {warning}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "config-dir":
        print(_config_dir_calltime())
        return 0
    state = load(_config_dir_calltime())
    for warning in state.warnings:
        print(f"session_menu_state: warning: {warning}", file=sys.stderr)
    if args.cmd == "memguard-env":
        for name, value in memguard_env(state).items():
            print(f"{name}={value}")
    elif args.cmd == "get":
        print(state.effort[args.lane])
    elif args.cmd == "get-temp":
        print(state.temperature[args.lane])
    elif args.cmd == "get-thinking":
        print("default" if state.thinking_session is None
              else "true" if state.thinking_session else "false")
    elif args.cmd == "kv-get":
        print(state.memguard["kv_dtype"].get(args.alias, "auto"))
    else:
        print(json.dumps({"effort": state.effort, "rate_limiter": state.rate_limiter,
                          "last_launched": state.last_launched,
                          "last_launched_tier": state.last_launched_tier,
                          "temperature": state.temperature,
                          "intercept_agents": state.intercept_agents,
                          "memguard": state.memguard,
                          "auto_takeover": state.auto_takeover,
                          "model_names": state.model_names,
                          "thinking_session": state.thinking_session}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except ConfigDirConflict as exc:
        print(f"session_menu_state: {exc}", file=sys.stderr)
        sys.exit(2)
