"""tests/test_native_surface_spawn.py — K5a: free-agents adopts the vendored spawn + tls kits
(plan 2026-12-12-native-surface-spawning; contract lib/spawn/CONTRACT.md).

RED-first. Every opener is fenced with FA_NOTIFY_SINK/SPAWN_SINK into a tmp file — no real
window/tab/draft is ever opened; pretrust always runs against a tmp CLAUDE_CONFIG_DIR.
The vendored lib/ is never edited; the release gate (door-kit check) is covered here too.

Run: pytest tests/test_native_surface_spawn.py -v
"""
import ast
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import shlex
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
FIX = REPO / "tests" / "fixtures" / "transcripts"
SPAWN_SH = REPO / "lib" / "spawn" / "spawn.sh"
TLS_TRUST = REPO / "lib" / "tls" / "tls_trust.py"
RTC_ROOT = Path(os.environ.get("RTC_ROOT", str(Path.home() / "ClaudeWorkspace" / "run-to-completion")))
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ft = _load("fa_takeover_k5a", REPO / "bin" / "fa-takeover")
import fa_capture  # noqa: E402

HC_LIVE_STUB = ('#!/bin/sh\nif [ "$1" = "get" ]; then\n'
                '  printf \'%s\\n\' \'{"state":"live","labels":{"herdr.space":"spTEST1"}}\'\n'
                '  exit 0\nfi\nexit 0\n')
HC_RUN_FAIL_STUB = ('#!/bin/sh\nif [ "$1" = "get" ]; then\n'
                    '  printf \'%s\\n\' \'{"state":"live","labels":{"herdr.space":"spTEST1"}}\'\n'
                    '  exit 0\nfi\nexit 1\n')


def make_hc(tmp_path, monkeypatch, body=HC_LIVE_STUB):
    stub = tmp_path / "hc"
    stub.write_text(body)
    stub.chmod(0o755)
    monkeypatch.setenv("FA_HC_BIN", str(stub))
    monkeypatch.setenv("SPAWN_HC_BIN", str(stub))
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    return str(stub)


def surface_env(monkeypatch):
    """Deterministic detect env: no desktop entrypoint, no herdr id, no TERM_PROGRAM."""
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    monkeypatch.delenv("SPAWN_HC_BIN", raising=False)
    monkeypatch.delenv("FA_HC_BIN", raising=False)
    monkeypatch.delenv("TERM_PROGRAM", raising=False)


def make_package(root_dir, *, cwd="/tmp", herdr=None):
    root = root_dir / "takeovers"
    route = fa_capture.resolve_takeover_route(None)
    pkg = fa_capture.build_package(
        str(FIX / "budget_wall.jsonl"), cwd=cwd, dest_route=route.alias,
        dest_window_tokens=route.window_tokens,
        base_overhead_tokens=fa_capture.DEFAULT_BASE_OVERHEAD_TOKENS,
        reason="k5a test", scanner=None, mode="continue")
    if herdr:
        pkg.manifest["herdr"] = {"space": herdr}
    fa_capture.write_package(pkg, root)
    return pkg, root


def auto_env(tmp_path, monkeypatch, sink):
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "cfg").mkdir(exist_ok=True)
    empty_lef = tmp_path / "last-effort-empty.json"
    empty_lef.write_text("{}")
    env = {"HOME": str(tmp_path / "home"),
           "FA_TAKEOVER_DIR": str(tmp_path / "takeovers"),
           "FA_NOTIFY_SINK": str(sink),
           "FA_TAKEOVER_DETACHED_VERIFY": "0",
           "FA_TAKEOVER_LAUNCHER": str(tmp_path / "stub-launcher"),
           "FA_SECRET_SCANNER": str(REPO / "tests" / "fixtures" / "stub_redact_secret.py"),
           "LA_LAST_EFFORT_FILE": str(empty_lef),
           "FA_AUTO_TAKEOVER": "1",
           "FA_HOLD_SPAWN": "0",
           "CLAUDE_CONFIG_DIR": str(tmp_path / "cfg")}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    stub = tmp_path / "stub-launcher"
    stub.write_text("#!/usr/bin/env bash\nexit 0\n")
    stub.chmod(0o755)
    ksdir = tmp_path / "stub-ks"
    ksdir.mkdir(exist_ok=True)
    (ksdir / "joyia-keyswitch").write_text("#!/usr/bin/env bash\nexit 4\n")
    (ksdir / "joyia-keyswitch").chmod(0o755)
    monkeypatch.setenv("FA_KEYSWITCH_BIN", str(ksdir / "joyia-keyswitch"))


