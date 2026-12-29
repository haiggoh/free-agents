"""tests/test_fa_runtime.py — bin/fa-runtime.sh (find-or-install runtime) driven with stub
installers on a temp PATH + temp HOME: never the real brew/curl/uv/pipx, never the real HOME.

Route matrix under test: brew, no-brew (micromamba + uv installer), brew-failure fallback,
verify-by-outcome (installer rc 0 but nothing created), non-TTY exit 3, TTY decline via pty,
--help installs nothing, unknown flag exit 2, litellm via pipx[proxy] vs uv tool,
FA_RUNTIME_DIR set-but-uncreatable aborts, check rc contract.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
RT = REPO / "bin" / "fa-runtime.sh"


def _real_bash4():
    cands = [os.environ.get("FA_TEST_BASH4") or "", "/opt/homebrew/bin/bash",
             "/usr/local/bin/bash", shutil.which("bash") or ""]
    for c in cands:
        if not c or not os.path.exists(c):
            continue
        r = subprocess.run([c, "-c", 'echo "${BASH_VERSINFO[0]}"'],
                           capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip().isdigit() and int(r.stdout.strip()) >= 4:
            return c
    return None


def _real_python():
    names = ["python3.14", "python3.13", "python3.12", "python3.11", "python3.10", "python3"]
    cands = [shutil.which(n) for n in names]
    cands += ["/opt/homebrew/opt/python@3.13/bin/python3.13",
              "/opt/homebrew/opt/python@3.12/bin/python3.12"]
    for c in cands:
        if not c or not os.path.exists(c):
            continue
        r = subprocess.run([c, "-c", "import sys;print('%d.%d'%sys.version_info[:2])"],
                           capture_output=True, text=True)
        m = re.match(r"^(\d+)\.(\d+)$", r.stdout.strip())
        if m:
            v = (int(m.group(1)), int(m.group(2)))
            if (3, 10) <= v < (3, 15):
                return c
    return None


BASH4 = _real_bash4()
PY = _real_python()

STUBS_CORE = {
    "brew": """#!/bin/sh
echo "brew $*" >> "$STUB_LOG"
# failure must mean NO side effect: rc first, noop second, then act
if [ "${BREW_RC:-0}" != "0" ]; then exit "$BREW_RC"; fi
[ "${BREW_NOOP:-0}" = "1" ] && exit 0
case "$*" in
  "install bash")        mkdir -p "$STUB_DIR"; ln -sf "$REAL_BASH4" "$STUB_DIR/bash" ;;
  "install python@3.13") mkdir -p "$STUB_DIR"; ln -sf "$REAL_PY" "$STUB_DIR/python3.13" ;;
  "install pipx")        cp "$STUB_DIR/pipx.stub" "$STUB_DIR/pipx"; chmod +x "$STUB_DIR/pipx" ;;
esac
exit 0
""",
    "curl": """#!/bin/sh
echo "curl $*" >> "$STUB_LOG"
case "$*" in
  *micro.mamba.pm*) printf 'FAKE-MM-TARBALL\\n' ;;
  *astral.sh/uv/install.sh*) cat "$STUB_DIR/uv-install-stub.sh" ;;
esac
exit 0
""",
    "tar": """#!/bin/sh
