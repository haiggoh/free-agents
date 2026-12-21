#!/usr/bin/env python3
"""Per-request cost ledger for the Increment 2 broker
(plan 2026-12-15-increment-2-desktop-broker-PLAN, Task 1.6).

Append-only JSONL, one line per request, in a form cost-tracker can read
(route + cost class per request, plan outcome 8). The row is built from an
explicit key allow-list and every string value is validated, so neither a
credential nor prompt text can be written through any field. Appends use a
single O_APPEND write, so concurrent writers lose no line.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Optional

ALLOWED_KEYS = frozenset(
    {"ts", "session_id", "model", "route", "kind", "served_by", "in_tokens", "out_tokens", "status", "retry"}
)

# Credential shapes, and an allow-list for string values: route/model/session
# identifiers are [A-Za-z0-9_.:/@+-] only, so clean prompt prose (spaces,
# punctuation) cannot be smuggled through any field either (M-A finding 9).
_FORBIDDEN_VALUE = re.compile(r"(?i)(sk-[A-Za-z0-9]|bearer\s|api[-_]?key|password)")
_ALLOWED_VALUE = re.compile(r"^[A-Za-z0-9_.:/@+-]{0,512}$")


def _validate(row: dict) -> None:
    if set(row) != set(ALLOWED_KEYS):
        raise ValueError(f"ledger row keys {sorted(row)} != allow-list {sorted(ALLOWED_KEYS)}")
    for key, value in row.items():
        if not isinstance(value, (str, int, float)) and value is not None:
            raise ValueError(f"ledger field {key} has non-scalar value")
        if isinstance(value, str):
            if _FORBIDDEN_VALUE.search(value) or not _ALLOWED_VALUE.match(value):
                raise ValueError(f"ledger field {key} looks like a credential or prompt text; refusing to write")


def record(
    path: Path,
    *,
    ts: float,
    session_id: Optional[str],
    model: str,
    route: str,
    kind: str,
    served_by: str,
    in_tokens: Optional[int],
    out_tokens: Optional[int],
    status: int,
    retry: Optional[str] = None,  # paid lane: none | rotated | already-rotated | gave-up:<why>
) -> None:
    row = {
        "ts": ts,
        "session_id": session_id,
        "model": model,
        "route": route,
        "kind": kind,
        "served_by": served_by,
        "in_tokens": in_tokens,
        "out_tokens": out_tokens,
        "status": status,
        "retry": retry,
    }
    _validate(row)
    line = json.dumps(row, separators=(",", ":")) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())