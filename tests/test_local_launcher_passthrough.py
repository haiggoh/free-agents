"""Task 2: local launcher forwards claude flags after alias/effort (dry-run verified).

All launcher cases run via --dry-run-skip-preflight: no backend is started, the
resolved command is only printed. The dry-run output carries one
`claude flags : <args, printf %q-quoted>` line (or `(none)`).
"""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = REPO / "bin" / "launch-claude-agent.sh"
LOCAL = REPO / "bin" / "local-session.sh"
CSL = REPO / "bin" / "csl"

# conftest fences LA_USER_STATE_DIR to an EMPTY roster (hermetic determinism). These
# tests exercise the real launcher against the SHIPPED example roster instead — the
# same fallback tests/test_csl_menu.sh takes with `-u LA_USER_STATE_DIR`.
ALIAS = "qwen-3.8-operator"


def hermetic_env(**extra):
    env = {k: v for k, v in os.environ.items() if k != "LA_USER_STATE_DIR"}
    env.update(extra)
    return env


def run_launcher(*args):
    return subprocess.run(
        ["bash", str(LAUNCHER), "--dry-run-skip-preflight", *args],
        capture_output=True, text=True, timeout=300, env=hermetic_env(),
    )


def flags_line(stdout):
    for line in stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("claude flags :"):
            return stripped
    return None


def effort_line(stdout):
    for line in stdout.splitlines():
        if line.strip().startswith("Effort"):
            return line.strip()
    return None


def test_effort_then_flags():
    r = run_launcher(ALIAS, "high", "--resume", "abc")
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    assert line is not None, f"no flags line in:\n{r.stdout[-800:]}"
    assert "--resume abc" in line, line
    eff = effort_line(r.stdout)
    assert eff is not None and "high" in eff, eff


def test_flag_right_after_alias():
    r = run_launcher(ALIAS, "--resume", "abc")
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    assert line is not None and "--resume abc" in line, r.stdout[-800:]
    eff = effort_line(r.stdout)
    # effort stays the alias default — "--resume" must never land in the effort slot
    assert eff is not None and "--resume" not in eff, eff


def test_double_dash():
    r = run_launcher(ALIAS, "--", "--verbose")
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    # exact: a -- that failed to be dropped would leave "claude flags : -- --verbose"
    assert line == "claude flags : --verbose", (line, r.stdout[-500:])


def test_name_with_space():
    r = run_launcher(ALIAS, "--name", "my restart")
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    # printf %q quoting survives the round trip: my\ restart
    assert line is not None and "my\\ restart" in line, line


def test_refused_flag():
    r = run_launcher(ALIAS, "--permission-mode", "plan")
    assert r.returncode == 2, f"rc={r.returncode} stdout={r.stdout[-800:]}"
    assert "--permission-mode" in r.stderr, r.stderr[-500:]


def test_local_session_forwards():
    r = subprocess.run(
        ["bash", str(LOCAL), "--dry-run-skip-preflight", ALIAS, "--resume", "abc"],
        capture_output=True, text=True, timeout=300, env=hermetic_env(),
    )
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    assert line is not None and "--resume abc" in line, r.stdout[-800:]


def _csl_stub(tmp_path):
    # one line per argument: a "$*"-joined stub would hide word-splitting
    stub = tmp_path / "stub-launcher.sh"
    stub.write_text('#!/usr/bin/env bash\nfor a in "$@"; do printf \'STUB-ARG <%s>\\n\' "$a"; done\n')
    stub.chmod(0o755)
    return stub


def test_csl_alias_forwards(tmp_path):
    # Pins the csl hop of the chain: csl must hand its args to the launcher
    # verbatim, ONE PER ARG (a "$*"-joined stub would hide word-splitting).
    stub = _csl_stub(tmp_path)
    r = subprocess.run(
        ["bash", str(CSL), ALIAS, "--resume", "abc"],
        capture_output=True, text=True, timeout=300, env=hermetic_env(CSL_LAUNCHER=str(stub)),
    )
    assert r.returncode == 0, (r.stdout[-800:], r.stderr[-800:])
    assert f"STUB-ARG <{ALIAS}>\nSTUB-ARG <--resume>\nSTUB-ARG <abc>" in r.stdout, r.stdout[-800:]


def test_csl_forwards_spaces_eq_and_effort(tmp_path):
    # Review Focus 1/5 at the csl hop: names with spaces, =-forms and the
    # effort positional all arrive intact (the LAUNCHER parses them, not csl).
    stub = _csl_stub(tmp_path)
    r = subprocess.run(
        ["bash", str(CSL), ALIAS, "high", "--name", "my restart", "--resume=abc"],
        capture_output=True, text=True, timeout=300, env=hermetic_env(CSL_LAUNCHER=str(stub)),
    )
    assert r.returncode == 0, (r.stdout[-800:], r.stderr[-800:])
    for expected in (f"<{ALIAS}>", "<high>", "<--name>", "<my restart>", "<--resume=abc>"):
        assert f"STUB-ARG {expected}" in r.stdout, (expected, r.stdout[-800:])


FORWARDED = [
    ("--fork-session",),
    ("-c",),
    ("--session-id", "uuid-123"),
    ("--add-dir", "/tmp"),
    ("-w", "wtname"),
    ("--agent", "my-agent"),
    ("-d", "filter"),
    ("--verbose",),
    ("-r", "id9"),
    ("--resume=eqid",),
    ("-n", "nm"),
]


@pytest.mark.parametrize("argv", FORWARDED)
def test_forwarded_flags_reach_claude(argv):
    # Each documented forwarded flag must survive the real launcher into the
    # would-run command — refusing one of them must fail here.
    r = run_launcher(ALIAS, *argv)
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    assert line is not None, r.stdout[-500:]
    for a in argv:
        assert a in line, (argv, line)


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
def test_effort_words_are_consumed(effort):
    r = run_launcher(ALIAS, effort, "--resume", "abc")
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    # the effort word is consumed as effort — it must never ride into claude's args
    assert line == "claude flags : --resume abc", (effort, line)


def test_non_effort_word_goes_to_claude():
    # anything after the alias that is not an effort word starts the claude flags
    r = run_launcher(ALIAS, "customword", "--resume", "abc")
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    assert line is not None and "customword" in line and "--resume abc" in line, line


def test_refused_eq_form_launcher():
    r = run_launcher(ALIAS, "--model=x")
    assert r.returncode == 2, f"rc={r.returncode} stderr={r.stderr[-500:]}"
    assert "--model" in r.stderr, r.stderr[-500:]


def test_local_session_refuses():
    # a dry run must never plan a launch the gate would reject
    r = subprocess.run(
        ["bash", str(LOCAL), "--dry-run-skip-preflight", ALIAS, "--model", "x"],
        capture_output=True, text=True, timeout=300, env=hermetic_env(),
    )
    assert r.returncode == 2, f"rc={r.returncode} stdout={r.stdout[-800:]}"
    assert "--model" in r.stderr, r.stderr[-500:]


def test_launcher_gate_sees_flag_after_resume():
    # under the launcher's set -u, the gate must survive a value-taking flag at a
    # later position AND still refuse the --model that follows it unconsumed
    r = run_launcher(ALIAS, "--resume", "--model", "x")
    assert r.returncode == 2, f"rc={r.returncode} stderr={r.stderr[-500:]}"
    assert "--model" in r.stderr, r.stderr[-500:]
