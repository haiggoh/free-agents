#!/usr/bin/env python3
"""The remote picker under a slow roster — the 2026-10-25/27 load-race family.

The reported repro (plan "csl crash bugfix", update on 0.46.6): reach "choose model"
while the roster is still loading and type into the live search — the list then stayed
empty behind a false "No API key saved yet" until csl was restarted. Root cause: a
`_regroup()` on the not-yet-landed roster set `_models_loaded = True` and rendered the
keyless instruction, so both fill sites then refused to fill. These tests pin the fix
and the no-keys semantics the fix must preserve.

Usage: python3 tests/test_picker_load_race.py -v   (or pytest)
Environment: none required; stub launchers + temp dirs per picker_harness/conftest.
"""
from pathlib import Path
import os
import sys
import unittest
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_picker_model as m  # noqa: E402
from picker_harness import RECORDER, REMOTE_INV, PilotCase, inventory_stub  # noqa: E402
import loadscale  # noqa: E402



@pytest.fixture(autouse=True)
def _sandbox_catalog_cache():
    """0.50.1: this module calls write_catalog_cache in-process from plain TestCases
    (no PilotCase env sandbox) — that wrote fixture rows into the REAL catalog cache and
    they showed up as live models. Sandbox the cache dir for every test in this file."""
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="fa-cat-cache-")
    old = os.environ.get(m.CATALOG_CACHE_DIR_ENV)
    os.environ[m.CATALOG_CACHE_DIR_ENV] = tmp
    yield
    if old is None:
        os.environ.pop(m.CATALOG_CACHE_DIR_ENV, None)
    else:
        os.environ[m.CATALOG_CACHE_DIR_ENV] = old
    shutil.rmtree(tmp, ignore_errors=True)


def slow_inventory_stub(text, secs=3):
    """inventory_stub, but the roster takes `secs` seconds to land: a deterministic
    window in which the UI is live and the roster is not. The sleep is load-scaled (0.67.11)
    like the settle window it must outlast — a fixed 3 s lost that race once loadscale worked."""
    return ("#!/bin/sh\n"
            f"sleep {secs * loadscale.current_scale():.2f}\n"
            "for a in \"$@\"; do [ \"$a\" = --inventory ] && { cat <<'EOF'\n" + text +
            "EOF\nexit 0; }; done\n" + RECORDER.split("\n", 1)[1])


class LoadRaceRegressions(PilotCase):
    """The reported repro, end to end against the real picker."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_search_during_roster_load_does_not_poison_the_screen(self):
        stub = Path(self.env["CSL_REMOTE_LAUNCHER"])
        stub.write_text(slow_inventory_stub(REMOTE_INV))
        stub.chmod(0o755)

        async def scenario(app, pilot, h):
            sm = app.screen_model
            # The race window must be OPEN, else this test proves nothing.
            self.assertIn("remote", getattr(app, "_loading", set()),
                          "roster already landed; the stub's sleep is too short")
            self.assertEqual(sm.agents, [])
            sm._toggle_choose_model()      # the user reaches "choose model" at once
            app.render_model()
            sm.set_search("g")             # ...and types before the roster arrives
            app.render_model()
            await h.settle(secs=8)         # the roster lands NOW
            self.assertTrue(sm.agents, "roster never reached the screen — poisoned")
            self.assertNotIn("__nokeys__", [g.id for g in sm.accordion.groups],
                             "an unlanded roster must not read as 'no API key'")
            self.assertTrue(any(not g.id.startswith("__") for g in sm.accordion.groups),
                            "provider groups never rendered after the load race")

        self.run_picker(scenario, start="remote")


class WarmCacheHydration(PilotCase):
    """A remote screen built from a WARM roster cache must paint the providers' disk-cached
    catalogs at once — not only when the roster lands mid-view (the common path never did)."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_cached_catalogs_paint_when_navigating_to_remote(self):
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/test-cat-row", True)])

        async def scenario(app, pilot, h):
            # 0.67.10: the roster lands after its local-capable verdicts (loader thread), so
            # wait for it by condition — settle's fixed window lost the race under -n load.
            await h.wait_for(lambda: "remote" in app.cache, "the roster to land")
            await h.press("r")             # goto remote with the roster already cached
            sm = app.screen_model
            self.assertIsInstance(sm, m.RemoteScreen)
            self.assertTrue(sm.agents, "precondition: the goto path got the cached roster")
            sm._toggle_choose_model()
            app.render_model()
            self.assertTrue(sm.catalogs.get("nvidia"),
                            "disk-cached catalog never painted on the goto path")
            # By IDENTITY, not display text: catalog rows render humanized names.
            self.assertIn(("item", "cat:nvidia:nvidia/test-cat-row"), app.row_ids,
                          "cached catalog row not rendered among the picker's rows")

        self.run_picker(scenario, start="home")


