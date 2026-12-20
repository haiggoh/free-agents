#!/usr/bin/env python3
"""A retirement entry must never advise using another RETIRED alias ("Use <alias>")."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_entry_advises_a_retired_alias():
    models = json.loads((ROOT / "config" / "broken-nvidia-models.json").read_text())["models"]
    broken = {m["alias"] for m in models if m.get("status") == "broken" and m.get("alias")}
    assert "nvidia-mistral-large4" in broken  # planted positive: the set is not empty/vacuous
    bad = []
    for m in models:
        for field in ("reason", "evidence"):
            for alias in re.findall(r"\b[Uu]se ([a-z0-9][a-z0-9-]+)", m.get(field, "")):
                if alias in broken:
                    bad.append((m.get("alias"), field, alias))
    assert not bad, bad
