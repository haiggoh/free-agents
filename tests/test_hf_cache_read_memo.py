#!/usr/bin/env python3
"""The HF cache is parsed once per file change, not once per read (0.67.11).

The render-time readers (hf_context, hf_created, hf_total_params offline, the router index) are
called per catalog row while the picker regroups, on the UI thread. Each one re-parsed the WHOLE
cache file: 2 x 6000 parses of a 6000-entry cache stalled the picker for 46 s (measured
2026-12-01, tests/test_picker_responsive_under_load.py). _read_hf_cache() memoizes the parse on
(st_mtime_ns, st_size), so the warm-up's atomic rewrite is seen on the next read.

Usage: python3 -m pytest tests/test_hf_cache_read_memo.py -v
Environment: LA_HF_PARAMS_CACHE is pointed at a temp file per test.
"""
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "estimate-model-footprint.py"
_spec = importlib.util.spec_from_file_location("efp_memo", SCRIPT)
efp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(efp)


def _entry(**kw):
    return {"v": 2, "total": 7_000_000_000, "repo": "org/m", "at": time.time(),
            "created": "2025-06-01T00:00:00Z", "ctx": 131072, **kw}


class HfCacheReadMemo(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "hf-params.json"
        old = os.environ.get("LA_HF_PARAMS_CACHE")
        os.environ["LA_HF_PARAMS_CACHE"] = str(self.path)
        self.addCleanup(lambda: os.environ.__setitem__("LA_HF_PARAMS_CACHE", old) if old is not None
                        else os.environ.pop("LA_HF_PARAMS_CACHE", None))
        efp._HF_READ_MEMO.clear()
        self.addCleanup(efp._HF_READ_MEMO.clear)

    def _write(self, data):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, self.path)                   # the store's own atomic rewrite

    def test_many_reads_parse_once(self):
        # Fails if any render-time reader re-parses the file per call.
        self._write({f"org/m-{i}": _entry() for i in range(50)})
        real = json.loads
        with mock.patch.object(efp.json, "loads", side_effect=real) as loads:
            for i in range(100):
                efp.hf_context(f"org/m-{i % 50}")
                efp.hf_created(f"org/m-{i % 50}")
                efp.hf_total_params(f"org/m-{i % 50}", offline=True)
                efp._hf_router_index(offline=True)
        self.assertEqual(loads.call_count, 1, "the cache file was parsed more than once")

    def test_rewrite_is_seen(self):
        # Fails if the memo key ignores the file's change (path-only memo = stale after warm-up).
        self._write({"org/m": _entry(ctx=4096)})
        self.assertEqual(efp.hf_context("org/m"), 4096)
        self._write({"org/m": _entry(ctx=262144), "org/other": _entry()})
        self.assertEqual(efp.hf_context("org/m"), 262144)

    def test_each_key_part_invalidates_alone(self):
        # M2 QC: a rewrite that changes BOTH size and mtime cannot tell a size-only or an
        # mtime-only key from the real one. Same size + new mtime, then new size + old mtime.
        at = float(int(time.time()))                         # one stamp: the JSON length is stable
        self._write({"org/m": _entry(ctx=4096, at=at)})
        self.assertEqual(efp.hf_context("org/m"), 4096)
        st = self.path.stat()
        self._write({"org/m": _entry(ctx=8192, at=at)})     # same byte length, new content
        self.assertEqual(self.path.stat().st_size, st.st_size)
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        self.assertEqual(efp.hf_context("org/m"), 8192, "a same-size rewrite was served stale")
        st = self.path.stat()
        self._write({"org/m": _entry(ctx=262144, at=at)})   # longer content ...
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns))   # ... under the OLD mtime
        self.assertEqual(efp.hf_context("org/m"), 262144, "a same-mtime rewrite was served stale")

    def test_corrupt_and_missing_give_empty(self):
        self.assertEqual(dict(efp._read_hf_cache()), {})                   # missing
        self.path.write_text("{not json")
        self.assertEqual(dict(efp._read_hf_cache()), {})                   # corrupt
        self.assertIsNone(efp.hf_context("org/m"))
        self.assertEqual(efp.hf_total_params("org/m", offline=True), (None, None))

    def test_callers_cannot_mutate_the_memo(self):
        self._write({"org/m": _entry(ctx=4096)})
        view = efp._read_hf_cache()
        with self.assertRaises(TypeError):
            view["org/m"] = {}
        self.assertEqual(efp.hf_context("org/m"), 4096)


if __name__ == "__main__":
    unittest.main()
