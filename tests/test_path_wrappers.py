"""tests/test_path_wrappers.py — the PATH-name layer: bin/free-agents|free-agent symlinks to
csl, the repo `shortcuts` file get-haiggoh's shim installer reads, bin/fa-write-wrappers.sh
(writes newest-copy wrappers into ~/.local/bin, never touching foreign or haiggoh-shim files),
the installer delegating to it, and the SessionStart hook that runs it with --missing-only.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
WRITER = REPO / "bin" / "fa-write-wrappers.sh"
HOOK = REPO / "hooks" / "ensure-path-wrappers.sh"


@pytest.fixture
def wenv(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    bindir = tmp_path / "bin-out"
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TERM": "xterm",
        "STUB_LOG": str(tmp_path / "stub.log"),
        "STUB_DIR": str(tmp_path / "stub-bin"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-config"),
    }

    def run(args, extra=None):
        e = dict(env)
        if extra:
            e.update(extra)
        return subprocess.run(["/bin/bash", str(WRITER), *args], env=e,
                              capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60)

    return run, env, bindir


def test_symlinks_resolve_to_csl():
    for name in ("free-agents", "free-agent"):
        p = REPO / "bin" / name
        assert p.is_symlink(), f"bin/{name} must be a symlink"
        assert os.path.realpath(p) == os.path.realpath(REPO / "bin" / "csl")
    r = subprocess.run([str(REPO / "bin" / "free-agents"), "--help"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    assert "csl — Claude Code Free-Agents: Session Launcher" in r.stdout


def test_writer_skips_foreign_and_shim_files(wenv):
    run, env, bindir = wenv
    bindir.mkdir()
    foreign = bindir / "csl"
    foreign.write_text("#!/bin/sh\necho mine\n")
    foreign.chmod(0o755)
    shim = bindir / "free-agent"
    # carries BOTH markers: the haiggoh-shim check is what must save it (a marker-only
    # check would see WRAPPER_MARK and overwrite it) — that is the mutation this pins
    shim.write_text("#!/bin/sh\n# haiggoh-shim\n# managed by free-agents install-free-agents.sh\necho shim\n")
    shim.chmod(0o755)
    foreign_bytes, shim_bytes = foreign.read_bytes(), shim.read_bytes()
    r = run(["--bin-dir", str(bindir)])
    assert r.returncode == 0, r.stderr
    assert foreign.read_bytes() == foreign_bytes  # foreign file untouched
    assert shim.read_bytes() == shim_bytes        # get-haiggoh shim untouched
    assert "left alone" in r.stderr
    assert (bindir / "free-agents").exists()      # ours was written


def test_writer_idempotent(wenv):
    run, env, bindir = wenv
    bindir.mkdir()
    r1 = run(["--bin-dir", str(bindir)])
    assert r1.returncode == 0, r1.stderr
    b1 = {p.name: p.read_bytes() for p in bindir.iterdir()}
    r2 = run(["--bin-dir", str(bindir)])
    assert r2.returncode == 0, r2.stderr
    b2 = {p.name: p.read_bytes() for p in bindir.iterdir()}
    assert b1 == b2


def test_wrapper_runs_newest_cache_version(wenv, tmp_path):
    run, env, bindir = wenv
    bindir.mkdir()
    cache = Path(env["CLAUDE_CONFIG_DIR"]) / "plugins" / "cache" / "haiggoh" / "free-agents"
    for ver, out in (("0.9.9", "V099"), ("0.10.0", "V0100")):
        d = cache / ver / "bin"
        d.mkdir(parents=True)
        (d / "csl").write_text(f"#!/bin/sh\necho {out}\n")
        (d / "csl").chmod(0o755)
    r = run(["--bin-dir", str(bindir)])
    assert r.returncode == 0, r.stderr
    wrapper = bindir / "csl"
    assert wrapper.exists()
    got = subprocess.run([str(wrapper)], env=dict(env), capture_output=True,
                         text=True, timeout=30)
    assert got.stdout.strip() == "V0100"  # newest numeric version wins


def test_hook_fast_and_exit_0(wenv, tmp_path):
    run, env, bindir = wenv
    Path(env["STUB_DIR"]).mkdir(exist_ok=True)
    t0 = time.time()
    r = subprocess.run(["/bin/bash", str(HOOK)],
                       env={**env, "CLAUDE_PLUGIN_ROOT": str(REPO)},
                       capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=10)
    elapsed = time.time() - t0
    assert r.returncode == 0, r.stderr
    assert elapsed < 5, f"SessionStart hook took {elapsed:.1f}s (budget 5s)"
    home_bin = Path(env["HOME"]) / ".local" / "bin"  # the hook writes to ~/.local/bin
    assert (home_bin / "csl").exists()
    assert (home_bin / "free-agents").exists()
    assert (home_bin / "free-agent").exists()


def test_installer_uses_shared_writer():
    src = (REPO / "scripts" / "install-free-agents.sh").read_text()
    assert "fa-write-wrappers.sh" in src
    assert "Runs the NEWEST free-agents copy" not in src  # heredoc template moved out


def test_get_haiggoh_reads_all_three():
    # plan-specified default; GET_HAIGGOH_ROOT overrides; the test skips when absent
    root = Path(os.environ.get("GET_HAIGGOH_ROOT",
                               "~/ClaudeWorkspace/get-haiggoh")).expanduser()
    if not (root / "get_haiggoh_shims.py").exists():
        pytest.skip("get-haiggoh checkout absent")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import get_haiggoh_shims
    names = get_haiggoh_shims.read_shortcuts(str(REPO))
    assert names == ["csl", "free-agents", "free-agent"]


def test_hooks_json_registers_ensure_path_wrappers():
    hooks = json.loads((REPO / "hooks" / "hooks.json").read_text())
    cmds = [h["command"] for group in hooks["hooks"]["SessionStart"] for h in group["hooks"]]
    assert any("ensure-path-wrappers.sh" in c for c in cmds)
    timeouts = [h.get("timeout") for group in hooks["hooks"]["SessionStart"]
                for h in group["hooks"] if "ensure-path-wrappers.sh" in h["command"]]
    assert timeouts == [5]
