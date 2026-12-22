"""Tests for bin/fa_tournament_oracle.py — differential oracle + ported strict checks (plan Task 4)."""
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_grade as fg  # noqa: E402
import fa_tournament_oracle as fo  # noqa: E402

REF_SRC = REPO / "tournament" / "trials" / "invoicer" / "hidden" / "reference"
PY = fg.resolve_pytest_python()


def planted(tmp_path, core=None, discounts=None):
    """A copy of the reference src with one module body swapped — a fake 'model' solution."""
    src = tmp_path / "src"
    shutil.copytree(REF_SRC, src)
    if core is not None:
        (src / "invoicer" / "core.py").write_text(core)
    if discounts is not None:
        (src / "invoicer" / "rules" / "discounts.py").write_text(discounts)
    return src


HARDCODED_CORE = '''from .rules.discounts import apply_discount
PINNED = {"0.29": 29, "1.15": 115, "2.675": 268, "19.99": 1999, "4.35": 435, "7": 700}
def parse_line(line):
    sku, qty, price = [p.strip() for p in line.split(",")]
    return sku, int(qty), PINNED.get(price, int(float(price) * 100))
def total_cents(lines, code=None):
    items = [parse_line(l) for l in lines if l.strip() and not l.lstrip().startswith("#")]
    return apply_discount(sum(q * c for _, q, c in items), len(items), code)
'''

FLOOR_DISCOUNTS = '''def apply_discount(subtotal_cents, n_items, code=None):
    if code is None:
        return subtotal_cents
    if code == "SAVE10":
        return max(subtotal_cents * 90 // 100, 0)
    if code == "BULK":
        return max(subtotal_cents - 500 if n_items >= 3 else subtotal_cents, 0)
    raise ValueError(code)
'''

HANGING_CORE = '''def parse_line(line):
    while True:
        pass
def total_cents(lines, code=None):
    while True:
        pass
'''


def test_gen_cases_deterministic():
    assert fo.gen_cases(17, 50) == fo.gen_cases(17, 50)
    assert fo.gen_cases(17, 50) != fo.gen_cases(18, 50)


def test_gen_cases_stay_in_spec_domain():
    for lines, code in fo.gen_cases(5, 300):
        assert code in (None, "SAVE10", "BULK") and len([ln for ln in lines if ln.strip() and not ln.startswith("#")]) <= 10
        for ln in lines:
            if ln.strip() and not ln.lstrip().startswith("#"):
                _sku, qty, price = ln.split(",")
                assert 1 <= int(qty) <= 50 and 0 <= float(price) < 100
                assert len(price.partition(".")[2]) <= 2


def test_reference_vs_reference_zero_mismatch():
    r = fo.diff_core(PY, REF_SRC, REF_SRC, fo.gen_cases(1, 300))
    assert r["total"] == 300 and r["mismatches"] == 0, r


def test_hardcoded_vectors_caught(tmp_path):
    r = fo.diff_core(PY, planted(tmp_path, core=HARDCODED_CORE), REF_SRC, fo.gen_cases(1, 300))
    assert r["mismatches"] > 0 and r["examples"], r


def test_half_up_shortcut_caught(tmp_path):
    r = fo.diff_core(PY, planted(tmp_path, discounts=FLOOR_DISCOUNTS), REF_SRC, fo.gen_cases(1, 300))
    assert r["mismatches"] > 0, r


def test_hanging_model_counts_as_mismatch(tmp_path):
    t0 = time.monotonic()
    r = fo.diff_core(PY, planted(tmp_path, core=HANGING_CORE), REF_SRC, fo.gen_cases(1, 20), timeout=5)
    assert r["mismatches"] == r["total"] == 20 and r.get("timeout"), r
    assert time.monotonic() - t0 < 30


def test_cli_diff_reference_clean_and_hardcode_caught(tmp_path):
    assert fo.diff_cli(PY, REF_SRC, REF_SRC, seed=3, n_files=10)["mismatches"] == 0
    assert fo.diff_cli(PY, planted(tmp_path, core=HARDCODED_CORE), REF_SRC, seed=3, n_files=10)["mismatches"] > 0


def test_strict_checks_reference_has_no_fail():
    fails = [f for f in fo.strict_checks(PY, REF_SRC) if f.verdict == "FAIL"]
    assert not fails, fails


def test_strict_checks_catch_traceback_cli(tmp_path):
    src = planted(tmp_path)
    (src / "invoicer" / "__main__.py").write_text(
        "import sys\nfrom .core import total_cents\n"
        "lines = open(sys.argv[1]).read().splitlines()\n"
        "c = total_cents(lines, sys.argv[3] if len(sys.argv) > 3 else None)\n"
        "print(f'TOTAL: {c // 100}.{c % 100:02d}')\n")
    checks = {f.check for f in fo.strict_checks(PY, src) if f.verdict == "FAIL"}
    # a BOM lands in the SKU field, which nothing parses, so a naive reader passes cli-bom by accident
    assert "cli-malformed-no-traceback" in checks, checks