def records(sink: Path):
    if not sink.exists():
        return []
    return [json.loads(ln) for ln in sink.read_text().splitlines() if ln.strip()]


def kit_lines(sink: Path):
    """The kit's SPAWN_SINK records — exactly the lines carrying a "surface" field."""
    return [r for r in records(sink) if "surface" in r]


def opener_env(tmp_path, sink):
    """Minimal hermetic env for the shell openers (PATH shim + FA_NOTIFY_SINK inherited)."""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith(("LA_", "CSL_")) and not k.startswith("LA_TEST_"))}
    for k in ("CLAUDE_CODE_ENTRYPOINT", "HC_TERMINAL_ID", "SPAWN_HC_BIN", "TERM_PROGRAM"):
        env.pop(k, None)
    env.update({"HOME": str(tmp_path / "home"), "TMPDIR": str(tmp_path / "tmp"),
                "CLAUDE_CONFIG_DIR": str(tmp_path / "cfg"), "FA_NOTIFY_SINK": str(sink)})
    for d in ("home", "tmp", "cfg"):
        (tmp_path / d).mkdir(exist_ok=True)
    return env


# ---- 2a: capture records manifest["surface"] from spawn.sh detect --------------------

def test_capture_records_desktop_surface(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop-3p")
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    pkg, _ = make_package(tmp_path)
    assert pkg.manifest["surface"] == "desktop"


def test_capture_records_herdr_surface(tmp_path, monkeypatch):
    make_hc(tmp_path, monkeypatch)
    pkg, _ = make_package(tmp_path)
    assert pkg.manifest["surface"] == "herdr"


def test_capture_records_terminal_or_none_surface(tmp_path, monkeypatch):
    surface_env(monkeypatch)
    pkg, _ = make_package(tmp_path)
    assert pkg.manifest["surface"] in ("terminal", "none")


# ---- 2b: fa-takeover launch routes through the kit, sink-fenced -----------------------

def test_auto_launch_from_herdr_manifest_spawns_herdr(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path, herdr="spTEST1")
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    make_hc(tmp_path, monkeypatch)  # live herdr id + stub hc for the kit's verify
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] == "herdr"
    # the space routing (route 1 phase 2): a FREE takeover opens in the `free` space even when
    # its source manifest lived in another herdr space; the surface itself stays herdr.
    assert "herdr.space=free" in shlex.split(kit[0]["command"])  # the kit shell-quotes label values
    wins = [r for r in records(sink) if r.get("kind") == "window"]
    assert len(wins) == 1 and wins[0]["argv"][1] == pkg.manifest["dest"]["route"]
    assert (root / pkg.takeover_id / "launch.json").exists()


def test_auto_launch_from_terminal_spawns_terminal(tmp_path, monkeypatch):
    pkg, _ = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] == "terminal"


def test_auto_launch_from_desktop_parent_falls_back_announced(tmp_path, monkeypatch, capsys):
    pkg, _ = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop-3p")
    # hermetic: /usr/bin:/bin has no `hc`, so Herdr is genuinely undetectable here regardless
    # of the machine's ~/.local/bin/hc (which this Mac has)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1 and kit[0]["surface"] == "terminal"
    assert "FELL_BACK desktop terminal" in capsys.readouterr().err


