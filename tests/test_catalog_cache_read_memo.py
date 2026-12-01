#!/usr/bin/env python3
"""A provider's catalog cache is parsed once per file change, not once per read (0.67.11).

read_catalog_cache runs on the picker's UI thread (_eager_catalog_kinds, _hydrate_catalogs),
once per provider per call site; each call re-parsed a whole catalog file (thousands of rows).
The parse is memoized on (st_mtime_ns, st_size); every call still returns NEW CatalogModel
objects, because the dataclass is mutable.

Usage: <picker-venv>/bin/python -m pytest tests/test_catalog_cache_read_memo.py -v
Environment: the catalog cache dir is pointed at a temp dir per test.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import session_picker_model as m  # noqa: E402


class CatalogCacheReadMemo(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = os.environ.get(m.CATALOG_CACHE_DIR_ENV)
        os.environ[m.CATALOG_CACHE_DIR_ENV] = self.tmp.name
        self.addCleanup(lambda: os.environ.__setitem__(m.CATALOG_CACHE_DIR_ENV, old) if old is not None
                        else os.environ.pop(m.CATALOG_CACHE_DIR_ENV, None))
        m._CATALOG_READ_MEMO.clear()
        self.addCleanup(m._CATALOG_READ_MEMO.clear)

    def test_many_reads_parse_once(self):
        # Fails if read_catalog_cache re-parses the file per call.
        m.write_catalog_cache("nvidia", [m.CatalogModel(f"nvidia/m-{i}", True) for i in range(500)])
        real = m.json.loads
        with mock.patch.object(m.json, "loads", side_effect=real) as loads:
            for _ in range(50):
                self.assertEqual(len(m.read_catalog_cache("nvidia")), 500)
                m.catalog_cache_fresh("nvidia")
        self.assertEqual(loads.call_count, 1, "the catalog file was parsed more than once")

    def test_rewrite_is_seen(self):
        # Fails if the memo key ignores the file's change (path-only memo = stale catalog).
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/old", True)])
        self.assertEqual([c.model_id for c in m.read_catalog_cache("nvidia")], ["nvidia/old"])
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/new-a", True), m.CatalogModel("nvidia/new-b")])
        self.assertEqual([c.model_id for c in m.read_catalog_cache("nvidia")], ["nvidia/new-a", "nvidia/new-b"])

    def test_each_key_part_invalidates_alone(self):
        # M2 QC: pin BOTH parts of the (mtime_ns, size) key — same size + new mtime, then new
        # size + old mtime; each must be seen.
        p = Path(self.tmp.name) / "nvidia.json"
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/aaaa", True)])
        self.assertEqual([c.model_id for c in m.read_catalog_cache("nvidia")], ["nvidia/aaaa"])
        st = p.stat()
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/bbbb", True)])   # same length
        self.assertEqual(p.stat().st_size, st.st_size)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        self.assertEqual([c.model_id for c in m.read_catalog_cache("nvidia")], ["nvidia/bbbb"])
        st = p.stat()
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/cccc-longer", True)])
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual([c.model_id for c in m.read_catalog_cache("nvidia")], ["nvidia/cccc-longer"])

    def test_corrupt_and_missing_give_none(self):
        self.assertIsNone(m.read_catalog_cache("nvidia"))                  # missing
        (Path(self.tmp.name) / "nvidia.json").write_text("{corrupt")
        self.assertIsNone(m.read_catalog_cache("nvidia"))                  # corrupt
        (Path(self.tmp.name) / "nvidia.json").write_text('{"rows": [[1, {}], ["ok/id", {}]]}')
        self.assertEqual([c.model_id for c in m.read_catalog_cache("nvidia")], ["ok/id"])

    def test_callers_cannot_mutate_the_memo(self):
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/a", True)])
        first = m.read_catalog_cache("nvidia")
        first[0].model_id = "mutated"
        first.append(m.CatalogModel("extra"))
        again = m.read_catalog_cache("nvidia")
        self.assertEqual([c.model_id for c in again], ["nvidia/a"])
        self.assertIsNot(again[0], first[0])


class FormatContextImportOnce(unittest.TestCase):
    """0.67.11: _format_context ran `import estimate_model_footprint` per row. That import always
    fails (the file is estimate-model-footprint.py) and Python never caches a FAILED import, so
    every row re-scanned sys.path on the picker's UI thread. Fails if the import is retried."""

    def test_the_delegate_import_is_attempted_once(self):
        import builtins
        m._FP_FORMAT_CONTEXT.clear()
        self.addCleanup(m._FP_FORMAT_CONTEXT.clear)
        real, attempts = builtins.__import__, []

        def counting(name, *a, **k):
            if name == "estimate_model_footprint":
                attempts.append(name)
            return real(name, *a, **k)
        with mock.patch.object(builtins, "__import__", side_effect=counting):
            labels = {m._format_context(131072) for _ in range(100)}
        self.assertEqual(labels, {"128k"})               # the label itself is unchanged
        self.assertLessEqual(len(attempts), 1, f"import attempted {len(attempts)} times")


if __name__ == "__main__":
    unittest.main()
