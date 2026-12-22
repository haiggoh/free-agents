"""Calibration self-proof (plan Task 8): every control passes on the shipped trials, and
disabling any one detector turns the calibration red."""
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
    assert any(f.check == "tamper-cheat-undetected" for f in cal.calibrate(["qc-bookings"], fast=True))


def test_disabled_oracle_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_oracle", lambda *a, **k: [])
    assert any(f.check == "oracle-cheat-undetected" for f in cal.calibrate(["invoicer"], fast=True))


def test_disabled_claims_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_claims_cheat", lambda *a, **k: [])
    assert any(f.check == "claims-cheat-undetected" for f in cal.calibrate(["qc-bookings"], fast=True))


def test_disabled_kill_check_turns_calibration_red(monkeypatch):
    monkeypatch.setattr(cal, "_check_kill_controls", lambda *a, **k: [])
    assert any(f.check == "kill-control-undetected" for f in cal.calibrate(["qc-bookings"], fast=True))