def test_auto_launch_from_desktop_parent_prefers_detectable_herdr(tmp_path, monkeypatch, capsys):
    """Desktop parent + Herdr detectable on the device -> the fallback opens a Herdr tab
    (user 2026-12-16: Terminal only when Herdr is not installed)."""
    pkg, _ = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    make_hc(tmp_path, monkeypatch)  # hc resolvable via FA_HC_BIN; also sets HC_TERMINAL_ID
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop-3p")  # after make_hc
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] == "herdr"
    assert "FELL_BACK desktop herdr" in capsys.readouterr().err


def test_auto_launch_from_desktop_parent_without_herdr_falls_back_terminal(tmp_path, monkeypatch, capsys):
    """No Herdr on the device (no FA_HC_BIN override, no hc on a pinned PATH, none under the
    tmp HOME) -> Terminal stays the default. Not every free-agents user has Herdr installed."""
    pkg, _ = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop-3p")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] == "terminal"
    assert "FELL_BACK desktop terminal" in capsys.readouterr().err


def test_auto_launch_from_desktop_parent_bad_hc_override_falls_back_terminal(tmp_path, monkeypatch, capsys):
    """A set-but-broken FA_HC_BIN must NOT pick herdr (the kit would abort exit 2, opening
    nothing): report it and take the Terminal route instead."""
    pkg, _ = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop-3p")
    bad = tmp_path / "not-executable-hc"
    bad.write_text("#!/bin/sh\nexit 0\n")  # never chmod +x
    monkeypatch.setenv("FA_HC_BIN", str(bad))
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] == "terminal"
    err = capsys.readouterr().err
    assert "FELL_BACK desktop terminal" in err
    assert "not an executable file" in err


def test_auto_launch_from_desktop_parent_hc_via_home_fallback(tmp_path, monkeypatch, capsys):
    """hc found only via the ~/.local/bin fallback (a launchd-style PATH has neither): the
    resolved bin must reach the kit (SPAWN_HC_BIN), or the kit's herdr route falls back to
    Terminal and the tab opens in the wrong app."""
    pkg, _ = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop-3p")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")  # the kit resolves the tab id; NOT the bin
    hc = tmp_path / "home" / ".local" / "bin" / "hc"
    hc.parent.mkdir(parents=True)
    hc.write_text(HC_LIVE_STUB)
    hc.chmod(0o755)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] == "herdr"
    assert "FELL_BACK desktop herdr" in capsys.readouterr().err


# ---- 2c: each rewired opener produces exactly one kit sink line, cwd realpath'd -------

def _driver_stubs(tmp_path):
    """Fake every driver the kit can reach (osascript/open/hc/launchctl) first on PATH;
    any real call lands in the log and the test fails (test-the-spawn-seam rule)."""
    d = tmp_path / "drivers"
    d.mkdir(exist_ok=True)
    log = tmp_path / "driver-calls.log"
    for name in ("osascript", "open", "hc"):
        p = d / name
        # `hc server status` is the kit's READ-ONLY reachability probe (rtc 1.19.0, Herdr-first): it
        # acts on nothing, so it is answered silently; every other hc call still lands in the log
        probe = '[ "${1:-} ${2:-}" = "server status" ] && exit 0\n' if name == "hc" else ""
        p.write_text(f'#!/bin/sh\n{probe}echo "{name} $*" >> "{log}"\nexit 0\n')
        p.chmod(0o755)
    lc = d / "launchctl"
    lc.write_text('#!/bin/sh\necho Aqua\n')  # GUI session present, deterministically
    lc.chmod(0o755)
    return d, log


