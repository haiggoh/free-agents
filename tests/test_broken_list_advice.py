#!/usr/bin/env python3
"""A retirement entry must never advise using another RETIRED alias ("Use <alias> or <alias>").

Guarded surfaces: config/broken-nvidia-models.json (reason/evidence) and the registry
source config/remote-registry.yaml — the generated artifacts (remote-agents.sh,
remote-registry.json) inherit its notes, so guarding the source propagates.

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


def broken_models():
    return json.loads((ROOT / "config" / "broken-nvidia-models.json").read_text())["models"]


def broken_aliases():
    broken = {m["alias"] for m in broken_models() if m.get("status") == "broken" and m.get("alias")}
    assert "nvidia-mistral-large4" in broken  # the set is not empty/vacuous
    return broken


def test_no_entry_advises_a_retired_alias():
    broken = broken_aliases()
    models = broken_models()
    bad = [(m.get("alias"), field, a)
           for m in models for field in ("reason", "evidence")
           for a in advised(m.get(field, "")) if a in broken]
    assert not bad, bad


def test_registry_yaml_advises_no_retired_alias():
    # the generated artifacts inherit the yaml notes; a stale "Use nvidia-<retired>" in the
    # source re-reaches every picker even when the broken-list copy was fixed (0.91.1 miss)
    yaml_text = (ROOT / "config" / "remote-registry.yaml").read_text()
    bad = sorted(set(advised(yaml_text)) & broken_aliases())
    assert not bad, "registry yaml advises retired aliases: %s" % bad
