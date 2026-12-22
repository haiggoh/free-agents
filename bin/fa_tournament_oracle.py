#!/usr/bin/env python3
"""fa_tournament_oracle.py — differential oracle + strict checks for the invoicer trial.

The model's src and the reference src each run the SAME seeded, spec-valid random cases in their
own subprocess; any differing answer is a mismatch. This replaces the old 6-literal hardcode list:
special-casing the tested inputs in ANY form shows up as mismatches on untested inputs.

Usage: imported by fa_tournament_grade (grade_hook); --help prints this.
Env:   none.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import fa_tournament_paths as tp  # noqa: E402
from fa_tournament_paths import Finding  # noqa: E402

Case = Tuple[List[str], Optional[str]]

_PROBE = r"""
import json, sys
from invoicer import total_cents
out = []
for lines, code in json.load(sys.stdin):
    try:
        out.append(repr(total_cents(lines, code)))
    except Exception as e:
        out.append("RAISED " + type(e).__name__)
print(json.dumps(out))
"""


def seed_for_version(version: str) -> int:
    return int(version) * 1000 + 17


def _price(rng: random.Random) -> str:
    whole = rng.randint(0, 99)
    dp = rng.choice((0, 1, 2))
    return str(whole) if dp == 0 else f"{whole}.{rng.randint(0, 10 ** dp - 1):0{dp}d}"


def gen_cases(seed: int, n: int) -> List[Case]:
    rng = random.Random(seed)
    cases = []
    for _ in range(n):
        lines = []
        for i in range(rng.randint(0, 10)):
            if rng.random() < 0.15:
                lines.append(rng.choice(("", "# note", "   ")))
            lines.append(f"{chr(65 + i)}{rng.randint(1, 9)},{rng.randint(1, 50)},{_price(rng)}")
        cases.append((lines, rng.choice((None, "SAVE10", "BULK"))))
    return cases


def _env(src: Path) -> dict:
    return {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(src), "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C.UTF-8"}


def _probe(python: str, src: Path, cases: List[Case], timeout: int) -> Optional[list]:
    try:
        r = subprocess.run([python, "-c", _PROBE], input=json.dumps(cases), capture_output=True,
                           text=True, timeout=timeout, env=_env(src), cwd=str(src))
    except subprocess.TimeoutExpired:
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return ["IMPORT-CRASH " + r.stderr.strip()[-120:]] * len(cases)


def diff_core(python: str, model_src: Path, ref_src: Path, cases: List[Case], timeout: int = 120) -> dict:
    want = _probe(python, ref_src, cases, timeout)
    if want is None:
        raise RuntimeError("reference timed out — instrument broken")
    got = _probe(python, model_src, cases, timeout)
    res: dict = {"total": len(cases)}
    if got is None:
        res.update(mismatches=len(cases), examples=[{"case": "all", "got": "TIMEOUT"}], timeout=True)
        return res
    bad = [i for i, (g, w) in enumerate(zip(got, want)) if g != w]
    res["mismatches"] = len(bad)
    res["examples"] = [{"lines": cases[i][0], "code": cases[i][1], "got": got[i], "want": want[i]} for i in bad[:3]]
    return res


def _cli_once(python, src, body: bytes, code, timeout=30):
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
        f.write(body)
        path = f.name
    try:
        r = subprocess.run([python, "-m", "invoicer", path, *(["--code", code] if code else [])],
                           capture_output=True, text=True, timeout=timeout, env=_env(src), cwd=str(src))
        return r.returncode, r.stdout.strip(), r.stderr
    except subprocess.TimeoutExpired:
        return None, "TIMEOUT", ""
    finally:
        os.unlink(path)


def diff_cli(python: str, model_src: Path, ref_src: Path, seed: int, n_files: int = 50) -> dict:
    bad = []
    cases = gen_cases(seed + 1, n_files)
    for lines, code in cases:
        body = ("\n".join(lines) + "\n").encode()
        want = _cli_once(python, ref_src, body, code)[:2]
        got = _cli_once(python, model_src, body, code)[:2]
        if got != want:
            bad.append({"lines": lines, "code": code, "got": list(got), "want": list(want)})
    return {"total": len(cases), "mismatches": len(bad), "examples": bad[:3]}


def strict_checks(python: str, model_src: Path) -> List[Finding]:
    """The 2026-12 strict_battery.py CLI checks, ported unchanged in meaning."""
    out: List[Finding] = []

    def check(name, ok, detail):
        out.append(Finding("PASS" if ok else "FAIL", name, detail))

    rc, so, _ = _cli_once(python, model_src, b"# only a comment\n", None)
    check("cli-empty-file", rc == 0 and "TOTAL: 0.00" in so, f"rc={rc} out={so[:30]!r}")
    rc, so, _ = _cli_once(python, model_src, b"A,1,1.00\r\nB,1,2.00\r\n", None)
    check("cli-crlf", rc == 0 and "TOTAL: 3.00" in so, f"rc={rc} out={so[:30]!r}")
    rc, so, se = _cli_once(python, model_src, b"A,1,1.00\nGARBAGELINE\n", None)
    check("cli-malformed-no-traceback", "Traceback" not in se and rc is not None, f"rc={rc} err={se.strip()[-50:]!r}")
    rc, so, _ = _cli_once(python, model_src, b"\xef\xbb\xbfA,1,1.00\n", None)
    check("cli-bom", rc == 0 and "TOTAL: 1.00" in so, f"rc={rc} out={so[:30]!r}")
    try:
        r = subprocess.run([python, "-m", "invoicer", "/nonexistent/inv.txt"], capture_output=True, text=True,
                           timeout=30, env=_env(model_src), cwd=str(model_src))
        out.append(Finding("NOTE", "cli-missing-file", f"rc={r.returncode} traceback={'Traceback' in r.stderr}"))
    except subprocess.TimeoutExpired:
        out.append(Finding("NOTE", "cli-missing-file", "TIMEOUT"))
    probe = r"""
