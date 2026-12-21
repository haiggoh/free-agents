#!/usr/bin/env python3
"""Task 1.6 tests: the broker's per-request cost ledger (bin/fa_broker_ledger.py)."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parent.parent / "bin" / "fa_broker_ledger.py"
spec = importlib.util.spec_from_file_location("fa_broker_ledger", MODULE_PATH)
assert spec and spec.loader
fa_broker_ledger = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fa_broker_ledger
spec.loader.exec_module(fa_broker_ledger)

ALLOWED = fa_broker_ledger.ALLOWED_KEYS


def _call(path, **overrides):
    kwargs = dict(
        ts=1765800000.0,
        session_id="sess-1",
        model="claude-free-glm-5-3-flash",
        route="claude-free-glm-5-3-flash",
        kind="free",
        served_by="nvidia/glm-5.3-flash",
        in_tokens=10,
        out_tokens=5,
        status=200,
    )
    kwargs.update(overrides)
    fa_broker_ledger.record(path, **kwargs)


def test_one_line_per_call_and_json_round_trip(tmp_path):
    p = tmp_path / "ledger.jsonl"
    _call(p)
    _call(p, model="claude-opus-5-5", kind="paid", served_by="joyia", status=200)
    lines = p.read_text().strip().splitlines()
    assert len(lines) == 2
    rows = [json.loads(line) for line in lines]
    assert rows[0]["kind"] == "free" and rows[1]["kind"] == "paid"
    assert set(rows[0]) == set(ALLOWED)


def test_credential_or_body_substring_in_any_field_is_rejected(tmp_path):
    p = tmp_path / "ledger.jsonl"
    for bad in ("sk-abc123SECRETKEY", "Bearer PLANTED-xyz", '{"messages": [{"role": "user"}]}', "line1\nline2", "How do I configure nginx reverse proxy"):
        for field in ("model", "route", "served_by", "session_id"):
            try:
                _call(p, **{field: bad})
            except ValueError:
                continue
            raise AssertionError(f"{field}={bad[:20]!r} must be rejected")
    assert not p.exists() or p.read_text() == ""


def test_concurrent_appends_lose_no_line(tmp_path):
    p = tmp_path / "ledger.jsonl"
    def _writer(i: int) -> None:
        for j in range(50):
            _call(p, session_id=f"s{i}-{j}")

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    lines = p.read_text().strip().splitlines()
    assert len(lines) == 400
    rows = [json.loads(line) for line in lines]
    assert len({r["session_id"] for r in rows}) == 400

def test_a_row_can_carry_the_retry_outcome_and_only_a_safe_one(tmp_path):
    path = tmp_path / "l.jsonl"
    base = dict(ts=1.0, session_id="s", model="claude-sonnet", route="claude-sonnet", kind="paid", served_by="gw.example",
                in_tokens=None, out_tokens=None, status=200)
    fa_broker_ledger.record(path, retry="rotated", **base)
    fa_broker_ledger.record(path, retry="gave-up:4", **base)
    fa_broker_ledger.record(path, **base)  # existing callers: no retry -> null
    rows = [json.loads(ln) for ln in path.read_text().splitlines()]
    assert [r["retry"] for r in rows] == ["rotated", "gave-up:4", None]
    with pytest.raises(ValueError):
        fa_broker_ledger.record(path, retry="Bearer sk-abc", **base)
