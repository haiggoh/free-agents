#!/usr/bin/env python3
"""proc_start must not depend on the caller's locale: the broker's identity record is written by launchd
(no locale) and read by `status`/`stop` from the user's shell (any locale)."""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bin"))
import fa_broker  # noqa: E402


def test_proc_start_asks_ps_in_the_c_locale_whatever_the_callers_locale_is(tmp_path, monkeypatch):
    fake = tmp_path / "ps"
    fake.write_text("#!/bin/sh\necho \"LOCALE=$LC_ALL\"\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    for caller_locale in ("de_DE.UTF-8", "ja_JP.UTF-8", "C"):
        monkeypatch.setenv("LC_ALL", caller_locale)
        assert fa_broker.proc_start(os.getpid()) == "LOCALE=C", caller_locale


def test_proc_start_of_a_real_process_is_the_same_in_every_locale(monkeypatch):
    monkeypatch.setenv("LC_ALL", "C")
    c = fa_broker.proc_start(os.getpid())
    assert re.fullmatch(r"[A-Z][a-z]{2}_[A-Z][a-z]{2}_\d{1,2}_\d\d:\d\d:\d\d_\d{4}", c), c
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    assert fa_broker.proc_start(os.getpid()) == c
