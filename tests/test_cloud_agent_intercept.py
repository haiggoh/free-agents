#!/usr/bin/env python3
"""hooks/cloud-agent-intercept.py through the REAL hook contract (stdin JSON -> stdout JSON).

Covers (0.43.0, cloud-screen plan Task 5): the three routing modes from cloud_session_env —
free-first (deny+redirect, ONE paid call after this session's free attempts are honestly
exhausted, via the fallback mark), free-only (deny, never falls back), paid (pass through) —
plus the legacy FA_REPLACE_AGENTS mapping, free sessions untouched, fail-open on bad input and
on a corrupt settings layer, and the Agent matcher in hooks.json. Config dir, mark dir, state
and plugin root are temp paths; the user's real ~/.claude is never read for a verdict."""
import json
import os
import pytest
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "cloud-agent-intercept.py"
sys.path.insert(0, str(ROOT / "bin"))
import fa_fallback_mark as fm  # noqa: E402


class Hook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.cfg = t / "cfg"
        self.cfg.mkdir()
        self.marks = t / "marks"
        self.marks.mkdir()
        self.root = t / "plugin"
        (self.root / "bin").mkdir(parents=True)
        self.got = t / "got.json"
        tool = self.root / "bin" / "free-agent-tool.py"
        tool.write_text("import sys\nopen(%r,'w').write(sys.stdin.read())\nprint('{\"content\":\"ok\"}')\n" % str(self.got))

    def run_hook(self, payload, **env):
        e = {k: v for k, v in os.environ.items()
             if k not in ("ANTHROPIC_BASE_URL", "FA_REPLACE_AGENTS", "FA_ROUTE_AGENT",
                          "FA_ROUTE_WORKFLOW", "FA_FALLBACK_MARK_DIR", "CLAUDE_CONFIG_DIR")}
        e.update(CLAUDE_CONFIG_DIR=str(self.cfg), FA_FALLBACK_MARK_DIR=str(self.marks),
                 CLAUDE_PLUGIN_ROOT=str(self.root), **env)
        r = subprocess.run([sys.executable, str(HOOK)],
                           input=payload if isinstance(payload, str) else json.dumps(payload),
                           capture_output=True, text=True, env=e, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def write_settings(self, env_extra):
        (self.cfg / "settings.json").write_text(json.dumps({"env": env_extra}))

    AGENT = {"tool_name": "Agent", "tool_input": {"prompt": "it's \"done\" $HOME `x`", "description": "probe",
                                                  "subagent_type": "code-reviewer"}, "session_id": "sess-h1"}

    def test_free_sessions_untouched(self):
        for base in ("http://localhost:4141", "http://127.0.0.1:8000"):
            self.assertIsNone(self.run_hook(self.AGENT, ANTHROPIC_BASE_URL=base, FA_ROUTE_AGENT="free-only"))
        self.assertEqual(list(self.marks.iterdir()), [], "a free session never consumes a mark")

    def test_other_tools_untouched(self):
        self.assertIsNone(self.run_hook({"tool_name": "Bash", "tool_input": {}}, FA_ROUTE_AGENT="free-only"))

    def test_paid_mode_passes_through(self):
        self.assertIsNone(self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example",
                                        FA_ROUTE_AGENT="paid"))

    def test_legacy_opt_out_still_means_paid(self):
        self.assertIsNone(self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example",
                                        FA_REPLACE_AGENTS="0"))

    def test_free_first_default_denies_with_a_redirect_that_runs(self):
        out = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example")
        self.assertEqual(out["permissionDecision"], "deny")
        reason = out["permissionDecisionReason"]
        lines = reason.splitlines()
        start = next(i for i, ln in enumerate(lines) if "free-agent-tool.py" in ln)
        delim = lines[start].rsplit("<<'", 1)[1].rstrip("'")
        end = lines.index(delim, start + 1)
        cmd = "\n".join(ln.strip() if i == 0 else ln for i, ln in enumerate(lines[start:end + 1]))
        subprocess.run(["bash", "-c", cmd], check=True, timeout=10)
        sent = json.loads(self.got.read_text())
        self.assertEqual(sent["prompt"], self.AGENT["tool_input"]["prompt"], "prompt passed verbatim")
        self.assertEqual(sent["subagent_type"], "code-reviewer")

    def test_deny_reason_leads_with_the_remote_lane_mark(self):
        # exact pin (branding/credit-moments): a cloud session carries 📡 — the remote
        # free lane the redirect steers to; the heredoc line below must stay intact
        out = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example",
                            LA_SESSION_KIND_EMOJI="")
        reason = out["permissionDecisionReason"]
        self.assertTrue(reason.startswith("📡 free-agents: replacement:"), reason[:60])

    def test_free_only_denies_and_says_it_never_falls_back(self):
        self.write_settings({cse_key() : "free-only"})
        out = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("never", out["permissionDecisionReason"].lower())

    def test_free_first_with_a_valid_mark_lets_exactly_one_call_through(self):
        old_dir = os.environ.get("FA_FALLBACK_MARK_DIR")
        os.environ["FA_FALLBACK_MARK_DIR"] = str(self.marks)   # write AND assertions in the sandbox
        try:
            fm.write_mark("sess-h1", [{"id": "gemini-3.8-flash", "provider": "gemini", "ok": False}])
            self.assertIsNone(self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example"),
                              "the armed mark lets the ONE native paid call through")
            self.assertFalse(fm.mark_path("sess-h1").exists(), "the mark is consumed (single use)")
        finally:
            if old_dir is None:
                os.environ.pop("FA_FALLBACK_MARK_DIR", None)
            else:
                os.environ["FA_FALLBACK_MARK_DIR"] = old_dir
        out = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example")
        self.assertEqual(out["permissionDecision"], "deny", "the second call is redirected again")

    def test_undecided_is_never_asked(self):
        out = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example")
        self.assertEqual(out["permissionDecision"], "deny", "an undecided user gets the redirect")
        self.assertNotEqual(out["permissionDecision"], "ask")
        out2 = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example")
        self.assertEqual(out2["permissionDecision"], "deny", "and again — no ask-once state file")

    def test_expired_mark_does_not_arm_the_paid_path(self):
        old_dir = os.environ.get("FA_FALLBACK_MARK_DIR")
        os.environ["FA_FALLBACK_MARK_DIR"] = str(self.marks)
        try:
            fm.write_mark("sess-h1", [], ttl_s=1)
            # The SUBPROCESS decides expiry with its own clock, so backdate the file instead
            # of patching this process's clock.
            mp = fm.mark_path("sess-h1")
            doc = json.loads(mp.read_text())
            doc["written_at"] -= 60
            mp.write_text(json.dumps(doc))
            out = self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example")
        finally:
            if old_dir is None:
                os.environ.pop("FA_FALLBACK_MARK_DIR", None)
            else:
                os.environ["FA_FALLBACK_MARK_DIR"] = old_dir
        self.assertEqual(out["permissionDecision"], "deny")

    def test_fail_open_on_garbage(self):
        self.assertIsNone(self.run_hook("not json", FA_ROUTE_AGENT="free-only"))

    def test_fail_open_when_the_settings_layer_is_corrupt(self):
        (self.cfg / "settings.json").write_text("not an object{")
        self.assertIsNone(self.run_hook(self.AGENT, ANTHROPIC_BASE_URL="https://gw.example"),
                          "a corrupt settings layer never blocks the user's Agent")

    def test_native_login_counts_as_cloud(self):
        out = self.run_hook(self.AGENT, FA_ROUTE_AGENT="free-only")
        self.assertEqual(out["permissionDecision"], "deny")

    def test_help_names_the_modes(self):
        r = subprocess.run([sys.executable, str(HOOK), "--help"], capture_output=True, text=True, timeout=5,
                           stdin=subprocess.PIPE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("FA_ROUTE_AGENT", r.stdout)
        self.assertIn("free-first", r.stdout)
        self.assertEqual(subprocess.run([sys.executable, str(HOOK), "--bogus"], capture_output=True).returncode, 2)

    def test_registered_on_agent_matcher(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        entry = [h for h in hooks if any("cloud-agent-intercept.py" in x["command"] for x in h["hooks"])]
        self.assertEqual(len(entry), 1)
        # 0.54.0: Agent AND Workflow are both routed (route[agent] / route[workflow])
        self.assertEqual(entry[0]["matcher"], "Agent|Workflow")
        # and a PostToolUse entry releases the atomically claimed fallback mark
        post = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"].get("PostToolUse", [])
        post_entry = [h for h in post if any("cloud-agent-intercept.py" in x["command"] for x in h["hooks"])]
        self.assertEqual(len(post_entry), 1)
        self.assertEqual(post_entry[0]["matcher"], "Agent|Workflow")


def cse_key():
    from cloud_session_env import ROUTE_ENV
    return ROUTE_ENV["agent"]


class SelfTestHermeticTests(unittest.TestCase):
    @pytest.mark.load_sensitive  # 0.92.1 gate 2026-12-21 (load ~21): --self-test subprocess hit the 30 s cap; passes solo
    def test_self_test_ignores_a_poisoned_real_settings_layer(self):
        # The in-file --self-test resolves the mode via cloud_session_env.route, whose
        # settings.json env is authoritative over the case env. Without isolation the
        # real machine's config decides the verdict (failed here 2026-10-31: 3 FAILs).
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "settings.json").write_text(json.dumps(
                {"env": {"FA_ROUTE_AGENT": "free-first", "FA_REPLACE_AGENTS": "1"}}),
                encoding="utf-8")
            env = {**os.environ, "CLAUDE_CONFIG_DIR": d}
            r = subprocess.run([sys.executable, str(HOOK), "--self-test"],
                               capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("FAIL", r.stdout)


class RoutingMessage(unittest.TestCase):
    """Task 2 (plan 2026-11-08-…-route-watcher): the deny message routes by task SHAPE, offers
    BOTH free routes as ready-to-run commands (dispatch heredoc + headless free session with a
    roster-resolved alias, never hardcoded), never implies exhaustion alone permits paid, and
    the routing block it appends is byte-for-byte the offload skill's marked section."""

    ROUTING_MARKER = "--- routing (from the offload skill) ---"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.cfg = t / "cfg"
        self.cfg.mkdir()
        self.marks = t / "marks"
        self.marks.mkdir()
        self.root = t / "plugin"
        (self.root / "bin").mkdir(parents=True)
        (self.root / "bin" / "free-agent-tool.py").write_text("print('{\"content\":\"ok\"}')\n")
        sk = self.root / "skills" / "offload"
        sk.mkdir(parents=True)
        shutil.copy(ROOT / "skills" / "offload" / "SKILL.md", sk / "SKILL.md")

    def deny_reason(self, **env):
        e = {k: v for k, v in os.environ.items()
             if k not in ("ANTHROPIC_BASE_URL", "FA_REPLACE_AGENTS", "FA_ROUTE_AGENT",
                          "FA_ROUTE_WORKFLOW", "FA_FALLBACK_MARK_DIR", "CLAUDE_CONFIG_DIR",
                          "FA_ROUTE_SESSION_ALIAS")}
        e.update(CLAUDE_CONFIG_DIR=str(self.cfg), FA_FALLBACK_MARK_DIR=str(self.marks),
                 CLAUDE_PLUGIN_ROOT=str(self.root), ANTHROPIC_BASE_URL="https://gw.example", **env)
        payload = {"tool_name": "Agent",
                   "tool_input": {"prompt": "probe", "description": "d"},
                   "session_id": "sess-rm"}
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                           capture_output=True, text=True, env=e, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def routing_block_of(self, reason):
        self.assertIn(self.ROUTING_MARKER, reason)
        return reason.split(self.ROUTING_MARKER, 1)[1]

    def test_message_leads_with_shape_test(self):
        block = self.routing_block_of(self.deny_reason())
        numbered = [ln for ln in block.splitlines() if ln.lstrip().startswith("1.")]
        self.assertTrue(numbered, f"no numbered routing item in block:\n{block}")
        first = numbered[0]
        self.assertIn("text in", first.lower())
        self.assertIn("read files", first)
        self.assertIn("run commands", first)

    def test_message_offers_dispatch_and_headless_session_commands(self):
        reason = self.deny_reason(FA_ROUTE_SESSION_ALIAS="test-alias-9")
        self.assertIn("free-agent-tool.py", reason)                       # the dispatch heredoc
        # never the OLD broken form (-p with the brief as its value, placed before the alias);
        # the real headless form is `-- -p` AFTER the alias (test below)
        self.assertNotIn('-p "<brief>"', reason)
        self.assertIn("free-session-handover", reason)
        self.assertIn("test-alias-9", reason)  # the alias still appears (in the handover route)
        reason2 = self.deny_reason(FA_ROUTE_SESSION_ALIAS="other-alias-3")  # alias not hardcoded
        self.assertIn("other-alias-3", reason2)
        self.assertNotIn("test-alias-9", reason2)

    def test_session_route_offers_headless_background_form(self):
        # 2026-11-27 plan-route-guard: remote-session.sh DOES run headless (`-- -p`, verified
        # live) — the session route offers that background form; the handover skill stays for
        # an interactive successor window
        reason = self.deny_reason(FA_ROUTE_SESSION_ALIAS="test-alias-9")
        self.assertIn("remote-session.sh test-alias-9 --prompt-file <brief.md> -- -p "
                      "--output-format json < /dev/null", reason)
        self.assertNotIn("never headless", reason)
        self.assertIn("free-session-handover", reason)

    def test_suggested_prompt_file_flag_is_accepted_by_the_real_parser(self):
        # QC 3b: the nudge suggests --prompt-file — prove the REAL remote-session.sh parser
        # accepts it (and rejects the old -p), via the parser's own error messages
        env = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "LC_ALL": "C"}
        ok = subprocess.run(["bash", str(ROOT / "bin/remote-session.sh"), "--dry-run",
                             "--prompt-file", "/nonexistent-handoff.md"],
                            env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(ok.returncode, 2)
        self.assertIn("need an alias", ok.stderr)          # flag parsed; failed later, not "unknown"
        self.assertNotIn("unknown option", ok.stderr)
        bad = subprocess.run(["bash", str(ROOT / "bin/remote-session.sh"), "--dry-run", "-p", "x"],
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("unknown option: -p", bad.stderr)

    def test_paid_requires_stated_reason_not_route_failure(self):
        low = self.deny_reason().lower()
        self.assertIn("stated reason", low)
        self.assertIn("exhaustion alone never permits paid", low)
        self.assertIn("not by itself a reason", low)

    def test_routing_text_single_source(self):
        import offload_routing
        emitted = self.routing_block_of(self.deny_reason())
        block = offload_routing.routing_block(str(ROOT))
        self.assertEqual(emitted, "\n" + block + "\n",
                         "the hook must emit the skill's marked block byte-for-byte")
        self.assertLess(len(block), 1500, "the marked block stays under its 1,500-byte cap")

    def test_first_available_alias_picks_first_keyed_row(self):
        import offload_routing
        sample = ("\x1b[1m📡  REMOTE cloud-API agents\x1b[0m\n\n"
                  "  #   ALIAS      DISPLAY   TIER   KEY\n"
                  "  1   no-key-x   Model X   free   ✗\n"
                  "  2   keyed-y    Model Y   free   ✓ nvidia\n"
                  "  3   keyed-z    Model Z   free   ✓ gemini\n")
        self.assertEqual(offload_routing.first_available_alias(sample), "keyed-y")
        self.assertEqual(offload_routing.first_available_alias("no rows here"), "")


class GrantRouting(unittest.TestCase):
    """Plan 2026-12-12 Task 4: a per-session paid-agent grant (bin/fa_paid_grant.py) opens the guard
    for ITS session only, in free-first AND free-only; everything else keeps the normal deny."""
    setUp = Hook.setUp
    run_hook = Hook.run_hook
    write_settings = Hook.write_settings
    GW = {"ANTHROPIC_BASE_URL": "https://gw.example"}

    def arm(self, sid="sess-g1", models=None):
        import fa_paid_grant as pg
        old = os.environ.get("FA_FALLBACK_MARK_DIR")
        os.environ["FA_FALLBACK_MARK_DIR"] = str(self.marks)
        try:
            pg.write_grant(sid, source="chat", quote="use sonnet agents please", models=models,
                           estimate=None)
        finally:
            if old is None:
                os.environ.pop("FA_FALLBACK_MARK_DIR", None)
            else:
                os.environ["FA_FALLBACK_MARK_DIR"] = old

    def call(self, tool="Agent", sid="sess-g1", model=None, **env):
        ti = {"prompt": "review", "description": "probe"}
        if model:
            ti["model"] = model
        return self.run_hook({"tool_name": tool, "tool_input": ti, "session_id": sid,
                              "tool_use_id": "tu-1"}, **{**self.GW, **env})

    def test_grant_lets_agent_through_free_first(self):
        self.arm()
        self.assertIsNone(self.call(model="sonnet"))
        self.assertIn("sess-g1", (self.marks / "grants.log").read_text())

    def test_grant_overrides_free_only(self):
        self.write_settings({cse_key(): "free-only"})
        self.arm()
        self.assertIsNone(self.call())

    def test_other_session_still_denied(self):
        self.arm(sid="sess-g1")
        out = self.call(sid="sess-other")
        self.assertEqual(out["permissionDecision"], "deny")

    def test_filtered_grant_wrong_model_denied_with_hint(self):
        self.arm(models={"sonnet": 2})
        out = self.call(model="opus")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("pass model: sonnet", out["permissionDecisionReason"])
        self.assertIsNone(self.call(model="sonnet"))

    def test_cap_reached_message_names_the_grant_once(self):
        # 0.81.1: live dogfood showed "⚠ paid-agent grant: paid-agent grant: haiku cap reached"
        self.arm(models={"haiku": 1})
        self.assertIsNone(self.call(model="haiku"))
        reason = self.call(model="haiku")["permissionDecisionReason"]
        first = reason.splitlines()[0]
        self.assertIn("haiku cap reached", first)
        self.assertEqual(first.count("paid-agent grant"), 1, first)

    def test_workflow_through_under_grant(self):
        self.arm(models={"sonnet": 1})
        self.assertIsNone(self.call(tool="Workflow"))

    def test_no_grant_keeps_normal_deny(self):
        out = self.call(model="sonnet")
        self.assertEqual(out["permissionDecision"], "deny")

    def test_deny_text_names_grant_cli(self):
        reason = self.call()["permissionDecisionReason"]
        self.assertIn("fa_paid_grant.py", reason)
        self.assertIn("--quote", reason)
        self.assertIn("--plan", reason)
        self.assertIn("Never paraphrase", reason)

    @pytest.mark.load_sensitive  # 0.92.1 gate 2026-12-21 (load ~21): hook subprocess hit the 10 s cap; passes solo
    def test_corrupt_grant_fails_closed_to_normal_deny(self):
        (self.marks / "sess-g1.grant.json").write_text("{nope")
        self.assertEqual(self.call()["permissionDecision"], "deny")

    def test_grant_deny_keeps_the_full_redirect_text(self):
        # QC gap 3: a grant denial is PREPENDED to the normal deny — the free-lane redirect survives
        self.arm(models={"sonnet": 2})
        out = self.call(model="opus")
        self.assertEqual(out["permissionDecision"], "deny")
        reason = out["permissionDecisionReason"]
        self.assertIn("pass model: sonnet", reason)
        self.assertIn("free-agent-tool.py", reason)
        self.assertIn("fa_paid_grant.py", reason)

    def test_free_only_deny_text_also_names_grant_cli(self):
        # QC gap 4: the grant CLI line appears in BOTH modes, free-only included
        self.write_settings({cse_key(): "free-only"})
        out = self.call(sid="sess-none")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("never", out["permissionDecisionReason"].lower())
        self.assertIn("fa_paid_grant.py", out["permissionDecisionReason"])

    def test_hook_call_consumes_the_cap(self):
        # QC gap 6: a hook-mediated call actually SPENDS the grant (decrement + slide), not just reads it
        import fa_paid_grant as pg
        self.arm(models={"sonnet": 1})
        self.assertIsNone(self.call(model="sonnet"))
        old = os.environ.get("FA_FALLBACK_MARK_DIR")
        os.environ["FA_FALLBACK_MARK_DIR"] = str(self.marks)
        try:
            self.assertEqual(pg.read_grant("sess-g1")["models"], {"sonnet": 0})
        finally:
            if old is None:
                os.environ.pop("FA_FALLBACK_MARK_DIR", None)
            else:
                os.environ["FA_FALLBACK_MARK_DIR"] = old
        out = self.call(model="sonnet")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("cap reached", out["permissionDecisionReason"])

    def test_grant_path_error_fails_open_to_normal_deny(self):
        # QC gap 5: if the grant path raises, the hook still returns the NORMAL deny (never blocks,
        # never passes) — exercised in-process so use_grant can be made to raise
        import importlib.util
        spec = importlib.util.spec_from_file_location("cai_under_test", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        real = mod.pg.use_grant

        def boom(*a, **k):
            raise RuntimeError("grant path exploded")
        mod.pg.use_grant = boom
        try:
            out = mod.decide({"tool_name": "Agent", "tool_input": {"prompt": "p"},
                              "session_id": "sess-g1"},
                             {"ANTHROPIC_BASE_URL": "https://gw.example", "FA_ROUTE_AGENT": "free-first",
                              "CLAUDE_CONFIG_DIR": str(self.cfg),
                              "FA_FALLBACK_MARK_DIR": str(self.marks),
                              "CLAUDE_PLUGIN_ROOT": str(self.root)})
        finally:
            mod.pg.use_grant = real
        self.assertIsNotNone(out)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("free-agent-tool.py", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_cli_to_hook_end_to_end_same_session_key(self):
        # the plan's false-success guard: the CLI arms CLAUDE_CODE_SESSION_ID's grant and the hook
        # spends payload["session_id"] — pin the seam through BOTH real entry points (subprocesses)
        import subprocess
        tdir = Path(self.tmp.name) / "proj" / "-p"
        tdir.mkdir(parents=True)
        q = "go ahead and use sonnet agents for the review"
        (tdir / "sess-e2e.jsonl").write_text(json.dumps(
            {"type": "user", "message": {"role": "user", "content": q}}) + "\n")
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": "sess-e2e",
               "FA_FALLBACK_MARK_DIR": str(self.marks), "FA_TRANSCRIPTS_DIR": str(tdir.parent),
               "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "fa_paid_grant.py"),
                            "--quote", q], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.call(sid="sess-e2e"), "the hook must spend the grant the CLI wrote")
        self.assertIn("sess-e2e", (self.marks / "grants.log").read_text())


class PartialDeploy(unittest.TestCase):
    """0.81.2 (waypoint free-agents-lane-mark): the _lane_mark fallback must be bound by the
    SAME except block that catches the emoji_constants import — a partial deploy must deny
    cleanly, not crash with NameError, and a missing grant module must not shadow the real
    lane_mark. The hook is copied into a temp plugin root whose bin/ is selectively populated,
    so the hook's own sys.path insertion (_BIN) resolves against the temp bin only."""

    def _run_partial_plugin(self, drop, extra_env=None):
        # the temp bin/ is the REAL bin/ minus `drop` — fa_paid_grant imports
        # fa_fallback_mark itself, so dropping fa_fallback_mark would fail the pg import and
        # accidentally trigger the fallback; drop exactly the module under test.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = Path(tmp.name)
        root = t / "plugin"
        (root / "hooks").mkdir(parents=True)
        (root / "bin").mkdir()
        shutil.copy(HOOK, root / "hooks" / "cloud-agent-intercept.py")
        for mod in (ROOT / "bin").glob("*.py"):
            if mod.name not in drop:
                shutil.copy(mod, root / "bin" / mod.name)
        (root / "bin" / "free-agent-tool.py").write_text("print('{\"content\":\"ok\"}')\n")
        sk = root / "skills" / "offload"
        sk.mkdir(parents=True)
        shutil.copy(ROOT / "skills" / "offload" / "SKILL.md", sk / "SKILL.md")
        cfg = t / "cfg"
        cfg.mkdir()
        marks = t / "marks"
        marks.mkdir()
        e = {k: v for k, v in os.environ.items()
             if k not in ("ANTHROPIC_BASE_URL", "FA_REPLACE_AGENTS", "FA_ROUTE_AGENT",
                          "FA_ROUTE_WORKFLOW", "FA_FALLBACK_MARK_DIR", "CLAUDE_CONFIG_DIR",
                          "FA_ROUTE_SESSION_ALIAS", "LA_SESSION_KIND_EMOJI")}
        e.update(CLAUDE_CONFIG_DIR=str(cfg), FA_FALLBACK_MARK_DIR=str(marks),
                 CLAUDE_PLUGIN_ROOT=str(root), ANTHROPIC_BASE_URL="https://gw.example",
                 **(extra_env or {}))
        payload = {"tool_name": "Agent",
                   "tool_input": {"prompt": "probe", "description": "d"},
                   "session_id": "sess-partial"}
        return subprocess.run([sys.executable, str(root / "hooks" / "cloud-agent-intercept.py")],
                              input=json.dumps(payload), capture_output=True, text=True,
                              env=e, timeout=10)

    def test_emoji_constants_missing_but_grant_module_present_denies_cleanly(self):
        # pg imports fine, emoji_constants does not: _lane_mark must still be bound (fallback)
        # and the deny must be a clean JSON verdict, not a NameError traceback.
        r = self._run_partial_plugin(drop={"emoji_constants.py"})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("free-agents:", out["permissionDecisionReason"])

    def test_grant_module_missing_keeps_the_real_lane_mark(self):
        # reverse direction: with emoji_constants present, a missing fa_paid_grant must NOT
        # redefine _lane_mark to the literal — set LA_SESSION_KIND_EMOJI=local so the real
        # lane_mark returns 🦾 while the fallback would return 📡.
        import emoji_constants
        local = emoji_constants.SESSION_EMOJI_LOCAL_STR
        r = self._run_partial_plugin(drop={"fa_paid_grant.py"},
                                     extra_env={"LA_SESSION_KIND_EMOJI": local})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(local, out["permissionDecisionReason"])
        self.assertNotIn("📡", out["permissionDecisionReason"].splitlines()[0])


if __name__ == "__main__":
    unittest.main()