def models_stub(rows_by_alias, secs=0):
    """inventory_stub plus `--models <alias>` answers (one TSV row set per provider).
    Catalog calls fall through to the recorder, so launches() sees every fetch.
    secs sleeps before answering ANY call, keeping the whole load in one settle window
    (load-scaled, like the window)."""
    cases = []
    for alias, rows in rows_by_alias.items():
        if rows:
            args = " ".join("'" + r.replace("'", "'\\''") + "'" for r in rows)
            cases.append(f"    {alias}) printf '%s\\n' {args} ;;")
    return ("#!/bin/sh\n" + (f"sleep {float(secs) * loadscale.current_scale():.2f}\n" if secs else "")
            + "for a in \"$@\"; do [ \"$a\" = --inventory ] && { cat <<'EOF'\n" + REMOTE_INV +
            "EOF\nexit 0; }; done\n"
            "if [ \"$2\" = \"--models\" ]; then\n  case \"$3\" in\n" +
            "\n".join(cases) + "\n  esac\nfi\n" + RECORDER.split("\n", 1)[1])


class _EagerEnv(PilotCase):
    """Shared env for the eager-warm-up tests: gate ON, and a stub that answers
    `--models <alias>` from MODELS. A base class so subclasses don't re-run each other's
    tests (unittest would collect inherited ones too)."""

    MODELS = {
        "nvidia-a": ['nvidia/cat-one\t{"tools": true}', "nvidia/cat-two\t{}", "nvidia/cat-three\t{}"],
        "gemini-flash": ["gemini/gcat-one\t{}"],
        "cerebras-oss": [],
    }

    def setUp(self):
        super().setUp()
        os.environ["LA_EAGER_CATALOGS"] = "1"   # the harness default opts the suite out
        # 0.50.1: fresh-cache skip would bypass the live fetches these tests assert —
        # pin max age to 0 so the eager path always goes live under test.
        os.environ["LA_CATALOG_CACHE_MAX_AGE_H"] = "0"
        self.addCleanup(os.environ.pop, "LA_CATALOG_CACHE_MAX_AGE_H", None)

    def _install_stub(self, secs=0):
        stub = Path(self.env["CSL_REMOTE_LAUNCHER"])
        stub.write_text(models_stub(self.MODELS, secs=secs))
        stub.chmod(0o755)


