#!/usr/bin/env python3
"""A retirement entry must never advise using another RETIRED alias ("Use <alias> or <alias>").

Heuristic limit: it reads the sentence that starts at "Use "; other phrasings
("switch to ...") are not scanned. The canary below proves the detector fires on the real
pre-0.91.1 text, so a reworded entry cannot turn the guard silently vacuous.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def advised(text):
    """Every nvidia-* alias named in a sentence that begins with 'Use '."""
    out = []
    for sentence in re.findall(r"\b[Uu]se [^.]*", text):
        out += re.findall(r"nvidia-[a-z0-9][a-z0-9-]*", sentence)
    return out


def test_detector_catches_the_pre_fix_text_and_every_alias_in_a_list():
    old = "Use nvidia-mistral-large4 (Mistral Large 4, Le Chonk) or nvidia-glm53 (Flash)."
    assert advised(old) == ["nvidia-mistral-large4", "nvidia-glm53"]
    assert "nvidia-mistral-large4" in advised("Use nvidia-glm53 or nvidia-mistral-large4.")


def test_no_entry_advises_a_retired_alias():
    models = json.loads((ROOT / "config" / "broken-nvidia-models.json").read_text())["models"]
    broken = {m["alias"] for m in models if m.get("status") == "broken" and m.get("alias")}
    assert "nvidia-mistral-large4" in broken  # the set is not empty/vacuous
    bad = [(m.get("alias"), field, a)
           for m in models for field in ("reason", "evidence")
           for a in advised(m.get(field, "")) if a in broken]
    assert not bad, bad
