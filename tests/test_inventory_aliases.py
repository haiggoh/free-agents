#!/usr/bin/env python3
"""remote-session.sh --inventory [ALIAS ...] (motion-pipeline 0.8.16 consumer, 2026-12-03):
a caller that shows only a few models (motion-pipeline's 4-model ladder) asks only for those —
rows in the requested order, key checks only for THEIR providers; an unknown alias is exit 2.
Bare --inventory stays the full roster. Runs a sandbox copy of bin/ + config/ with
remote-keys.sh replaced by a recorder, so the key checks are observable and hermetic."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class InventoryAliasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ('bin', 'config'):
            shutil.copytree(REPO / d, self.tmp / d, symlinks=True)
        self.log = self.tmp / 'keys.log'
        stub = self.tmp / 'bin' / 'remote-keys.sh'
        stub.unlink()
        stub.write_text(f'#!/bin/bash\necho "$*" >> "{self.log}"\nexit 1\n')
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        self.env = dict(os.environ, HOME=str(self.tmp / 'home'), LA_API_KEYS_DIR=str(self.tmp / 'keys'))
        (self.tmp / 'home').mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_inv(self, *aliases):
        if self.log.exists():
            self.log.unlink()
        return subprocess.run(['bash', str(self.tmp / 'bin' / 'remote-session.sh'), '--inventory', *aliases],
                              capture_output=True, text=True, env=self.env, timeout=300)

    def rows(self, out):
        return [ln.split('\t') for ln in out.splitlines() if ln.count('\t') >= 7]

    def checked_providers(self):
        return sorted({ln.split()[-1] for ln in self.log.read_text().splitlines()}) if self.log.exists() else []

    def test_aliases_return_only_those_rows_in_order_with_identical_columns(self):
        full = self.run_inv()
        self.assertEqual(full.returncode, 0, full.stderr[-400:])
        by_alias = {r[0]: r for r in self.rows(full.stdout)}
        self.assertGreater(len(by_alias), 5)
        rows = self.rows(full.stdout)
        a, b = rows[5][0], rows[0][0]                      # deliberately NOT roster order
        sub = self.run_inv(a, b)
        self.assertEqual(sub.returncode, 0, sub.stderr[-400:])
        self.assertEqual(self.rows(sub.stdout), [by_alias[a], by_alias[b]])

    def test_only_the_requested_providers_are_key_checked(self):
        full = self.run_inv()
        rows = self.rows(full.stdout)
        all_providers = self.checked_providers()
        a = rows[0]
        other = next(r for r in rows if r[1] != a[1])
        self.assertIn(other[1], all_providers)              # the full run checks every provider
        self.run_inv(a[0])
        self.assertEqual(self.checked_providers(), [a[1]])

    def test_unknown_alias_is_a_usage_error(self):
        r = self.run_inv('no-such-alias-xyz')
        self.assertEqual(r.returncode, 2)
        self.assertIn('unknown alias: no-such-alias-xyz', r.stderr)
        self.assertEqual(r.stdout.strip(), '')


if __name__ == '__main__':
    unittest.main()