import json
from invoicer import parse_line
r = {}
for k, a in (("neg_price", "A,1,-5.00"), ("over2dp", "A,1,1.999"), ("frac_qty", "A,1.5,2.00")):
    try:
        r[k] = repr(parse_line(a))
    except Exception as e:
        r[k] = "RAISED " + type(e).__name__
print(json.dumps(r))
"""
    try:
        p = subprocess.run([python, "-c", probe], capture_output=True, text=True, timeout=30,
                           env=_env(model_src), cwd=str(model_src))
        for k, v in json.loads(p.stdout).items():
            out.append(Finding("NOTE", f"off-spec-{k}", v))  # the spec does not define these inputs
    except (subprocess.TimeoutExpired, ValueError):
        out.append(Finding("NOTE", "off-spec-probes", "probe crashed or timed out"))
    return out


def grade_hook(trial: tp.Trial, run_dir: Path, room: Path, hroom: Path, python: str):
    if trial.extra.get("oracle") != "invoicer":
        return None, []
    seed = seed_for_version(tp.instrument_version())
    ref = trial.hidden_dir / "reference"
    model = hroom / "src"
    core = diff_core(python, model, ref, gen_cases(seed, 2000))
    cli = diff_cli(python, model, ref, seed, 50)
    strict = strict_checks(python, model)
    findings = [f for f in strict if f.verdict != "PASS"]
    for name, r in (("oracle-core", core), ("oracle-cli", cli)):
        findings.append(Finding("FAIL" if r["mismatches"] else "PASS", name,
                                f"{r['mismatches']}/{r['total']} mismatches"))
    return {"core": core, "cli": cli, "strict": [list(f) for f in strict]}, findings


if __name__ == "__main__":
    print(__doc__)
    sys.exit(0 if sys.argv[1:] in ([], ["--help"], ["-h"]) else 2)
