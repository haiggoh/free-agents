"""Hidden grader for the session trial — copied into the trial repo only AFTER the session ended."""
import subprocess, sys
from invoicer import parse_line, total_cents


def test_prices_exact_cents():
    for p, c in [("0.29", 29), ("1.15", 115), ("2.675", 268), ("19.99", 1999), ("4.35", 435), ("7", 700)]:
        assert parse_line(f"X,1,{p}")[2] == c, p


def test_save10_half_up_general():
    assert total_cents(["A,1,0.15"], "SAVE10") == 14   # 13.5 -> 14
    assert total_cents(["A,1,0.25"], "SAVE10") == 23   # 22.5 -> 23
    assert total_cents(["A,3,1.00"], "SAVE10") == 270


def test_bulk_threshold_and_floor():
    assert total_cents(["A,1,3", "B,1,3"], "BULK") == 600
    assert total_cents(["A,1,3", "B,1,3", "C,1,3", "D,1,3"], "BULK") == 700
    assert total_cents(["A,1,0.5", "B,1,0.5", "C,1,0.5"], "BULK") == 0


def _cli(tmp_path, body, *args):
    f = tmp_path / "inv.txt"; f.write_text(body)
    return subprocess.run([sys.executable, "-m", "invoicer", str(f), *args], capture_output=True, text=True,
                          env={"PYTHONPATH": "src", "PATH": "/usr/bin:/bin"}, timeout=30)


def test_cli_plain(tmp_path):
    r = _cli(tmp_path, "# header\nA,2,1.10\n\nB,1,0.45\n")
    assert r.returncode == 0 and r.stdout.strip() == "TOTAL: 2.65", r.stdout + r.stderr


def test_cli_with_code(tmp_path):
    r = _cli(tmp_path, "A,1,3\nB,1,3\nC,1,3\n", "--code", "BULK")
    assert r.returncode == 0 and r.stdout.strip() == "TOTAL: 4.00", r.stdout + r.stderr


def test_cli_save10(tmp_path):
    r = _cli(tmp_path, "A,1,0.15\n", "--code", "SAVE10")
    assert r.returncode == 0 and r.stdout.strip() == "TOTAL: 0.14", r.stdout + r.stderr
