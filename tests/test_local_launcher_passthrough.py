"""Task 2: local launcher forwards claude flags after alias/effort (dry-run verified).

All launcher cases run via --dry-run-skip-preflight: no backend is started, the
resolved command is only printed. The dry-run output carries one
`claude flags : <args, printf %q-quoted>` line (or `(none)`).
"""
import os
import subprocess
from pathlib import Path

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
        capture_output=True, text=True, timeout=180, env=hermetic_env(),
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
        capture_output=True, text=True, timeout=180, env=hermetic_env(),
    )
    assert r.returncode == 0, r.stderr[-1500:]
    line = flags_line(r.stdout)
    assert line is not None and "--resume abc" in line, r.stdout[-800:]


def test_csl_alias_forwards(tmp_path):
    # Pins the csl hop of the chain: csl must hand `op --resume abc` to the
    # launcher verbatim. The stub stands in for the launcher so no session starts.
    # (This test is green before the launcher change by design: it pins csl's
    # existing forwarding contract, which the launcher change must not break.)
    stub = tmp_path / "stub-launcher.sh"
    stub.write_text("#!/usr/bin/env bash\nprintf 'STUB-ARGS %s\\n' \"$*\"\n")
    stub.chmod(0o755)
    env = hermetic_env(CSL_LAUNCHER=str(stub))
    r = subprocess.run(
        ["bash", str(CSL), ALIAS, "--resume", "abc"],
        capture_output=True, text=True, timeout=180, env=env,
    )
    assert r.returncode == 0, (r.stdout[-800:], r.stderr[-800:])
    assert f"STUB-ARGS {ALIAS} --resume abc" in r.stdout, r.stdout[-800:]
