#!/usr/bin/env python3
"""K6b: --model-names real|spoofed — real model ids as a mode ON TOP of spoofing.

Golden fixtures (tests/fixtures/model_names_golden_*) were captured on main 0.83.1 BEFORE
this change: the --dry-run stdout and the written proxy config. spoofed mode (the default,
and the explicit --model-names spoofed) must stay BYTE-IDENTICAL to them — the spoofing
machinery is never touched, real mode only adds on top.

Harness: reuses tests/test_remote_session.py's sandboxed fixture (never the real ~/.claude
or keys); FREE_AGENTS_CONFIG_DIR points the menu store at a fixture dir.

Run: pytest tests/test_model_name_mode.py -v
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tests'))
sys.path.insert(0, str(REPO / 'bin'))
import test_remote_session as trs  # noqa: E402
import session_menu_state as sms   # noqa: E402


import pytest

# load_sensitive (2026-12-18, waypoint gate-flakes-when-a-peer-runs): spawn-a-child tests
# that intermittently lose sandboxed state under the -n 12 gate's own parallelism (6/6 gate
# reds on 2026-12-17/18, all green serially, box quiet). COVERAGE NOTE: the gate runs
# -m 'not load_sensitive', so these tests do NOT run at ship time - run them serially
# before touching roster/launcher code.
def _band(text):
    # The proxy scan band is harness env (RemoteSessionTests pins 24141-24150 since d073f72a, so
    # stub proxies never squat the real 4141-4190 band), not model-name output: compare it as a
    # placeholder on BOTH sides, like the root and settings-file path below.
    return re.sub(r'(proxy band\s+: )\d+-\d+', r'\1<BAND>', text)


GOLDEN_DRY = _band((REPO / 'tests/fixtures/model_names_golden_dry_run.txt').read_text())
GOLDEN_CFG = (REPO / 'tests/fixtures/model_names_golden_proxy.yaml').read_text()


def _normalize(text, root):
    text = re.sub(r'\S*claude-blind-trust-settings-remote-\d+\.json', '<BLIND-TRUST-SETTINGS-FILE>', text)
    return _band(text.replace(str(root), '<ROOT>'))


class ModelNameModeTests(trs.RemoteSessionTests):
    def setUp(self):
        super().setUp()
        self.store = self.root / 'menu-store'
        self.store.mkdir()
        self.env['FREE_AGENTS_CONFIG_DIR'] = str(self.store)
        # The goldens pin roster row 1's spoofed output, captured on 0.83.1; only that row matches
        # them (another row differs in autocompact, reasoning_effort and fallbacks). Its model was
        # retired later, and since 0.105.55 the launcher refuses retired ids. Retirement is not
        # what these tests measure (test_glm53_retired_0493 covers it), so this sandbox's copy of
        # the end-of-life list forgets that one model. The goldens stay byte-identical.
        eol = self.root / 'config/broken-nvidia-models.json'
        data = json.loads(eol.read_text())
        data['models'] = [m for m in data.get('models', []) if m.get('model_id') != self._row()[2]]
        eol.write_text(json.dumps(data))

    def _row(self):
        return self.roster()[0]          # pinned row 1: the row the goldens were captured from

    def _dry(self, *extra, csl=False):
        args = (('remote',) if csl else ()) + (self._row()[0], *extra, '--dry-run')
        return self.run_cli(*args, csl=csl)

    def _write_config(self, mode_env):
        cfg = self.root / 'proxy-model-names.yaml'
        cfg.unlink(missing_ok=True)
        env = dict(self.env)
        if mode_env:
            env['LA_MODEL_NAMES'] = mode_env
        prov, model = self._row()[1], self._row()[2]
        r = subprocess.run(['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5"',
                            'config', str(self.root / 'bin/library.sh'), str(cfg), prov, model, 'true'],
                           env=env, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return cfg.read_text()

    def _model_name_lines(self, cfg):
        return [line for line in cfg.splitlines() if line.startswith('  - model_name:')]

    # ---- GOLDEN: spoofed mode byte-identical to main ---------------------------

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_golden_spoofed_no_flag_and_explicit_flag(self):
        for extra in ((), ('--model-names', 'spoofed')):
            with self.subTest(extra=extra):
                r = self._dry(*extra)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(_normalize(r.stdout, self.root), GOLDEN_DRY)
        for mode in (None, 'spoofed'):
            with self.subTest(cfg_mode=mode):
                self.assertEqual(self._write_config(mode), GOLDEN_CFG)

    # ---- real mode --------------------------------------------------------------

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_real_mode_dry_run_and_proxy_config(self):
        model = self._row()[2]
        r = self._dry('--model-names', 'real')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'model names    : real ({model})', r.stdout)
        cfg = self._write_config('real')
        lines = self._model_name_lines(cfg)
        self.assertEqual(lines[0], f'  - model_name: "{model}"', 'real id must be FIRST in model_list')
        for spoof in self._get_spoof_ids():
            self.assertIn(f'  - model_name: {spoof}', lines)
        self.assertIn('  - model_name: "claude-*"', lines)
        golden_lines = self._model_name_lines(GOLDEN_CFG)
        self.assertEqual(len(lines), len(golden_lines) + 1, 'real mode adds exactly one entry')
        self.assertEqual(lines[1:], golden_lines, 'every other entry is unchanged')

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_real_mode_launch_argv_config_and_max_output(self):
        self._stub_full_launch()
        self.env['LAUNCH_ENV_DUMP'] = str(self.root / 'launch-env.json')
        self.stub('claude', '''#!/usr/bin/env python3
import json, os, sys
if '--help' in sys.argv: print('Fixture Claude'); sys.exit(0)
if '--version' in sys.argv: print('2.1.286'); sys.exit(0)
with open(os.environ['CLAUDE_ARGV'], 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
with open(os.environ['LAUNCH_ENV_DUMP'], 'w') as f:
    json.dump({'model': sys.argv[sys.argv.index('--model') + 1],
               'max_out': os.environ.get('CLAUDE_CODE_MAX_OUTPUT_TOKENS')}, f)
''')
        model = self._row()[2]
        r = self.run_launch(self._row()[0], '--model-names', 'real', '--prompt', 'x', cwd=self._target())
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        argv = json.loads((self.root / 'claude-argv').read_text().strip().splitlines()[-1])
        self.assertEqual(argv[argv.index('--model') + 1], model, 'claude --model must be the REAL id')
        dump = json.loads((self.root / 'launch-env.json').read_text())
        self.assertEqual(dump['max_out'], '128000', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS still exported (unknown ids otherwise get 32k)')
        cfgs = sorted((self.root / 'local-agents-remote').glob('proxy-*.yaml'))
        self.assertTrue(cfgs, 'no proxy config written')
        lines = self._model_name_lines(cfgs[0].read_text())
        self.assertEqual(lines[0], f'  - model_name: "{model}"')

    # ---- invalid values abort naming them, exit 2 --------------------------------

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_invalid_model_names_arg_aborts_naming_it(self):
        r = self._dry('--model-names', 'bogus')
        self.assertEqual(r.returncode, 2)
        self.assertIn('bogus', r.stderr)
        self.assertIn('model-names', r.stderr)

    # ---- setting: round-trip, validation, precedence -----------------------------

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_setting_roundtrip_and_validation(self):
        self.assertEqual(sms.load(self.store).model_names, 'spoofed')  # default when absent
        self.assertIsNone(sms.save_model_names(self.store, 'real'))
        self.assertEqual(sms.load(self.store).model_names, 'real')
        doc = json.loads((self.store / sms.PREFS_NAME).read_text())
        self.assertEqual(doc['schema_version'], sms.SCHEMA_VERSION)
        self.assertEqual(doc['model_names'], 'real')
        with self.assertRaises(ValueError, msg='model_names'):
            sms.save_model_names(self.store, 'bogus')
        p = self.store / sms.PREFS_NAME
        p.write_text(json.dumps({'schema_version': sms.SCHEMA_VERSION, 'model_names': 'bogus'}))
        with self.assertRaises(ValueError, msg='model_names'):
            sms._parse(p.read_bytes())
        with self.assertRaises(ValueError, msg='model_names'):
            sms.stored_model_names(self.store)
        p.write_text(json.dumps({'schema_version': 12, 'model_names': 'real'}))
        with self.assertRaises(ValueError, msg='schema_version 13'):
            sms._parse(p.read_bytes())

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_precedence_arg_over_setting_over_default(self):
        model = self._row()[2]
        # no setting, no arg -> default spoofed -> golden
        r = self._dry()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(_normalize(r.stdout, self.root), GOLDEN_DRY)
        # stored real, no arg -> real
        sms.save_model_names(self.store, 'real')
        r = self._dry()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'model names    : real ({model})', r.stdout)
        # explicit spoofed beats stored real -> golden
        r = self._dry('--model-names', 'spoofed')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(_normalize(r.stdout, self.root), GOLDEN_DRY)
        # stored invalid value -> abort exit 2 naming it
        (self.store / sms.PREFS_NAME).write_text(
            json.dumps({'schema_version': sms.SCHEMA_VERSION, 'model_names': 'bogus'}))
        r = self._dry()
        self.assertEqual(r.returncode, 2)
        self.assertIn('bogus', r.stderr)

    # ---- csl passes the flag through ---------------------------------------------

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_csl_passes_model_names_through(self):
        r = self._dry('--model-names', 'real', csl=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'model names    : real ({self._row()[2]})', r.stdout)

    # ---- --swap-model rewrites a LIVE config: the session keeps asking for ITS id ----
    # (independent review of b6ec9c3f, item 4: a swap must not re-derive the mode from the
    # stored setting / the new target — the running claude still asks the proxy for the old id)

    def _bash(self, snippet, *args):
        r = subprocess.run(['bash', '-c', f'source "$1"; shift; {snippet}', 'x',
                            str(self.root / 'bin/library.sh'), *args],
                           env=self.env, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_cfg_real_model_id_reads_the_running_config(self):
        real = self._write_config('real')
        spoofed = self._write_config('spoofed')
        for name, text, want in (('real', real, self._row()[2]), ('spoofed', spoofed, '')):
            with self.subTest(mode=name):
                cfg = self.root / f'running-{name}.yaml'
                cfg.write_text(text)
                self.assertEqual(self._bash('_cfg_real_model_id "$1"', str(cfg)).strip(), want)
        # a dedicated classifier writes quoted claude-sonnet-5 entries FIRST: not a real id
        cfg = self.root / 'running-classifier.yaml'
        cfg.write_text('  - model_name: "claude-sonnet-5"\n    litellm_params:\n' + real)
        self.assertEqual(self._bash('_cfg_real_model_id "$1"', str(cfg)).strip(), self._row()[2])

    # load_sensitive: spawns the real launcher/CLI in subprocesses; timing-bound under shared load
    @pytest.mark.load_sensitive
    def test_swap_keeps_the_running_sessions_real_id(self):
        old = self._row()[2]
        cfg = self.root / 'swapped.yaml'
        env = dict(self.env, LA_MODEL_NAMES='real', LA_REAL_MODEL_ID=old)
        prov = self._row()[1]
        r = subprocess.run(['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5"',
                            'config', str(self.root / 'bin/library.sh'), str(cfg), prov,
                            'some-vendor/the-new-target', 'true'],
                           env=env, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self._model_name_lines(cfg.read_text())
        self.assertEqual(lines[0], f'  - model_name: "{old}"', 'the OLD id still answers, now routed to the new target')
        self.assertIn('some-vendor/the-new-target', cfg.read_text())
        self.assertNotIn('  - model_name: "some-vendor/the-new-target"', cfg.read_text())


if __name__ == '__main__':
    unittest.main()
