"""No test file may deselect its WHOLE module from the ship gate.

The gate runs pytest -m 'not load_sensitive' (rtc-ship.json test_cmd), so a module-level
``pytestmark = pytest.mark.load_sensitive`` silently deselects EVERY test in the file —
including every test ADDED LATER. Hit three times on 2026-12-22 alone (watch-until in
run-to-completion, test_port_queue_wait.py, live_proxy/test_stream_timeout.py in 0.98.0).

Marks belong on the individual tests/classes with flake evidence, each with a one-line
``# why`` comment. This test fails on any module-level occurrence under tests/ (any
``pytestmark =`` at column 0 whose value mentions load_sensitive before a comment).
"""
import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent

_ASSIGN = re.compile(r"^pytestmark\s*=")


def test_no_module_wide_load_sensitive_marks():
    offenders = []
    for path in sorted(TESTS.rglob("*.py")):
        if path.name == Path(__file__).name:
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if _ASSIGN.match(code) and "load_sensitive" in code:
                offenders.append(f"{path.relative_to(TESTS)}:{lineno}: {line.strip()}")
    assert not offenders, (
        "module-wide load_sensitive deselects every test in the file from the ship gate "
        "(rtc-test-gate-deselects-all anti-pattern) — mark the evidenced tests instead:\n"
        + "\n".join(offenders)
    )