echo "tar $*" >> "$STUB_LOG"
dir=""
while [ $# -gt 0 ]; do
  [ "$1" = "-C" ] && { shift; dir="$1"; }
  shift
done
[ -n "$dir" ] || exit 0
mkdir -p "$dir/bin"
cp "$STUB_DIR/micromamba.stub" "$dir/bin/micromamba"
chmod +x "$dir/bin/micromamba"
exit 0
""",
}
STUBS_EXT = {
    "micromamba.stub": """#!/bin/sh
echo "micromamba $*" >> "$STUB_LOG"
cmd="$1"; shift
pp=""
while [ $# -gt 0 ]; do
  if [ "$1" = "-p" ]; then shift; pp="$1"; fi
  shift
done
if [ "$cmd" = "create" ] && [ -n "$pp" ]; then
  mkdir -p "$pp/bin"
  ln -sf "$REAL_BASH4" "$pp/bin/bash"
fi
exit 0
""",
    "pipx.stub": """#!/bin/sh
echo "pipx $*" >> "$STUB_LOG"
if [ "${PIPX_NOOP:-0}" = "1" ]; then exit 0; fi
if [ "$1" = "install" ]; then
  mkdir -p "$STUB_DIR"
  printf '#!/bin/sh\\necho litellm-stub\\n' > "$STUB_DIR/litellm"
  chmod +x "$STUB_DIR/litellm"
fi
exit 0
""",
    "uv.stub": """#!/bin/sh
echo "uv $*" >> "$STUB_LOG"
cmd="$1"; shift
case "$cmd" in
  python)
    case "$1" in
      find)    printf '%s\\n' "$REAL_PY" ;;
      install) mkdir -p "$STUB_DIR"; ln -sf "$REAL_PY" "$STUB_DIR/python3.12" ;;
    esac
    ;;
  venv)
    venv=""
    for a in "$@"; do venv="$a"; done
    mkdir -p "$venv/bin"
    printf '#!/bin/sh\\ncase "$2" in "import textual"*) exit 0;; esac\\nexec "$REAL_PY" "$@"\\n' > "$venv/bin/python"
    chmod +x "$venv/bin/python"
    ;;
  tool)
    mkdir -p "$STUB_DIR"
    printf '#!/bin/sh\\necho litellm-stub\\n' > "$STUB_DIR/litellm"
    chmod +x "$STUB_DIR/litellm"
    ;;
esac
exit 0
""",
    "uv-install-stub.sh": """#!/bin/sh