class EagerStartupFetch(_EagerEnv):
    """The startup warm-up fetches every keyed provider's catalog once per session, so the
    home count and the model lists are real from the first paint (user decision 2026-10-27)."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_every_keyed_provider_catalog_fetches_once_at_startup(self):
        self._install_stub()

        async def scenario(app, pilot, h):
            await h.settle()
            seen = [r for r in self.launches() if "--models" in r["argv"]]
            aliases = {r["argv"][r["argv"].index("--models") + 1] for r in seen}
            self.assertEqual(aliases, {"nvidia-a", "gemini-flash", "cerebras-oss"},
                             f"catalog fetches scheduled for: {aliases or 'nothing'}")

        self.run_picker(scenario, start="home")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_store_seeds_from_disk_and_records_landings(self):
        self._install_stub()
        m.write_catalog_cache("nvidia", [m.CatalogModel("nvidia/c1", True),
                                         m.CatalogModel("nvidia/c2", True)])
        (Path(self.env["LA_REMOTE_CATALOG_CACHE_DIR"]) / "gemini.json").write_text("{corrupt")

        async def scenario(app, pilot, h):
            await h.settle()
            # nvidia: 2 seeded from disk, overwritten by the 3-row landing;
            # gemini: corrupt file seeds nothing, its landing records 1;
            # cerebras: an EMPTY success is inconclusive, so it records nothing
            # (review finding 5: it must not be pinned pinned-only nor block the disk).
            self.assertEqual(app.catalog_counts, {"nvidia": 3, "gemini": 1, "cerebras": 0})
            self.assertEqual([c.model_id for c in app.catalog_rows["nvidia"]],
                             ["nvidia/cat-one", "nvidia/cat-two", "nvidia/cat-three"])
            self.assertNotIn("cerebras", app.catalog_rows,
                             "an empty live reply must not count as the provider's catalog")

        self.run_picker(scenario, start="home")


class HomeCatalogCount(_EagerEnv):
    """The home row counts the full catalog sum over the providers the user has keys for —
    never the agent roster ("(51 listed)" was stale fiction), and 0 for a keyless user."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_home_lists_the_catalog_sum(self):
        # secs=3 keeps the "?" phase observable: the stub sleeps on every call, so the
        # roster AND the catalog fetches land inside the same settle window.
        self._install_stub(secs=3)

        async def scenario(app, pilot, h):
            self.assertIn("remote", getattr(app, "_loading", set()))
            self.assertIn("(? listed)", h.text(), "unknown total must read ?, not a stale roster count")
            await h.settle(secs=8)     # stubs sleep 3s each: the fetches land inside this window
            self.assertIn("(4 listed)", h.text(), f"home label: {h.labels('actions')}")

        self.run_picker(scenario, start="home")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_keyless_user_reads_zero_listed(self):
        keyless = REMOTE_INV.replace("\t0\t1\n", "\t0\t0\n")
        stub = Path(self.env["CSL_REMOTE_LAUNCHER"])
        stub.write_text(inventory_stub(keyless))
        stub.chmod(0o755)

        async def scenario(app, pilot, h):
            await h.settle()
            self.assertIn("(0 listed)", h.text(), f"home label: {h.labels('actions')}")

        self.run_picker(scenario, start="home")


