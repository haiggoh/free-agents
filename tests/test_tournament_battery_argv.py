"""csl's "Run battery exam" (TournamentScreen r → prompt:tournament-model) argv. Shipped bug
(2026-12-29 → fixed 2027-01-02): csl ran BIN/"harness/tournament/run_battery.py" — bin/harness/
does not exist, so every press failed with python3's "can't open file". The argv now comes from
ONE model helper (csl and the NiceGUI front-end both call it), and this test feeds its script
the way the child would run it (the spawn-seam rule)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import session_picker_model as m  # noqa: E402


def test_argv_shape_and_out_dir(tmp_path):
    argv = m.tournament_battery_argv("claude-sonnet", "20270102-120000", home=tmp_path)
    assert argv == ["python3", str(ROOT / "harness" / "tournament" / "run_battery.py"),
                    "--model", "claude-sonnet",
                    "--out", str(tmp_path / ".claude" / "logs" / "tournament-20270102-120000")]


def test_the_script_exists_and_its_parser_accepts_the_argv(tmp_path):
    argv = m.tournament_battery_argv("claude-sonnet", "20270102-120000", home=tmp_path)
    assert Path(argv[1]).is_file(), f"battery script missing: {argv[1]}"
    # the child's own parser: --help exits 0 only if the script runs at all (no network)
    r = subprocess.run([sys.executable, argv[1], "--help"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-400:]
    for flag in ("--model", "--out"):
        assert flag in r.stdout


def test_csl_builds_its_argv_through_the_helper():
    # one source: csl's prompt branch must call the helper, never rebuild the path itself
    src = (ROOT / "bin" / "session_picker.py").read_text()
    assert "m.tournament_battery_argv(" in src
    assert "harness/tournament/run_battery.py" not in src
