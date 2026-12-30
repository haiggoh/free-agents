#!/usr/bin/env python3
"""Task 2 (extensa plan): the `extensa-qwen4-35b` lane is visible (registry roster, picker label)
and dispatchable only on opt-in, and an unreachable home GPU box fails over fast.

The provider runner is STUBBED (dispatch_entry replaced) like tests/test_dispatch_fallback.py:
no network, no real keys. The extensa entry under test is the REAL one from
config/dispatch-preferences.json, so a drift in its shape is caught here.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import socket
import subprocess
import sys

import pytest
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALIAS, MODEL = "extensa-qwen4-35b", "extensa-qwen4"

# Wall-clock assertions (fail-over "within <5s>") hold on an idle box but flake in a
# loaded shared gate: measured 2026-12-18 in the v0.88.0 ship, the fail-over path took
# 5.04s against its 5s cap under twelve xdist workers at load 26 (3.9s standalone).

_loader = importlib.machinery.SourceFileLoader("free_agent_tool_extensa", str(ROOT / "bin" / "free-agent-tool.py"))
_spec = importlib.util.spec_from_loader("free_agent_tool_extensa", _loader)
assert _spec is not None and _spec.loader is not None
fat = importlib.util.module_from_spec(_spec)
_loader.exec_module(fat)


def _real_entry() -> dict:
    order = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())["order"]
    hits = [e for e in order if e.get("id") == ALIAS]
    assert hits, f"{ALIAS} missing from config/dispatch-preferences.json order"
    return hits[0]


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_registry_roster_lists_the_lane():
    yaml_text = (ROOT / "config" / "remote-registry.yaml").read_text()
    assert re.search(rf"- alias: {ALIAS}\n\s+provider: extensa\n\s+model_id: {MODEL}\n", yaml_text)
    js = [e for e in json.loads((ROOT / "config" / "remote-registry.json").read_text())["entries"]
          if e["alias"] == ALIAS]
    assert len(js) == 1 and (js[0]["provider"], js[0]["model_id"]) == ("extensa", MODEL)


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_roster_row_survives_being_sourced_by_bash():
    """The row is parsed the way the launchers do: source the file, read the array."""
    r = subprocess.run(["bash", "-c", 'source config/remote-agents.sh >/dev/null 2>&1; '
                        'printf "%s\\n" "${LA_REMOTE_AGENTS[@]}"'],
                       cwd=ROOT, capture_output=True, text=True, timeout=30)
    rows = [ln.split("|") for ln in r.stdout.splitlines() if ln.startswith(ALIAS + "|")]
    assert len(rows) == 1, r.stderr
    row = rows[0]
    assert len(row) == 7 and row[:3] == [ALIAS, "extensa", MODEL] and row[4] == "unknown"


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_picker_labels_the_provider():
    sys.path.insert(0, str(ROOT / "bin"))
    try:
        import session_picker_model as spm
    finally:
        sys.path.remove(str(ROOT / "bin"))
    assert spm.PROVIDER_LABELS["extensa"] == "Extensa"


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_key_tooling_lists_the_provider(tmp_path):
    """remote-keys.sh --list walks ALL_PROVIDERS: a provider missing from it is never checked."""
    r = subprocess.run([str(ROOT / "bin" / "remote-keys.sh"), "--list"], capture_output=True, text=True,
                       timeout=30, env={**os.environ, "LA_API_KEYS_DIR": str(tmp_path)})
    assert re.search(r"^extensa\s+EXTENSA_API_KEY\s+missing", r.stdout, re.M), r.stdout + r.stderr


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_list_shows_the_lane_but_never_tries_it_by_default(tmp_path):
    def lane_line(**extra):
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "free-agent-tool.py"), "--list"],
                           capture_output=True, text=True, timeout=60,
                           env={**os.environ, "LA_API_KEYS_DIR": str(tmp_path), **extra})
        assert r.returncode == 0, r.stderr
        return next((ln for ln in r.stdout.splitlines() if "Extensa CUDA box" in ln), "")

    (tmp_path / "extensa").write_text("k")  # a key alone is not enough: untested lanes need the opt-in
    line = lane_line()
    assert line.strip().startswith("○") and "not smoke-tested yet" in line, line
    (tmp_path / "extensa").unlink()
    line = lane_line(FA_DISPATCH_INCLUDE_UNTESTED="1")
    assert line.strip().startswith("○") and "no key" in line, line

# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_dispatch_entry_is_last_and_opt_in():
    order = json.loads((ROOT / "config" / "dispatch-preferences.json").read_text())["order"]
    ids = [x["id"] for x in order]
    # Was `order[-1] == ALIAS`, red since meta-muse-ember was appended (2026-12-24). The guarantee is
    # "never leads a default ladder": only untested lanes may follow it, so it sits in the trailing tail.
    assert ALIAS in ids
    assert all(x["smoke_tested"] is False for x in order[ids.index(ALIAS):]), \
        "self-hosted lane must never lead a default ladder"
    e = _real_entry()
    assert (e["kind"], e["provider"], e["model"]) == ("remote", "extensa", MODEL)
    assert e["smoke_tested"] is False, "unverified until Task 7 produces a hardware receipt"
    assert e["family"] == "alibaba"


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_skipped_without_opt_in_even_with_a_key(tmp_path):
    (tmp_path / "extensa").write_text("k")
    env = {"LA_API_KEYS_DIR": str(tmp_path)}
    assert fat.availability(_real_entry(), env) == "not smoke-tested yet"
    env["FA_DISPATCH_INCLUDE_UNTESTED"] = "1"
    assert fat.availability(_real_entry(), env) == ""
    assert "no key" in fat.availability(_real_entry(), {"LA_API_KEYS_DIR": str(tmp_path / "none"),
                                                        "FA_DISPATCH_INCLUDE_UNTESTED": "1"})


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_unreachable_host_fails_over_within_cap(monkeypatch, tmp_path):
    keys = tmp_path / "keys"
    keys.mkdir()
    for p in ("extensa", "p2"):
        (keys / p).write_text("k")
    prefs = {"order": [_real_entry(),
                       {"id": "B", "kind": "remote", "provider": "p2", "model": "m2", "display": "B",
                        "smoke_tested": True, "family": "fb", "roles": ["operator"]}],
             "paid_fallback": {"wall_clock_cap_s": 3600, "attempt_max_s": 900, "attempt_stall_s": 300,
                               "min_attempt_s": 10, "min_real_attempts": 3, "min_providers": 2}}
    pf = tmp_path / "prefs.json"
    pf.write_text(json.dumps(prefs))
    env = {"FA_DISPATCH_PREFS": str(pf), "LA_API_KEYS_DIR": str(keys), "FA_DISPATCH_INCLUDE_UNTESTED": "1",
           "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    calls = []

    def stub(entry, _prompt, _env, **_kw):
        calls.append(entry["id"])
        if entry["provider"] == "extensa":  # what a refused TCP connect to the tunnel looks like
            raise fat.DispatchFailed("✖ REMOTE extensa failed: Connection refused (127.0.0.1:8087)")
        return "from B"

    monkeypatch.setattr(fat, "dispatch_entry", stub)
    out, err = io.StringIO(), io.StringIO()
    t0 = time.monotonic()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fat.run({"prompt": "x"}, env)
    assert rc == 0, out.getvalue()
    assert calls == [ALIAS, "B"], "extensa tried first (pinned by order here), then falls over"
    assert json.loads(out.getvalue())["model_used"] == "B"
    assert time.monotonic() - t0 < 5, "fail-over must not wait out a timeout"
    assert f"LANE_FAILED {ALIAS}" in err.getvalue()


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_real_refused_connection_is_a_fast_conn_failure(tmp_path, monkeypatch):
    """No stub: the real dispatcher against the real (closed) 127.0.0.1:8087 — the shape a user
    sees when the SSH tunnel is down. Skipped if something really listens there."""
    import socket
    import pytest
    with socket.socket() as s:
        s.settimeout(0.5)
        if s.connect_ex(("127.0.0.1", 8087)) == 0:
            pytest.skip("something listens on 127.0.0.1:8087; refusal cannot be exercised")
    (tmp_path / "extensa").write_text("k")
    # dispatch_entry's subprocess inherits the REAL environment (it ignores the env argument)
    monkeypatch.setenv("LA_API_KEYS_DIR", str(tmp_path))
    t0 = time.monotonic()
    try:
        fat.dispatch_entry(_real_entry(), "hi", {}, timeout_s=20, stall_s=10)
    except fat.DispatchFailed as err:
        msg = str(err)
    else:
        raise AssertionError("a closed port must not produce an answer")
    assert time.monotonic() - t0 < 10
    assert "extensa" in msg and "refused" in msg.lower(), msg
    assert fat._error_class(msg) == "conn"


# load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
@pytest.mark.load_sensitive
def test_hung_tunnel_is_cut_by_the_stall_timer(tmp_path, monkeypatch):
    """The nastier outage: the SSH tunnel is up and ACCEPTS, but the box never answers. A real
    listener on 127.0.0.1:8087 that reads and stays silent; the attempt must end at the stall
    timer, not run to the 900 s attempt budget."""
    import pytest
    srv = socket.socket()
    try:
        srv.bind(("127.0.0.1", 8087))
    except OSError:
        srv.close()
        pytest.skip("127.0.0.1:8087 is in use; cannot stage a silent server")
    srv.listen(4)
    held = []
    stop = threading.Event()

    def accept_and_stay_silent():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(srv.accept()[0])
            except OSError:
                continue

    th = threading.Thread(target=accept_and_stay_silent, daemon=True)
    th.start()
    (tmp_path / "extensa").write_text("k")
    monkeypatch.setenv("LA_API_KEYS_DIR", str(tmp_path))
    t0 = time.monotonic()
    try:
        fat.dispatch_entry(_real_entry(), "hi", {}, timeout_s=60, stall_s=2)
    except fat.DispatchFailed as err:
        msg = str(err)
    else:
        raise AssertionError("a silent server must not produce an answer")
    finally:
        stop.set()
        th.join(2)
        for c in held:
            c.close()
        srv.close()
    assert time.monotonic() - t0 < 30, "must end at the stall timer, not the attempt budget"
    assert fat._error_class(msg) in ("timeout", "stall"), msg