class SubheadlineCounts(unittest.TestCase):
    """The remote screen's "N model(s) visible (hidden: M)" line counts catalog rows too,
    and stays consistent with what the list actually renders (2026-10-27 plan)."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_visible_hidden_counts_catalog_rows(self):
        s = m.Settings()                     # show_old defaults False
        s.catalog_model_old = lambda prov, mid: mid.endswith("-old")
        pinned = m.RemoteAgent("nvidia-a", "nvidia", "NVIDIA A", "unknown",
                               has_key=True, model_id="nvidia/pinned-one")
        lane = m.RemoteScreen(s, [pinned], owner=m.DIRECT_ROOT)
        lane.set_catalog("nvidia-a", [
            m.CatalogModel("nvidia/pinned-one", True),   # duplicate of the pinned row
            m.CatalogModel("nvidia/cat-two", True),
            m.CatalogModel("nvidia/cat-three", True),
            m.CatalogModel("nvidia/cat-old", True),      # hidden by the age filter
        ], None)
        self.assertEqual(lane.policy, "3 model(s) visible  (hidden: 1)")
        lane.set_search("two")
        self.assertIn('matching "two"', lane.policy)     # the search line keeps its form


class VerdictMemo(PilotCase):
    """The per-row verdicts (fit/params/old) are computed ONCE per model per session: a
    regroup asks for every row of every provider, and the estimator reads its cache files
    from disk on every call — the 2026-10-28 freeze (4000+ rows, multi-second stalls).
    A PilotCase so the suite's skip path covers it: the ship gate runs pytest on an
    interpreter without textual (plain import of the picker module would error there)."""
    """The per-row verdicts (fit/params/old) are computed ONCE per model per session: a
    regroup asks for every row of every provider, and the estimator reads its cache files
    from disk on every call — the 2026-10-28 freeze (4000+ rows, multi-second stalls)."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_verdicts_computed_once_per_model(self):
        import session_picker as sp
        calls = []
        sp._VERDICT_MEMO.clear()
        sp._footprint()   # warm the module singleton so the memo, not the import, is measured

        def fake_estimate(model_id, use_hf, hf_offline):
            calls.append(model_id)
            return {"suggested": "local-capable"}
        fp = sp._footprint()
        real_estimate = fp.estimate
        fp.estimate = fake_estimate
        try:
            self.assertTrue(sp.catalog_local_capable("prov", "p/m-one"))
            self.assertTrue(sp.catalog_local_capable("prov", "p/m-one"))   # memo hit: NO new call
            self.assertTrue(sp.catalog_local_capable("other", "p/m-one"))  # provider is not part of the verdict
            self.assertEqual(len(calls), 1, "a repeated verdict call recomputed the estimate")
        finally:
            fp.estimate = real_estimate
            sp._VERDICT_MEMO.clear()

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_memo_can_be_bypassed(self):
        # Mutation guard for the test above: popping the memo entry must recompute.
        import session_picker as sp
        calls = []
        sp._VERDICT_MEMO.clear()
        fp = sp._footprint()
        real_estimate = fp.estimate
        fp.estimate = lambda mid, use_hf, hf_offline: calls.append(mid) or {"suggested": "cloud"}
        try:
            sp.catalog_local_capable("prov", "p/m-two")
            first = len(calls)
            sp._VERDICT_MEMO.pop(("cap", "p/m-two"), None)
            sp.catalog_local_capable("prov", "p/m-two")
            self.assertGreater(len(calls), first, "removing the memo entry did not recompute — nothing was pinned")
        finally:
            fp.estimate = real_estimate
            sp._VERDICT_MEMO.clear()