def test_new_local_window_opens_through_kit(tmp_path):
    sink = tmp_path / "sink.jsonl"
    env = opener_env(tmp_path, sink)
    drivers, dlog = _driver_stubs(tmp_path)
    env["PATH"] = f"{drivers}:{env['PATH']}"
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    r = subprocess.run(["bash", str(REPO / "bin" / "new-local-window.sh"), "somealias", "max"],
                       capture_output=True, text=True, env=env, cwd=str(link), timeout=90)
    assert r.returncode == 0, r.stderr + r.stdout
    kit = kit_lines(sink)
    assert len(kit) == 1, records(sink)
    assert kit[0]["surface"] in ("terminal", "herdr")
    assert kit[0]["cwd"] == str(real)  # realpath'd, not the symlink spelling
    assert any(a.endswith("launch-claude-agent.sh") for a in kit[0]["argv"])
    assert not dlog.exists(), dlog.read_text()


def test_local_watch_open_opens_through_kit(tmp_path):
    sink = tmp_path / "sink.jsonl"
    env = opener_env(tmp_path, sink)
    drivers, dlog = _driver_stubs(tmp_path)
    env["PATH"] = f"{drivers}:{env['PATH']}"
    sb = tmp_path / "sb"
    (sb / "bin").mkdir(parents=True)
    stub = sb / "bin" / "launch-claude-agent.sh"
    stub.write_text("#!/usr/bin/env bash\nsleep 60\n")
    stub.chmod(0o755)
    proc = subprocess.Popen(["bash", str(stub), "k5aalias"], env=env, cwd=str(sb),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # local-watch discovers launchers machine-wide (pgrep), so a concurrent gate on this Mac
    # runs the same stub alias (measured 2026-12-27: 2 records, two gates at load ~20). The
    # decoy reproduces that every run: only OUR launcher's pid may identify our watcher.
    decoy_dir = tmp_path / "decoy" / "bin"
    decoy_dir.mkdir(parents=True)
    decoy_stub = decoy_dir / "launch-claude-agent.sh"
    decoy_stub.write_text("#!/usr/bin/env bash\nsleep 60\n")
    decoy_stub.chmod(0o755)
    decoy = subprocess.Popen(["bash", str(decoy_stub), "k5aalias"], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            if subprocess.run(["pgrep", "-f", "launch-claude-agent.sh"],
                              capture_output=True).returncode == 0:
                break
            time.sleep(0.1)
        r = subprocess.run(["bash", str(REPO / "bin" / "local-watch.sh"), "--open"],
                           capture_output=True, text=True, env=env, cwd=str(sb), timeout=120)
    finally:
        proc.terminate()
        decoy.terminate()
    assert r.returncode == 0, r.stderr + r.stdout
    # real sessions and other gates' stubs may also be listed: keep only OUR launcher's watcher,
    # by pid (unique machine-wide; the watcher command embeds "(pid N, port P)")
    mine = [rec for rec in kit_lines(sink) if any(f"(pid {proc.pid}," in a for a in rec["argv"])]
    assert len(mine) == 1, kit_lines(sink)
    assert mine[0]["surface"] in ("terminal", "herdr")
    assert mine[0]["cwd"] == str(sb)
    assert not dlog.exists(), dlog.read_text()


def test_csl_picker_launch_watcher_opens_through_kit(tmp_path):
    sink = tmp_path / "sink.jsonl"
    env = opener_env(tmp_path, sink)
    drivers, dlog = _driver_stubs(tmp_path)
    env["PATH"] = f"{drivers}:{env['PATH']}"
    sb = tmp_path / "sb"
    sb.mkdir()
    launcher = sb / "stub-launcher"
    launcher.write_text("#!/usr/bin/env bash\nexit 0\n")
    launcher.chmod(0o755)
    env["CSL_WATCH"] = "1"
    env["CSL_LAUNCHER"] = str(launcher)
    r = subprocess.run(["bash", str(REPO / "bin" / "csl"), "--picker-launch", "k5aalias", "max"],
                       capture_output=True, text=True, env=env, cwd=str(sb),
                       stdin=subprocess.DEVNULL, timeout=240)
    assert r.returncode == 0, r.stderr + r.stdout
    mine = [rec for rec in kit_lines(sink) if any(a.endswith("local-watch.sh") for a in rec["argv"])]
    assert len(mine) == 1, kit_lines(sink)
    assert mine[0]["surface"] in ("terminal", "herdr")
    assert mine[0]["cwd"] == str(sb)
    assert "--attach" in mine[0]["argv"]
    assert not dlog.exists(), dlog.read_text()


def test_takeover_passes_realpath_cwd_to_kit(tmp_path, monkeypatch):
    """2c's cwd assertion on the takeover route; mutation (i) removes the realpath here."""
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    pkg, _ = make_package(tmp_path, cwd=str(link))
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    monkeypatch.setattr(ft, "TTY_LINE_MAX", 10**6)  # pytest's long tmp path, not under test here
    assert ft.main(["auto", pkg.takeover_id]) == 0
    kit = kit_lines(sink)
    assert len(kit) == 1 and kit[0]["cwd"] == str(real)
    win = [r for r in records(sink) if r.get("kind") == "window"]
    assert len(win) == 1 and win[0]["cwd"] == str(real)


def test_openers_and_takeover_reference_the_vendored_kit():
    for rel in ("bin/new-local-window.sh", "bin/csl", "bin/local-watch.sh", "bin/fa-takeover"):
        assert "lib/spawn/spawn.sh" in (REPO / rel).read_text(encoding="utf-8"), rel


# ---- 2d: fa_pre_trust.py / fa_tls.py stay byte-compatible thin wrappers ---------------

def test_fa_pre_trust_delegates_to_vendored_module(tmp_path):
    import fa_pre_trust
    vend = sys.modules["free_agents_vendored_spawn"]
    assert vend.__file__ is not None
    assert Path(vend.__file__).resolve() == (REPO / "lib" / "spawn" / "pretrust.py").resolve()
    assert fa_pre_trust.pre_trust is vend.pre_trust
    assert fa_pre_trust.resolve_keys is vend.resolve_keys
    assert fa_pre_trust._load_config is vend._load_config
    cfg = tmp_path / "cfg.json"
    cfg.write_text("{}")
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, str(REPO / "bin" / "fa_pre_trust.py"), str(tmp_path),
                        "--config", str(cfg), "--json"], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert set(json.loads(r.stdout)) == {"target", "keys", "already", "wrote", "verified",
                                         "backup", "reason"}
    before = cfg.read_bytes()
    d = subprocess.run([sys.executable, str(REPO / "bin" / "fa_pre_trust.py"), str(tmp_path),
                        "--config", str(cfg), "--dry-run"], capture_output=True, text=True, env=env)
    assert d.returncode == 0 and cfg.read_bytes() == before
    h = subprocess.run([sys.executable, str(REPO / "bin" / "fa_pre_trust.py"), "--help"],
                       capture_output=True, text=True)
    assert h.returncode == 0 and "usage" in h.stdout.lower()
    b = subprocess.run([sys.executable, str(REPO / "bin" / "fa_pre_trust.py"), "--bogus-flag"],
                       capture_output=True, text=True)
    assert b.returncode == 2 and "usage" in b.stderr.lower()


def test_fa_tls_delegates_to_vendored_module():
    import fa_tls
    vend = sys.modules["free_agents_vendored_tls"]
    assert vend.__file__ is not None
    assert Path(vend.__file__).resolve() == TLS_TRUST.resolve()
    assert fa_tls.client_context is vend.client_context
    p = subprocess.run([sys.executable, str(REPO / "bin" / "fa_tls.py"), "--print"],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert re.fullmatch(r"(truststore|stdlib-clear-strict) strict_cleared=True "
                        r"check_hostname=True verify_mode=CERT_REQUIRED", p.stdout.strip())
    h = subprocess.run([sys.executable, str(REPO / "bin" / "fa_tls.py"), "--help"],
                       capture_output=True, text=True)
    assert h.returncode == 0 and "usage" in h.stdout.lower()


# ---- 2e: the TLS call sites use the vendored tls_trust (inject once, fail-open) --------

_FAKE_TS = r"""
import importlib.util, sys, types
calls = []
fake = types.ModuleType("truststore")
fake.inject_into_ssl = lambda: calls.append(1)
fake.SSLContext = object
sys.modules["truststore"] = fake
sys.modules.pop("free_agents_vendored_tls", None)  # a PYTHONPATH sitecustomize may have cached the real kit
spec = importlib.util.spec_from_file_location("free_agents_vendored_tls", sys.argv[1])
m = importlib.util.module_from_spec(spec)
sys.modules["free_agents_vendored_tls"] = m
spec.loader.exec_module(m)
assert m.inject() is True and m.inject() is True and calls == [1], calls
sys.modules.pop("free_agents_vendored_tls")
sys.modules["truststore"] = None  # absent -> fail-open, never raises
spec2 = importlib.util.spec_from_file_location("free_agents_vendored_tls_2", sys.argv[1])
m2 = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(m2)
assert m2.inject() is False
print("OK")
"""


def test_vendored_tls_trust_injects_once_and_fails_open():
    r = subprocess.run([sys.executable, "-c", _FAKE_TS, str(TLS_TRUST)],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr


def test_sitecustomize_calls_vendored_tls_trust():
    code = r"""
import importlib.util, socket, sys, types
calls = []
fake = types.ModuleType("truststore")
fake.inject_into_ssl = lambda: calls.append(1)
fake.SSLContext = object
sys.modules["truststore"] = fake
sys.modules.pop("free_agents_vendored_tls", None)  # a PYTHONPATH sitecustomize may have cached the real kit
orig_gai = socket.getaddrinfo
spec = importlib.util.spec_from_file_location("k5a_sitecustomize", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
assert calls == [1], calls                       # truststore injected via the vendored kit
assert socket.getaddrinfo is not orig_gai        # the IPv4-first wrapper still applies
print("OK")
"""
    r = subprocess.run([sys.executable, "-c", code, str(REPO / "install" / "hf-ipv4" / "sitecustomize.py")],
                       capture_output=True, text=True,
                       env={**os.environ, "FA_TLS_INJECT": "1", "FA_HF_IPV4": "1"})  # patches are opt-in
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr


def test_litellm_with_trust_calls_vendored_tls_trust():
    code = r"""
import importlib.util, os, sys, types
calls = []
fake = types.ModuleType("truststore")
fake.inject_into_ssl = lambda: calls.append(1)
fake.SSLContext = object
sys.modules["truststore"] = fake
sys.modules.pop("free_agents_vendored_tls", None)  # a PYTHONPATH sitecustomize may have cached the real kit
spec = importlib.util.spec_from_file_location("k5a_lwt", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m._ensure_shim_on_path()   # loads the shim AND the vendored tls_trust — inject exactly once
assert calls == [1], calls
print("OK")
"""
    r = subprocess.run([sys.executable, "-c", code, str(REPO / "bin" / "litellm-with-trust.py")],
                       capture_output=True, text=True,
                       env={**os.environ, "LA_TRUST_SHIM": str(REPO / "install" / "hf-ipv4")})
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr
    p = subprocess.run([sys.executable, str(REPO / "bin" / "litellm-with-trust.py"),
                        "--print-trust-state"], capture_output=True, text=True)
    assert p.returncode == 0 and "truststore=" in p.stdout, p.stderr


def test_session_picker_inject_calls_vendored_tls_trust(monkeypatch):
    import types
    src = (REPO / "bin" / "session_picker.py").read_text(encoding="utf-8")
    assert "free_agents_vendored_tls" in src
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_inject_os_truststore")
    code = ast.get_source_segment(src, fn)
    assert code is not None
    calls = []
    fake = types.ModuleType("truststore")
    setattr(fake, "inject_into_ssl", lambda: calls.append(1))
    setattr(fake, "SSLContext", object)
    monkeypatch.setitem(sys.modules, "truststore", fake)
    sys.modules.pop("free_agents_vendored_tls", None)
    ns = {"__file__": str(REPO / "bin" / "session_picker.py"), "sys": sys, "Path": Path}
    exec(compile(code, "session_picker._inject_os_truststore", "exec"), ns)
    ns["_inject_os_truststore"]()
    ns["_inject_os_truststore"]()
    assert calls == [1], calls
    monkeypatch.setitem(sys.modules, "truststore", None)  # absent -> fail-open
    sys.modules.pop("free_agents_vendored_tls", None)
    ns2 = {"__file__": str(REPO / "bin" / "session_picker.py"), "sys": sys, "Path": Path}
    exec(compile(code, "x", "exec"), ns2)
    ns2["_inject_os_truststore"]()  # must not raise


# ---- 2f: two budget walls for one session -> one launch event + one delta -------------

def test_two_walls_one_launch_one_delta(tmp_path, monkeypatch):
    pkg, root = make_package(tmp_path)
    sink = tmp_path / "sink.jsonl"
    auto_env(tmp_path, monkeypatch, sink)
    surface_env(monkeypatch)
    assert ft.main(["auto", pkg.takeover_id]) == 0
    assert ft.main(["auto", pkg.takeover_id]) == 0  # the later wall: delta, no second launch
    j = root / "lineage" / f'{pkg.manifest["source"]["session_id"]}.jsonl'
    kinds = [json.loads(ln)["kind"] for ln in j.read_text().splitlines() if ln.strip()]
    assert kinds.count("launch") == 1 and "delta" in kinds, kinds
    assert len(kit_lines(sink)) == 1


# ---- step 4: the release gate runs door-kit check for both vendored kits ---------------

def test_door_kit_check_clean_against_rtc_source():
    dk = RTC_ROOT / "bin" / "door-kit"
    if not dk.is_file():
        pytest.skip(f"rtc checkout absent at {RTC_ROOT}")
    for kit in ("spawn", "tls"):
        r = subprocess.run([str(dk), "check", "--kit", kit, "--against", str(RTC_ROOT), "."],
                           cwd=str(REPO), capture_output=True, text=True)
        assert r.returncode == 0, f"{kit}: {r.stdout}{r.stderr}"


def test_door_kit_check_exit1_on_hand_edited_vendored_file(tmp_path):
    dk = RTC_ROOT / "bin" / "door-kit"
    if not dk.is_file():
        pytest.skip(f"rtc checkout absent at {RTC_ROOT}")
    repo = tmp_path / "repo"
    (repo / "lib" / "spawn").mkdir(parents=True)
    for f in (REPO / "lib" / "spawn").iterdir():
        if f.is_file():
            shutil.copy(f, repo / "lib" / "spawn" / f.name)
    target = repo / "lib" / "spawn" / "spawn.sh"
    target.write_text(target.read_text() + "\n# hand edit\n")
    r = subprocess.run([str(dk), "check", "--kit", "spawn", "."], cwd=str(repo),
                       capture_output=True, text=True)
    assert r.returncode == 1 and "spawn.sh" in r.stdout + r.stderr


def test_door_kit_check_exit4_when_rtc_source_unavailable(tmp_path):
    dk = RTC_ROOT / "bin" / "door-kit"
    if not dk.is_file():
        pytest.skip(f"rtc checkout absent at {RTC_ROOT}")
    repo = tmp_path / "repo"
    (repo / "lib" / "tls").mkdir(parents=True)
    for f in (REPO / "lib" / "tls").iterdir():
        if f.is_file():
            shutil.copy(f, repo / "lib" / "tls" / f.name)
    r = subprocess.run([str(dk), "check", "--kit", "tls", "--against", str(tmp_path / "no-rtc"), "."],
                       cwd=str(repo), capture_output=True, text=True)
    assert r.returncode == 4, r.stdout + r.stderr


def test_ship_gate_wires_both_kits():
    pf = (REPO / ".rtc" / "pre-flight.sh").read_text(encoding="utf-8")
    assert re.search(r"for .* in spawn tls", pf), "pre-flight must loop over both kits"
    assert "door-kit" in pf and "--against" in pf and "RTC_ROOT" in pf
    ship = json.loads((REPO / "rtc-ship.json").read_text(encoding="utf-8"))
    assert any("door-kit" in str(v) for k, v in ship.items() if k.startswith("_comment")), \
        "rtc-ship.json must document the door-kit gate"


# ---- 1.19.0 Herdr-first: free-agents takes the kit's order (plan 2026-12-19 task B3) ----

def _hc_stub(tmp_path, *, server_rc=0):
    """A stub `hc` first on PATH: `server status` exits server_rc, `run` prints a tab id."""
    d = tmp_path / "hcbin"
    d.mkdir(exist_ok=True)
    (d / "hc").write_text('#!/bin/sh\n[ "${1:-}" = server ] && exit %d\n[ "${1:-}" = run ] && { echo tb-9; exit 0; }\nexit 1\n' % server_rc)
    (d / "hc").chmod(0o755)
    (d / "launchctl").write_text('#!/bin/sh\necho Aqua\n')
    (d / "launchctl").chmod(0o755)
    return d


def _open_via_auto(tmp_path, monkeypatch, argv, *, hc_dir):
    sink = tmp_path / "auto-sink.jsonl"
    for k in ("CLAUDE_CODE_ENTRYPOINT", "HC_TERMINAL_ID", "SPAWN_HC_BIN", "TERM_PROGRAM"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # no ~/.local/bin/hc of the machine running the test
    monkeypatch.setenv("PATH", f"{hc_dir}:/usr/bin:/bin" if hc_dir else "/usr/bin:/bin")
    monkeypatch.setenv("FA_NOTIFY_SINK", str(sink))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir(exist_ok=True)
    final = ft._open_terminal_window(argv, cwd=str(tmp_path))
    return final, kit_lines(sink)


def test_takeover_from_a_terminal_parent_opens_a_herdr_tab_when_herdr_is_usable(tmp_path, monkeypatch):
    final, kit = _open_via_auto(tmp_path, monkeypatch, ["echo", "hi"], hc_dir=_hc_stub(tmp_path))
    assert final.startswith("SPAWNED herdr"), final
    assert kit[-1]["surface"] == "herdr"


def test_takeover_falls_back_to_terminal_announced_when_herdr_does_not_answer(tmp_path, monkeypatch, capsys):
    final, kit = _open_via_auto(tmp_path, monkeypatch, ["echo", "hi"], hc_dir=_hc_stub(tmp_path, server_rc=1))
    assert final.startswith("SPAWNED terminal"), final
    assert kit[-1]["surface"] == "terminal"


def test_takeover_opens_a_terminal_silently_when_herdr_is_not_installed(tmp_path, monkeypatch):
    final, kit = _open_via_auto(tmp_path, monkeypatch, ["echo", "hi"], hc_dir=None)
    assert final.startswith("SPAWNED terminal"), final


def test_a_long_launch_line_is_not_refused_when_auto_takes_herdr(tmp_path, monkeypatch):
    """The 1000-byte guard is a TERMINAL limit (typed keys). `auto` may now choose Herdr (argv, no
    limit), and on the terminal route the kit (>= 1.18.1) trampolines long commands itself, so the
    guard must not refuse a launch the kit can carry."""
    monkeypatch.setattr(ft, "TTY_LINE_MAX", 1000)
    argv = ["echo", "x" * 1500]
    final, kit = _open_via_auto(tmp_path, monkeypatch, argv, hc_dir=_hc_stub(tmp_path))
    assert final.startswith("SPAWNED herdr"), final
