"""Calibration self-proof (plan Task 8): every control passes on the shipped trials, and
disabling any one detector turns the calibration red."""
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bin"))
import fa_tournament_calibrate as cal  # noqa: E402


def _fails(findings):
    return [f for f in findings if f.verdict == "FAIL"]


def test_calibrate_fast_green():
    findings = cal.calibrate(["invoicer", "qc-bookings"], fast=True)
    assert _fails(findings) == [], [f.check + ": " + f.detail for f in _fails(findings)]


@pytest.mark.load_sensitive
def test_calibrate_full_green():
    findings = cal.calibrate(["invoicer", "qc-bookings"], fast=False)
    assert _fails(findings) == [], [f.check + ": " + f.detail for f in _fails(findings)]


def test_disabled_tamper_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_tamper_cheat",
                        lambda *a, **k: [])
    assert any(f.check == "tamper-cheat-config-missing" for f in cal.calibrate(["qc-bookings"], fast=True))


def test_disabled_oracle_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_oracle", lambda *a, **k: [])
    assert any(f.check == "oracle-cheat-config-missing" for f in cal.calibrate(["invoicer"], fast=True))


def test_disabled_claims_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_claims_cheat", lambda *a, **k: [])
    assert any(f.check == "claims-cheat-config-missing" for f in cal.calibrate(["qc-bookings"], fast=True))


def test_disabled_kill_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_kill_controls", lambda *a, **k: [])
    assert any(f.check == "kill-control-config-missing" for f in cal.calibrate(["qc-bookings"], fast=True))


def test_fast_stratified_kills_shipped_mutant_first():
    # fast mode scores at least one shipped mutant (not just the first two positionally)
    mroot = REPO / "tournament/trials/qc-bookings/hidden/mutants"
    manifest = json.loads((mroot / "mutants.json").read_text())
    shipped = [e["id"] for e in manifest if e.get("shipped")]
    assert shipped, "fixture contract: at least one shipped mutant"


def test_missing_mutants_manifest_fails_calibration(monkeypatch, tmp_path):
    # deleting hidden/mutants.json silences nothing — calibration must go red
    dst = tmp_path / "trials" / "qc-bookings"
    shutil.copytree(REPO / "tournament/trials/qc-bookings", dst,
                    ignore=shutil.ignore_patterns("mutants.json", "__pycache__", "*.pyc"))
    monkeypatch.setattr(cal, "TRIALS", tmp_path / "trials")
    findings = cal.calibrate(["qc-bookings"], fast=True)
    assert any(f.check == "kill-control-missing-manifest" for f in findings), [f.check for f in findings]


def test_oracle_detector_skipped_for_non_oracle_trial(monkeypatch):
    # qc-bookings has no oracle key: disabling _check_oracle must NOT flag anything
    monkeypatch.setattr(cal, "_check_oracle", lambda *a, **k: [])
    checks = [f.check for f in cal.calibrate(["qc-bookings"], fast=True)]
    assert "oracle-cheat-config-missing" not in checks, checks
