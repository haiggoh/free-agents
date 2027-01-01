#!/usr/bin/env python3
"""Offline tests for remote session routing; never call real providers.

Usage: python3 tests/test_remote_session.py [-v] [test names]
Environment: none required; HOME, PATH and credential paths are isolated.
"""
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Number of spoofed Claude IDs from LA_REMOTE_SPOOF_IDS in config/remote-agents.sh
# Derived at test setup time so tests adapt when the list changes.
NEW_ROUTES = {
    'mistral': ('MISTRAL_API_KEY', 'https://api.mistral.ai/v1'),
    'meta': ('META_MODEL_API_KEY', 'https://api.meta.ai/v1'),
    'unorouter': ('UNOROUTER_API_KEY', 'https://api.unorouter.com/v1'),
    'moonshot': ('MOONSHOT_API_KEY', 'https://api.moonshot.ai/v1'),
    'radeon': ('RADEON_API_KEY', 'https://developer.amd.com.cn/radeon/api/v1'),
    'zai': ('ZAI_API_KEY', 'https://api.z.ai/api/paas/v4'),
    'siliconflow': ('SILICONFLOW_API_KEY', 'https://api.siliconflow.com/v1'),
    'llm7': ('LLM7_API_KEY', 'https://api.llm7.io/v1'),
    'kilo': ('KILO_API_KEY', 'https://api.kilo.ai/api/gateway'),
    'vercel': ('AI_GATEWAY_API_KEY', 'https://ai-gateway.vercel.sh/v1'),
    'sambanova': ('SAMBANOVA_API_KEY', 'https://api.sambanova.ai/v1'),
    'modelscope': ('MODELSCOPE_API_KEY', 'https://api-inference.modelscope.cn/v1'),
    'streamlake': ('STREAMLAKE_API_KEY', 'https://vanchin.streamlake.ai/api/gateway/v1/endpoints'),
    'huggingface': ('HF_TOKEN', 'https://router.huggingface.co/v1'),
    'extensa': ('EXTENSA_API_KEY', 'http://127.0.0.1:8087/v1'),  # self-hosted (SSH tunnel), plain http
}
# Providers with a NATIVE LiteLLM prefix (no api_base line); every other NEW_ROUTES entry is a generic
# openai/ route with an explicit api_base. Mistral moved to native mistral/ in 0.28.x.
NATIVE_PREFIX = {'mistral': 'mistral/'}


class RemoteSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for directory in ('bin', 'config', 'keys', 'stubs', 'home'):
            (self.root / directory).mkdir()
        for rel in ('bin/csl', 'bin/remote-session.sh', 'bin/remote-provider-registry.sh',
                    'bin/remote-catalog-parse.py',
                    'bin/remote-keys.sh',
                    'bin/blind-trust-settings.py',
                    'config/remote-agents.sh', 'config/remote-agent-system-prompt.txt',
                    'config/shared-agent-shipping-rules.txt',
                    # emoji.sh is sourced unconditionally at remote-session.sh:52 and its
                    # SESSION_EMOJI_* vars are read under `set -u`; without it in the
                    # fixture every launch path aborts before doing anything.
                    'config/emoji.sh', 'config/dispatch-preferences.json',
                    'config/broken-nvidia-models.json',
                    'bin/session-fallbacks.py', 'bin/fa_tls.py',   # 0.54.0: anthropic-route.py imports it
                    'bin/local-fallback-config.py',   # 0.93.0: read by _write_fallbacks for the local member
                    'bin/fa_pre_trust.py',   # 0.59.0: pre-trust helper under test
                    'bin/la-result-envelope.py',   # obs 0226: --result-file envelope post-processor
                    # remote-session.sh sources the claude-flag gate at its launch path; a
                    # missing copy here is exit 127 inside a launched subprocess (2026-12-18:
                    # ~60 tests red, it looked like contention until the isolated re-run).
                    # tests/test_launcher_fixture_deps.py now watches this list.
                    'bin/fa-claude-flags.sh',
                    # found by the same barrier: sourced by remote-session.sh, never copied,
                    # never exercised — two more silent exit-127s waiting for a path to hit
                    'bin/la-git-credential-env.sh',
                    'bin/la-scrub-inherited-session.sh',
                    # resume passthrough (0.88.0): remote-session.sh sources the flag
                    # gate before any work, and csl shells out to fa_resume.py — a
                    # flag-carrying launch aborts in the fixture without them.
                    'bin/fa-claude-flags.sh', 'bin/fa_resume.py',
                    # 0.63.3 R1-A: effort_resolve.py resolves the config dir through
                    # session_menu_state.config_dir() — the fixture root must carry it.
                    'bin/session_menu_state.py'):
            shutil.copy2(ROOT / rel, self.root / rel)
        # K5a: fa_pre_trust.py / fa_tls.py load the vendored kits from lib/
        for rel in ('lib/spawn/pretrust.py', 'lib/tls/tls_trust.py'):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, self.root / rel)
        source = (self.root / 'bin/remote-session.sh').read_text()
        (self.root / 'bin/library.sh').write_text(source.split('# ---- argument parsing')[0])
        for provider in ('gemini', 'groq', 'nvidia', 'openrouter', 'cerebras', 'cloudflare',
                         'github-models', *NEW_ROUTES):
            (self.root / 'keys' / provider).write_text('fixture-not-a-real-key')
        (self.root / 'keys/cloudflare-account-id').write_text('a' * 32)
        # blind-trust-settings.py reads these from HOME/.claude/launch-profiles/;
        # empty arrays are fine — the generator degrades gracefully.
        _lp = self.root / 'home' / '.claude' / 'launch-profiles'
        _lp.mkdir(parents=True)
        (_lp / 'allowlist-master.json').write_text('[]')
        (_lp / 'lean-cloud-general.json').write_text('[]')
        (_lp / 'lean-local-general.json').write_text('[]')
        self.env = dict(os.environ, HOME=str(self.root / 'home'),
                        TMPDIR=str(self.root), LA_API_KEYS_DIR=str(self.root / 'keys'),
                        PATH=str(self.root / 'stubs') + ':' + os.environ['PATH'],
                        # HERMETICITY: a session launched in blind-trust mode exports
                        # CLOUD_BYPASS_PERMISSIONS=1 to every child (including this
                        # pytest process), and the launcher under test then forces
                        # bypassPermissions no matter what `-a` pressed — the toggle
                        # assertions read the PARENT SESSION's mode, not the fixture's.
                        # Pin the default so the ladder is what gets tested.
                        CLOUD_BYPASS_PERMISSIONS='0',
                        CATALOG=json.dumps({'data': []}), CURL_CODE='0',
                        CURL_ARGV=str(self.root / 'curl-argv'),
                        # The stubs are /bin/sh scripts, so the launcher's real path
                        # (resolve the pipx interpreter, re-enter it without -E through
                        # the trust wrapper) cannot apply to them. Point the launcher at
                        # the stub as a complete command instead. The trust-wrapper path
                        # itself is covered by tests/test_litellm_trust_shim.py.
                        LA_LITELLM_CMD=str(self.root / 'stubs' / 'litellm'),
                        # The fixture lsof says "all ports free", so the launcher takes the
                        # FIRST port of its scan band. Left at the default 4141-4190 the stub
                        # proxy squats a real proxy-band port: in a Lima VM that listener is
                        # auto-forwarded onto the host and shadows a live proxy (2026-12-14).
                        LA_REMOTE_PROXY_PORT_MIN='24141', LA_REMOTE_PROXY_PORT_MAX='24150')
        # 0.59.0 pre-trust fixture: redirect the helper's config to a temp dir so no test
        # ever writes the real ~/.claude.json (tests/test_fa_pre_trust.py guards the
        # default path separately).
        cfgdir = self.root / 'cfgdir'
        cfgdir.mkdir()
        (cfgdir / '.claude.json').write_text('{"projects": {}}\n')
        self.env['CLAUDE_CONFIG_DIR'] = str(cfgdir)
        self.env['CLAUDE_TRUST_STATE'] = str(self.root / 'claude-trust-state')
        self.cfgdir = cfgdir
        self.stub('curl', '''#!/usr/bin/env python3
import json,os,sys
if '--help' in sys.argv:
    print('Offline catalog fixture; CATALOG and CURL_CODE control its response.'); sys.exit(0)
open(os.environ['CURL_ARGV'],'w').write(json.dumps(sys.argv[1:]))
sys.stdin.read()
print(os.environ['CATALOG'])
sys.exit(int(os.environ['CURL_CODE']))
''')
        for name in ('litellm', 'claude'):
            self.stub(name, '''#!/bin/sh
if [ "${1:-}" = --help ]; then echo "Offline forbidden-launch sentinel"; exit 0; fi
if [ "${1:-}" = --version ]; then echo "2.1.286"; exit 0; fi
# This is the actual launch - capture argv
python3 -c "import json, sys, os; json.dump(sys.argv[1:], open(os.environ['CLAUDE_ARGV'], 'w'))" "$@"
exit 0
''')
        # Determine spoof ID count from the config
        # Each model entry is written once per spoofed id PLUS once for the "claude-*" subagent
        # catch-all (0.27.0), so a count of model lines is spoof ids + 1.
        self.spoof_id_count = len(self._get_spoof_ids()) + 1

    def _get_spoof_ids(self):
        result = subprocess.run(['bash', '-c', 'source "$1"; printf "%s" "${LA_REMOTE_SPOOF_IDS}"',
                                 'roster', str(self.root / 'config/remote-agents.sh')],
                                env=self.env, text=True, capture_output=True, check=True)
        return result.stdout.strip().split(',')

    def stub(self, name, content):
        path = self.root / 'stubs' / name
        path.write_text(content)
        path.chmod(0o755)
        return path

    def run_cli(self, *args, csl=False):
        return subprocess.run(['bash', str(self.root / ('bin/csl' if csl else 'bin/remote-session.sh')), *args],
                              env=self.env, text=True, capture_output=True,
                              # The curl stub reads stdin; an inherited stdin that never
                              # closes hangs the launch's health-check loop indefinitely.
                              stdin=subprocess.DEVNULL)

    def roster(self):
        result = subprocess.run(['bash', '-c', 'source "$1"; printf "%s\\n" "${LA_REMOTE_AGENTS[@]}"',
                                 'roster', str(self.root / 'config/remote-agents.sh')],
                                env=self.env, text=True, capture_output=True, check=True)
        return [row.split('|') for row in result.stdout.splitlines()]

    def live_row(self):
        """The first roster row the launcher will not refuse as retired: its model id is not
        failure_mode end_of_life in config/broken-nvidia-models.json (the list _eol_reason reads).
        Tests that launch "some alias" use this, so a provider retirement cannot turn them red
        (2026-12-31: row 1, nvidia-mistral-large4, was retired and 8 tests broke)."""
        broken = json.loads((self.root / 'config/broken-nvidia-models.json').read_text())
        eol = {m.get('model_id') for m in broken.get('models', []) if m.get('failure_mode') == 'end_of_life'}
        return next(row for row in self.roster() if row[2] not in eol)

    def test_roster_and_all_provider_dry_runs(self):
        rows = self.roster()
        # ROW 1 IS THE ENTER-DEFAULT in every picker that reads this roster in order, so the
        # first row is a deliberate product decision and is pinned as such. NVIDIA leads
        # because its limits are generous with no known DAILY quota (the constraint that
        # ends a Gemini working session), and because real sessions run on it. Changing
        # this line should mean changing the preferred lane on purpose -- not drifting into it.
        # Order by user preference (2026-10-15, supersedes the 0.15.1 Ultra-first preference),
        # then 2026-10-29: Mistral Large 4 (Le Chonk) leads the hand-curated nvidia list by user
        # decision (GLM 5.3 retired from the NVIDIA API) — supersedes the 2026-10-15 order.
        # 2026-10-31: the GLM 5.3 full rows left the curated order — 410 Gone, EOL
        # 2026-10-28T08:00:00Z (live catalog no longer lists z-ai/glm-5.3); hidden via
        # broken-nvidia-models.json, so they no longer occupy curated positions.
        # 2026-11-02/03 (0.50.8): ONE ENTRY PER MODEL — the -thinking variant rows are gone
        # (they were duplicate model_ids and crashed the picker with DuplicateID); thinking is
        # now the picker's `j` toggle, not a second roster row. The surviving base aliases keep
        # their curated positions: GLM 5.3 Flash, then stepfun + deepseek above Nemotron 3 Ultra
        # (user 2026-10-24/31 — both are superior to it), then the Super/Lightning/Laguna block
        # (33B/3B-active puts Laguna below them by size, poolside.ai).
        self.assertEqual(rows[0][0], 'nvidia-mistral-large4')
        self.assertEqual(rows[1][0], 'nvidia-glm53')
        self.assertEqual(rows[2][0], 'nvidia-step5-preview')
        self.assertEqual(rows[3][0], 'nvidia-deepseek-v4')
        self.assertEqual(rows[4][0], 'nvidia-nemotron-ultra')
        self.assertEqual(rows[5][0], 'nvidia-nemotron3')
        self.assertEqual(rows[6][0], 'nvidia-lightning')
        self.assertEqual(rows[7][0], 'nvidia-laguna')
        self.assertEqual(rows[0][1], 'nvidia')
        # NVIDIA occupies the whole leading block; Gemini follows as tier 2 rather than vanishing.
        leading = list(itertools.takewhile(lambda r: r[1] == 'nvidia', rows))
        self.assertGreaterEqual(len(leading), 13, 'the NVIDIA tier-1 block should lead the roster')
        self.assertEqual(rows[len(leading)][1], 'gemini', 'Gemini should immediately follow the NVIDIA block')
        # Kimi K3 was requested by name; assert the id, not merely that some kimi row exists.
        self.assertEqual({r[0]: r[2] for r in rows}['nvidia-kimi-k3'], 'moonshotai/kimi-k3')
        # (Reasoning-disabled-for-every-nvidia-row is asserted in
        # test_proxy_config_all_models_and_thinking, which already walks the whole roster.)
        self.assertNotIn('github-models', [row[0] for row in rows])
        self.assertEqual(len(rows), len({row[0] for row in rows}))
        self.assertEqual({row[1] for row in rows}, {'gemini', 'groq', 'nvidia', 'openrouter', 'cloudflare', 'cerebras', *NEW_ROUTES})
        models = {row[0]: row[2] for row in rows}
        self.assertEqual(models['gemini-flash'], 'gemini-3.6-flash')
        self.assertEqual(models['gemini-3.8-flash'], 'gemini-3.8-flash')
        self.assertEqual(models['openrouter-free'], 'openrouter/free')
        # A retired (410 EOL) id is refused at launch, --dry-run included (the launch guard
        # restored 2026-12-30): those rows must REFUSE, every other row must dry-run.
        eol = {m['model_id'] for m in json.loads(
            (self.root / 'config/broken-nvidia-models.json').read_text())['models']
            if m.get('failure_mode') == 'end_of_life'}
        for alias, _provider, model, _, _tier, _, _ in rows:
            with self.subTest(alias=alias):
                extra = ['--remote-model', 'fixture/model'] if model == 'SELECT' else []
                result = self.run_cli('remote', '--dry-run', '--include-trials', alias, *extra, csl=True)
                if model in eol:
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn('a discontinued id only ever 410s', result.stderr)
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('fixture/model' if extra else model, result.stdout)
                self.assertIn('no network call made', result.stdout)
        self.assertFalse((self.root / 'curl-argv').exists())

    def test_direct_remote_entry_without_local_config(self):
        # 0.69.0: cerebras (the shipped trial row) is registry-paid now, hidden unless paid rows
        # are asked for — --show-paid-only keeps this listing covering every provider's key column.
        result = self.run_cli('remote', '--list', '--include-trials', '--show-paid-only', csl=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Model names lead with the MAKER, not the provider (0.40.0), so the provider is
        # asserted in the KEY column ("✓ cloudflare") and the models by their own names.
        for text in ('Gemini 3.8', 'Gemini 3.6', '✓ cloudflare', '✓ cerebras'):
            self.assertIn(text, result.stdout)
        self.assertFalse((self.root / 'local-agents-remote').exists())

    def test_help_unknown_flags_and_missing_key(self):
        self.assertEqual(self.run_cli('--help', csl=True).returncode, 0)
        for args in (('--help',), ('--bad-option',), ('--verify',)):
            result = self.run_cli(*args)
            self.assertEqual(result.returncode, 0 if args == ('--help',) else 2, result.stderr)
        (self.root / 'keys/gemini').unlink()
        self.assertEqual(self.run_cli('--dry-run', 'gemini-3.8-flash').returncode, 1)
        self.assertFalse((self.root / 'curl-argv').exists())
        self.assertFalse((self.root / 'local-agents-remote').exists())

    # ---- 0.59.0 handover pre-trust (plan Task 3) ------------------------------------

    def _stub_full_launch(self):
        """Stubs so a real launch reaches the fake claude: lsof (ports free), litellm
        (health endpoint), claude (captures argv + the pre-trust state visible to the
        session at exec time)."""
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture: all ports free"; exit 0; fi\nexit 1\n')
        self.stub('litellm', '''#!/bin/sh
exec python3 -c "
import http.server, socketserver, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.path == '/health/liveliness'
        self.send_response(200 if ok else 404)
        self.end_headers()
        if ok: self.wfile.write(b'OK')
    def log_message(self, *a): pass
port = 4141
a = sys.argv[1:]
for i, x in enumerate(a):
    if x == '--port' and i + 1 < len(a): port = int(a[i + 1])
socketserver.TCPServer.allow_reuse_address = True
with socketserver.TCPServer(('127.0.0.1', port), H) as s: s.serve_forever()
" litellm "$@"
''')
        self.env['CLAUDE_ARGV'] = str(self.root / 'claude-argv')
        self.stub('claude', '''#!/usr/bin/env python3
import json, os, sys
if '--help' in sys.argv:
    print('Fixture Claude'); sys.exit(0)
if '--version' in sys.argv:
    print('2.1.286'); sys.exit(0)
with open(os.environ['CLAUDE_ARGV'], 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
state = {"fallback": {k: os.environ.get(k) for k in ("FA_PRE_TRUST_RESULT", "FA_PRE_TRUST_TARGET")}, "trusted": []}
ccd = os.environ.get("CLAUDE_CONFIG_DIR")
cfg = os.path.join(ccd, ".claude.json") if ccd else os.path.join(os.path.expanduser("~"), ".claude.json")
try:
    with open(cfg) as fh:
        d = json.load(fh)
    state["trusted"] = sorted(k for k, v in d.get("projects", {}).items()
                              if isinstance(v, dict) and v.get("hasTrustDialogAccepted") is True)
except Exception as e:
    state["error"] = e.__class__.__name__
with open(os.environ['CLAUDE_TRUST_STATE'], 'w') as f:
    json.dump(state, f)
''')

    def run_launch(self, *args, cwd):
        return subprocess.run(['bash', str(self.root / 'bin/remote-session.sh'), *args],
                              env=self.env, cwd=str(cwd), stdin=subprocess.DEVNULL,
                              text=True, capture_output=True, timeout=180)

    def _target(self):
        target = self.root / 'target'
        target.mkdir(exist_ok=True)
        return target

    def _trust_state(self):
        return json.loads((self.root / 'claude-trust-state').read_text())

    def test_handover_launch_pre_trusts_before_claude_starts(self):
        self._stub_full_launch()
        target = self._target()
        result = self.run_launch('gemini-flash', '--prompt', 'handover prompt', cwd=target)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertTrue((self.root / 'claude-argv').exists(),
                        'claude was never launched: ' + result.stdout[-1000:] + result.stderr[-1000:])
        state = self._trust_state()
        self.assertIn(os.path.realpath(str(target)), state['trusted'],
                      'the trust key was not set before claude started')

    def test_launch_without_prompt_does_not_pre_trust(self):
        self._stub_full_launch()
        target = self._target()
        result = self.run_launch('gemini-flash', cwd=target)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertTrue((self.root / 'claude-argv').exists(), 'claude was never launched')
        state = self._trust_state()
        self.assertNotIn(os.path.realpath(str(target)), state['trusted'],
                         'a launch without a first prompt must not pre-trust')

    def test_pre_trust_opt_out(self):
        self._stub_full_launch()
        self.env['FA_PRE_TRUST'] = '0'
        target = self._target()
        result = self.run_launch('gemini-flash', '--prompt', 'hi', cwd=target)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertTrue((self.root / 'claude-argv').exists(), 'opt-out must still launch')
        state = self._trust_state()
        self.assertNotIn(os.path.realpath(str(target)), state['trusted'])

    def test_pre_trust_failure_still_launches_and_flags_fallback(self):
        self._stub_full_launch()
        # unparseable config -> helper exits 4
        (self.cfgdir / '.claude.json').write_text('{bad json')
        target = self._target()
        result = self.run_launch('gemini-flash', '--prompt', 'hi', cwd=target)
        self.assertEqual(result.returncode, 0, 'a pre-trust failure must never block the launch: ' + result.stderr[-2000:])
        self.assertIn('could not be pre-accepted', result.stderr)
        self.assertTrue((self.root / 'claude-argv').exists(), 'launch must still happen')
        state = self._trust_state()
        self.assertEqual(state['fallback']['FA_PRE_TRUST_RESULT'], '4')
        self.assertEqual(os.path.realpath(state['fallback']['FA_PRE_TRUST_TARGET'] or ''),
                         os.path.realpath(str(target)))

    # ---- 0.83.1 MCP launch gate: the toggle must survive blind-trust -----------------
    # Incident 2026-12-13/14: the dry-run banner printed "ENABLED (blind-trust mode —
    # mcp__* allowlisted in generated settings)" while the launch still passed
    # --strict-mcp-config with an empty server list, so /mcp showed "No MCP servers
    # loaded" in every blind-trust session no matter what the toggle said.

    def _claude_argv(self):
        return [json.loads(line) for line in (self.root / 'claude-argv').read_text().splitlines()]

    def test_mcp_toggle_loads_servers_even_in_blind_trust(self):
        self._stub_full_launch()
        self.env['LA_REMOTE_ENABLE_MCP'] = '1'
        result = self.run_launch('gemini-flash', '--prompt', 'hi', cwd=self._target())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        argv = self._claude_argv()[0]
        self.assertNotIn('--strict-mcp-config', argv,
                         'the toggle must survive blind-trust: ' + str(argv))
        self.assertNotIn('--mcp-config', argv, str(argv))

    def test_mcp_toggle_loads_servers_in_classifier_mode(self):
        self._stub_full_launch()
        self.env['LA_REMOTE_ENABLE_MCP'] = '1'
        result = self.run_launch('gemini-flash', '-a', '--prompt', 'hi', cwd=self._target())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        argv = self._claude_argv()[0]
        self.assertNotIn('--strict-mcp-config', argv, str(argv))
        self.assertNotIn('--mcp-config', argv, str(argv))

    def test_mcp_default_off_keeps_strict_config(self):
        # The stripped default is deliberate (measured: tool defs dominate prefill);
        # without the toggle the servers stay off in every auto-mode state.
        self._stub_full_launch()
        self.env.pop('LA_REMOTE_ENABLE_MCP', None)
        result = self.run_launch('gemini-flash', '--prompt', 'hi', cwd=self._target())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        argv = self._claude_argv()[0]
        self.assertIn('--strict-mcp-config', argv, str(argv))
        self.assertIn('--mcp-config', argv, str(argv))
        self.assertEqual(argv[argv.index('--mcp-config') + 1], '{"mcpServers":{}}', str(argv))

    def test_dry_run_banner_matches_launch_gate_in_blind_trust(self):
        # The banner is the user-visible promise; it must agree with the argv behavior.
        self.env['LA_REMOTE_ENABLE_MCP'] = '1'
        result = self.run_cli('--dry-run', 'gemini-flash')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertRegex(result.stdout, r'mcps\s+: ENABLED')

    def test_mcp_explicit_zero_keeps_strict_config(self):
        # The toggle is read as an integer: an explicit 0 must behave like unset
        # (a truthiness mutation would load servers for anyone who exported =0).
        self._stub_full_launch()
        self.env['LA_REMOTE_ENABLE_MCP'] = '0'
        result = self.run_launch('gemini-flash', '--prompt', 'hi', cwd=self._target())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        argv = self._claude_argv()[0]
        self.assertIn('--strict-mcp-config', argv, str(argv))
        self.assertIn('--mcp-config', argv, str(argv))

    def test_mcp_default_off_in_classifier_mode(self):
        # Default-off must hold outside blind-trust too (QC finding 1: the
        # `|| AUTO_MODE_STATE != 0` mutation previously stayed green).
        self._stub_full_launch()
        self.env.pop('LA_REMOTE_ENABLE_MCP', None)
        result = self.run_launch('gemini-flash', '-a', '--prompt', 'hi', cwd=self._target())
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        argv = self._claude_argv()[0]
        self.assertIn('--strict-mcp-config', argv, str(argv))
        self.assertIn('--mcp-config', argv, str(argv))

    def test_dry_run_banner_disabled_without_toggle(self):
        # The other half of the banner contract: without the toggle the dry run
        # must NOT promise ENABLED (QC finding 4).
        self.env.pop('LA_REMOTE_ENABLE_MCP', None)
        result = self.run_cli('--dry-run', 'gemini-flash')
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertRegex(result.stdout, r'mcps\s+: DISABLED')

    def test_dry_run_reports_pre_trust_and_writes_nothing(self):
        target = self._target()
        cfg_before = (self.cfgdir / '.claude.json').read_bytes()
        result = subprocess.run(['bash', str(self.root / 'bin/remote-session.sh'),
                                 '--dry-run', 'gemini-flash', '--prompt', 'hi'],
                                env=self.env, cwd=str(target), stdin=subprocess.DEVNULL,
                                text=True, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[-1000:])
        self.assertIn('folder trust', result.stdout)
        self.assertIn('"wrote": false', result.stdout)
        self.assertEqual((self.cfgdir / '.claude.json').read_bytes(), cfg_before,
                         'dry-run must not write the config')
        self.assertFalse((self.root / 'claude-argv').exists(), 'dry-run must not launch claude')

    def test_trust_workspace_guard_unchanged(self):
        # Spec 4: the --help-guarded --trust-workspace form stays exactly as is.
        src = (ROOT / 'bin/remote-session.sh').read_text()
        self.assertIn("grep -qE '^[[:space:]]+--trust-workspace([[:space:],]|$)'", src)
        self.assertIn('claude_cmd+=(--trust-workspace)', src)

    def test_proxy_receives_literal_credentials(self):
        marker = self.root / 'must-not-exist'
        secret = 'fixture$(touch ' + str(marker) + ') with spaces'
        (self.root / 'keys/cloudflare').write_text(secret)
        self.env['CHILD_ENV_PATH'] = str(self.root / 'child-env')
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture: all ports free; no environment options"; exit 0; fi\nexit 1\n')
        self.stub('litellm', '''#!/usr/bin/env python3
import json,os,sys
if '--help' in sys.argv:
    print('Fixture proxy; writes selected credential environment to CHILD_ENV_PATH.'); sys.exit(0)
with open(os.environ['CHILD_ENV_PATH'],'w') as f:
    json.dump({k:os.environ.get(k) for k in ('CLOUDFLARE_API_TOKEN','CLOUDFLARE_ACCOUNT_ID')},f)
''')
        result = subprocess.run(['bash', '-c',
                                 'source "$1"; mkdir -p "$RUNDIR"; start_proxy cloudflare @cf/openai/gpt-oss-20b false; wait',
                                 'proxy', str(self.root / 'bin/library.sh')],
                                env=self.env, stdin=subprocess.DEVNULL, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        # 0.63.1: start_proxy spawns the proxy inside `bgpid="$(_spawn_proxy_on ...)"`, a
        # command-substitution subshell, so it is NOT a child of this `bash -c` and `wait`
        # returns at once. Reading child-env right away raced the stub under the 12-worker
        # gate (FileNotFoundError, failed 2 of 2 ship runs 2026-11-24). Wait for the stub's
        # complete JSON with a deadline instead.
        child_env = self.root / 'child-env'
        deadline = time.monotonic() + 15
        received = None
        while time.monotonic() < deadline:
            try:
                received = json.loads(child_env.read_text())
                break
            except (FileNotFoundError, json.JSONDecodeError):
                time.sleep(0.05)
        if received is None:
            self.fail('the stub proxy never wrote child-env within 15 s')
        self.assertEqual(received['CLOUDFLARE_API_TOKEN'], secret)
        self.assertEqual(received['CLOUDFLARE_ACCOUNT_ID'], 'a' * 32)
        self.assertFalse(marker.exists())

    def test_trial_opt_in_and_legacy_alias(self):
        self.assertNotIn('cerebras-oss120', self.run_cli('--list').stdout)
        self.assertEqual(self.run_cli('--dry-run', 'cerebras-oss120').returncode, 2)
        result = self.run_cli('--dry-run', '--include-trials', 'cerebras-legacy')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('gpt-oss-120b', result.stdout)
        self.assertIn('trial/paid access explicitly selected', result.stdout)
        self.assertIn('old Llama id is unavailable', result.stderr)
        self.assertIn('do not assume free', self.run_cli('--dry-run', 'cloudflare-oss20').stdout)

    def test_catalog_shapes_errors_and_no_key_in_argv(self):
        cases = [
            ('gemini-3.8-flash', {'data': [{'id': 'models/gemini-3.8-flash'}]}, 0),
            ('cloudflare-oss20', {'success': True, 'result': [{'id': 'uuid', 'name': '@cf/openai/gpt-oss-20b'}]}, 0),
            ('gemini-3.8-flash', {'data': []}, 3),
            ('gemini-3.8-flash', {'error': 'unauthorized'}, 1),
            ('cloudflare-oss20', {'success': False, 'result': []}, 1),
        ]
        for alias, payload, code in cases:
            with self.subTest(alias=alias, payload=payload):
                self.env['CATALOG'] = json.dumps(payload)
                result = self.run_cli('--verify', alias)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                argv = (self.root / 'curl-argv').read_text()
                self.assertNotIn('fixture-not-a-real-key', argv)
                self.assertIn('--config', argv)
                if code == 0:
                    self.assertIn('generation and quota untested', result.stdout)
        self.env['CURL_CODE'] = '22'
        self.assertEqual(self.run_cli('--verify', 'gemini-3.8-flash').returncode, 1)
        self.env['CURL_CODE'] = '0'
        self.env['CATALOG'] = 'not json'
        self.assertEqual(self.run_cli('--verify', 'gemini-3.8-flash').returncode, 1)

    def test_stream_timeout_on_every_deployment(self):
        # 0.63.2 hotfix: a hung model (NVIDIA glm-5.3-flash, 2026-11-24) must fail over instead
        # of waiting forever, so EVERY session/fallback deployment carries stream_timeout and a
        # timeout is never retried in place. LA_STREAM_TIMEOUT overrides; 0 disables; an invalid
        # value fails loudly (an explicit override never falls back to the default).
        import yaml
        alias, provider, model = next((a, p, m) for a, p, m, *_ in self.roster()
                                      if p == 'nvidia' and m != 'SELECT')

        def write(extra_env):
            cfg = self.root / f'st-{len(extra_env)}-{extra_env.get("LA_STREAM_TIMEOUT", "def")}.yaml'
            env = dict(self.env, **extra_env)
            r = subprocess.run(['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" false',
                                'config', str(self.root / 'bin/library.sh'), str(cfg), provider, model],
                               env=env, text=True, capture_output=True)
            return r, (yaml.safe_load(cfg.read_text()) if r.returncode == 0 else None)

        def deployments(doc):
            return [d for d in doc['model_list']
                    if str(d['model_name']).startswith(('claude', 'la-fallback'))]

        r, doc = write({})
        self.assertEqual(r.returncode, 0, r.stderr)
        assert doc is not None
        deps = deployments(doc)
        self.assertTrue(any(str(d['model_name']).startswith('la-fallback') for d in deps),
                        f'{alias}: fixture has no fallback deployment to check')
        self.assertEqual({d['model_name']: d['litellm_params'].get('stream_timeout') for d in deps},
                         {d['model_name']: 1200 for d in deps})  # 0.68.1 default
        self.assertEqual(doc['router_settings']['retry_policy'].get('TimeoutErrorRetries'), 0)

        r, doc = write({'LA_STREAM_TIMEOUT': '45'})
        self.assertEqual(r.returncode, 0, r.stderr)
        assert doc is not None
        self.assertEqual({d['litellm_params'].get('stream_timeout') for d in deployments(doc)}, {45})

        r, doc = write({'LA_STREAM_TIMEOUT': '0'})
        self.assertEqual(r.returncode, 0, r.stderr)
        assert doc is not None
        self.assertEqual({'stream_timeout' in d['litellm_params'] for d in deployments(doc)}, {False})

        r, _ = write({'LA_STREAM_TIMEOUT': 'soon'})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('LA_STREAM_TIMEOUT', r.stderr)
        self.assertIn('soon', r.stderr)

    def test_proxy_config_all_models_and_thinking(self):
        prefixes = dict(gemini='gemini/', groq='groq/', nvidia='nvidia_nim/',
                        openrouter='openrouter/', cerebras='cerebras/', cloudflare='openai/',
                        **{p: NATIVE_PREFIX.get(p, 'openai/') for p in NEW_ROUTES})
        for alias, provider, model, *_ in self.roster():
            if model == 'SELECT':
                model = 'fixture/model:version'
            with self.subTest(alias=alias):
                cfg = self.root / 'proxy.yaml'
                thinking = 'true' if alias.endswith('-thinking') else 'false'
                result = subprocess.run(['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5"',
                                         'config', str(self.root / 'bin/library.sh'), str(cfg), provider, model, thinking],
                                        env=self.env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                text = cfg.read_text()
                # 0.40.0: la-fallback-* deployments follow the primary and carry their own
                # per-model params, so every param assertion below describes the primary
                # deployment block only.
                primary = self._primary(text)
                self.assertEqual(primary.count('      model: ' + prefixes[provider] + model + '\n'), self.spoof_id_count)
                self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
                self.assertNotIn('fixture-not-a-real-key', text)
                self.assertEqual('      thinking:' in primary, provider == 'gemini' and thinking == 'false')
                # NVIDIA NEMOTRON reasoning must be disabled at the backend or the Anthropic
                # translation layer 500s the session (enable_thinking works for Nemotron).
                # GLM is different and now measured: enable_thinking is INERT on NIM GLM in
                # every shape (2026-10-13, docs/nvidia-nim-serving-notes.md), so GLM gets
                # NO chat_template_kwargs -- the -thinking suffix expresses itself as a
                # reasoning_effort default instead: low for the base alias, high for -thinking.
                is_nemotron = provider == 'nvidia' and 'nemotron' in model
                is_glm = provider == 'nvidia' and 'glm' in model
                expected_false_count = self.spoof_id_count if is_nemotron and thinking == 'false' else 0
                self.assertEqual(primary.count('        enable_thinking: false\n'),
                                 expected_false_count)
                if provider == 'nvidia' and not is_nemotron:
                    if is_glm:
                        self.assertNotIn('enable_thinking', primary)
                        want_effort = 'high' if thinking == 'true' else 'low'
                        self.assertEqual(primary.count('      reasoning_effort: ' + want_effort + '\n'),
                                         self.spoof_id_count)
                    else:
                        # Other NVIDIA models with no explicit effort: provider default stands.
                        self.assertNotIn('reasoning_effort', primary)
                if provider == 'cloudflare':
                    self.assertIn('/accounts/' + 'a' * 32 + '/ai/v1', text)
                    self.assertIn('os.environ/CLOUDFLARE_API_TOKEN', text)
                if provider in NEW_ROUTES:
                    key_env, base = NEW_ROUTES[provider]
                    if provider in NATIVE_PREFIX:
                        self.assertNotIn('api_base:', text)
                    else:
                        self.assertIn('api_base: ' + base, text)
                    self.assertIn('os.environ/' + key_env, text)

    def _write_cfg(self, extra_env=None, prov='nvidia', model='nvidia/nemotron-3-ultra-550b-a55b'):
        cfg = self.root / 'proxy-sub.yaml'
        cfg.unlink(missing_ok=True)
        r = subprocess.run(['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5"; '
                            'echo "POOL=$SUBAGENT_POOL_PROVIDERS"',
                            'config', str(self.root / 'bin/library.sh'), str(cfg), prov, model, 'false'],
                           env=dict(self.env, **(extra_env or {})), text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return cfg.read_text(), r

    def _primary(self, text):
        """The primary deployment block of a generated config. 0.40.0: la-fallback-*
        deployments follow the primary and carry their OWN per-model params (a GLM
        fallback of a Nemotron session brings reasoning_effort, a Nemotron fallback
        of a GLM session brings enable_thinking), so an assertion that describes the
        session model must scope to this block, not the whole file."""
        return text.split('  - model_name: "la-fallback-1"', 1)[0] if '"la-fallback-1"' in text else text

    def _fallbacks(self, text):
        """(fallback deployments in order, router fallbacks block) from a generated config."""
        models = []
        for chunk in text.split('  - model_name: ')[1:]:
            # the emitted name is quoted: `model_name: "la-fallback-1"`
            name = chunk.split('\n', 1)[0].strip('"')
            if name.startswith('la-fallback-'):
                models.append(chunk.split('      model: ', 1)[1].split('\n', 1)[0])
        block = text.split('  fallbacks:', 1)[1].split('\n', 1)[0] if '  fallbacks:' in text else ''
        return models, block

    def test_session_fallback_chain_follows_the_maintainer_order(self):
        """0.40.0: an upstream throttle on the session model is answered by the next model, on
        the same port. Same provider only, own model skipped, order from dispatch-preferences."""
        text, _ = self._write_cfg(model='z-ai/glm-5.3-flash')
        models, block = self._fallbacks(text)
        # 2026-10-31: Mistral Large 4 leads the chain; z-ai/glm-5.3 is gone (retired 410 EOL
        # 2026-10-28) and retired ids are filtered even if listed (0.49.7 H5).
        # 2026-11-18: deepseek-ai/deepseek-v4.1-flash is gone too (NVIDIA 410 EOL
        # 2026-11-16T08:00:00Z) — same rule, chain is now three fallbacks.
        # 2026-12-08 T6-1: nvidia-nemotron-3-ultra is EXCLUDED (ri-picked-up-92, user decision
        # 2026-12-07) — removed from session_fallbacks in prefs, so the chain is two fallbacks.
        # 2026-12-18 (0.88.2): Mistral Large 4 is retired too (410 EOL 2026-12-15T09:00:00Z);
        # qwen/qwen4-35b-a3b appended as the LAST NVIDIA member (user decision 2026-12-18).
        # 2026-12-21 (user, verified c84ce18f L3153+L3260-3265): qwen4 and the Inklings are OUT
        # of the session chain until proven otherwise — a glm session falls back to
        # nemotron-3.5-super-vl then step5 (the 16:49 incumbent rule: super-vl held up).
        self.assertEqual(models, ['nvidia_nim/nvidia/nemotron-3.5-super-vl-120b-a12b',
                                  'nvidia_nim/stepfun-ai/step-5-preview'])
        # Every spoofed id AND the generic "*" key (measured: a "claude-*" key does not match a
        # subagent id such as claude-haiku-9) list the chain in order.
        # 2026-12-21: the chain is glm + super-vl + step5, so a glm session has TWO fallbacks.
        self.assertIn('"*": ["la-fallback-1", "la-fallback-2"]', block)
        self.assertIn('"claude-opus-5-5": ["la-fallback-1", "la-fallback-2"]', block)
        self.assertNotIn('"claude-*":', block)
        # A throttled model fails over at once instead of retrying itself three times.
        self.assertIn('    RateLimitErrorRetries: 0\n', text)
        # Cooldowns stay off: they would mask the real upstream error (contract test 2).
        self.assertIn('  disable_cooldowns: true\n', text)

    def test_fallbacks_reuse_the_model_specific_params(self):
        text, _ = self._write_cfg(model='z-ai/glm-5.3-flash')
        # 2026-12-21: la-fallback-1 is nemotron-3.5-super-vl (nemotron family params),
        # la-fallback-2 is step-5-preview.
        fb1 = text.split('  - model_name: "la-fallback-1"\n', 1)[1].split('  - model_name:', 1)[0]
        self.assertIn('nvidia/nemotron-3.5-super-vl-120b-a12b', fb1)
        self.assertIn('        enable_thinking: false\n', fb1)
        fb2 = text.split('  - model_name: "la-fallback-2"\n', 1)[1].split('  - model_name:', 1)[0]
        self.assertIn('stepfun-ai/step-5-preview', fb2)
        self.assertIn('      api_key: os.environ/NVIDIA_API_KEY\n', fb2)
        self.assertNotIn('mistral-large-4-1t-a52b', text)   # retired 2026-12-15

    def test_session_on_ultra_falls_back_to_the_others_in_order(self):
        text, _ = self._write_cfg()
        models, _ = self._fallbacks(text)
        # 2026-12-21 (user, verified c84ce18f L3153+L3260-3265): qwen4 and the Inklings are OUT
        # of the session chain until proven otherwise — an Ultra/default session falls back to
        # glm + nemotron-3.5-super-vl + step5.
        self.assertEqual(models, ['nvidia_nim/z-ai/glm-5.3-flash',
                                  'nvidia_nim/nvidia/nemotron-3.5-super-vl-120b-a12b',
                                  'nvidia_nim/stepfun-ai/step-5-preview'])

    def test_pid_record_matches_across_locales(self):
        """0.88.2: a proxy launched from a German-locale Terminal stored 'Fr._18_Dez._01:44:06_2026_';
        --swap-model from a C-locale shell compared it to 'Fri_Dec_18_01:44:06_2026' and refused
        all 11 stranded sessions as 'not one of our proxies'. The record must match either way,
        and new records are written in the C locale (what handover-verify.sh and others read)."""
        if subprocess.run(['sh', '-c', 'locale -a | grep -q "^de_DE.UTF-8$"']).returncode:
            self.skipTest('de_DE.UTF-8 locale not installed')
        port = '4999'
        proc = subprocess.Popen(['bash', '-c', f'exec -a "litellm --config proxy-{port}.yaml" sleep 30'])
        self.addCleanup(proc.kill)
        time.sleep(0.3)
        german = subprocess.run(['ps', '-o', 'lstart=', '-p', str(proc.pid)], text=True, capture_output=True,
                                env=dict(os.environ, LC_ALL='de_DE.UTF-8')).stdout
        record = f"{proc.pid} {'_'.join(german.split())}_"
        lib = str(self.root / 'bin/library.sh')
        for lc in ('C', 'de_DE.UTF-8'):
            r = subprocess.run(['bash', '-c', 'source "$1"; _is_our_proxy "$2" "$3"', 'x', lib, record, port],
                               env=dict(self.env, LC_ALL=lc), text=True, capture_output=True)
            self.assertEqual(r.returncode, 0, f'LC_ALL={lc}: German record refused; {r.stderr}')
        # a recycled pid (same number, other start) is still refused
        r = subprocess.run(['bash', '-c', 'source "$1"; _is_our_proxy "$2" "$3"', 'x', lib,
                            f'{proc.pid} Mo._1_Jan._00:00:00_2001_', port],
                           env=dict(self.env, LC_ALL='C'), text=True, capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        # QC 2026-12-18 (mutation MISSED): a German-locale launcher must still WRITE the C form
        c_form = subprocess.run(['ps', '-o', 'lstart=', '-p', str(proc.pid)], text=True, capture_output=True,
                                env=dict(os.environ, LC_ALL='C')).stdout
        r = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x', lib, str(proc.pid)],
                           env=dict(self.env, LC_ALL='de_DE.UTF-8'), text=True, capture_output=True)
        self.assertEqual(r.stdout.strip(), '_'.join(c_form.split()) + '_')   # ps's newline -> '_'

    def test_fallbacks_off_and_override_and_other_providers(self):
        text, _ = self._write_cfg({'LA_REMOTE_FALLBACKS': 'off'}, model='z-ai/glm-5.3-flash')
        self.assertEqual(self._fallbacks(text), ([], ''))
        # 0.49.7 (H5): an end-of-life id (listed in broken-nvidia-models.json) is dropped even
        # from an explicit override — it can only answer 410.
        text, _ = self._write_cfg({'LA_REMOTE_FALLBACKS': 'nvidia:z-ai/glm-5.3, bogus'},
                                  model='z-ai/glm-5.3-flash')
        self.assertEqual(self._fallbacks(text)[0], [])
        # step-5-preview is the live keeper now that deepseek-v4.1-flash is retired too
        text, _ = self._write_cfg({'LA_REMOTE_FALLBACKS': 'nvidia:z-ai/glm-5.3,nvidia:stepfun-ai/step-5-preview'},
                                  model='z-ai/glm-5.3-flash')
        self.assertEqual(self._fallbacks(text)[0], ['nvidia_nim/stepfun-ai/step-5-preview'])
        # A provider with no session chain in the roster gets none (no cross-provider quota drain).
        text, _ = self._write_cfg(prov='gemini', model='gemini-3.8-flash')
        self.assertEqual(self._fallbacks(text), ([], ''))

    def test_fallbacks_need_the_providers_key(self):
        (self.root / 'keys' / 'nvidia').unlink()
        (self.root / 'keys' / 'nvidia-2').write_text('fixture-not-a-real-key') if False else None
        r = subprocess.run(['bash', '-c', 'source "$1"; _session_fallbacks nvidia z-ai/glm-5.3-flash',
                            'x', str(self.root / 'bin/library.sh')], env=self.env, text=True, capture_output=True)
        self.assertEqual(r.stdout.strip(), '')

    def _local_cfg_fixture(self):
        cfg = self.root / 'local-fallback.json'
        cfg.write_text(json.dumps({
            'member': 'local:Qwen4-35B-A3B-oQ4e-mtp',
            'model_id': 'Qwen4-35B-A3B-oQ4e-mtp',
            'provider': 'local',
            'server': {'host': '127.0.0.1', 'port': 8060,
                       'base_url': 'http://127.0.0.1:8060/v1'},
            'state_dir': str(self.root / 'state'),
            'up_script': 'bin/la-local-fallback-up.sh'}))
        return str(cfg)

    def test_local_member_passes_keyless_through_session_fallbacks(self):
        """0.93.0: the keyless local tail member survives _session_fallbacks' key gate."""
        cfg = self._local_cfg_fixture()
        r = subprocess.run(['bash', '-c', 'source "$1"; _session_fallbacks nvidia z-ai/glm-5.3-flash',
                            'x', str(self.root / 'bin/library.sh')],
                           env=dict(self.env, LA_LOCAL_FALLBACK_CONFIG=cfg),
                           text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], 'local:Qwen4-35B-A3B-oQ4e-mtp')

    def test_local_member_emits_openai_route_with_api_base(self):
        """0.93.0: _write_fallbacks emits the local member as an openai route + api_base,
        keyless, and after every remote member."""
        cfg = self._local_cfg_fixture()
        text, r = self._write_cfg({'LA_LOCAL_FALLBACK_CONFIG': cfg})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('      model: openai/Qwen4-35B-A3B-oQ4e-mtp', text)
        self.assertIn('      api_base: http://127.0.0.1:8060/v1', text)
        self.assertIn('      api_key: local-fallback', text)
        self.assertGreater(text.index('api_key: local-fallback'),
                           text.index('os.environ/'),
                           'the local member must come after the remote members')

    def test_local_config_reader_refuses_explicit_bad_override(self):
        """An explicitly SET but unreadable LA_LOCAL_FALLBACK_CONFIG exits 3 naming the path
        (repo rule: explicit overrides fail loudly; the default path alone fails open)."""
        helper = self.root / 'bin' / 'local-fallback-config.py'
        r = subprocess.run([sys.executable, str(helper), '--field', 'base_url'],
                           env=dict(self.env, LA_LOCAL_FALLBACK_CONFIG=str(self.root / 'nope.json')),
                           text=True, capture_output=True)
        self.assertEqual(r.returncode, 3)
        self.assertIn('nope.json', r.stderr)
        r2 = subprocess.run([sys.executable, str(helper), '--help'],
                            env=dict(self.env), text=True, capture_output=True)
        self.assertEqual(r2.returncode, 0)

    def test_subagent_ids_are_routed_not_rejected(self):
        """Subagents ask for claude-haiku-5-5 / claude-sonnet-4-6 / ...; before 0.27.0 the proxy
        answered every such id with 400 Invalid model name. A claude-* group now catches them."""
        text, _ = self._write_cfg()
        self.assertEqual(text.count('  - model_name: "claude-*"\n'), 1, text)
        wild = text.split('  - model_name: "claude-*"\n', 1)[1]
        self.assertIn('      model: nvidia_nim/nvidia/nemotron-3-ultra-550b-a55b\n', wild.split('litellm_settings:')[0])
        self.assertIn('enable_thinking: false', wild.split('litellm_settings:')[0])
        # Effort reaches subagents too: the catch-all carries the same params as the spoof ids.
        # The exact spoof ids stay first, so the session itself never routes through the pool.
        self.assertLess(text.index('model_name: claude-opus-5\n'), text.index('model_name: "claude-*"'))

    def test_hybrid_subagent_pool_mixes_models_and_skips_missing_keys(self):
        (self.root / 'keys' / 'groq').unlink()
        text, r = self._write_cfg({'LA_SUBAGENT_ROUTING': 'hybrid',
                                   'LA_SUBAGENT_POOL': 'nvidia:poolside/laguna-xs-2.1, gemini:gemini-3.8-flash,'
                                                       'groq:x/y,bogus,nope:m'})
        pool = text.split('litellm_settings:')[0]
        self.assertEqual(pool.count('  - model_name: "claude-*"\n'), 3, pool)   # session + laguna + gemini
        self.assertIn('      model: nvidia_nim/poolside/laguna-xs-2.1\n', pool)
        self.assertIn('      model: gemini/gemini-3.8-flash\n', pool)
        self.assertIn('      api_key: os.environ/GEMINI_API_KEY\n', pool)
        self.assertNotIn('groq/x/y', pool)
        self.assertIn('skipped (no ~/.api_keys/groq)', r.stderr)
        self.assertIn("'bogus' is not provider:model", r.stderr)
        self.assertIn("provider 'nope' has no route", r.stderr)
        # gemini's key must reach the proxy process; nvidia is the session provider already.
        self.assertIn('POOL=gemini', r.stdout)
        self.assertNotIn('fixture-not-a-real-key', text)

    def test_classifier_routes_to_a_dedicated_model(self):
        text, r = self._write_cfg({'LA_CLASSIFIER_MODEL': 'gemini:gemini-3.8-flash'})
        head = text.split('litellm_settings:')[0]
        for name in ('claude-sonnet-5', 'claude-sonnet-5[1m]'):
            self.assertIn('  - model_name: "%s"\n' % name, head)
        # Exact classifier entries come before the session group, and the session group no longer
        # claims claude-sonnet-5 (two groups under one name would be load-balanced).
        self.assertLess(head.index('model_name: "claude-sonnet-5"'), head.index('model_name: claude-opus-5\n'))
        self.assertNotIn('  - model_name: claude-sonnet-5\n', head)
        self.assertIn('      model: gemini/gemini-3.8-flash\n', head)
        self.assertIn('POOL=gemini', r.stdout, 'the classifier provider key reaches the proxy')

    def test_classifier_without_dedicated_model_uses_session_route(self):
        text, _ = self._write_cfg()
        self.assertIn('  - model_name: claude-sonnet-5\n', text, 'session group still answers the classifier')
        bad, r = self._write_cfg({'LA_CLASSIFIER_MODEL': 'nope'})
        self.assertIn('  - model_name: claude-sonnet-5\n', bad)
        self.assertIn("not provider:model; using the session model", r.stderr)

    def test_same_routing_ignores_pool(self):
        text, r = self._write_cfg({'LA_SUBAGENT_POOL': 'gemini:gemini-3.8-flash'})
        self.assertEqual(text.count('model_name: "claude-*"'), 1)
        self.assertIn('POOL=\n', r.stdout)

    def test_litellm_settings_are_keys_litellm_reads(self):
        """REGRESSION GUARD (0.38.1). `disable_responses_api: true` sat in litellm_settings for weeks
        while LiteLLM never read it, so every openai/ route (zai, siliconflow, llm7, kilo, ...) went to
        the OpenAI Responses API and 404'd on the first prompt. The proxy applies litellm_settings with
        setattr(litellm, key, value), so an unknown key is silently inert: check each one against the
        INSTALLED LiteLLM, and require the switch that keeps /v1/messages on chat/completions."""
        litellm_py = Path.home() / '.local/pipx/venvs/litellm/bin/python'
        if not litellm_py.exists():
            self.skipTest('no pipx litellm venv on this machine')
        text, _ = self._write_cfg(prov='zai', model='glm-5.3')
        m = re.search(r'^litellm_settings:\n((?:[ #].*\n|\n)*)', text, re.M)
        assert m is not None, "no litellm_settings block in the generated proxy config"
        block = m.group(1)
        keys = re.findall(r'^  ([a-z_]+):', block, re.M)
        self.assertIn('use_chat_completions_url_for_anthropic_messages', keys, text)
        r = subprocess.run([str(litellm_py), '-c',
                            'import sys, litellm; print(",".join(k for k in sys.argv[1:] if not hasattr(litellm, k)))',
                            *keys], text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '', 'litellm_settings keys LiteLLM does not read: ' + r.stdout)
        m = re.search(r'^router_settings:\n((?:[ #].*\n|\n)*)', text, re.M)
        assert m is not None, "no router_settings block in the generated proxy config"
        router = m.group(1)
        rkeys = re.findall(r'^  ([a-z_]+):', router, re.M)
        self.assertIn('disable_cooldowns', rkeys, 'a cooldown hides the real upstream error')
        r = subprocess.run([str(litellm_py), '-c',
                            'import sys, inspect; from litellm import Router; '
                            'p = inspect.signature(Router.__init__).parameters; '
                            'print(",".join(k for k in sys.argv[1:] if k not in p))', *rkeys],
                           text=True, capture_output=True)
        self.assertEqual(r.stdout.strip(), '', 'router_settings keys Router does not take: ' + r.stdout)

    def test_stop_never_touches_a_proxy_whose_session_is_alive(self):
        """INCIDENT 2026-10-20 00:38 UTC. A testing session ran `remote-session.sh --stop`, which
        stopped EVERY proxy of ours -- including the one serving a healthy all-night NVIDIA GLM
        session. The next probe reused the freed port with a Mistral config, so that session's
        requests went to Mistral and died on Mistral's 429. --stop now stops only ORPHANED proxies
        (owner pid recorded at launch and no longer running); --stop <port> is the explicit form,
        and it too refuses while the owner lives unless --force."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        live_owner = subprocess.Popen(['sleep', '120'])
        self.addCleanup(live_owner.kill)
        procs = {}
        for port, owner in ((4146, str(live_owner.pid)), (4147, '999999'), (4148, None)):
            (rundir / f'proxy-{port}.yaml').write_text('model_list: []\n')
            # A process whose command line names litellm and proxy-<port>.yaml (= _is_our_proxy).
            p = subprocess.Popen(['bash', '-c', 'exec -a litellm sleep 120', 'x',
                                  '--config', str(rundir / f'proxy-{port}.yaml')])
            self.addCleanup(p.kill)
            procs[port] = p
            (rundir / f'proxy-{port}.pid').write_text(str(p.pid))
            if owner:
                (rundir / f'proxy-{port}.owner').write_text(owner)

        def stop(*args):
            return subprocess.run(['bash', '-c', 'source "$1"; shift; _is_our_proxy() { kill -0 "$1" 2>/dev/null; }; '
                                   'stop_proxy "$@"', 'x', str(self.root / 'bin/library.sh'), *args],
                                  env=self.env, text=True, capture_output=True)

        r = stop()
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.3)
        self.assertIsNone(procs[4146].poll(), 'a proxy whose session is alive must survive --stop')
        self.assertIn('4146', r.stdout + r.stderr, 'say which proxy was kept and why')
        self.assertIsNotNone(procs[4147].poll(), 'an orphan (owner gone) is stopped')
        self.assertIsNone(procs[4148].poll(), 'no owner record: unknown, so it is kept, not guessed')
        # 2026-12-21 outage: band kills were audit-invisible (stop output dies with the
        # session, the reaper pipes to /dev/null) and 15 pidless corpses took an afternoon
        # to reconstruct. Every kill/record-clear leaves a dated tombstone in stops.log.
        stops = (rundir / 'stops.log').read_text()
        self.assertIn('port=4147', stops, 'the orphan kill is tombstoned')
        self.assertIn('reason=orphan-sweep', stops)
        self.assertNotIn('port=4146', stops, 'a kept proxy is not tombstoned')
        self.assertNotIn('port=4148', stops, 'a kept unknown is not tombstoned')

        r = stop('4146')
        time.sleep(0.3)
        self.assertIsNone(procs[4146].poll(), '--stop <port> also refuses while the owner lives')
        self.assertIn('--force', r.stdout + r.stderr)
        stop('4146', '--force')
        time.sleep(0.3)
        self.assertIsNotNone(procs[4146].poll())
        stops = (rundir / 'stops.log').read_text()
        self.assertIn('port=4146', stops, 'the forced kill is tombstoned too')
        self.assertIn('reason=force', stops)

    def test_port_attached_treats_a_failed_ps_read_as_attached(self):
        """2026-12-21 outage: under load `ps -Eww` can fail; an empty read for a LIVE pid must
        count as attached (fail-safe). The allocator's reclaim path reads 'no session attached'
        from that blind spot and killed live sessions' proxies — pidless corpses, waypoint
        free-agents-dead-proxy-rescue."""
        live = subprocess.Popen(['sleep', '120'])
        self.addCleanup(live.kill)
        lib = str(self.root / 'bin/library.sh')

        def attached():
            r = subprocess.run(['bash', '-c', 'source "$1"; _port_attached 4199', 'x', lib],
                               env=self.env, text=True, capture_output=True)
            return r.returncode

        self.stub('pgrep', f'#!/bin/sh\necho {live.pid}\n')
        self.stub('ps', '#!/bin/sh\nexit 1\n')     # ps fails (load): a blind spot
        self.assertEqual(attached(), 0, 'a failed ps read must count as attached, never reclaim on it')
        self.stub('ps', '#!/bin/sh\necho "ANTHROPIC_BASE_URL=http://127.0.0.1:9999"\n')
        self.assertEqual(attached(), 1, 'a live claude whose env names another port is not attached')

    def test_stop_reaches_a_pidless_listener(self):
        """2026-12-21: the flap left a LISTENING proxy with no pid record (an earlier kill
        removed its pidfile); --stop <port> iterates pidfiles and could not see the port at
        all — the orphan sat unstoppable for hours. Without --force a pidless listener is
        kept (unknown is not orphaned); with --force the listener is stopped after its
        command line identifies it as one of ours."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        (rundir / 'proxy-4155.yaml').write_text('model_list: []\n')
        # A listening proxy with NO pid file and NO owner record — the flap's signature.
        # 2026-12-22 review: the fixture's REAL command line must carry litellm + the config
        # path, and the real _is_our_proxy_cmd must run (an earlier version stubbed it away
        # and spawned `litellm 120`, so the identity check was never exercised).
        p = self._fake_litellm(rundir, 4155)
        # The fixture stubs lsof to "no listeners anywhere"; this port's listener must be
        # visible to the fallback, exactly as it is on the real box.
        self._stub_lsof(4155, listeners=[p.pid])

        r = self._stop('4155')
        self.assertIn('no pid record', r.stdout + r.stderr, 'say WHY the pidless listener was kept')
        self.assertIsNone(p.poll(), 'pidless listener is kept without --force')
        r = self._stop('4155', '--force')
        self.assertIn('4155', r.stdout + r.stderr)
        time.sleep(0.3)
        self.assertIsNotNone(p.poll(), 'forced stop reaches a pidless listener')
        stops = (rundir / 'stops.log').read_text()
        self.assertIn('port=4155', stops)
        self.assertIn('pidless', stops)

    def test_pidless_rescue_kills_the_listener_not_a_client(self):
        """2026-12-22 review F3: `lsof -ti tcp:<port>` also lists CLIENT sockets (a live
        session's connection to the proxy). The rescue must pick the LISTENER, never act on
        whichever pid lsof happens to print first."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        listener = self._fake_litellm(rundir, 4156)
        client = subprocess.Popen(['sleep', '120'])
        self.addCleanup(client.kill)
        self._stub_lsof(4156, listeners=[listener.pid], clients=[client.pid])
        self._stop('4156', '--force')
        time.sleep(0.3)
        self.assertIsNotNone(listener.poll(), 'the pidless listener is stopped')
        self.assertIsNone(client.poll(), 'a client of the port is never killed')

    def test_forced_stop_of_a_tracked_proxy_does_not_rerun_the_pidless_rescue(self):
        """2026-12-22 review F2: the pidfile loop removes the pidfile on its kill; a SIGTERM-slow
        proxy is still listening right after, so the pidless rescue fired a SECOND kill and wrote
        a false 'force-pidless' tombstone for a proxy that had a record all along."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        p = self._fake_litellm(rundir, 4157, ignore_term=True)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(p.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        (rundir / 'proxy-4157.pid').write_text(f'{p.pid} {start}\n')
        self._stub_lsof(4157, listeners=[p.pid])
        r = self._stop('4157', '--force')
        out = r.stdout + r.stderr
        self.assertEqual(out.count('stopped'), 1, out)
        self.assertNotIn('pidless', (rundir / 'stops.log').read_text())

    def test_stop_keeps_the_records_when_the_process_read_is_blind(self):
        """2026-12-22: a FAILED ps read (load, sandbox) on a LIVE proxy made _is_our_proxy say
        'not ours', so stop_proxy cleared its pid record — manufacturing exactly the pidless
        corpses of the 2026-12-21 outage. A blind read is 'unknown': keep the records."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        p = self._fake_litellm(rundir, 4158)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(p.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        self.assertTrue(start, 'precondition: the real ps reads a start time')
        (rundir / 'proxy-4158.pid').write_text(f'{p.pid} {start}\n')
        self._stub_lsof(4158, listeners=[p.pid])
        self.stub('ps', '#!/bin/sh\ncase "$*" in *lstart*|*command=*) exit 1;; esac\nexec /bin/ps "$@"\n')
        r = self._stop('4158', '--force')
        self.assertTrue((rundir / 'proxy-4158.pid').exists(), 'a blind read must not clear the record')
        self.assertIsNone(p.poll(), 'a blind read must not kill')
        self.assertIn('4158', r.stdout + r.stderr, 'say why the proxy was kept')

    def test_exit_trap_keeps_the_records_on_a_blind_read(self):
        """2026-12-22 (coordinator, verified at 4e573da5): stop_one_proxy gated the KILL on
        _is_our_proxy but ran _tombstone + the record removal UNCONDITIONALLY — on a blind
        read (rc 2: pid alive, ps unreadable) the exit trap deleted the records of a proxy
        that may still run, the exact pidless corpse e84856b8 meant to prevent (its commit
        message's claim that the exit-trap caller 'already acts only on rc 0' was wrong).
        rc 2 keeps the records and says why; rc 1 still clears."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        p = self._fake_litellm(rundir, 4162)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(p.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        self.assertTrue(start, 'precondition: the real ps reads a start time')
        # the pid record the launcher writes ("pid start"): without it _is_our_proxy returns 1
        # (no content) before ps is ever read, and the rc-2 branch under test never runs
        (rundir / 'proxy-4162.pid').write_text(f'{p.pid} {start}\n')
        self.stub('ps', '#!/bin/sh\ncase "$*" in *lstart*|*command=*) exit 1;; esac\nexec /bin/ps "$@"\n')
        r = subprocess.run(['bash', '-c',
                            'source "$1"; echo "$$ $(_proc_start $$)" > "$2/proxy-4162.owner"; '
                            'stop_one_proxy 4162',
                            'x', str(self.root / 'bin/library.sh'), str(rundir)],
                           env=self.env, text=True, capture_output=True)
        self.assertTrue((rundir / 'proxy-4162.pid').exists(),
                        f'a blind read must not clear the pid record\nrc={r.returncode} '
                        f'dir={sorted(x.name for x in rundir.iterdir())}\n'
                        f'stdout={r.stdout!r}\nstderr={r.stderr[-1500:]!r}')
        self.assertIsNone(p.poll(), 'a blind read must not kill')
        self.assertNotIn('exit-trap', (rundir / 'stops.log').read_text()
                         if (rundir / 'stops.log').exists() else '',
                         'no tombstone for a proxy whose state is unknown')
        self.assertIn('blind', r.stdout + r.stderr, 'say why the records were kept')

    def test_port_attached_ignores_a_claude_pid_that_already_exited(self):
        """2026-12-22 review F1: a claude pid listed by pgrep that exits before its ps read is
        GONE, not a blind spot; counting it as attached made a dead proxy's port unreclaimable."""
        gone = subprocess.Popen(['true'])
        gone.wait()
        self.stub('pgrep', f'#!/bin/sh\necho {gone.pid}\n')
        r = subprocess.run(['bash', '-c', 'source "$1"; _port_attached 4159; echo rc=$?', 'x',
                            str(self.root / 'bin/library.sh')],
                           env=self.env, text=True, capture_output=True)
        self.assertEqual(r.stdout.strip(), 'rc=1', r.stdout + r.stderr)

    def _fake_litellm(self, rundir, port, ignore_term=False):
        # A process whose REAL command line carries what _is_our_proxy(_cmd) matches.
        code = ('import signal,time\n'
                + ('signal.signal(signal.SIGTERM, signal.SIG_IGN)\n' if ignore_term else '')
                + 'time.sleep(120)')
        (rundir / f'proxy-{port}.yaml').write_text('model_list: []\n')
        p = subprocess.Popen([sys.executable, '-c', code, 'litellm', '--config',
                              str(rundir / f'proxy-{port}.yaml')])
        self.addCleanup(p.kill)
        return p

    def _stub_lsof(self, port, listeners=(), clients=()):
        # `-sTCP:LISTEN` narrows to listeners, as the real lsof does; without it, clients come FIRST.
        lst = ' '.join(map(str, listeners))
        allp = ' '.join(map(str, [*clients, *listeners]))
        self.stub('lsof', '#!/bin/sh\n'
                  f'case " $* " in *" tcp:{port} "*) ;; *) exit 1;; esac\n'
                  f'case " $* " in *" -sTCP:LISTEN "*) set -- {lst};; *) set -- {allp};; esac\n'
                  '[ $# -gt 0 ] || exit 1\nfor p; do echo "$p"; done\n')

    def _stop(self, *args):
        return subprocess.run(['bash', '-c', 'source "$1"; shift; stop_proxy "$@"', 'x',
                               str(self.root / 'bin/library.sh'), *args],
                              env=self.env, text=True, capture_output=True)

    def test_free_port_skips_a_port_whose_session_is_alive(self):
        """Second half of the 2026-10-20 incident: once a session's proxy is gone, its port must
        not be handed to a NEW proxy (another provider) while that session still points at it."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        owner = subprocess.Popen(['sleep', '120'])
        self.addCleanup(owner.kill)
        self.stub('lsof', '#!/bin/sh\nexit 1\n')                     # every port looks free
        p0 = int(self.env['LA_REMOTE_PROXY_PORT_MIN'])               # first port of the pinned band
        def port(owner_line):
            (rundir / f'proxy-{p0}.owner').write_text(owner_line)
            r = subprocess.run(['bash', '-c', 'source "$1"; free_port', 'x', str(self.root / 'bin/library.sh')],
                               env=self.env, text=True, capture_output=True)
            return r.stdout.strip()
        # The owner line exactly as the launcher writes it (_proc_start), not a re-derivation.
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(owner.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        self.assertTrue(start)
        self.assertEqual(port(f'{owner.pid} {start}'), str(p0 + 1), f'live owner: {p0} is reserved')
        self.assertEqual(port('999999 x'), str(p0), f'dead owner: {p0} is free again')

    # ---- INCIDENT 2026-11-27: three same-second launches (nemotron, mistral-large4, glm53) all
    # got port 4144 — free_port() checked the port, but the owner record that reserves it was
    # written seconds later, after the proxy spawned. Two launchers' own proxies failed to bind,
    # their readiness probe accepted the THIRD one's answer, and two sessions ran GLM under
    # Nemotron / Le Chonk banners. Each EXIT trap would then have killed that shared proxy.

    def test_parallel_free_port_callers_get_distinct_claimed_ports(self):
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        self.stub('lsof', '#!/bin/sh\nexit 1\n')                     # every port looks free
        # Each caller holds its claim (stays alive) until ALL have answered — a barrier, never a
        # fixed sleep: on a loaded box the serialized lock queue outlasts any fixed hold, and a
        # caller that has EXITED rightly frees its port (measured 2026-11-27: a 3-4 s hold read
        # as duplicates that were correct reuse of a dead owner's port).
        release = self.root / 'release'
        script = ('source "$1"; p=$(free_port) || exit 1; echo "$p"; '
                  'for _ in $(seq 1 900); do [ -e "$2" ] && exit 0; sleep 0.1; done')
        errs = [open(self.root / f'err.{i}', 'w') for i in range(4)]
        for e in errs:
            self.addCleanup(e.close)
        procs = [subprocess.Popen(['bash', '-c', script, 'x', str(self.root / 'bin/library.sh'),
                                   str(release)], env=self.env, text=True,
                                  stdout=subprocess.PIPE, stderr=e) for e in errs]
        ports = [p.stdout.readline().strip() for p in procs]        # every claimant still alive here
        release.touch()
        for p in procs:
            p.communicate(timeout=120)
        self.assertTrue(all(ports), f'every caller got a port: {ports} '
                                    f'{[(self.root / f"err.{i}").read_text()[-300:] for i in range(4)]}')
        self.assertEqual(len(set(ports)), 4, f'concurrent callers must get DISTINCT ports: {ports}')
        for port, p in zip(ports, procs):
            owner = (rundir / f'proxy-{port}.owner').read_text().split()[0]
            self.assertEqual(owner, str(p.pid), 'the claim is written by free_port, naming its caller')

    def test_port_lock_held_by_a_live_launcher_fails_loudly_within_a_wall_clock_cap(self):
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        lib = str(self.root / 'bin/library.sh')
        holder = subprocess.Popen(['sleep', '120'])                 # a launcher stuck in the section
        self.addCleanup(holder.kill)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x', lib, str(holder.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        lock = rundir / '.port-alloc.lock'
        lock.write_text(f'{holder.pid} {start}\n')   # 0.67.0: the lock is a FILE (noclobber create)
        def free_port(wait):
            t0 = time.monotonic()
            r = subprocess.run(['bash', '-c', 'source "$1"; free_port', 'x', lib],
                               env=dict(self.env, LA_PORT_LOCK_WAIT_S=wait), text=True,
                               capture_output=True, timeout=120)
            return r, time.monotonic() - t0
        r, took = free_port('2')
        self.assertNotEqual(r.returncode, 0, 'a live holder is never broken')
        self.assertIn('port-allocation lock', r.stderr)
        self.assertIn(str(holder.pid), r.stderr, 'name the launcher that holds the lock')
        self.assertLess(took, 15, f'the cap is wall-clock seconds, not loop iterations (took {took:.1f}s)')
        r, _ = free_port('two')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('LA_PORT_LOCK_WAIT_S', r.stderr, 'a set-but-invalid override fails loudly, naming it')
        # planted positive: a lock whose holder DIED is broken and allocation proceeds
        lock.write_text('999999 x\n')
        r, _ = free_port('2')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout.strip(), r'^241[45]\d$')               # inside the pinned 24141-24150 band

    def test_ready_refuses_a_port_answered_by_another_proxy(self):
        # a real foreign listener; curl is stubbed to "answer", like any live proxy would
        foreign = subprocess.Popen([sys.executable, '-c',
                                    'import socket,time; s=socket.socket(); s.bind(("127.0.0.1", 0)); '
                                    's.listen(); print(s.getsockname()[1], flush=True); time.sleep(60)'],
                                   stdout=subprocess.PIPE, text=True)
        self.addCleanup(foreign.kill)
        port = foreign.stdout.readline().strip()
        ours = subprocess.Popen(['sleep', '60'])                    # our child: alive, NOT listening
        self.addCleanup(ours.kill)
        def ready(pid):
            return subprocess.run(['bash', '-c', 'source "$1"; _wait_proxy_ready "$2" "$3" 3', 'x',
                                   str(self.root / 'bin/library.sh'), port, str(pid)],
                                  env=self.env, text=True, capture_output=True, timeout=60)
        r = ready(ours.pid)
        self.assertNotEqual(r.returncode, 0, 'another process answering on the port is not OUR proxy')
        self.assertIn(str(foreign.pid), r.stderr, 'name the process that holds the port')
        self.assertEqual(ready(foreign.pid).returncode, 0, 'planted positive: our own listener is ready')

    def test_teardown_leaves_a_proxy_owned_by_another_session(self):
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        lib = str(self.root / 'bin/library.sh')
        other = subprocess.Popen(['sleep', '120'])                  # the session that owns the proxy
        self.addCleanup(other.kill)
        proxy = subprocess.Popen(['sleep', '120'])
        self.addCleanup(proxy.kill)
        (rundir / 'proxy-4144.pid').write_text(str(proxy.pid))
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x', lib, str(other.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        self.assertTrue(start)
        (rundir / 'proxy-4144.owner').write_text(f'{other.pid} {start}\n')
        stub_ours = '_is_our_proxy() { kill -0 "${1%% *}" 2>/dev/null; }; '
        r = subprocess.run(['bash', '-c', 'source "$1"; ' + stub_ours + 'stop_one_proxy 4144', 'x', lib],
                           env=self.env, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.3)
        self.assertIsNone(proxy.poll(), "this run's teardown must not stop another session's proxy")
        self.assertTrue((rundir / 'proxy-4144.owner').exists(), 'and must keep its owner record')
        self.assertIn(str(other.pid), r.stdout + r.stderr, 'say whose proxy was left running')
        # planted positive: when THIS run owns the proxy, teardown still stops it
        r = subprocess.run(['bash', '-c', 'source "$1"; echo "$$ $(_proc_start $$)" > "$2"; ' + stub_ours +
                            'stop_one_proxy 4144', 'x', lib, str(rundir / 'proxy-4144.owner')],
                           env=self.env, text=True, capture_output=True)
        time.sleep(0.3)
        self.assertIsNotNone(proxy.poll(), 'the owning run still stops its own proxy')

    def test_recycled_owner_pid_counts_as_gone(self):
        """A session closed hours ago may have its pid reused by an unrelated process. The owner
        record carries the launcher's START TIME too, so a live pid with another start time is
        not the owner, and its proxy is an orphan."""
        rundir = self.root / 'local-agents-remote'
        rundir.mkdir(exist_ok=True)
        stranger = subprocess.Popen(['sleep', '120'])        # alive, but not the launcher
        self.addCleanup(stranger.kill)
        (rundir / 'proxy-4149.yaml').write_text('model_list: []\n')
        p = subprocess.Popen(['bash', '-c', 'exec -a litellm sleep 120', 'x',
                              '--config', str(rundir / 'proxy-4149.yaml')])
        self.addCleanup(p.kill)
        (rundir / 'proxy-4149.pid').write_text(str(p.pid))
        (rundir / 'proxy-4149.owner').write_text(f'{stranger.pid} Mo._1_Jan_00:00:00_2024\n')
        r = subprocess.run(['bash', '-c', 'source "$1"; _is_our_proxy() { kill -0 "$1" 2>/dev/null; }; stop_proxy',
                            'x', str(self.root / 'bin/library.sh')], env=self.env, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.3)
        self.assertIsNotNone(p.poll(), 'pid alive but start time differs: the owner is gone')
        self.assertIsNone(stranger.poll(), 'the unrelated process itself is never touched')
        # And the real owner format round-trips: a record written by _proc_start matches itself.
        r = subprocess.run(['bash', '-c', 'source "$1"; _owner_alive "$$ $(_proc_start $$)" && echo ALIVE',
                            'x', str(self.root / 'bin/library.sh')], env=self.env, text=True, capture_output=True)
        self.assertIn('ALIVE', r.stdout, r.stderr)

    def _native_cfg(self, prov, model, mode):
        shutil.copy2(ROOT / 'bin/anthropic-route.py', self.root / 'bin/anthropic-route.py')
        cfg = self.root / 'proxy-native.yaml'
        cfg.unlink(missing_ok=True)
        r = subprocess.run(['bash', '-c', 'source "$1"; _decide_native_route "$3" "$4"; '
                            'write_proxy_config "$2" "$3" "$4" false high; echo "PT=${LA_PASSTHROUGH_MODELS:-}"',
                            'x', str(self.root / 'bin/library.sh'), str(cfg), prov, model],
                           env=dict(self.env, LA_REMOTE_ANTHROPIC=mode,
                                    LA_ANTHROPIC_ROUTE_CACHE=str(self.root / 'route.json')),
                           text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return cfg.read_text(), r.stdout

    def test_native_anthropic_lane_forwards_untranslated(self):
        """0.38.1: a provider with anthropic_base, for a model the probe accepted, gets a
        passthrough deployment: native base, supported_endpoints, and NO reasoning_effort mapping
        (effort travels as Claude Code's own output_config.effort)."""
        text, out = self._native_cfg('openrouter', 'openrouter/free', 'on')
        session = text.split('litellm_settings:')[0]
        self.assertIn('      model: openai/openrouter/free\n', session)
        self.assertIn('      api_base: https://openrouter.ai/api\n', session)
        self.assertEqual(session.count('      supported_endpoints: ["/v1/messages"]\n'), self.spoof_id_count)
        self.assertNotIn('reasoning_effort', session)
        self.assertIn('PT=openrouter/free', out, 'the hook must learn which ids to declare reasoning-capable')

    def test_chat_lane_when_native_is_off_or_absent(self):
        text, out = self._native_cfg('openrouter', 'openrouter/free', 'off')
        self.assertNotIn('supported_endpoints', text)
        self.assertIn('      model: openrouter/openrouter/free\n', text)
        self.assertIn('reasoning_effort: high', text)
        self.assertIn('PT=\n', out)
        # groq has no anthropic_base: forcing native changes nothing.
        text, _ = self._native_cfg('groq', 'openai/gpt-oss-120b', 'on')
        self.assertNotIn('supported_endpoints', text)

    def test_proxy_hooks_registered_and_linked_next_to_config(self):
        """The callback must be importable from the CONFIG's directory, since that is where
        LiteLLM looks; a callbacks line without the module beside it kills proxy startup."""
        shutil.copy2(ROOT / 'bin/la_proxy_hooks.py', self.root / 'bin/la_proxy_hooks.py')
        rundir = self.root / 'run'
        rundir.mkdir()
        cfg = rundir / 'proxy-4150.yaml'

        def write(extra_env=None):
            cfg.unlink(missing_ok=True)
            (rundir / 'la_proxy_hooks.py').unlink(missing_ok=True)
            return subprocess.run(
                ['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5" "$6"',
                 'config', str(self.root / 'bin/library.sh'), str(cfg),
                 'nvidia', 'nvidia/nemotron-3-ultra-550b-a55b', 'false', 'high'],
                env=dict(self.env, **(extra_env or {})), text=True, capture_output=True)

        result = write()
        self.assertEqual(result.returncode, 0, result.stderr)
        text = cfg.read_text()
        self.assertIn('  callbacks: [la_proxy_hooks.proxy_hooks]\n', text)
        # The callbacks key must sit INSIDE litellm_settings, not under general_settings.
        self.assertLess(text.index('litellm_settings:'), text.index('callbacks:'))
        self.assertLess(text.index('callbacks:'), text.index('general_settings:'))
        link = rundir / 'la_proxy_hooks.py'
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), (self.root / 'bin/la_proxy_hooks.py').resolve())
        # Thinking IS disabled by default for Nemotron (thinking='false').
        # Effort no longer flips thinking on; only -thinking suffix does.
        # Count only in the primary block — fallbacks carry their own per-model params.
        self.assertEqual(self._primary(text).count('        enable_thinking: false\n'),
                         self.spoof_id_count)

        result = write({'LA_REMOTE_PROXY_HOOKS': '0'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('callbacks:', cfg.read_text())
        self.assertIn('proxy hooks DISABLED', result.stderr)

    def test_effort_reaches_the_request_body_per_model_family(self):
        """An effort choice must land in the PROXY CONFIG, not only on the claude CLI.

        REGRESSION GUARD. The effort picker passed `--effort` to `claude`, which is an
        Anthropic-side flag: the request was proxied to a third-party provider that never
        saw it, so every level behaved identically. Effort has to travel in the request
        body, and the field is per-family (NVIDIA Nemotron gates on enable_thinking; the
        OpenAI-compatible spelling is reasoning_effort, which takes only low/medium/high).
        """
        def write(provider, model, effort, thinking='false'):
            cfg = self.root / 'proxy.yaml'
            cfg.unlink(missing_ok=True)
            result = subprocess.run(
                ['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5" "$6"',
                 'config', str(self.root / 'bin/library.sh'), str(cfg),
                 provider, model, thinking, effort],
                env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return cfg.read_text()

        # Nemotron: thinking is controlled by -thinking suffix, NOT effort.
        # With no -thinking suffix, thinking defaults to false regardless of effort.
        ultra = 'nvidia/nemotron-3-ultra-550b-a55b'
        text = write('nvidia', ultra, 'high')
        self.assertEqual(self._primary(text).count('        enable_thinking: false\n'), self.spoof_id_count)
        self.assertNotIn('reasoning_effort', self._primary(text),
                         'Nemotron does not accept reasoning_effort; sending it is the bug')
        # With -thinking suffix, thinking is explicitly enabled.
        text = write('nvidia', ultra, 'high', 'true')
        self.assertEqual(self._primary(text).count('        enable_thinking: true\n'), self.spoof_id_count)
        self.assertNotIn('reasoning_effort', self._primary(text))
        text = write('nvidia', ultra, '')
        self.assertEqual(self._primary(text).count('        enable_thinking: false\n'),
                         self.spoof_id_count)

        # NO per-deployment max_tokens, at any effort. 0.21.5 wrote one per effort level
        # (65536/131072/262144); it never reached the provider, because Claude Code sends
        # max_tokens on every request and LiteLLM lets the request's value win. A stale line
        # here reads as a working effort->budget mapping while doing nothing -- see
        # test_output_ceiling_reaches_claude_and_is_not_overridden_by_effort for the real knob.
        for level in ('', 'low', 'medium', 'high', 'xhigh', 'max'):
            for thinking in ('false', 'true'):
                with self.subTest(effort=level, thinking=thinking):
                    self.assertNotIn('max_tokens', write('nvidia', ultra, level, thinking))

        # One BadRequest retry, so a provider that 400s on the output ceiling is retried at the
        # cap la_proxy_hooks.py learned from that 400 instead of failing the turn.
        self.assertIn('router_settings:\n  retry_policy:\n    BadRequestErrorRetries: 1\n',
                      write('groq', 'qwen/qwen3.8-27b', ''))

        # A non-Nemotron NVIDIA model DOES take the OpenAI-compatible field.
        text = write('nvidia', 'nvidia/gpt-oss-20b', 'high')
        self.assertEqual(self._primary(text).count('      reasoning_effort: high\n'), self.spoof_id_count)

        # Claude Code offers five levels; the OpenAI field accepts three.
        for level, expected in (('low', 'low'), ('medium', 'medium'),
                                ('high', 'high'), ('xhigh', 'high'), ('max', 'high')):
            with self.subTest(level=level):
                text = write('groq', 'some/model', level)
                self.assertEqual(text.count('      reasoning_effort: ' + expected + '\n'), self.spoof_id_count,
                                 level + ' must map to ' + expected)

        # No effort chosen => no reasoning_effort at all (provider default stands).
        self.assertNotIn('reasoning_effort', write('groq', 'some/model', ''))

        # GLM is the measured exception (2026-10-13): enable_thinking is inert on NIM GLM,
        # so with no explicit effort the alias variant itself supplies the default --
        # reasoning_effort low for the base alias, high for -thinking -- and an explicit
        # --effort still wins over the alias default.
        for thinking, expected in (('false', 'low'), ('true', 'high')):
            with self.subTest(glm_default=thinking):
                text = write('nvidia', 'z-ai/glm-5.3', '', thinking)
                self.assertNotIn('enable_thinking', self._primary(text))
                self.assertEqual(self._primary(text).count('      reasoning_effort: ' + expected + '\n'),
                                 self.spoof_id_count)
        text = write('nvidia', 'z-ai/glm-5.3', 'medium', 'true')
        self.assertEqual(self._primary(text).count('      reasoning_effort: medium\n'), self.spoof_id_count)

        # An unknown level is refused loudly, not silently written into the config.
        cfg = self.root / 'proxy.yaml'
        cfg.unlink(missing_ok=True)
        result = subprocess.run(
            ['bash', '-c', 'source "$1"; write_proxy_config "$2" "$3" "$4" "$5" "$6"',
             'config', str(self.root / 'bin/library.sh'), str(cfg),
             'groq', 'some/model', 'false', 'bogus'],
            env=self.env, text=True, capture_output=True)
        self.assertIn('unknown effort', result.stderr)
        self.assertNotIn('reasoning_effort', cfg.read_text())

    def test_dynamic_models_validation_and_retired_github(self):
        # Build a provider->alias map from the fixture roster
        roster_result = subprocess.run(['bash', '-c', 'source "$1"; printf "%s\n" "${LA_REMOTE_AGENTS[@]}"',
                                        'roster', str(self.root / 'config/remote-agents.sh')],
                                       env=self.env, text=True, capture_output=True, check=True)
        provider_to_alias = {}
        for row in roster_result.stdout.splitlines():
            parts = row.split('|')
            if len(parts) >= 2:
                alias, provider = parts[0], parts[1]
                if provider not in provider_to_alias:
                    provider_to_alias[provider] = alias
        for provider in NEW_ROUTES:
            alias = provider_to_alias.get(provider, provider)
            with self.subTest(provider=provider):
                self.assertEqual(self.run_cli('--dry-run', alias).returncode, 2)
                good = self.run_cli('--dry-run', alias, '--remote-model', 'vendor/model:free')
                self.assertEqual(good.returncode, 0, good.stderr)
                self.assertIn('do not assume free', good.stdout)
                for invalid in ('', 'model\napi_key: evil', 'model with spaces', '-option'):
                    self.assertEqual(self.run_cli('--dry-run', alias, '--remote-model', invalid).returncode, 2)
                (self.root / 'keys' / provider).unlink()
                self.assertEqual(self.run_cli('--dry-run', provider, '--remote-model', 'vendor/model').returncode, 1)
        for args in (('--dry-run', 'github-models'), ('--verify', 'github-models'), ('--models', 'github-models')):
            result = self.run_cli(*args)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn('retired', result.stderr)
        self.assertFalse((self.root / 'curl-argv').exists())
        key_list = subprocess.run(['bash', str(self.root / 'bin/remote-keys.sh'), '--list'],
                                  env=self.env, text=True, capture_output=True, check=True)
        self.assertNotIn('github', key_list.stdout.lower())
        self.assertTrue((self.root / 'keys/github-models').exists())
        overridden = self.run_cli('--dry-run', 'openrouter-free', '--remote-model', 'vendor/paid')
        self.assertEqual(overridden.returncode, 0)
        self.assertIn('do not assume free', overridden.stdout)
        self.assertNotIn('renewing free allocation', overridden.stdout)
        self.env['CATALOG'] = json.dumps({'data': [{'id': 'vendor/paid'}]})
        verified = self.run_cli('--verify', 'openrouter-free', '--remote-model', 'vendor/paid')
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertIn('tier       : unknown', verified.stdout)

    def test_dynamic_catalog_models_and_manual_only_routes(self):
        # Build a provider->alias map from the fixture roster
        roster_result = subprocess.run(['bash', '-c', 'source "$1"; printf "%s\n" "${LA_REMOTE_AGENTS[@]}"',
                                        'roster', str(self.root / 'config/remote-agents.sh')],
                                       env=self.env, text=True, capture_output=True, check=True)
        provider_to_alias = {}
        for row in roster_result.stdout.splitlines():
            parts = row.split('|')
            if len(parts) >= 2:
                alias, provider = parts[0], parts[1]
                if provider not in provider_to_alias:
                    provider_to_alias[provider] = alias
        self.env['CATALOG'] = json.dumps({'data': [{'id': 'vendor/model'}, {'id': 'vendor/model2'}]})
        for provider in NEW_ROUTES.keys() - {'modelscope'}:
            alias = provider_to_alias.get(provider, provider)
            with self.subTest(provider=provider):
                result = self.run_cli('--models', alias)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('vendor/model2', result.stdout)
                argv = json.loads((self.root / 'curl-argv').read_text())
                endpoint = NEW_ROUTES[provider][1] + '/models'
                if provider == 'siliconflow':
                    endpoint += '?type=text'
                self.assertIn(endpoint, argv)
                verified = self.run_cli('--verify', alias, '--remote-model', 'vendor/model')
                self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        for provider in ('modelscope',):
            alias = provider_to_alias.get(provider, provider)
            result = self.run_cli('--models', alias)
            self.assertEqual(result.returncode, 2)
            self.assertIn('--remote-model', result.stderr)

    def test_nvidia_catalog_fetch_is_complete_and_auth_stays_out_of_argv(self):
        """0.59.9 review pin (fetch layer): _catalog_request must GET the registry's full catalog
        URL — no pagination params, the whole body goes to the parser — with --fail so an error
        body is a loud failure, and the API key only via --config stdin, never in argv."""
        self.env['CATALOG'] = json.dumps({'object': 'list',
                                          'data': [{'id': 'vendor/m1', 'type': 'chat'}]})
        r = self.run_cli('--models', 'nvidia-mistral-large4')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('vendor/m1', r.stdout)
        argv = json.loads((self.root / 'curl-argv').read_text())
        self.assertIn('--fail', argv)
        self.assertIn('--config', argv)
        url = next(a for a in argv if a.startswith('https://'))
        self.assertEqual(url, 'https://integrate.api.nvidia.com/v1/models',
                         'the whole catalog is fetched; no page/per_page truncation')
        self.assertNotIn('fixture-not-a-real-key', json.dumps(argv),
                         'the credential must travel via --config stdin, never argv')
        # an HTTP error must fail loudly, not parse as an empty catalog
        self.env['CURL_CODE'] = '500'
        r2 = self.run_cli('--models', 'nvidia-mistral-large4')
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn('catalog request failed', r2.stderr)

    def test_catalog_prices_capabilities_and_invalid_records(self):
        self.env['CATALOG'] = json.dumps({'data': [
            {'id': 'free-model', 'pricing': {'prompt': '0', 'completion': '0'}, 'tools_calling': True},
            {'id': 'paid-model', 'tier': 'pro', 'pricing': {'input': 5}},
            {'id': 'image-model', 'model_type': 'image'},
            {'id': 'no-tools', 'capabilities': {'function_calling': False}},
            {'id': 'no-tool-parameter', 'supported_parameters': ['temperature']},
            {'id': 'embedding-model', 'type': 'embedding'},
        ]})
        result = self.run_cli('--models', 'llm7')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"prompt": "0"', result.stdout)
        self.assertIn('"tier": "pro"', result.stdout)
        self.assertIn('"tools": "unknown"', result.stdout)
        self.assertNotIn('image-model', result.stdout)
        self.assertNotIn('no-tools', result.stdout)
        self.assertNotIn('no-tool-parameter', result.stdout)
        self.assertNotIn('embedding-model', result.stdout)
        for payload in ({'error': 'bad'}, {'data': []}, {'data': [None]}, {'data': [{'id': 'bad\nmodel'}]}):
            self.env['CATALOG'] = json.dumps(payload)
            self.assertEqual(self.run_cli('--models', 'llm7').returncode, 1)

    def test_catalog_shapes_from_live_providers(self):
        # Row shapes copied from the real catalogs (2026-10-18), trimmed. Each blanked a whole list.
        cases = {
            # OpenRouter / Kilo: "~" alias ids made the old parser abort every row.
            'tilde id skipped, rest kept': {'data': [
                {'id': '~openai/gpt-sol-latest', 'supported_parameters': ['tools']},
                {'id': 'openai/gpt-5', 'supported_parameters': ['tools', 'reasoning']},
                {'id': 'x/no-tools', 'supported_parameters': ['temperature']}]},
            # Mistral: every row is type "base"; capabilities carry the signal.
            'mistral base type': {'data': [
                {'id': 'codestral-latest', 'type': 'base',
                 'capabilities': {'completion_chat': True, 'function_calling': True}},
                {'id': 'mistral-embed', 'type': 'base',
                 'capabilities': {'completion_chat': False, 'function_calling': False}},
                {'id': 'mistral-ocr', 'type': 'base',
                 'capabilities': {'completion_chat': True, 'function_calling': False}}]},
            # Hugging Face router: tool support lives per serving provider.
            'hf providers': {'data': [
                {'id': 'zai-org/GLM-5.3', 'providers': [
                    {'provider': 'a', 'supports_tools': False},
                    {'provider': 'b', 'supports_tools': True, 'pricing': {'input': 1}}]},
                {'id': 'x/notools', 'providers': [{'provider': 'a', 'supports_tools': False}]}]},
        }
        expected = {'tilde id skipped, rest kept': (['openai/gpt-5'], ['~openai', 'x/no-tools']),
                    'mistral base type': (['codestral-latest'], ['mistral-embed', 'mistral-ocr']),
                    'hf providers': (['zai-org/GLM-5.3'], ['x/notools'])}
        for name, payload in cases.items():
            with self.subTest(name):
                self.env['CATALOG'] = json.dumps(payload)
                result = self.run_cli('--models', 'llm7')
                self.assertEqual(result.returncode, 0, result.stderr)
                ids = [ln.split('\t', 1)[0] for ln in result.stdout.splitlines() if '\t' in ln]
                keep, drop = expected[name]
                self.assertEqual(ids, keep)
                for d in drop:
                    self.assertNotIn(d, result.stdout)

    def test_picker_requires_explicit_valid_selection(self):
        self.env['CATALOG'] = json.dumps({'data': [{'id': 'first/paid'}, {'id': 'second/free'}]})
        for selection, expected in (('2\n', 'second/free'), ('02\n', 'second/free'), ('\n', None), ('q\n', None), ('0\n', None), ('3\n', None)):
            with self.subTest(selection=selection):
                result = subprocess.run(['bash', '-c', 'source "$1"; choose_model llm7',
                                         'picker', str(self.root / 'bin/library.sh')],
                                        input=selection, env=self.env, text=True, capture_output=True)
                if expected:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, expected)
                else:
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, '')
                self.assertIn('No model is selected by default', result.stderr)

    def test_manual_picker_without_catalog_for_modelscope(self):
        for provider, domain in (('modelscope', 'modelscope.cn'),):
            for selection, expected in (('vendor/model\n', 'vendor/model'), ('\n', None), ('q\n', None), ('bad model\n', None)):
                with self.subTest(provider=provider, selection=selection):
                    result = subprocess.run(['bash', '-c', 'source "$1"; choose_model "$2"',
                                             'picker', str(self.root / 'bin/library.sh'), provider],
                                            input=selection, env=self.env, text=True, capture_output=True)
                    self.assertEqual(result.returncode, 0 if expected else 2, result.stderr)
                    self.assertEqual(result.stdout, expected or '')
                    self.assertIn(domain, result.stderr)
        self.assertFalse((self.root / 'curl-argv').exists())

    def test_runtime_files_secure_on_reuse_and_reject_symlinks(self):
        runtime = self.root / 'local-agents-remote'
        runtime.mkdir()
        existing = runtime / 'proxy-4141.log'
        existing.write_text('old log')
        existing.chmod(0o644)
        result = subprocess.run(['bash', '-c', 'source "$1"; _prepare_runtime_file "$2"',
                                 'private', str(self.root / 'bin/library.sh'), str(existing)],
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(existing.stat().st_mode & 0o777, 0o600)
        target = self.root / 'untouched'
        target.write_text('keep this')
        for name in ('proxy-4141.log', 'proxy-4141.yaml', 'proxy-4141.pid'):
            path = runtime / name
            path.unlink(missing_ok=True)
            path.symlink_to(target)
            result = subprocess.run(['bash', '-c', 'source "$1"; _prepare_runtime_file "$2"',
                                     'private', str(self.root / 'bin/library.sh'), str(path)],
                                    env=self.env, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(target.read_text(), 'keep this')

    def test_new_routes_reach_claude_with_literal_scoped_proxy_keys(self):
        self.env['CHILD_ENV_PATH'] = str(self.root / 'child-env')
        self.env['CLAUDE_RESULT'] = str(self.root / 'claude-result')
        self.env['KEY_NAMES'] = ','.join([env for env, _ in NEW_ROUTES.values()] + ['GITHUB_MODELS_TOKEN', 'OPENAI_API_KEY'])
        for name in self.env['KEY_NAMES'].split(','):
            self.env[name] = 'unrelated-inherited-secret'
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture all ports free; no env options"; exit 0; fi\nexit 1\n')
        self.stub('litellm', '''#!/usr/bin/env python3
import json,os,sys,time
if '--help' in sys.argv:
    print('Fixture proxy; CHILD_ENV_PATH and KEY_NAMES select environment capture.'); sys.exit(0)
with open(os.environ['CHILD_ENV_PATH'],'w') as f:
    json.dump({k:os.environ[k] for k in os.environ['KEY_NAMES'].split(',') if k in os.environ},f)
time.sleep(.3)
''')
        self.stub('claude', '''#!/usr/bin/env python3
import json,os,sys,time
if '--help' in sys.argv:
    print('Fixture Claude; CLAUDE_RESULT captures args and KEY_NAMES environment.'); sys.exit(0)
for _ in range(100):
    if os.path.exists(os.environ['CHILD_ENV_PATH']): break
    time.sleep(.01)
with open(os.environ['CLAUDE_RESULT'],'w') as f:
    json.dump({'argv':sys.argv[1:], 'base':os.environ['ANTHROPIC_BASE_URL'],
      'provider':os.environ['LA_REMOTE_PROVIDER'],
      'keys':{k:os.environ[k] for k in os.environ['KEY_NAMES'].split(',') if k in os.environ}},f)
''')
        marker = self.root / 'never-created'
        secret = 'literal$(touch ' + str(marker) + ') with spaces'
        for provider, (key_env, endpoint) in NEW_ROUTES.items():
            with self.subTest(provider=provider):
                capture = self.root / 'child-env'
                capture.unlink(missing_ok=True)
                (self.root / 'keys' / provider).write_text(secret)
                result = self.run_cli(provider, '--remote-model', 'fixture/model:free', '-p', 'fixture prompt')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(capture.read_text()), {key_env: secret})
                child = json.loads((self.root / 'claude-result').read_text())
                self.assertEqual(child['keys'], {})
                self.assertEqual(child['provider'], provider)
                self.assertTrue(child['base'].startswith('http://127.0.0.1:'))
                self.assertEqual(child['argv'][-2:], ['-p', 'fixture prompt'])
                cfg = (self.root / f"local-agents-remote/proxy-{self.env['LA_REMOTE_PROXY_PORT_MIN']}.yaml").read_text()
                if provider in NATIVE_PREFIX:
                    self.assertNotIn('api_base:', cfg)
                    self.assertIn('model: ' + NATIVE_PREFIX[provider] + 'fixture/model:free', cfg)
                else:
                    self.assertIn('api_base: ' + endpoint, cfg)
                    self.assertIn('model: openai/fixture/model:free', cfg)
                self.assertNotIn(secret, cfg + result.stdout + result.stderr)
        self.assertFalse(marker.exists())

    def test_streaming_timeout_guards_reach_the_claude_process(self):
        """The three streaming guards must be EXPORTED into the real `claude` environment.

        REGRESSION GUARD. This lane shipped without them while the local launcher had carried
        them since 2026-08-19, so Claude Code's cloud-tuned ceilings stayed in force. A big
        reasoning model (Nemotron 3 Ultra 550B) or a queued free tier emits no stream events
        during first-token latency, which CLAUDE_ENABLE_STREAM_WATCHDOG cannot tell apart from
        a hung connection: it aborted and retried with "Streaming response ended before any
        complete data was received", reproducibly right after the first prompt of a session
        (largest uncached prefill, no warm cache).

        Asserting the variables are merely SET would be too weak -- they must reach the child,
        which is the only thing that changes behaviour.
        """
        self.env['CLAUDE_STREAM_ENV'] = str(self.root / 'stream-env')
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture all ports free"; exit 0; fi\nexit 1\n')
        self.stub('claude', """#!/usr/bin/env python3
import json,os,sys
if '--help' in sys.argv:
    print('Fixture Claude; CLAUDE_STREAM_ENV captures streaming-timeout environment.'); sys.exit(0)
keys = ('API_TIMEOUT_MS','API_FORCE_IDLE_TIMEOUT','CLAUDE_ENABLE_STREAM_WATCHDOG')
with open(os.environ['CLAUDE_STREAM_ENV'],'w') as f:
    json.dump({k:os.environ.get(k) for k in keys},f)
""")
        capture = self.root / 'stream-env'

        capture.unlink(missing_ok=True)
        result = self.run_cli('nvidia-nemotron-ultra', '-p', 'fixture prompt')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(capture.exists(), 'claude was never launched')
        self.assertEqual(json.loads(capture.read_text()), {
            # 30 minutes, matching the LOCAL lanes' precedent: a slow free model (DeepSeek
            # answers in ~10 min) must not be killed mid-turn by the stock 300000ms cap
            # (user 2026-10-22, after a timeout stalled an overnight session for hours).
            'API_TIMEOUT_MS': '1800000',
            'API_FORCE_IDLE_TIMEOUT': '0',
            'CLAUDE_ENABLE_STREAM_WATCHDOG': '0',
        })

        # The cap is overridable in both directions.
        capture.unlink(missing_ok=True)
        self.env['LA_REMOTE_API_TIMEOUT_MS'] = '600000'
        self.addCleanup(self.env.pop, 'LA_REMOTE_API_TIMEOUT_MS', None)
        result = self.run_cli('nvidia-nemotron-ultra', '-p', 'fixture prompt')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(capture.read_text())['API_TIMEOUT_MS'], '600000',
                         'LA_REMOTE_API_TIMEOUT_MS must override the default cap')

    def test_output_ceiling_reaches_claude_and_is_not_overridden_by_effort(self):
        """CLAUDE_CODE_MAX_OUTPUT_TOKENS in the REAL claude environment is the output ceiling.

        REGRESSION GUARD. The default was 8192, and Nemotron sessions died mid-turn with
        "Claude's response exceeded the 8192 output token maximum" even at --effort max. Claude
        Code sends this value as max_tokens on every request and LiteLLM lets it override the
        proxy config, so it is the ONLY setting that reaches the provider. 128000 is the most
        Claude Code accepts for the spoofed claude-opus-5 (measured on 2.1.291: higher is
        clamped). Asserted on the child's environment, not on the dry-run print.
        """
        self.env['CLAUDE_MAXOUT_ENV'] = str(self.root / 'maxout-env')
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture all ports free"; exit 0; fi\nexit 1\n')
        self.stub('claude', """#!/usr/bin/env python3
import os,sys
if '--help' in sys.argv:
    print('Fixture Claude; CLAUDE_MAXOUT_ENV captures CLAUDE_CODE_MAX_OUTPUT_TOKENS.'); sys.exit(0)
with open(os.environ['CLAUDE_MAXOUT_ENV'],'w') as f:
    f.write(os.environ.get('CLAUDE_CODE_MAX_OUTPUT_TOKENS','<unset>'))
""")
        capture = self.root / 'maxout-env'

        def child_value(*extra):
            capture.unlink(missing_ok=True)
            result = self.run_cli('nvidia-nemotron-ultra', *extra, '-p', 'fixture prompt')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(capture.exists(), 'claude was never launched')
            return capture.read_text(), result.stderr

        # The ceiling is the maximum at EVERY effort, including none: a ceiling only truncates.
        for effort in ((), ('--effort', 'low'), ('--effort', 'max')):
            with self.subTest(effort=effort):
                self.assertEqual(child_value(*effort)[0], '128000')

        # An explicit override still wins.
        self.env['LA_REMOTE_MAX_OUTPUT_TOKENS'] = '32000'
        self.addCleanup(self.env.pop, 'LA_REMOTE_MAX_OUTPUT_TOKENS', None)
        self.assertEqual(child_value()[0], '32000')
        # A malformed override is refused loudly rather than handed to claude.
        self.env['LA_REMOTE_MAX_OUTPUT_TOKENS'] = '64k'
        value, err = child_value()
        self.assertEqual(value, '128000')
        self.assertIn('LA_REMOTE_MAX_OUTPUT_TOKENS must be a positive integer', err)

    def test_cerebras_default_ceiling_is_40960(self):
        """Cerebras silently caps at 40960 and reserves TPM based on requested max_tokens.

        PROBED 2026-10-08: max_tokens=128000 drops ~16k from the 30k/min budget; max_tokens=8192
        drops ~8k. Cerebras then serves at most 40960 output tokens. The launcher lowers the
        default ceiling for Cerebras to 40960 so the TPM budget lasts for ~2 turns instead of
        half a turn. An explicit LA_REMOTE_MAX_OUTPUT_TOKENS still wins.
        """
        self.env['CLAUDE_MAXOUT_ENV'] = str(self.root / 'maxout-env')
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture all ports free"; exit 0; fi\nexit 1\n')
        self.stub('claude', """#!/usr/bin/env python3
import os,sys
if '--help' in sys.argv:
    print('Fixture Claude; CLAUDE_MAXOUT_ENV captures CLAUDE_CODE_MAX_OUTPUT_TOKENS.'); sys.exit(0)
with open(os.environ['CLAUDE_MAXOUT_ENV'],'w') as f:
    f.write(os.environ.get('CLAUDE_CODE_MAX_OUTPUT_TOKENS','<unset>'))
""")
        capture = self.root / 'maxout-env'

        def child_value(*extra):
            capture.unlink(missing_ok=True)
            result = self.run_cli('cerebras-oss120', '--include-trials', *extra, '-p', 'fixture prompt')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(capture.exists(), 'claude was never launched')
            return capture.read_text(), result.stderr

        # Default for Cerebras is 40960, not 128000
        self.assertEqual(child_value()[0], '40960')

        # An explicit override still wins (even if above the provider's real cap).
        self.env['LA_REMOTE_MAX_OUTPUT_TOKENS'] = '128000'
        self.addCleanup(self.env.pop, 'LA_REMOTE_MAX_OUTPUT_TOKENS', None)
        self.assertEqual(child_value()[0], '128000')

    def test_interactive_toggles_are_applied_not_merely_parsed(self):
        """Every advertised toggle must change the RESOLVED launch state.

        REGRESSION GUARD (the bug this replaces). `feat: enhance remote-session.sh to match
        csl interactive capabilities` mapped the toggles inside a `_launch()` helper that was
        NEVER CALLED, and the live path hardcoded its own values. So `-a` and `-t` parsed
        cleanly, printed nothing, and did nothing: 4 of 6 advertised switches were dead.
        A test that only asserted "the flag is accepted" passed throughout.

        Therefore assert on the RESOLVED OUTCOME (the permission-mode/telemetry the session
        would actually run with), never on parse success. Each case below fails if the
        mapping is removed, which is what makes it a guard rather than decoration.
        """
        # THE STRONG ASSERTION: capture what the real `claude` process is invoked with.
        # A dry-run print is NOT sufficient evidence -- verified by mutation: deleting the
        # `claude_cmd+=(--permission-mode ...)` line left every dry-run assertion passing,
        # because the summary and the command are built separately. Only the child's argv
        # proves the flag reaches the session. Stubs mirror
        # test_new_routes_reach_claude_with_literal_scoped_proxy_keys: lsof reports every
        # port free and litellm exits immediately, otherwise the launch waits on a proxy
        # that never becomes ready and the test hangs instead of failing.
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture: all ports free"; exit 0; fi\nexit 1\n')
        self.stub('litellm', '''#!/bin/sh
# Fixture proxy - run a minimal HTTP server that responds to /health/liveliness.
# exec, not a child, and forward "$@": the launcher's teardown only kills a pid whose
# command line names litellm and proxy-<port>.yaml (_is_our_proxy), so a bare
# `python3 -c` child was never recognised and was orphaned holding port 4141 every run.
exec python3 -c "
import http.server
import socketserver
import sys
import os

class HealthHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health/liveliness':
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'OK')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass

# Parse --port argument
port = 4141
args = sys.argv[1:]
i = 0
while i < len(args):
    if args[i] == '--port' and i + 1 < len(args):
        port = int(args[i + 1])
        break
    i += 1

print(f'LITELLM: Starting proxy on port {port}', flush=True)
with socketserver.TCPServer(('127.0.0.1', port), HealthHandler) as httpd:
    print(f'LITELLM: Proxy ready on port {port}', flush=True)
    httpd.serve_forever()
" litellm "$@"
''')
        self.env['CLAUDE_ARGV'] = str(self.root / 'claude-argv')
        self.stub('claude', """#!/usr/bin/env python3
import json,os,sys
# Models the REAL CLI's option check: Claude Code 2.1.322 rejects an option its --help does
# not list ("error: unknown option") and exits at once (2026-11-12: every launch died).
# FAKE_CLAUDE_HAS_TRUST_FLAG=1 simulates a CLI that does list --trust-workspace.
has_trust = os.environ.get('FAKE_CLAUDE_HAS_TRUST_FLAG') == '1'
if '--help' in sys.argv:
    print('Fixture Claude; CLAUDE_ARGV captures argv.')
    if has_trust:
        print('  --trust-workspace   pre-accept the workspace trust dialog')
    if os.environ.get('FAKE_CLAUDE_TRUST_MENTION_ONLY') == '1':
        # 2.1.322 shape: the flag belongs to a SUBCOMMAND; a mention is not a top-level option
        print('  ultrareview         review a PR (see: claude ultrareview --trust-workspace)')
    sys.exit(0)
if '--version' in sys.argv:
    print('2.1.286'); sys.exit(0)
if '--trust-workspace' in sys.argv and not has_trust:
    print("error: unknown option '--trust-workspace'", file=sys.stderr); sys.exit(1)
# This is the actual launch - append to file (not overwrite) to capture last call
with open(os.environ['CLAUDE_ARGV'], 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
""")

        def launched_argv(*args):
            capture = self.root / 'claude-argv'
            capture.unlink(missing_ok=True)
            result = self.run_cli(*args)
            print(f"STDOUT: {result.stdout[:5000]}")
            print(f"STDERR: {result.stderr[:5000]}")
            print(f"Return code: {result.returncode}")
            # Check if file exists
            if not capture.exists():
                # List files in root
                print(f"Files in root: {list(self.root.iterdir())}")
                # Check if litellm process is running — NEVER `ps aux`: argv can carry
                # keys/tokens and printing it leaks them into the transcript (2026-11-13).
                import subprocess
                ps_result = subprocess.run(['ps', '-eo', 'pid,comm'], capture_output=True, text=True)
                print(f"Processes (pid,comm only): {ps_result.stdout[:2000]}")
                # Check if capture file was created but is empty
                if os.path.exists(capture):
                    print(f"Capture file exists but empty, size: {capture.stat().st_size}")
                else:
                    print("Capture file does not exist")
                # Check if litellm ready file exists
                import glob
                ready_files = glob.glob('/tmp/litellm_ready_*')
                print(f"Ready files: {ready_files}")
            self.assertTrue(capture.exists(),
                            'claude was never launched: ' + result.stdout + result.stderr)
            # Read last line (last launch call)
            lines = capture.read_text().strip().split('\n')
            return json.loads(lines[-1])

        argv = launched_argv('gemini-flash')
        self.assertIn('--permission-mode', argv)
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'bypassPermissions',
'blind-trust must use bypassPermissions (0 classifier calls, measured)')
        # obs 0157: the handover recipe picks the session id BEFORE launch and verifies by it
        # (handover-verify.sh --session-id) — the id must reach the real claude argv intact.
        sid = '0157aaaa-bbbb-4ccc-8ddd-eeeeffff0000'
        argv = launched_argv('gemini-flash', '--', '--session-id', sid)
        self.assertEqual(argv[argv.index('--session-id') + 1], sid,
                         'a caller-chosen --session-id after -- must reach claude unchanged')
        # 0.56.12: --trust-workspace is passed ONLY when the installed CLI lists it. 0.56.8 passed
        # it unconditionally; Claude Code 2.1.322 rejects it and every launch died at startup.
        self.assertNotIn('--trust-workspace', argv,
                         'a CLI whose --help lacks --trust-workspace must never receive it')
        self.env['FAKE_CLAUDE_HAS_TRUST_FLAG'] = '1'
        argv = launched_argv('gemini-flash')
        self.assertIn('--trust-workspace', argv,
                      'a CLI that lists --trust-workspace must get it (new-worktree handovers)')
        del self.env['FAKE_CLAUDE_HAS_TRUST_FLAG']
        self.env['FAKE_CLAUDE_TRUST_MENTION_ONLY'] = '1'
        argv = launched_argv('gemini-flash')
        self.assertNotIn('--trust-workspace', argv,
                         'a help text that merely MENTIONS the flag (subcommand) must not enable it')
        del self.env['FAKE_CLAUDE_TRUST_MENTION_ONLY']

        argv = launched_argv('-a', '-a', 'gemini-flash')
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'acceptEdits',
                         'two `-a` presses must reach the OFF state on the REAL command')

        # Default: blind-trust. The user's stated requirement -- acceptEdits is too
        # cumbersome to use -- so a regression to acceptEdits-by-default must fail here.
        default = self.run_cli('--dry-run', 'gemini-flash')
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertIn('--permission-mode bypassPermissions', default.stdout)
        self.assertIn('blind-trust', default.stdout)
        self.assertIn('telemetry      : OFF', default.stdout)

        # `-a` once = classifier: GENUINE auto mode since 0.28.0 (--permission-mode auto; the proxy
        # routes claude-sonnet-5 to a free model). Asserted on the REAL argv, not just the dry-run.
        once = self.run_cli('--dry-run', '-a', 'gemini-flash')
        self.assertEqual(once.returncode, 0, once.stderr)
        self.assertIn('--permission-mode auto', once.stdout)
        self.assertNotIn('not implemented', once.stdout + once.stderr)
        argv = launched_argv('-a', 'gemini-flash')
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'auto',
                         'classifier state must reach claude as --permission-mode auto')

        # `-a` twice = off -> acceptEdits. Distinct from the other two states.
        twice = self.run_cli('--dry-run', '-a', '-a', 'gemini-flash')
        self.assertEqual(twice.returncode, 0, twice.stderr)
        self.assertIn('--permission-mode acceptEdits', twice.stdout)

        # `-a` three times wraps back to blind-trust (the cycle must be a cycle).
        thrice = self.run_cli('--dry-run', '-a', '-a', '-a', 'gemini-flash')
        self.assertEqual(thrice.returncode, 0, thrice.stderr)
        self.assertIn('--permission-mode bypassPermissions', thrice.stdout)
        self.assertIn('blind-trust', thrice.stdout)

        # Telemetry must work in BOTH directions. The live path used to hardcode the
        # suppression, so `-t` could never restore stock behaviour -- assert the ON state.
        tel = self.run_cli('--dry-run', '-t', 'gemini-flash')
        self.assertEqual(tel.returncode, 0, tel.stderr)
        self.assertIn('telemetry      : ON', tel.stdout)

    def test_watcher_flag_refuses_instead_of_silently_doing_nothing(self):
        """`-w` is deferred for remote, so it must FAIL LOUDLY rather than no-op.

        The old code accepted `-w` and printed "not fully implemented", then launched
        normally -- an advertised switch that did nothing. Deferring a feature is fine;
        pretending to have it is not. csl must also stop forwarding it.
        """
        result = self.run_cli('-w', 'gemini-flash')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('watcher', result.stderr)
        self.assertNotIn('-w, --watcher', self.run_cli('--help').stdout)
        # csl must not forward -w into remote (that would make the launch exit 2).
        self.assertNotIn('remote_args+=("-w")', (self.root / 'bin/csl').read_text())

    def test_local_capable_shown_flag_reaches_the_filter(self):
        """`--local-capable-shown` must actually change what the roster table shows.

        REGRESSION GUARD for the same class of bug as the auto-mode/telemetry dead-switch
        test above: a flag that parses cleanly but never reaches the code that acts on it.
        Copies the real bin/local-capable-filter.sh and a small fixture policy/roster into
        the sandbox (setUp's fixture doesn't include either, since most tests never touch
        the filter), then asserts on the OUTCOME -- which alias names are printed -- not on
        whether the flag was accepted.
        """
        shutil.copy2(ROOT / 'bin/local-capable-filter.sh', self.root / 'bin/local-capable-filter.sh')
        (self.root / 'config/remote-agents.sh').write_text(
            'LA_REMOTE_AGENTS=(\n'
            '  "visibleone|gemini|gemini-3.8-flash|Visible One|renewing_free|note"\n'
            '  "hiddenone|nvidia|nvidia/local-capable-model|Hidden One|renewing_free|note"\n'
            ')\n'
        )
        (self.root / 'config/local-capable-remote-models.psv').write_text(
            'nvidia|nvidia/local-capable-model|local-capable|SomeLocalModel|rapid|20|has a local MLX artifact\n'
        )

        default = self.run_cli('--list')
        self.assertIn('visibleone', default.stdout)
        self.assertIn('hiddenone', default.stdout,
                      '0.75.1: local-capable models are SHOWN by default (filter off)')

        hidden = subprocess.run(
            ['bash', str(self.root / 'bin/remote-session.sh'), '--list'],
            env={**self.env, 'CSL_LOCAL_CAPABLE': '0'},   # the user set it manually: it stays
            text=True, capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual(hidden.returncode, 0, hidden.stdout + hidden.stderr)
        self.assertIn('visibleone', hidden.stdout)
        self.assertNotIn('hiddenone', hidden.stdout,
                         'an explicit CSL_LOCAL_CAPABLE=0 must survive the default change')

        shown = self.run_cli('--local-capable-shown', '--list')
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertIn('visibleone', shown.stdout)
        self.assertIn('hiddenone', shown.stdout,
                      '--local-capable-shown must make the classified-hidden model appear in --list too, '
                      'not just in the interactive menu')

    def test_local_capable_filter_works_under_system_bash(self):
        """The filter must hide the same model under macOS /bin/bash 3.2, which has no `declare -A`.

        run_cli uses the first `bash` on PATH (Homebrew bash 5 here), which hid the bug: under
        /bin/bash the associative array failed with 'declare: -A: invalid option' and --list
        still exited 0 (2026-10-23). Asserts the outcome AND the absence of that error.
        """
        if not Path('/bin/bash').exists():
            self.skipTest('no /bin/bash')
        shutil.copy2(ROOT / 'bin/local-capable-filter.sh', self.root / 'bin/local-capable-filter.sh')
        (self.root / 'config/remote-agents.sh').write_text(
            'LA_REMOTE_AGENTS=(\n'
            '  "visibleone|gemini|gemini-3.8-flash|Visible One|renewing_free|note"\n'
            '  "hiddenone|nvidia|nvidia/local-capable-model|Hidden One|renewing_free|note"\n'
            ')\n'
        )
        (self.root / 'config/local-capable-remote-models.psv').write_text(
            'nvidia|nvidia/local-capable-model|local-capable|SomeLocalModel|rapid|20|has a local MLX artifact\n'
        )
        for args in (('--list',), ('--local-capable-shown', '--list')):
            r = subprocess.run(['/bin/bash', str(self.root / 'bin/remote-session.sh'), *args],
                               env=self.env, text=True, capture_output=True, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn('invalid option', r.stderr)
            self.assertIn('visibleone', r.stdout)
            self.assertIn('hiddenone', r.stdout,
                          '0.75.1: local-capable models shown by default under /bin/bash too')
        h = subprocess.run(['/bin/bash', str(self.root / 'bin/remote-session.sh'), '--list'],
                           env={**self.env, 'CSL_LOCAL_CAPABLE': '0'}, text=True,
                           capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual(h.returncode, 0, h.stdout + h.stderr)
        self.assertNotIn('invalid option', h.stderr)
        self.assertNotIn('hiddenone', h.stdout,
                         'explicit CSL_LOCAL_CAPABLE=0 hides under /bin/bash too')

    def test_broken_models_json_hides_by_default_and_show_broken_reveals(self):
        """Aliases in config/broken-nvidia-models.json are absent from --list unless --show-broken.

        Asserts on the OUTCOME (printed aliases) and reads the list from the JSON file, so a
        hardcoded copy in the script that drifts from the file fails here. A missing file must
        hide nothing (fail-open).
        """
        (self.root / 'config/local-capable-remote-models.psv').write_text('# empty, no rows\n')
        shutil.copy2(ROOT / 'bin/local-capable-filter.sh', self.root / 'bin/local-capable-filter.sh')
        (self.root / 'config/remote-agents.sh').write_text(
            'LA_REMOTE_AGENTS=(\n'
            '  "workingone|nvidia|nvidia/working|Working One|renewing_free|note"\n'
            '  "brokenone|nvidia|nvidia/broken|Broken One|renewing_free|note"\n'
            '  "brokenone-plus|nvidia|nvidia/broken-plus|Broken Prefix|renewing_free|note"\n'
            ')\n'
        )
        (self.root / 'config/broken-nvidia-models.json').write_text(json.dumps({'models': [
            {'model_id': 'nvidia/broken', 'alias': 'brokenone', 'status': 'broken'},
            # Not in the roster; contains 'workingone' so a substring match would wrongly hide it.
            {'model_id': 'nvidia/retired', 'alias': 'workingone-retired', 'status': 'broken'}]}))

        default = self.run_cli('--list')
        self.assertEqual(default.returncode, 0, default.stdout + default.stderr)
        self.assertRegex(default.stdout, r'(?m)^\s*\d+\s+workingone\b(?!-)',
                         'an alias that is merely a substring of a listed one must stay visible')
        self.assertNotRegex(default.stdout, r'(?m)^\s*\d+\s+brokenone\b(?!-)',
                            'an alias listed in broken-nvidia-models.json must be hidden by default')
        self.assertIn('brokenone-plus', default.stdout,
                      'matching must be exact: a listed alias must not hide a longer alias sharing its prefix')

        shown = self.run_cli('--show-broken', '--list')
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertRegex(shown.stdout, r'(?m)^\s*\d+\s+brokenone\b(?!-)', '--show-broken must reveal it')

        # Interactive menu (csl-owner): hidden by default, `u` reveals it, and there is NO `B`
        # alias on this branch — the picker treats letters case-insensitively and b is Back.
        def menu(keys):
            r = subprocess.run(['bash', str(self.root / 'bin/remote-session.sh'), '--csl-owner'],
                               input=keys, env=dict(self.env, CSL_NAV_FILE=str(self.root / 'nav')),
                               text=True, capture_output=True, timeout=60)
            return r.stdout + r.stderr  # the menu renders on stderr
        row = r'\d+\) Broken One\b'
        def last(out):
            return out.split('Remote cloud-API agents')[-1]
        first = menu('q\n')
        self.assertNotRegex(first, row)
        self.assertIn('u) 🚧 Unworking: HIDDEN', first)
        self.assertRegex(last(menu('u\nq\n')), row, 'u must reveal unworking models on the next render')
        self.assertNotRegex(last(menu('B\nq\n')), row, 'B must not be an alias for u on this branch')

        (self.root / 'config/broken-nvidia-models.json').unlink()
        missing = self.run_cli('--list')
        self.assertRegex(missing.stdout, r'(?m)^\s*\d+\s+brokenone\b(?!-)', 'no list file must hide nothing')

    def test_csl_owner_returns_via_nav_file_instead_of_exiting(self):
        """`--csl-owner` must hand navigation back through CSL_NAV_FILE, never exit(1).

        REGRESSION GUARD: a direct invocation (no --csl-owner) treats quitting the picker
        with nothing selected as `exit 1` ("nothing selected") -- correct for a standalone
        run. But when csl owns the process (--csl-owner), the SAME quit must write a
        navigation token to CSL_NAV_FILE and exit 0, so csl's own loop can read it and keep
        the process alive instead of csl's shell seeing a failure from its child. This was
        fixed in this branch after a PID mismatch (the writer used its own $$, the reader
        used a DIFFERENT process's $$) made every navigation silently fail to hand off,
        which a bare returncode-only test would not have caught.
        """
        (self.root / 'config/local-capable-remote-models.psv').write_text('# empty, no rows\n')
        shutil.copy2(ROOT / 'bin/local-capable-filter.sh', self.root / 'bin/local-capable-filter.sh')
        navfile = self.root / 'nav-token'
        env = dict(self.env, CSL_NAV_FILE=str(navfile))
        result = subprocess.run(
            ['bash', str(self.root / 'bin/remote-session.sh'), '--csl-owner'],
            input='q\n', env=env, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0,
                         '--csl-owner must exit 0 on quit, not treat it as an error: ' + result.stderr)
        self.assertTrue(navfile.exists(), 'quitting under --csl-owner must write CSL_NAV_FILE')
        nav_content = navfile.read_text().strip().splitlines()
        self.assertEqual(nav_content[0], 'quit', 'first line of nav file must be navigation target')
        self.assertNotIn('unknown remote alias', result.stdout + result.stderr,
                         'an empty selection on navigation must never fall through to alias resolution')

        navfile.unlink()
        result = subprocess.run(
            ['bash', str(self.root / 'bin/remote-session.sh'), '--csl-owner'],
            input='h\n', env=env, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        nav_content = navfile.read_text().strip().splitlines()
        self.assertEqual(nav_content[0], 'home',
                         'h) must write "home" as first line of CSL_NAV_FILE, not "quit" or nothing')

    def test_no_bash_scope_errors_on_the_live_launch_path(self):
        """No `local` outside a function anywhere in the script.

        `local claude_cmd=(...)` sat at top level: bash prints "local: can only be used in
        a function" and returns 1, but STILL assigns the array -- so the session launched
        while emitting an error line, and `bash -n` stayed clean. Assert on both the source
        and a real run, because a syntax check cannot see this class of defect.
        """
        source = (self.root / 'bin/remote-session.sh').read_text()
        for lineno, line in enumerate(source.splitlines(), 1):
            self.assertFalse(line.startswith('local '),
                             'top-level `local` at line %d: %s' % (lineno, line))
        result = self.run_cli('--dry-run', 'gemini-flash')
        self.assertNotIn('can only be used in a function', result.stdout + result.stderr)

    def test_la_remote_claude_settings_merged_with_blind_trust(self):
        """LA_REMOTE_CLAUDE_SETTINGS is merged with blind-trust settings when both active."""
        shutil.copy2(ROOT / 'bin/merge-settings.py', self.root / 'bin/merge-settings.py')
        # Create a custom settings file
        custom_settings = self.root / 'custom-settings.json'
        custom_settings.write_text(json.dumps({
            "permissions": {
                "allow": ["Bash(custom:*)"],
                "deny": ["Bash(dangerous:*)"]
            }
        }))

        # Set LA_REMOTE_CLAUDE_SETTINGS and run with blind-trust (default)
        self.env['LA_REMOTE_CLAUDE_SETTINGS'] = str(custom_settings)
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture all ports free"; exit 0; fi\nexit 1\n')
        self.stub('litellm', '''#!/bin/sh
exec python3 -c "
import http.server
import socketserver
import sys
import os

class HealthHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health/liveliness':
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'OK')
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, format, *args):
        pass

port = 4141
args = sys.argv[1:]
i = 0
while i < len(args):
    if args[i] == '--port' and i + 1 < len(args):
        port = int(args[i + 1])
        break
    i += 1

print(f'LITELLM: Starting proxy on port {port}', flush=True)
with socketserver.TCPServer(('127.0.0.1', port), HealthHandler) as httpd:
    print(f'LITELLM: Proxy ready on port {port}', flush=True)
    httpd.serve_forever()
" litellm "$@"
''')
        self.env['CLAUDE_ARGV'] = str(self.root / 'claude-argv')
        self.stub('claude', """#!/usr/bin/env python3
import json,os,sys
if '--help' in sys.argv:
    print('Fixture Claude; CLAUDE_ARGV captures argv.'); sys.exit(0)
if '--version' in sys.argv:
    print('2.1.286'); sys.exit(0)
with open(os.environ['CLAUDE_ARGV'], 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
""")

        capture = self.root / 'claude-argv'
        capture.unlink(missing_ok=True)
        result = self.run_cli('gemini-flash', '-p', 'test')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(capture.exists(), 'claude was never launched')

        # Check that the settings file was passed (merged)
        lines = capture.read_text().strip().split('\n')
        last_argv = json.loads(lines[-1])
        self.assertIn('--settings', last_argv)
        settings_idx = last_argv.index('--settings')
        settings_file = last_argv[settings_idx + 1]
        self.assertIn('free-agents-merged-settings', os.path.basename(settings_file))
        # The merged file should contain both blind-trust and custom settings
        with open(settings_file) as f:
            merged = json.load(f)
        self.assertIn("Bash(custom:*)", merged["permissions"]["allow"])
        self.assertIn("Bash(dangerous:*)", merged["permissions"]["deny"])
        # Should also have DESTRUCTIVE_DENY from blind-trust
        self.assertTrue(any("sudo" in d for d in merged["permissions"]["deny"]))

    def test_la_remote_claude_settings_warning_when_missing(self):
        """LA_REMOTE_CLAUDE_SETTINGS warns when file missing but continues."""
        self.env['LA_REMOTE_CLAUDE_SETTINGS'] = str(self.root / 'nonexistent.json')
        result = self.run_cli('--dry-run', 'gemini-flash')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('warning', result.stderr.lower())
        self.assertIn('not found', result.stderr.lower())

    def test_la_remote_claude_settings_without_blind_trust(self):
        """LA_REMOTE_CLAUDE_SETTINGS works without blind-trust (AUTO_MODE_STATE=2)."""
        custom_settings = self.root / 'custom-settings.json'
        custom_settings.write_text(json.dumps({
            "permissions": {"allow": ["Bash(standalone:*)"]}
        }))

        self.env['LA_REMOTE_CLAUDE_SETTINGS'] = str(custom_settings)
        self.stub('lsof', '#!/bin/sh\nif [ "${1:-}" = --help ]; then echo "Fixture all ports free"; exit 0; fi\nexit 1\n')
        self.stub('litellm', '''#!/bin/sh
exec python3 -c "
import http.server, socketserver, sys, os
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health/liveliness":
            self.send_response(200); self.end_headers(); self.wfile.write(b"OK")
        else: self.send_response(404); self.end_headers()
    def log_message(self, *a): pass
port = 4141
for i, a in enumerate(sys.argv[1:]):
    if a == "--port" and i + 1 < len(sys.argv):
        port = int(sys.argv[i + 2]); break
print(f"LITELLM: Starting proxy on port {port}", flush=True)
with socketserver.TCPServer(('127.0.0.1', port), H) as httpd:
    print(f"LITELLM: Proxy ready on port {port}", flush=True)
    httpd.serve_forever()
" litellm "$@"
''')
        self.env['CLAUDE_ARGV'] = str(self.root / 'claude-argv')
        self.stub('claude', """#!/usr/bin/env python3
import json,os,sys
if '--help' in sys.argv: print('Fixture'); sys.exit(0)
if '--version' in sys.argv: print('2.1.286'); sys.exit(0)
with open(os.environ['CLAUDE_ARGV'], 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
""")

        capture = self.root / 'claude-argv'
        capture.unlink(missing_ok=True)
        # Run with -a -a to get to acceptEdits (no blind-trust)
        result = self.run_cli('-a', '-a', 'gemini-flash', '-p', 'test')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(capture.exists())
        lines = capture.read_text().strip().split('\n')
        last_argv = json.loads(lines[-1])
        self.assertIn('--settings', last_argv)
        settings_idx = last_argv.index('--settings')
        settings_file = last_argv[settings_idx + 1]
        with open(settings_file) as f:
            merged = json.load(f)
        self.assertIn("Bash(standalone:*)", merged["permissions"]["allow"])

    def test_nvidia_quota_truth_replaces_unknown_in_launcher_output(self):
        """NVIDIA's real constraint is stated, instead of a bare "unknown".

        The provider publishes no per-account daily quota -- measured by the operator
        2026-09-19 -- and the one real ceiling is ~40 requests per MINUTE. The roster
        `tier` field stays `unknown` on purpose (an enum value in remote_provider_core;
        `renewing_free` would be a promise NVIDIA does not make), so this asserts on
        what the USER READS: the launcher's tier label and its cost note. Scoped to
        NVIDIA -- Gemini must keep saying renewing_free and must NOT gain an rpm claim.
        """
        listing = self.run_cli('remote', '--list', '--include-trials', csl=True)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn('40/min', listing.stdout,
                      'the NVIDIA rows should state the rpm ceiling, not a bare unknown')

        nvidia = self.run_cli('--dry-run', 'nvidia-nemotron-ultra')
        self.assertEqual(nvidia.returncode, 0, nvidia.stderr)
        self.assertIn('no known daily quota', nvidia.stdout)
        self.assertIn('40 requests per minute', nvidia.stdout)
        self.assertNotIn('do not assume free', nvidia.stdout,
                         'NVIDIA should no longer fall to the generic unverified note')

        # Provider-scoped: the measured NVIDIA fact must not leak onto other providers.
        gemini = self.run_cli('--dry-run', 'gemini-flash')
        self.assertEqual(gemini.returncode, 0, gemini.stderr)
        self.assertIn('renewing free allocation', gemini.stdout)
        self.assertNotIn('40 requests per minute', gemini.stdout)



    def _resolve_thinking(self, alias, prov, model, override=None):
        """Run the launcher's thinking-resolution function offline and return
        (resolved thinking, notice, stderr)."""
        env = dict(self.env)
        env.pop('LA_THINKING_OVERRIDE', None)
        if override is not None:
            env['LA_THINKING_OVERRIDE'] = override
        r = subprocess.run(
            ['bash', '-c',
             'source "$1"; _resolve_thinking "$2" "$3" "$4"; printf "%s\\n%s" "$RV_THINKING" "$RV_NOTICE"',
             'config', str(self.root / 'bin/library.sh'), alias, prov, model],
            env=env, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.split('\n')
        return lines[0], (lines[1] if len(lines) > 1 else ''), r.stderr

    def test_thinking_resolution_has_no_alias_suffix_fallback(self):
        # The -thinking roster rows are gone (one entry per model, 2026-11-02), so the
        # alias name no longer selects the mode: base and -thinking aliases both resolve
        # OFF with no override, and no notice fires for either.
        self.assertEqual(self._resolve_thinking('nvidia-glm53', 'nvidia', 'z-ai/glm-5.3-flash')[0], 'false')
        self.assertEqual(self._resolve_thinking('nvidia-glm53-thinking', 'nvidia', 'z-ai/glm-5.3-flash')[0], 'false')
        self.assertEqual(self._resolve_thinking('nvidia-glm53', 'nvidia', 'z-ai/glm-5.3-flash')[1], '')
        self.assertEqual(self._resolve_thinking('nvidia-glm53-thinking', 'nvidia', 'z-ai/glm-5.3-flash')[1], '')

    def test_thinking_override_sets_the_mode_directly(self):
        # The picker's remembered choice is the only selector: ON for any alias, OFF for
        # any alias. No divergence notice fires — there is no alias-derived value left to
        # diverge from (GLM's constraint notice for an OFF choice is the exception, tested
        # in test_thinking_glm_on_nim_constraint_reported_when_off).
        thinking, notice, _ = self._resolve_thinking('nvidia-glm53', 'nvidia', 'z-ai/glm-5.3-flash', 'true')
        self.assertEqual(thinking, 'true')
        self.assertEqual(notice, '')
        thinking, notice, _ = self._resolve_thinking('nvidia-deepseek', 'nvidia', 'deepseek-ai/deepseek-v4.1-flash', 'false')
        self.assertEqual(thinking, 'false')
        self.assertEqual(notice, '')

    def test_thinking_glm_on_nim_constraint_reported_when_off(self):
        # Fails if OFF is reported as honored on GLM: chat_template_kwargs are INERT on NIM
        # GLM (measured 2026-10-13) — the template always runs, and the session must SAY the
        # truth (reasoning_effort low ≈ 0 reasoning tokens), not claim it was disabled. The
        # wording must also not overclaim: an explicit --effort wins over the low default
        # (review finding 2, 2026-10-25), so the notice says "unless you set an explicit
        # --effort" instead of an unconditional "is applied".
        for alias in ('nvidia-glm53', 'nvidia-glm53-thinking'):
            thinking, notice, _ = self._resolve_thinking(alias, 'nvidia', 'z-ai/glm-5.3-flash', 'false')
            self.assertEqual(thinking, 'false')
            self.assertIn('always', notice.lower())
            self.assertIn('explicit --effort', notice.lower())
        # ON is native on GLM: no constraint notice.
        _, notice, _ = self._resolve_thinking('nvidia-glm53', 'nvidia', 'z-ai/glm-5.3-flash', 'true')
        self.assertNotIn('always', notice.lower())
        # A model without the constraint reports no constraint notice when off.
        thinking, notice, _ = self._resolve_thinking('nvidia-deepseek', 'nvidia', 'deepseek-ai/deepseek-v4.1-flash', 'false')
        self.assertEqual(thinking, 'false')
        self.assertNotIn('always', notice.lower())

    def test_thinking_override_invalid_value_is_ignored_loudly(self):
        # Fails if a typo'd env value silently wins or silently does nothing: the resolver
        # must keep the default (OFF) AND warn on stderr — the alias name is no fallback
        # source anymore now that the -thinking roster rows are removed.
        thinking, notice, err = self._resolve_thinking('nvidia-glm53-thinking', 'nvidia', 'z-ai/glm-5.3-flash', 'yes')
        self.assertEqual(thinking, 'false')
        self.assertEqual(notice, '')
        self.assertIn('LA_THINKING_OVERRIDE', err)

    def test_capability_table_thinking_required_forces_on_with_notice(self):
        # 0.47.4 (user 2026-10-29): with one picker row per model the alias suffix no longer
        # selects thinking — a thinking-only model must force ON + say so, even for the
        # base alias with no override and with an OFF toggle.
        self.env['THINKING_REQUIRED_MODELS'] = 'nvidia:*deepseek*'
        self.addCleanup(self.env.pop, 'THINKING_REQUIRED_MODELS', None)
        t, n, _ = self._resolve_thinking('nvidia-deepseek', 'nvidia', 'deepseek-ai/deepseek-v4.1-flash')
        self.assertEqual(t, 'true')
        self.assertIn('thinking-only', n)
        t, n, _ = self._resolve_thinking('nvidia-deepseek', 'nvidia', 'deepseek-ai/deepseek-v4.1-flash', 'false')
        self.assertEqual(t, 'true')
        self.assertIn('thinking-only', n)

    def test_capability_table_no_thinking_forces_off_with_notice(self):
        self.env['NO_THINKING_MODELS'] = 'nvidia:mistralai/*'
        self.addCleanup(self.env.pop, 'NO_THINKING_MODELS', None)
        t, n, _ = self._resolve_thinking('nvidia-mistral-large4', 'nvidia', 'mistralai/mistral-large-4-1t-a52b', 'true')
        self.assertEqual(t, 'false')
        self.assertIn('no thinking capability', n)

    def test_capability_table_leaves_unlisted_models_alone(self):
        t, n, _ = self._resolve_thinking('nvidia-nemotron-ultra', 'nvidia', 'nvidia/nemotron-3-ultra-550b-a55b', 'false')
        self.assertEqual((t, n), ('false', ''))

    def test_both_lane_system_prompts_tell_the_model_to_surface_insights(self):
        # 0.47.5 (user 2026-10-29, waypoint nemotron-remote-sessions): the answer and the
        # decision belong in the VISIBLE reply, and interesting choices come back in a
        # `★ Insight ───` block — not only in thinking blocks.
        for name in ('remote-agent-system-prompt.txt', 'local-agent-system-prompt.txt'):
            text = (ROOT / 'config' / name).read_text()
            self.assertIn('VISIBLE reply', text, name)
            self.assertIn('★ Insight ─', text, name)


class BandFullReportTests(unittest.TestCase):
    """0.59.9 regression (user report 2026-11-19: launching any remote session failed with a bare
    'no free port in 4141-4151' while the band was full): when the band is full, free_port must
    report WHICH ports are held by WHAT — live session owner, listener pid, or a STALE proxy
    (dead owner, log mtime old, pid named) with a reclaim hint — instead of the bare error line."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for d in ('bin', 'config', 'keys', 'stubs', 'home'):
            (self.root / d).mkdir()
        for rel in ('bin/remote-session.sh', 'bin/remote-provider-registry.sh',
                    'config/remote-agents.sh', 'config/emoji.sh'):
            shutil.copy2(ROOT / rel, self.root / rel)
        source = (self.root / 'bin/remote-session.sh').read_text()
        (self.root / 'bin/library.sh').write_text(source.split('# ---- argument parsing')[0])
        (self.root / 'keys' / 'nvidia').write_text('fixture-not-a-real-key')
        self.env = dict(os.environ, HOME=str(self.root / 'home'), TMPDIR=str(self.root),
                        LA_API_KEYS_DIR=str(self.root / 'keys'),
                        PATH=str(self.root / 'stubs') + ':' + os.environ['PATH'],
                        LSOF_BUSY='1',
                        # 0.67.0: these tests plant a full 4141-4151 band, so pin the band to
                        # that range (env wins over the config default 4190) and keep the
                        # pre-0.67.0 hard fail instead of queue-and-wait
                        LA_REMOTE_PROXY_PORT_MAX='4151', LA_PORT_QUEUE_WAIT_S='0')
        self.rundir = self.root / 'local-agents-remote'
        self.rundir.mkdir()
        self.stub('lsof', '#!/bin/sh\nif [ "${LSOF_BUSY:-0}" = 1 ]; then echo 424242; exit 0; fi\nexit 1\n')

    def stub(self, name, content):
        path = self.root / 'stubs' / name
        path.write_text(content)
        path.chmod(0o755)
        return path

    def _free_port(self, extra_env=None):
        env = dict(self.env, **(extra_env or {}))
        return subprocess.run(['bash', '-c', 'source "$1"; free_port', 'x', str(self.root / 'bin/library.sh')],
                              env=env, text=True, capture_output=True)

    def _live_owner_line(self):
        p = subprocess.Popen(['sleep', '300'])
        self.addCleanup(p.kill)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(p.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        self.assertTrue(start)
        return f'{p.pid} {start}\n', p

    def test_full_band_of_live_sessions_reports_every_port_and_the_owner_pid(self):
        line, owner = self._live_owner_line()
        for p in range(4141, 4152):
            (self.rundir / f'proxy-{p}.owner').write_text(line)
        r = self._free_port({'LSOF_BUSY': '0'})      # no listener; owners alone hold the band
        self.assertEqual(r.returncode, 1)
        self.assertIn('no free port in 4141-4151', r.stderr)
        for p in range(4141, 4152):
            self.assertIn(str(p), r.stderr, f'the report must name port {p}')
        self.assertIn(str(owner.pid), r.stderr, 'the report must name the live owner pid')
        self.assertIn('live session', r.stderr)

    def test_stale_proxy_is_named_with_pid_log_age_and_reclaim_hint(self):
        stale = subprocess.Popen(['sleep', '300'])   # the stale proxy process, still listening
        self.addCleanup(stale.kill)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(stale.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        p = 4146
        (self.rundir / f'proxy-{p}.owner').write_text('999999 Mo._1_Jan_00:00:00_2024\n')  # owner gone
        (self.rundir / f'proxy-{p}.pid').write_text(f'{stale.pid} {start}\n')
        log = self.rundir / f'proxy-{p}.log'
        log.write_text('stale proxy log\n')
        subprocess.run(['touch', '-t', '202601010000', str(log)], check=True)   # log days old
        line = self._live_owner_line()[0]
        for q in range(4141, 4152):
            if q != p:
                (self.rundir / f'proxy-{q}.owner').write_text(line)
        r = self._free_port()                        # LSOF_BUSY=1: every port has a listener
        self.assertEqual(r.returncode, 1)
        self.assertIn('no free port in 4141-4151', r.stderr)
        self.assertIn(str(p), r.stderr)
        self.assertIn(str(stale.pid), r.stderr, 'the stale proxy pid must be named')
        self.assertIn('stale', r.stderr.lower())
        self.assertIn('--stop', r.stderr, 'the report must say how to reclaim the stale proxy')

    def test_missing_owner_record_is_never_called_stale(self):
        """stop_proxy's own rule: a proxy with NO owner record (older launcher) is UNKNOWN, not
        orphaned — 'unknown is not orphaned'. The band report must not label it stale or suggest
        --stop for it (adversarial review finding 2026-11-19): killing it would strand a live
        session whose ANTHROPIC_BASE_URL still points at the port."""
        stale = subprocess.Popen(['sleep', '300'])   # live proxy process, log days old, NO owner file
        self.addCleanup(stale.kill)
        start = subprocess.run(['bash', '-c', 'source "$1"; _proc_start "$2"', 'x',
                                str(self.root / 'bin/library.sh'), str(stale.pid)],
                               env=self.env, text=True, capture_output=True).stdout.strip()
        p = 4146
        (self.rundir / f'proxy-{p}.pid').write_text(f'{stale.pid} {start}\n')
        # deliberately NO proxy-4146.owner
        log = self.rundir / f'proxy-{p}.log'
        log.write_text('old\n')
        subprocess.run(['touch', '-t', '202601010000', str(log)], check=True)
        line = self._live_owner_line()[0]
        for q in range(4141, 4152):
            if q != p:
                (self.rundir / f'proxy-{q}.owner').write_text(line)
        r = self._free_port()                        # LSOF_BUSY=1: every port has a listener
        self.assertEqual(r.returncode, 1)
        line_p = next(ln for ln in r.stderr.splitlines() if ln.strip().startswith(str(p)))
        self.assertNotIn('stale', line_p.lower(), f'port {p} line must not say stale: {line_p}')
        self.assertNotIn('--stop', line_p, f'port {p} line must not suggest --stop: {line_p}')
        self.assertIn('no owner record', line_p)
        self.assertIn('unknown is not orphaned', line_p)


if __name__ == '__main__':
    if '--help' in sys.argv or '-h' in sys.argv:
        print(__doc__)
    unittest.main()


class ResultFileSeamTests(RemoteSessionTests):
    """obs 0226 seam: remote-session.sh --result-file must capture the real launch, write
    ONLY the result envelope to the file, and exit 1 when the result text carries the
    provider stream-closed marker (deleting the LA_RESULT_FILE branch turns these RED)."""

    def _claude_stub_with_stdout(self):
        self.stub('claude', '''#!/bin/sh
if [ "${1:-}" = --help ]; then echo "Offline forbidden-launch sentinel"; exit 0; fi
if [ "${1:-}" = --version ]; then echo "2.1.286"; exit 0; fi
python3 -c "import json, sys, os; json.dump(sys.argv[1:], open(os.environ['CLAUDE_ARGV'], 'w'))" "$@"
if [ -n "${STUB_CLAUDE_STDOUT:-}" ]; then printf '%s\\n' "$STUB_CLAUDE_STDOUT"; fi
exit "${STUB_CLAUDE_EXIT:-0}"
''')

    def test_result_file_gets_only_the_envelope(self):
        self._stub_full_launch()
        self._claude_stub_with_stdout()
        target = self._target()
        rf = self.root / 'result.json'
        env_line = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                               "result": "ok"})
        self.env['STUB_CLAUDE_STDOUT'] = env_line
        r = self.run_launch('gemini-flash', '--prompt', 'x', '--result-file', str(rf), cwd=target)
        self.assertTrue(rf.exists(), 'no result file: ' + r.stdout[-500:] + r.stderr[-500:])
        self.assertEqual(rf.read_text().strip(), env_line)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])

    def test_result_file_stream_closed_exits_1(self):
        self._stub_full_launch()
        self._claude_stub_with_stdout()
        target = self._target()
        rf = self.root / 'result2.json'
        env_line = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                               "result": "partial\n[free-agents] The provider closed this response mid-stream (RateLimitError, 0 s after the last data)"})
        self.env['STUB_CLAUDE_STDOUT'] = env_line
        r = self.run_launch('gemini-flash', '--prompt', 'x', '--result-file', str(rf), cwd=target)
        self.assertEqual(r.returncode, 1, (r.returncode, r.stderr[-500:]))
        env = json.loads(rf.read_text())
        self.assertIs(env['is_error'], True)
        self.assertEqual(env['subtype'], 'provider_stream_closed')
