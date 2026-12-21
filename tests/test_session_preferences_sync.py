#!/usr/bin/env python3
"""tests/test_session_preferences_sync.py — 0.59.9 pin: config/session-preferences.json 'order'
(the full-SESSION model ladder) must only name aliases the live roster still offers and that are
not retired/broken. Rule: "a retired id must never be in a fallback chain" (0.59.8, deepseek-v4.1-
flash 410 EOL 2026-11-16) — extended 2026-11-19 to the session ladder after a session launcher
put a quota-limited model on top of a full interactive session.

Also pinned: dispatch-only providers (Gemini — fine for stateless dispatches, never for full
sessions; the quota is the problem, not the model) never appear in the session order.

Usage: python3 tests/test_session_preferences_sync.py [-v]   (or pytest)
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def roster_aliases():
    """Aliases from the generated config/remote-agents.sh LA_REMOTE_AGENTS block."""
    text = (ROOT / 'config' / 'remote-agents.sh').read_text()
    # first field of a quoted roster entry — any charset, not just [a-z0-9-] (review 2026-11-19:
    # a future alias with _ . or uppercase must not false-fail the sync test)
    return set(re.findall(r'^\s*"([^"|]+)\|', text, re.MULTILINE))


def broken_aliases():
    data = json.loads((ROOT / 'config' / 'broken-nvidia-models.json').read_text())
    return {m['alias'] for m in data.get('models', [])
            if m.get('status', 'broken') == 'broken' and m.get('alias')}


class SessionPreferencesSyncTests(unittest.TestCase):
    def _prefs(self):
        return json.loads((ROOT / 'config' / 'session-preferences.json').read_text())

    def test_session_order_aliases_exist_in_roster_and_are_not_retired(self):
        order = self._prefs()['order']
        self.assertTrue(order, 'the session order must not be empty')
        roster, broken = roster_aliases(), broken_aliases()
        missing = [a for a in order if a not in roster]
        retired = [a for a in order if a in broken]
        self.assertEqual(missing, [], f'session-order aliases absent from the roster: {missing}')
        self.assertEqual(retired, [], f'retired ids must never be in a session chain: {retired}')

    def test_no_dispatch_only_provider_leads_or_fills_a_session(self):
        """Gemini aliases are dispatch-only (quota burns in minutes inside a full session,
        user 2026-11-19): none may appear in the full-session order at all."""
        order = self._prefs()['order']
        gemini = [a for a in order if a.startswith('gemini')]
        self.assertEqual(gemini, [], f'dispatch-only models must not be in the session order: {gemini}')

    def test_nemotron_ultra_is_off_the_session_ladder(self):
        """User 2026-12-19: Nemotron 3 Ultra is not strong enough (already off the dispatch ladder
        since 2026-12-07); motion-pipeline's menu follows this order, so it must not return."""
        self.assertNotIn('nvidia-nemotron-ultra', self._prefs()['order'])

    def test_session_order_is_glm_then_step5(self):
        """User 2026-12-21: Inkling 2 Small and qwen4-on-NVIDIA are OUT of the session ladder
        until proven otherwise (amendment to the 2026-12-19 placement; inkling's own quiet-window
        family evidence is a valid negative for mini, and small's 12-18 session attempts failed).
        Nemotron 3.5 Super VL also waits OUTSIDE: the user-ordered head-to-head vs
        nvidia/nemotron-3-ultra-550b-a55b is unmeasurable (NVIDIA returned HTTP 400 for the Ultra
        id on 2026-12-21, receipts sessions/nemotron-3-ultra-550b/try1/proxy.log), so the
        "genuinely better in quality" gate is unmet. Exact placement is pinned so a future edit
        must consciously rewrite this test."""
        self.assertEqual(
            self._prefs()['order'],
            ['nvidia-glm53', 'nvidia-step5-preview'],
        )

    def test_session_fallbacks_and_preferences_say_the_same_chain(self):
        """2026-12-21: the proxy fallback chain (dispatch-preferences.session_fallbacks, model
        ids) and the session ladder (session-preferences.order, aliases) drifted apart across
        0.88.2-0.91.0 (qwen4 tail vs inkling-2-small third slot). One chain, two surfaces: the
        alias sequence must map to the same provider:model-id sequence."""
        import yaml
        reg = yaml.safe_load((ROOT / 'config' / 'remote-registry.yaml').read_text())
        alias_to_model = {e['alias']: (e['provider'], e['model_id']) for e in reg['entries']}
        prefs = json.loads((ROOT / 'config' / 'dispatch-preferences.json').read_text())
        fallbacks = [f"{e['provider']}:{e['model']}"
                     for e in prefs['session_fallbacks']['order']]
        from_session_prefs = [f"{alias_to_model[a][0]}:{alias_to_model[a][1]}"
                              for a in self._prefs()['order']]
        self.assertEqual(fallbacks, from_session_prefs,
                         'session_fallbacks and session-preferences.order must be one chain')


if __name__ == '__main__':
    if '--help' in sys.argv or '-h' in sys.argv:
        print(__doc__)
    unittest.main()
