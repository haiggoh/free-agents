#!/usr/bin/env python3
"""Plan A Task 8: every row of the three acquisition catalogs parses to the 10-field schema, and
the Muse Glimmer row is pinned to an exact revision (a moving `main` could change the weights
under the smoke verdict recorded for it) and runs on oMLX (muse_glimmer loads nowhere else)."""
import re
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config"
FILES = [CONFIG / f"model-catalog.acquisitions.{k}.psv" for k in ("gguf", "omlx", "rapid")]
FIELDS = ("alias", "label", "repo", "revision", "subdir", "size_GB", "group", "status",
          "include_patterns", "runtime")
GLIMMER = "glimmer-1.5-oq4e"


def rows():
    out = []
    for f in FILES:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip() and not line.startswith("#"):
                out.append((f.name, n, line.split("|")))
    return out


def test_every_row_has_the_schema():
    got = rows()
    assert len(got) >= 18, len(got)  # an empty parse is a failure, never a pass
    for name, n, cols in got:
        assert len(cols) == len(FIELDS), f"{name}:{n} has {len(cols)} fields"
        r = dict(zip(FIELDS, cols))
        assert r["alias"] and r["repo"].count("/") == 1 and r["runtime"], f"{name}:{n}"
        float(r["size_GB"])
    aliases = [c[0] for _, _, c in got]
    assert len(aliases) == len(set(aliases)), "duplicate alias across the catalogs"


def test_glimmer_row_is_pinned_and_omlx():
    hits = [(name, dict(zip(FIELDS, c))) for name, _, c in rows() if c[0] == GLIMMER]
    assert len(hits) == 1, hits
    name, r = hits[0]
    assert name == "model-catalog.acquisitions.omlx.psv"
    assert re.fullmatch(r"[0-9a-f]{40}", r["revision"]), r["revision"]
    assert r["runtime"] == "omlx" and r["status"] in ("evaluation", "deferred")
    assert r["repo"] == "mlx-community/Muse-Glimmer-1.5-30B-oQ4e"
