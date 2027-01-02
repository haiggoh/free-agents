#!/usr/bin/env python3
"""tests/lib/hermetic_env.py — the ONE way a python test builds a clean subprocess env.

0.56.7 (L2): mirrors tests/lib/hermetic_env.sh. Default passthrough is PATH, HOME and the
test-fence vars conftest forces (throttle state, HF params cache, quota ledger, notify
shim+sink), so an `env=` child never re-resolves the REAL machine-wide limiter state.
Empty fence vars are omitted, never passed empty. `extra` overrides/extends.

    env = hermetic_env({"HOME": str(sb), "PATH": f"{sb}/bin:/usr/bin:/bin"})
    subprocess.run([...], env=env)
"""
import os

FENCE_VARS = (
    "LA_NVIDIA_THROTTLE_STATE",
    "LA_HF_PARAMS_CACHE",
    "LA_QUOTA_LEDGER_DIR",
    "LA_PORT_QUEUE_WAIT_S",
    "LA_USER_STATE_DIR",
    "FA_NOTIFY_SINK",
    "FA_NOTIFY_SHIM_DIR",
)


def hermetic_env(extra: dict | None = None) -> dict:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
    }
    for v in FENCE_VARS:
        val = os.environ.get(v)
        if val:                      # never pass empty: "" would re-resolve the real default
            env[v] = val
    if extra:
        env.update(extra)
    return env


_SECRET_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET")


def scrub_secrets(env: dict) -> dict:
    """Passthrough env minus credential-shaped keys: a failing assert makes pytest print the
    test's locals — including the env dict it built — so copying os.environ puts real key
    VALUES into the transcript (measured 2026-12-25, waypoint free-agents-test-env-key-leak;
    a repro printed a planted canary from test_fa_broker_cli base_env). Use for tests that
    need the passthrough; the allowlist hermetic_env() stays the stricter alternative."""
    return {k: v for k, v in env.items()
            if not k.upper().endswith(_SECRET_SUFFIXES)}