class LoadingPlaceholder(PilotCase):
    """While the model list is loading, the empty-list placeholder plays the same hourglass
    animation as the status line — not a static "nothing to show here yet" (2026-10-28)."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_placeholder_animates_while_loading_then_yields_to_rows(self):
        import session_picker as sp
        stub = Path(self.env["CSL_REMOTE_LAUNCHER"])
        stub.write_text(slow_inventory_stub(REMOTE_INV, secs=3))
        stub.chmod(0o755)

        async def scenario(app, pilot, h):
            sm = app.screen_model
            sm._toggle_choose_model()
            app.render_model()
            ol = app.query_one("#rows")
            first = str(ol.get_option_at_index(0).prompt)
            self.assertIn("loading", first, f"placeholder while loading reads: {first!r}")
            app._tick_loading()
            app._tick_loading()
            app._tick_loading()
            second = str(ol.get_option_at_index(0).prompt)
            self.assertNotEqual(first, second, "the placeholder does not animate")
            await h.settle(secs=8)
            self.assertGreater(ol.option_count, 1, "real rows never replaced the placeholder")

        self.run_picker(scenario, start="remote")


class ReviewFixPass(PilotCase):
    """Findings from the 0.47.0 whole-branch review (DeepSeek V4.1 Flash, cross-family)."""

    MODELS = {
        "nvidia-a": ['nvidia/cat-one\t{"tools": true}', "nvidia/cat-two\t{}", "nvidia/cat-three\t{}"],
        "gemini-flash": ["gemini/gcat-one\t{}"],
        "cerebras-oss": [],
    }

    def setUp(self):
        super().setUp()
        os.environ["LA_EAGER_CATALOGS"] = "1"

    def _install_stub(self, secs=0):
        stub = Path(self.env["CSL_REMOTE_LAUNCHER"])
        stub.write_text(models_stub(self.MODELS, secs=secs))
        stub.chmod(0o755)

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_a_pre_warm_verdict_does_not_outlive_the_warmup(self):
        # Finding 1: a verdict computed while the HF cache was still cold (fail-open)
        # must be recomputed after the warm-up fills it.
        import session_picker as sp
        sp._VERDICT_MEMO.clear()
        fp = sp._footprint()
        real_created, real_total = fp.hf_created, fp.hf_total_params
        fp.hf_created = lambda mid: None                      # cold cache: fail-open "not old"
        try:
            self.assertFalse(sp.catalog_model_old("prov", "p/m-old"))
            fp.hf_created = lambda mid: "2023-01-01T00:00:00Z"    # the warm-up fills it
            fp.hf_total_params = lambda mid, timeout=4.0: (7_000_000_000, "org/repo")
            sp._warm_hf_cache("prov", ["p/m-old"])    # (provider, ids) since 0.55.8; red since then
            self.assertTrue(sp.catalog_model_old("prov", "p/m-old"),
                            "the pre-warm verdict survived the warm-up")
        finally:
            fp.hf_created, fp.hf_total_params = real_created, real_total
            sp._VERDICT_MEMO.clear()

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_b_counts_record_on_landings_even_with_the_eager_gate_off(self):
        # Finding 2: with LA_EAGER_CATALOGS=0 nothing seeds catalog_counts, and the
        # hasattr guard then dropped every landing's count — home read 0 while the
        # groups listed thousands.
        self._install_stub()
        os.environ["LA_EAGER_CATALOGS"] = "0"
        self.addCleanup(os.environ.__setitem__, "LA_EAGER_CATALOGS", "1")

        async def scenario(app, pilot, h):
            await h.press("r")
            sm = app.screen_model
            sm._toggle_choose_model()
            app.render_model()
            sm.set_search("cat")        # a live search loads every keyed roster unprompted
            await h.settle(secs=8)
            self.assertEqual(app._home_catalog_total(), 4,
                             "landings under the eager opt-out must still count — "
                             f"got {getattr(app, 'catalog_counts', None)}")
            self.assertEqual(app.catalog_counts.get("nvidia"), 3)

        self.run_picker(scenario, start="remote")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_c_empty_success_does_not_pin_the_provider_pinned_only(self):
        # Finding 5: a transient empty response was recorded as success, which blocked
        # re-fetch AND hydrate — the disk cache was never consulted either.
        self._install_stub()
        m.write_catalog_cache("cerebras", [m.CatalogModel("cerebras/disk-one", True),
                                           m.CatalogModel("cerebras/disk-two", True)])

        async def scenario(app, pilot, h):
            await h.settle()                     # eager landings: cerebras answered EMPTY
            await h.press("r")
            sm = app.screen_model
            sm._toggle_choose_model()
            app.render_model()
            rows = app.query_one("#rows")
            ids = [str(rows.get_option_at_index(i).prompt) for i in range(rows.option_count)]
            self.assertTrue(sm.catalogs.get("cerebras"),
                            f"disk cache never consulted after an empty live reply: {ids[:6]}")

        self.run_picker(scenario, start="home")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_d_live_landings_hydrate_a_screen_built_later(self):
        # Coverage pin (review finding 13): the in-memory overlay path — an eager landing
        # with NO disk cache must paint when the remote screen is built later.
        self._install_stub()

        async def scenario(app, pilot, h):
            await h.settle()                     # eager landings populate catalog_rows
            await h.press("r")
            sm = app.screen_model
            sm._toggle_choose_model()
            app.render_model()
            self.assertIn(("item", "cat:nvidia:nvidia/cat-one"), app.row_ids,
                          "a live landing did not hydrate the screen built later")

        self.run_picker(scenario, start="home")


class VersionSurfaces(PilotCase):
    """Version visibility (user request 2026-10-28): antenna before arm in the title, a
    small print row on home, an About screen, and LA_FREE_AGENTS_VERSION on every launch."""

    def _policy_text(self, app):
        from textual.widgets import Static
        return str(app.query_one("#policy", Static).render())

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_title_shows_the_antenna_before_the_arm(self):
        async def scenario(app, pilot, h):
            title = h.title()
            self.assertLess(title.index("\U0001F4E1"), title.index("\U0001F9BE"), f"title: {title}")
        self.run_picker(scenario, start="home")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_home_version_renders_in_its_own_widget(self):
        # 0.47.2 (user 2026-10-29): the version is NOT part of the subheadline — it has its
        # own #version widget in its own colour, so it reads as a footer, not the subtitle.
        import session_picker_model as m
        from textual.widgets import Static
        async def scenario(app, pilot, h):
            self.assertNotIn(f"free-agents v{m.plugin_version()}", self._policy_text(app))
            vtext = str(app.query_one("#version", Static).render())
            self.assertIn(f"free-agents v{m.plugin_version()}", vtext)
        self.run_picker(scenario, start="home")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_about_screen_shows_version_and_paths(self):
        # 0.48.0: the version is the bottom #version footer on About too (like Home), plus
        # a sentence at the top of the policy; the install path stays in the policy.
        import session_picker_model as m
        from textual.widgets import Static
        async def scenario(app, pilot, h):
            await h.press("i")
            self.assertEqual(h.screen(), "AboutScreen")
            vtext = str(app.query_one("#version", Static).render())
            self.assertIn(f"free-agents v{m.plugin_version()}", vtext)
            self.assertIn(f"free-agents v{m.plugin_version()}", self._policy_text(app))  # top sentence
            self.assertIn(str(Path(h.case.sp.__file__).resolve().parent.parent), self._policy_text(app))  # install path
            await h.press("b")
            self.assertEqual(h.screen(), "HomeScreen")
        self.run_picker(scenario, start="home")

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_launch_carries_the_version_env(self):
        import session_picker_model as m
        async def scenario(app, pilot, h):
            await h.press("r"); await h.press("c")
            await h.wait_text("NVIDIA A", secs=10)
            await h.goto_row("item", "nvidia-a")
            await h.press("enter")
            await h.settle()
            recs = [r for r in self.launches()
                    if r["prog"] == "remote-session.sh" and "--models" not in r["argv"]]
            self.assertTrue(recs, f"no launch recorded; got {[r['argv'] for r in self.launches()]}")
            self.assertEqual(recs[-1]["env"].get("LA_FREE_AGENTS_VERSION"), m.plugin_version())
        self.run_picker(scenario, start="home")


class NoKeysSemantics(unittest.TestCase):
    """`__nokeys__` is an instruction for a keyless roster — never for an unlanded one."""

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_keyless_roster_still_shows_the_nokeys_instruction(self):
        agents = [m.RemoteAgent(f"a{i}", "prov", f"Model {i}", "free", has_key=False)
                  for i in range(3)]
        lane = m.RemoteScreen(m.Settings(), agents, owner=m.DIRECT_ROOT)
        self.assertIn("__nokeys__", [g.id for g in lane.accordion.groups])
        self.assertTrue(lane._models_loaded)

    # load_sensitive: drives the real picker in pilot processes; 0.92.1 gate flaked the family at load ~21-27
    @pytest.mark.load_sensitive
    def test_unlanded_roster_renders_neither_nokeys_nor_loaded(self):
        lane = m.RemoteScreen(m.Settings(), [], owner=m.DIRECT_ROOT)
        self.assertNotIn("__nokeys__", [g.id for g in lane.accordion.groups])
        self.assertFalse(lane._models_loaded)


if __name__ == "__main__":
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__.strip())
        sys.exit(0)
    unittest.main()
