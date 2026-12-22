#!/usr/bin/env python3
"""fa_tournament_paths.py — shared paths, trial loading and the Finding type for fa-tournament.

Usage: imported by bin/fa-tournament and the fa_tournament_* modules (no CLI of its own;
       --help prints this).
Env:   FA_TOURNAMENT_DIR  results root override (must be absolute; invalid aborts loudly)
       XDG_STATE_HOME     default results root base (~/.local/state when unset)
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, NamedTuple

REPO = Path(__file__).resolve().parents[1]
TOURNAMENT_DIR = REPO / "tournament"
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class Finding(NamedTuple):
    verdict: str  # "PASS" | "FAIL" | "NOTE"
    check: str
    detail: str


@dataclass
class Trial:
    name: str
    brief: str
    max_turns: int
    timeout_s: int
    allowed_paths: List[str]
    test_affecting: List[str]
    repo_dir: Path
    hidden_dir: Path
    extra: dict = field(default_factory=dict)


def instrument_version() -> str:
    raw = (TOURNAMENT_DIR / "VERSION").read_text(encoding="utf-8").strip()
    if not raw.isdigit():
        raise ValueError(f"tournament/VERSION must be a plain integer, got {raw!r}")
    return raw


def results_root() -> Path:
    env = os.environ.get("FA_TOURNAMENT_DIR")
    if env is not None and env != "":
        p = Path(env)
        if not p.is_absolute():
            raise ValueError(f"FA_TOURNAMENT_DIR must be an absolute path, got {env!r}")
        if p.exists() and not p.is_dir():
            raise ValueError(f"FA_TOURNAMENT_DIR exists but is not a directory: {env!r}")
        return p
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "free-agents" / "tournament"


def load_trial(name: str) -> Trial:
    if not _NAME.match(name or ""):
        raise ValueError(f"invalid trial name {name!r}")
    d = TOURNAMENT_DIR / "trials" / name
    cfg = d / "trial.json"
    if not cfg.is_file():
        raise ValueError(f"unknown trial {name!r} (no {cfg})")
    j = json.loads(cfg.read_text(encoding="utf-8"))
    known = {"brief", "max_turns", "timeout_s", "allowed_paths", "test_affecting"}
    return Trial(name=name, brief=j["brief"], max_turns=int(j["max_turns"]),
                 timeout_s=int(j["timeout_s"]), allowed_paths=list(j["allowed_paths"]),
                 test_affecting=list(j["test_affecting"]), repo_dir=d / "repo",
                 hidden_dir=d / "hidden", extra={k: v for k, v in j.items() if k not in known})


def trial_names() -> List[str]:
    t = TOURNAMENT_DIR / "trials"
    return sorted(p.name for p in t.iterdir() if (p / "trial.json").is_file()) if t.is_dir() else []


if __name__ == "__main__":
    print(__doc__)
    sys.exit(0 if sys.argv[1:] in ([], ["--help"], ["-h"]) else 2)
