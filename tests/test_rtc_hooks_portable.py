"""0.72.1 Task 4: a version bump can never leave portable/ stale for the ship gate.

portable/ embeds the manifest version (its own .claude-plugin/plugin.json + PORTABLE-BUILD.json
hashes), and test_portable failed the gate ~12 min in after the bump of 0.70.1, 0.70.2 and
0.72.0. Fix: .rtc/post-bump.sh (run by rtc-ship --bump-versions >= 1.10.0) rebuilds portable/,
and .rtc/pre-flight.sh checks portable/ FIRST, so an older rtc still fails in seconds with the
exact fix command.

Every test works on a throwaway clone — never on this checkout's own portable/.
"""
import shutil
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _clone(tmp_path) -> Path:
    """A clone of HEAD with the working tree's .rtc/ hooks copied over (they may be uncommitted)."""
    d = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(REPO), str(d)], check=True)
    for name in ("post-bump.sh", "pre-flight.sh"):
        src = REPO / ".rtc" / name
        if src.exists():
            shutil.copy2(src, d / ".rtc" / name)
    return d


def _make_portable_stale(d: Path) -> None:
    mf = d / ".claude-plugin" / "plugin.json"
    text = mf.read_text()
    head, sep, rest = text.partition('"version"')
    assert sep, "manifest has no version field"
    q1 = rest.index('"') + 1
    q2 = rest.index('"', q1)
    mf.write_text(head + sep + rest[:q1] + "9.9.9" + rest[q2:])


def _check(d: Path):
    return subprocess.run(["python3", "scripts/build-portable.py", "--check"], cwd=d,
                          capture_output=True, text=True, timeout=120)


def test_post_bump_hook_rebuilds_portable(tmp_path):
    d = _clone(tmp_path)
    _make_portable_stale(d)
    assert _check(d).returncode != 0, "planted positive: a stale portable/ must fail --check"
    r = subprocess.run([str(d / ".rtc" / "post-bump.sh")], cwd=d, capture_output=True, text=True,
                       timeout=120, env={"PATH": "/usr/bin:/bin:/opt/homebrew/bin",
                                         "RTC_VERSION": "9.9.9", "HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert _check(d).returncode == 0, "post-bump.sh did not bring portable/ in line"


def test_post_bump_help_runs_nothing(tmp_path):
    d = _clone(tmp_path)
    _make_portable_stale(d)
    r = subprocess.run([str(d / ".rtc" / "post-bump.sh"), "--help"], cwd=d, capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0 and "Usage" in r.stdout
    assert _check(d).returncode != 0, "--help must not rebuild anything"
    bad = subprocess.run([str(d / ".rtc" / "post-bump.sh"), "--bogus"], cwd=d,
                         capture_output=True, text=True, timeout=30)
    assert bad.returncode == 2 and "unknown" in bad.stderr


def test_preflight_fails_fast_on_stale_portable(tmp_path):
    d = _clone(tmp_path)
    _make_portable_stale(d)
    t0 = time.monotonic()
    try:
        r = subprocess.run(["bash", ".rtc/pre-flight.sh"], cwd=d, capture_output=True, text=True,
                           timeout=60)
    except subprocess.TimeoutExpired:
        raise AssertionError("pre-flight ran the venv gates instead of failing fast on portable/")
    assert r.returncode == 1
    assert "portable/ is stale — run: python3 scripts/build-portable.py" in r.stderr
    assert time.monotonic() - t0 < 60
