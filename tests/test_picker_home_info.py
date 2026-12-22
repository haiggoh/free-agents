#!/usr/bin/env python3
"""csl Home: every action row gets an infobox entry, and the orphan row says WHAT it acts on.

User 2026-12-21: the "Clean up orphans" row landed without context — the reader could not tell
it operates on the ACTIVE LOCAL MODEL SERVERS — and Home had no per-row infobox at all (the lane
screens have had one since R5; Home only needs to opt in plus an actions-row hop in the front
end, whose keyboard branch was a literal `pass`).

Model-side tests run on any python; the hover wiring drives the real picker through the Pilot
harness with a synthetic Hovered on the #actions list.
Run: picker-venv python -m pytest tests/test_picker_home_info.py -q
Mutation: dropping the actions branch in on_hover_option_list_hovered makes
test_hover_on_actions_shows_the_row_info fail (the info falls back to the header line);
emptying an info_text entry or dropping the prefix makes the model tests fail.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
sys.path.insert(0, str(ROOT / "tests"))
import session_picker_model as m  # noqa: E402
from picker_harness import PilotCase  # noqa: E402  (textual stays lazy; harness skips sans venv)


def home():
    h = m.HomeScreen(m.Settings())
    h.calls = []
    h.on_evict = lambda mode, argv: h.calls.append((mode, argv))
    return h


class HomeRowInfo(unittest.TestCase):
    def test_orphan_row_leads_with_the_server_context(self):
        label = {a.key: a for a in home().actions()}["x"].label
        self.assertIn("Active local model servers:", label,
                      f"the row must say what it acts on:\n{label}")

    def test_every_home_row_has_an_infobox_entry(self):
        h = home()
        fallback = h.info_text("not-a-key").strip()
        self.assertTrue(fallback, "the no-row (Home header) entry is missing")
        for key in [a.key for a in h.actions()]:
            text = h.info_text(key)
            self.assertTrue(text and text.strip(), f"row {key!r} has no infobox entry")
            self.assertNotIn("TODO", text, f"row {key!r}: placeholder text shipped")
            self.assertNotEqual(text.strip(), fallback,
                                f"row {key!r} fell back to the header — no dedicated entry")
        self.assertTrue(h.info_text(None).strip(), "no-row (Home header) entry missing")

    def test_orphan_info_names_the_mechanism_and_the_safety(self):
        text = home().info_text("x")
        self.assertIn("idle", text, text)
        self.assertIn("VRAM", text, text)
        self.assertIn("live session", text, text)  # the protection clause, not the inflection


class HomeInfoWiring(PilotCase):
    def test_hover_on_actions_shows_the_row_info(self):
        seen = {}

        async def scenario(app, pilot, h):
            from textual.widgets import OptionList, Static
            import session_picker as sp
            actions = app.query_one("#actions", OptionList)
            xidx = next(i for i in range(actions.option_count)
                        if str(actions.get_option_at_index(i).id or "").startswith("a:")
                        and app.action_ids[int(actions.get_option_at_index(i).id[2:])].key == "x")
            actions.post_message(sp.HoverOptionList.Hovered(xidx, actions))
            await h.settle()
            info = app.query_one("#info", Static)
            seen["info"] = str(info.renderable) if info.display else "<hidden>"

        self.run_picker(scenario, start="home")
        self.assertIn("Sweep the active local model servers", seen.get("info", ""), seen)
        self.assertIn("idle", seen.get("info", ""), seen)


if __name__ == "__main__":
    unittest.main()
