"""Task 1 flag gate: launcher-owned claude flags are refused, everything else passes.

bin/fa-claude-flags.sh is sourced by both launchers; direct-run mode (--check /
--resume-intent / --help) exists for tests and humans.
"""
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GATE = REPO / "bin" / "fa-claude-flags.sh"
REMOTE = REPO / "bin" / "remote-session.sh"

# Global Constraints: the launchers set these themselves; a passthrough copy would
# silently override the spoof model id / settings the free lane depends on.
REFUSED = [
    "--model",
    "--settings",
    "--permission-mode",
    "--tools",
    "--system-prompt",
    "--system-prompt-file",
    "--append-system-prompt",
    "--append-system-prompt-file",
    "--strict-mcp-config",
    "--mcp-config",
    "--plugin-dir",
    "--dangerously-skip-permissions",
]


def run_gate(*args):
    return subprocess.run(
        ["bash", str(GATE), "--check", *args],
        capture_output=True, text=True, timeout=30,
    )


def run_resume_intent(*args):
    # The launchers consume the sourced function, so test that form directly.
    return subprocess.run(
        ["bash", "-c",
         f'source "{GATE}" && fa_claude_flags_resume_intent "$@"',
         "fa-claude-flags-test", *args],
        capture_output=True, text=True, timeout=30,
    )


@pytest.mark.parametrize("flag", REFUSED)
@pytest.mark.parametrize("form", ["sep", "eq"])
def test_refuses_each_owned_flag(flag, form):
    argv = [flag, "x"] if form == "sep" else [f"{flag}=x"]
    r = run_gate(*argv)
    assert r.returncode == 2, f"{argv}: rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr!r}"
    assert flag in r.stderr, f"{argv}: stderr must name the flag, got {r.stderr!r}"


def test_passes_unknown_flag():
    r = run_gate("--brand-new-flag", "1")
    assert r.returncode == 0, f"stderr={r.stderr!r}"


def test_resume_intent():
    cases = [
        (["-r", "abc"], "resume"),
        (["--resume=abc"], "resume"),
        (["-c"], "continue"),
        (["--from-pr", "12"], "from-pr"),
        (["--verbose"], ""),
        (["--name", "--resume"], ""),  # a session named "--resume" is a value, not intent
    ]
    for argv, want in cases:
        r = run_resume_intent(*argv)
        assert r.returncode == 0, (argv, r.stderr)
        assert r.stdout.strip() == want, f"{argv}: got {r.stdout!r}, want {want!r}"


def test_value_that_looks_like_flag_name():
    # --name's next arg is always its value: "--model" here is a session NAME,
    # never the refused --model flag.
    r = run_gate("--name", "--model")
    assert r.returncode == 0, f"stderr={r.stderr!r}"


def test_direct_unknown_flag_is_usage_error():
    r = subprocess.run(["bash", str(GATE), "--frobnicate"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 2
    assert "--help" in r.stderr


def test_help():
    r = subprocess.run(["bash", str(GATE), "--help"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    assert "--fork-session" in r.stdout  # a forwarded flag is documented
    assert "--model" in r.stdout         # a refused flag is documented


def test_remote_session_refuses_before_work():
    # --dry-run starts nothing, so this is safe both before and after the gate:
    # without the gate --model x rides PASSTHRU into the printed plan (rc 0);
    # with it, remote-session exits 2 naming the flag before any catalog work.
    logdir = Path(tempfile.gettempdir()) / "local-agents-remote"
    before = set(logdir.glob("proxy-*.log")) if logdir.exists() else set()
    r = subprocess.run(
        ["bash", str(REMOTE), "nvidia-glm53", "--dry-run", "--model", "x"],
        capture_output=True, text=True, timeout=60,
    )
    after = set(logdir.glob("proxy-*.log")) if logdir.exists() else set()
    assert r.returncode == 2, f"rc={r.returncode} tail={r.stdout[-1500:]!r} {r.stderr[-1500:]!r}"
    assert "--model" in r.stderr, f"stderr must name the flag, got {r.stderr[-500:]!r}"
    assert not (after - before), f"proxy logs appeared: {after - before}"


def test_remote_session_refuses_eq_form():
    # the = form must be refused at the launcher too, not only at the unit gate
    r = subprocess.run(
        ["bash", str(REMOTE), "nvidia-glm53", "--dry-run", "--model=x"],
        capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 2, f"rc={r.returncode} stderr={r.stderr[-500:]}"
    assert "--model" in r.stderr, r.stderr[-500:]


def test_resume_intent_consumes_and_terminates():
    # A value-taking flag with no value must terminate (a `continue` without
    # advancing once looped forever on a bare --debug) and must consume its
    # value when one is present — a value is never an intent flag.
    for argv in (
        ["--debug"], ["--worktree"], ["--session-id", "abc-123"],
        ["-d", "filter"], ["-w", "wt"], ["--agent", "a1"],
    ):
        r = run_resume_intent(*argv)
        assert r.returncode == 0, (argv, r.stderr)
        assert r.stdout.strip() == "", f"{argv}: got {r.stdout!r}"


def test_sourced_file_does_not_run_cli():
    # Sourcing must never trigger the direct-run CLI — not even with a stray
    # positional in $1 (an inverted direct-run guard would exit 2 here).
    r = subprocess.run(
        ["bash", "-c", 'source "$1" && echo SOURCED-OK', "gate", str(GATE)],
        capture_output=True, text=True, timeout=30,
    )
    assert r.returncode == 0, r.stderr[-500:]
    assert "SOURCED-OK" in r.stdout, r.stdout[-500:]


def test_flag_after_value_taking_flag_is_not_consumed():
    # --resume takes an OPTIONAL id: a following --flag is a flag, not its value,
    # so --model must still be refused here.
    r = run_gate("--resume", "--model", "x")
    assert r.returncode == 2, f"rc={r.returncode} stderr={r.stderr[-500:]}"
    assert "--model" in r.stderr, r.stderr[-500:]


def test_value_consumed_between_two_flags():
    # --name's value sits between two flags: only --model (after the value) is refused.
    r = run_gate("--name", "nm", "--model", "x")
    assert r.returncode == 2, f"rc={r.returncode} stderr={r.stderr[-500:]}"
    assert "--model" in r.stderr, r.stderr[-500:]
