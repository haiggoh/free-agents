"""tests/test_paid_filter_picker.py — 0.69.0: csl hides paid models by default and labels them.

remote-session.sh --inventory now reports tier `paid` for every row of a registry-paid provider;
roster rows can also be `paid_only`. Catalog rows take the provider's tier through _catalog_tier,
so a paid provider with no pinned row still reads paid.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import session_menu_state as sms  # noqa: E402
import session_picker_model as m  # noqa: E402

LABEL = "💳 paid — fails without credits"


def agent(provider, tier, alias=None):
    return m.RemoteAgent(alias or f"{provider}-{tier}", provider, f"{provider} model", tier,
                         model_id=f"{provider}/model-{tier}")


class PaidFilter(unittest.TestCase):
    def test_paid_and_paid_only_hidden_by_default(self):
        rows = [agent("nvidia", "unknown"), agent("llm7", "paid"), agent("mistral", "paid_only")]
        self.assertEqual([a.provider for a in m.visible_agents(m.Settings(), rows)], ["nvidia"])

    def test_paid_shown_when_the_filter_is_off(self):
        rows = [agent("nvidia", "unknown"), agent("llm7", "paid"), agent("mistral", "paid_only")]
        s = m.Settings(remote_filters={"paid_shown": True})
        self.assertEqual([a.provider for a in m.visible_agents(s, rows)], ["nvidia", "llm7", "mistral"])

    def test_tier_label_names_the_cost(self):
        self.assertEqual(m.tier_label("paid", "llm7"), LABEL)
        self.assertEqual(m.tier_label("paid_only", "mistral"), LABEL)
        self.assertNotIn("paid", m.tier_label("renewing_free", "gemini"))

    def test_catalog_tier_follows_the_registry_without_a_pinned_row(self):
        self.assertEqual(m._catalog_tier("llm7", None), "paid")
        self.assertEqual(m._catalog_tier("zai", None), "unknown")
        self.assertEqual(m._catalog_tier("groq", agent("groq", "renewing_free")), "renewing_free")
        self.assertEqual(m._catalog_tier("vercel", agent("vercel", "unknown")), "paid")


class PaidFilterRow(unittest.TestCase):
    def test_row_p_toggles_and_persists_paid_shown(self):
        s = m.Settings(remote_filters={"large_context_only": True})
        scr = m.RemoteFiltersScreen(s)
        row = next(a for a in scr.actions() if a.key == "p")
        self.assertIn("Paid models", row.label)
        self.assertIn("HIDDEN", row.label)
        row.run()
        self.assertIs(s.remote_filters["paid_shown"], True)
        self.assertIs(sms.load(sms.config_dir()).remote_filters.get("paid_shown"), True)
        row = next(a for a in scr.actions() if a.key == "p")
        self.assertIn("SHOWN", row.label)
        row.run()
        self.assertIs(sms.load(sms.config_dir()).remote_filters.get("paid_shown"), False)


def _labels(groups):
    """Every rendered row label under groups, nested provider groups included."""
    out = {}
    for g in groups:
        for i in getattr(g, "items", []) or []:
            if isinstance(i, m.Group):
                out.update(_labels([i]))
            else:
                out[i.id] = i.label
    return out


class PaidRowsAreLabelledWhereverShown(unittest.TestCase):
    """QC gaps 2+3 (2026-12-03 review): catalog rows and Lowkey's API rows must carry the label."""

    def setUp(self):
        import os
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        old = os.environ.get(m.CATALOG_CACHE_DIR_ENV)
        os.environ[m.CATALOG_CACHE_DIR_ENV] = d.name   # never the real catalog cache
        self.addCleanup(lambda: os.environ.pop(m.CATALOG_CACHE_DIR_ENV) if old is None
                        else os.environ.__setitem__(m.CATALOG_CACHE_DIR_ENV, old))

    def _remote(self, **filters):
        s = m.Settings(remote_filters=filters or None)
        rows = [m.RemoteAgent("llm7", "llm7", "LLM7 (choose model)", "paid", model_id="SELECT"),
                m.RemoteAgent("groq-x", "groq", "Groq X", "renewing_free", model_id="vendor/gx")]
        lane = m.RemoteScreen(s, rows, owner=m.DIRECT_ROOT)
        lane._choose_model_visible = True
        lane.accordion.expand("llm7")
        lane.catalog_kind_needed()
        lane.set_catalog("llm7", [m.CatalogModel("vendor/paid-cat")], None)
        return _labels(lane.groups())

    def test_remote_catalog_row_of_a_paid_provider_hidden_by_default(self):
        self.assertNotIn("cat:llm7:vendor/paid-cat", self._remote())

    def test_remote_catalog_row_of_a_paid_provider_labelled_when_shown(self):
        labels = self._remote(paid_shown=True)
        self.assertIn(LABEL, labels["cat:llm7:vendor/paid-cat"])

    def test_lowkey_api_rows_of_a_paid_provider_are_labelled(self):
        s = m.Settings()
        lk = m.LowkeyScreen(s, [m.LocalModel(alias="qwen-3.8-operator", family="qwen")],
                            api_agents=[m.RemoteAgent("llm7-a", "llm7", "LLM7 A", "paid", model_id="vendor/l"),
                                        m.RemoteAgent("gem", "gemini", "Gemini F", "renewing_free",
                                                      model_id="vendor/g")])
        lk.set_api_catalogs({})
        labels = _labels(lk.groups())
        self.assertIn(LABEL, labels["llm7:vendor/l"])
        self.assertNotIn(LABEL, labels["gemini:vendor/g"])


if __name__ == "__main__":
    unittest.main()