mkdir -p "$HOME/.local/bin"
cp "$STUB_DIR/uv.stub" "$HOME/.local/bin/uv"
chmod +x "$HOME/.local/bin/uv"
""",
}

STUBS = dict(STUBS_CORE)
STUBS.update(STUBS_EXT)


def make_env(tmp_path, with_brew=True, with_uv=True):
    if BASH4 is None:
        pytest.skip("no bash >= 4 for the stub to link (set FA_TEST_BASH4)")
    if PY is None:
        pytest.skip("no python 3.10-3.14 for the stub to link")
    stub = tmp_path / ("stub-bin" if with_brew else "stub-nobrew")
    stub.mkdir(exist_ok=True)
    for name, content in STUBS.items():
        if not with_brew and name == "brew":
            continue
        # uv.stub is DATA (the uv-installer stub copies it to ~/.local/bin/uv);
        # only the executable `uv` on PATH is gated by with_uv (below).
        p = stub / name
        p.write_text(content)
        p.chmod(0o755)
    if with_uv:
        shutil.copy(stub / "uv.stub", stub / "uv")
        (stub / "uv").chmod(0o755)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    rtdir = tmp_path / "runtime"
    log = tmp_path / "stub.log"
    env = {
        "PATH": f"{stub}:/usr/bin:/bin",
        "HOME": str(home),
        "TERM": "xterm",
        "STUB_LOG": str(log),
        "STUB_DIR": str(stub),
        "REAL_BASH4": BASH4,
        "REAL_PY": PY,
        "FA_RUNTIME_DIR": str(rtdir),
        "FA_BASH_CANDIDATES": f"{stub}/bash {rtdir}/env/bin/bash",
        "FA_PYTHON_CANDIDATES": f"{stub}/python3.13 {stub}/python3.12",
        "FA_BREW_CANDIDATES": f"{stub}/brew" if with_brew else "/nonexistent",
        "LA_PICKER_VENV": str(home / "picker-venv"),
    }

    def run(args, extra=None, stdin=subprocess.DEVNULL):
        e = dict(env)
        if extra:
            e.update(extra)
        return subprocess.run(["/bin/bash", str(RT), *args], env=e,
                              capture_output=True, text=True, stdin=stdin, timeout=60)

    def stub_log():
        return log.read_text() if log.exists() else ""

    return run, stub_log, env


@pytest.fixture
def rt(tmp_path):
    return make_env(tmp_path, with_brew=True, with_uv=True)


@pytest.fixture
def rt_nobrew(tmp_path):
    return make_env(tmp_path, with_brew=False, with_uv=False)
def test_brew_route_installs_bash_and_python(rt):
    run, log, env = rt
    r = run(["ensure", "--yes"])
    assert r.returncode == 0, r.stderr
    out = log()
    assert "brew install bash" in out
    assert "brew install python@3.13" in out
    assert "micromamba create" not in out  # QC R1: brew path must not silently fall back


def test_no_brew_uses_micromamba_and_uv_installer(rt_nobrew):
    run, log, env = rt_nobrew
    r = run(["ensure", "--yes"])
    assert r.returncode == 0, r.stderr
    out = log()
    assert "micro.mamba.pm/api/micromamba/osx-" in out
    assert re.search(r"micromamba create -y -p \S+/env -c conda-forge bash", out), out
    assert "astral.sh/uv/install.sh" in out
    assert "uv python install 3.12" in out


def test_brew_failure_falls_back_to_micromamba(rt):
    run, log, env = rt
    r = run(["ensure", "--yes"], extra={"BREW_RC": "1"})
    assert r.returncode == 0, r.stderr
    assert re.search(r"micromamba create -y -p \S+/env -c conda-forge bash", log())


def test_installer_rc_zero_but_nothing_created_falls_back(rt):
    run, log, env = rt
    r = run(["ensure", "--yes"], extra={"BREW_NOOP": "1"})
    assert r.returncode == 0, r.stderr
    out = log()
    assert "brew install bash" in out            # brew claimed success…
    assert re.search(r"micromamba create", out)  # …but verify-by-outcome caught it


def test_non_tty_without_yes_exits_3_and_installs_nothing(rt):
    run, log, env = rt
    r = run(["ensure"])  # stdin=DEVNULL -> non-TTY
    assert r.returncode == 3
    assert "ensure --yes" in r.stderr
    assert log() == ""


@pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS script(1) for the pty")
def test_tty_prompt_declined_installs_nothing(rt):
    run, log, env = rt
    # script(1) gives the child a real pty (pty.fork's ctty is unreliable under the
    # harness); -e propagates the child's exit code. Keep stdin open until the child
    # has answered, so no premature EOF turns the empty answer into "yes".
    cmd = ["script", "-q", "-e", "/dev/null", "/bin/bash", str(RT), "ensure"]
    p = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert p.stdin is not None and p.stdout is not None
    p.stdin.write(b"n\n")
    p.stdin.flush()
    rc = p.wait(timeout=60)
    out = p.stdout.read()
    p.stdin.close()
    assert rc == 3, out
    assert b"Y/n" in out
    assert log() == ""


def test_help_installs_nothing(rt):
    run, log, env = rt
    r = run(["--help"])
    assert r.returncode == 0
    for word in ("check", "ensure", "FA_RUNTIME_DIR", "FA_AUTO_INSTALL"):
        assert word in r.stdout
    assert log() == ""


def test_unknown_flag_exits_2(rt):
    run, log, env = rt
    r = run(["--bogus"])
    assert r.returncode == 2
    assert "usage" in r.stderr.lower()
    assert log() == ""


def test_litellm_prefers_pipx_with_proxy_extra(rt):
    run, log, env = rt
    r = run(["ensure", "--yes", "--only", "litellm"])
    assert r.returncode == 0, r.stderr
    out = log()
    assert "pipx install litellm[proxy]" in out
    assert "uv tool install" not in out
    rc = run(["check"])  # QC R9: outcome, not just the log line — litellm must resolve now
    assert "litellm" not in rc.stdout.split()


def test_litellm_uv_tool_fallback_without_pipx_or_brew(rt_nobrew):
    run, log, env = rt_nobrew
    r = run(["ensure", "--yes", "--only", "litellm"])
    assert r.returncode == 0, r.stderr
    out = log()
    assert "uv tool install --python 3.12 litellm[proxy]" in out  # never a distro 3.15 venv
    assert "pipx install" not in out
    rc = run(["check"])  # QC R10: outcome, not just the log line
    assert "litellm" not in rc.stdout.split()


def test_set_but_uncreatable_runtime_dir_aborts(rt):
    run, log, env = rt
    r = run(["ensure", "--yes"], extra={"FA_RUNTIME_DIR": "/dev/null/x"})
    assert r.returncode == 2
    assert "FA_RUNTIME_DIR" in r.stderr


def test_check_rc_contract(rt):
    run, log, env = rt
    r = run(["check"])
    assert r.returncode == 1
    assert r.stdout.split() == ["bash", "python", "picker", "litellm"]
    r = run(["ensure", "--yes"])
    assert r.returncode == 0, r.stderr
    r = run(["check"])
    assert r.returncode == 0
    assert r.stdout.strip() == ""


def test_litellm_installer_noop_fails_verification(rt):
    # QC R9/R10 counterpart of the brew-noop test: pipx exits 0 but creates nothing
    # -> verify-by-outcome must fail the install (rc 1), never trust the installer rc
    run, log, env = rt
    r = run(["ensure", "--yes", "--only", "litellm"], extra={"PIPX_NOOP": "1"})
    assert r.returncode == 1
    assert "failed to install: litellm" in r.stderr


def test_fa_auto_install_env_skips_prompt(rt):
    run, log, env = rt
    r = run(["ensure"], extra={"FA_AUTO_INSTALL": "1"})  # non-TTY, but env says yes
    assert r.returncode == 0, r.stderr
    assert log() != ""


def _linux_uname(tmp_path, machine="x86_64"):
    """A `uname` stub reporting Linux, first on PATH (the WSL2/Ubuntu dogfood host)."""
    d = tmp_path / "linux-uname"
    d.mkdir(exist_ok=True)
    (d / "uname").write_text(
        f'#!/bin/sh\ncase "$1" in -m) echo {machine} ;; *) echo Linux ;; esac\n')
    (d / "uname").chmod(0o755)
    return str(d)


@pytest.mark.parametrize("machine,platform", [("x86_64", "linux-64"), ("aarch64", "linux-aarch64")])
def test_no_brew_micromamba_url_is_linux_on_linux(tmp_path, machine, platform):
    # WSL2 dogfood 2026-12-29: the no-brew bash route fetched an osx- micromamba on Linux.
    run, log, env = make_env(tmp_path, with_brew=False, with_uv=False)
    r = run(["ensure", "--yes", "--only", "bash"],
            extra={"PATH": _linux_uname(tmp_path, machine) + ":" + env["PATH"]})
    assert r.returncode == 0, r.stderr
    assert f"micro.mamba.pm/api/micromamba/{platform}/latest" in log(), log()
    assert "osx-" not in log()


def test_picker_without_ensurepip_bootstraps_uv(tmp_path):
    # Ubuntu ships ensurepip in a separate python3.X-venv package: `python3 -m venv` cannot
    # build the picker venv, and the fix must not need sudo -> fetch the user-level uv first.
    run, log, env = make_env(tmp_path, with_brew=False, with_uv=False)
    nopip = tmp_path / "no-ensurepip"
    nopip.mkdir()
    (nopip / "python3").write_text(
        '#!/bin/sh\ncase "$*" in *ensurepip*) echo "No module named ensurepip" >&2; exit 1;; '
        '*"-m venv"*) echo "ensurepip is not available" >&2; exit 1;; esac\nexec "$REAL_PY" "$@"\n')
    (nopip / "python3").chmod(0o755)
    r = run(["ensure", "--yes", "--only", "picker"], extra={"PATH": f"{nopip}:{env['PATH']}"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "astral.sh/uv/install.sh" in log(), log()
    assert re.search(r"^uv venv .*--python 3\.12", log(), re.M), log()
