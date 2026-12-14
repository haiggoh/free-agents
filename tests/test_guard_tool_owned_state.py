#!/usr/bin/env python3
"""Tests for hooks/guard-tool-owned-state.py -- the PreToolUse plugin-state guard.

Drives the hook the way Claude Code does: a JSON payload on stdin, a decision on stdout.
--self-test covers the decision function; this exercises the subprocess boundary and the
hooks.json registration, which is where a hook actually fails.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "guard-tool-owned-state.py"


def _default_env():
    # These tests exercise the guard's DEFAULT location (~/.claude), so the conftest's per-test
    # CLAUDE_CONFIG_DIR sandbox (0.63.2) is removed for the hook subprocess; a test that wants a
    # custom config dir passes it through extra_env.
    env = dict(os.environ)
    env.pop("CLAUDE_CONFIG_DIR", None)
    return env


def run(tool, tool_input, extra_env=None, raw=None):
    env = _default_env()
    env.pop("LA_STATE_GUARD_DISABLE", None)
    env.update(extra_env or {})
    stdin = raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": tool_input})
    p = subprocess.run([sys.executable, str(GUARD)], input=stdin, capture_output=True, text=True, env=env)
    out = p.stdout.strip()
    return p.returncode, (json.loads(out) if out else None)


def denied(parsed):
    return bool(parsed) and parsed["hookSpecificOutput"].get("permissionDecision") == "deny"


class GuardToolOwnedState(unittest.TestCase):
    def test_self_test_passes(self):
        p = subprocess.run([sys.executable, str(GUARD), "--self-test"], capture_output=True, text=True,
                           env=_default_env())
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_incident_write_is_denied_with_version_bump_advice(self):
        rc, out = run("Write", {"file_path": os.path.expanduser("~/.claude/plugins/installed_plugins.json"),
                                "content": "{}"})
        self.assertEqual(rc, 0)
        self.assertTrue(denied(out))
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("VERSION BUMP", reason)
        self.assertIn("get-haiggoh apply", reason)

    def test_deny_reason_leads_with_the_lane_mark(self):
        # exact pin (branding/credit-moments): the mark sits before "free-agents:"
        target = os.path.expanduser("~/.claude/plugins/installed_plugins.json")
        _, out = run("Write", {"file_path": target, "content": "{}"},
                     extra_env={"ANTHROPIC_BASE_URL": "http://localhost:4143",
                                "LA_SESSION_KIND_EMOJI": ""})
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertTrue(reason.startswith("📡 free-agents: BLOCKED"), reason[:60])
        _, out = run("Write", {"file_path": target, "content": "{}"},
                     extra_env={"ANTHROPIC_BASE_URL": "http://localhost:8000",
                                "LA_SESSION_KIND_EMOJI": ""})
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertTrue(reason.startswith("🦾 free-agents: BLOCKED"), reason[:60])

    def test_incident_bash_cp_is_denied(self):
        _, out = run("Bash", {"command": "! cp /tmp/installed_plugins.json ~/.claude/plugins/installed_plugins.json"})
        self.assertTrue(denied(out))

    def test_naming_the_cache_is_not_writing_it(self):
        # 0.19.7 regression: 0.19.5/0.19.6 denied these because a cache path and a write verb
        # appeared ANYWHERE in the command, not in the same write. Measured live during an audit.
        cache = os.path.expanduser("~/.claude/plugins/cache/haiggoh/p/1.0")
        for cmd in (f"python3 {cache}/scan.py > /tmp/out.txt",
                    f"{cache}/redact.py f.txt; rm /tmp/x",
                    f"cp {cache}/a.py /tmp/a.py",
                    f"{cache}/audit.py --dir ~/m 2>&1 | tail -1; rm -f /tmp/p.py"):
            _, out = run("Bash", {"command": cmd})
            self.assertIsNone(out, f"wrongly denied: {cmd}")

    def test_writes_reached_by_cd_or_chaining_are_denied(self):
        for cmd in ("cd ~/.claude/plugins && rm -rf cache/haiggoh",
                    "cd ~/.claude && cp /tmp/x plugins/installed_plugins.json",
                    "cd ~/.claude/plugins/cache/haiggoh && echo hi > a.py",
                    "ls /tmp; tee ~/.claude/plugins/installed_plugins.json < /tmp/x",
                    "sudo rm -rf ~/.claude/plugins/cache/haiggoh"):
            _, out = run("Bash", {"command": cmd})
            self.assertTrue(denied(out), f"not denied: {cmd}")

    def test_read_is_allowed_silently(self):
        rc, out = run("Bash", {"command": "cat ~/.claude/plugins/installed_plugins.json"})
        self.assertEqual((rc, out), (0, None))

    def test_claude_config_dir_is_honoured(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "plugins", "installed_plugins.json")
            _, out = run("Edit", {"file_path": target}, {"CLAUDE_CONFIG_DIR": d})
            self.assertTrue(denied(out))
            # ...and the default root is then NOT the protected one.
            _, out = run("Edit", {"file_path": os.path.expanduser("~/.claude/plugins/installed_plugins.json")},
                         {"CLAUDE_CONFIG_DIR": d})
            self.assertIsNone(out)

    def test_disable_env_allows(self):
        _, out = run("Write", {"file_path": os.path.expanduser("~/.claude/plugins/installed_plugins.json")},
                     {"LA_STATE_GUARD_DISABLE": "1"})
        self.assertIsNone(out)

    def test_malformed_payload_fails_open(self):
        rc, out = run(None, None, raw="not json")
        self.assertEqual((rc, out), (0, None))

    def test_unknown_flag_does_not_run(self):
        p = subprocess.run([sys.executable, str(GUARD), "--bogus"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)

    def test_hooks_json_has_no_duplicate_keys(self):
        # Two branches each adding "PreToolUse" merge cleanly in git; json.loads then keeps only the
        # LAST one and silently drops the other guard.
        def no_dupes(pairs):
            keys = [k for k, _ in pairs]
            dup = {k for k in keys if keys.count(k) > 1}
            self.assertFalse(dup, f"duplicate keys in hooks.json: {dup}")
            return dict(pairs)
        json.loads((ROOT / "hooks" / "hooks.json").read_text(), object_pairs_hook=no_dupes)

    def test_both_pretooluse_guards_registered(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        cmds = " ".join(c["command"] for h in hooks for c in h["hooks"])
        self.assertIn("guard-own-endpoint.py", cmds)
        self.assertIn("guard-tool-owned-state.py", cmds)

    def test_shared_rules_carry_the_no_partial_rewrite_rule(self):
        # The hook covers the registry files; the prose rule covers every OTHER file a model might
        # "restore" by retyping it. Both launchers load this file into every free session.
        text = (ROOT / "config" / "shared-agent-shipping-rules.txt").read_text()
        self.assertIn("NEVER REWRITE A FILE FROM A PARTIAL VIEW", text)
        self.assertIn("MISSING VERSION BUMP", text)
        self.assertIn("does NOT escape the sandbox", text)

    def test_registered_in_hooks_json_for_every_file_tool(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        entry = [h for h in hooks if any("guard-tool-owned-state.py" in c["command"] for c in h["hooks"])]
        self.assertEqual(len(entry), 1)
        tools = set(entry[0]["matcher"].split("|"))
        self.assertTrue({"Bash", "Write", "Edit", "MultiEdit", "NotebookEdit"} <= tools)


    def test_read_of_cache_is_allowed_every_write_target_blocked(self):
        # The rule: block only when a cache/registry path is the TARGET of a write. Reads and
        # mere mentions (including running a cached script after writing an unrelated /tmp
        # file) are allowed; every write shape is denied. The literal incident repro:
        cache_file = os.path.expanduser("~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py")
        registry = os.path.expanduser("~/.claude/plugins/installed_plugins.json")
        allowed = [
            "cat > /tmp/x.sh <<'EOF'\necho hi\nEOF\nbash " + cache_file,
            "cat " + cache_file,
            "ls ~/.claude/plugins/cache/haiggoh/p/1.0/bin",
            "grep -n x " + cache_file,
            "diff " + cache_file + " /tmp/y",
            "bash " + cache_file,
        ]
        for cmd in allowed:
            _, out = run("Bash", {"command": cmd})
            self.assertIsNone(out, f"wrongly denied a read: {cmd!r}")
        blocked = [
            "echo x > " + registry,
            "sed -i '' s/a/b/ " + cache_file,
            "cp /tmp/a " + cache_file,
            "rm -rf ~/.claude/plugins/cache/haiggoh/p/1.0",
            "echo x | tee " + os.path.expanduser("~/.claude/plugins/known_marketplaces.json"),
            'python3 -c "open(\'' + registry + "','w')\"",
        ]
        for cmd in blocked:
            _, out = run("Bash", {"command": cmd})
            self.assertTrue(denied(out), f"not denied a write: {cmd!r}")


CACHE = os.path.expanduser("~/.claude/plugins/cache/haiggoh/p/1.0")
REGISTRY = os.path.expanduser("~/.claude/plugins/installed_plugins.json")


def nudged(parsed):
    return bool(parsed) and parsed["hookSpecificOutput"].get("additionalContext")


class GuardSoftening(unittest.TestCase):
    """0.83.1: the 64-of-95 false positives measured by replaying past denials. Every one was a
    READ (audit-scan from the cache, json.load of the registry) caught by a co-occurrence test."""

    def test_reads_in_inline_code_are_allowed(self):
        for cmd in (
            # heredoc: `->` and json.dump to /tmp are not writes to the registry
            f"python3 - <<'PY'\nimport json\nd=json.load(open('{REGISTRY}'))\n"
            "for k,v in d['plugins'].items(): print(k, '->', v)\nPY",
            f"python3 - <<'PY'\nimport json\nd=json.load(open('{REGISTRY}'))\n"
            "json.dump(d, open('/tmp/x.json','w'))\nPY",
            f"python3 -c \"import json; d=json.load(open('{REGISTRY}')); "
            "open('/tmp/o.txt','w').write(str(d))\"",
            f"bash -c '{CACHE}/scripts/audit-scan.py > /tmp/log.txt 2>/dev/null'",
            f"sh -c 'python3 {CACHE}/s.py 2>/dev/null | head'",
        ):
            _, out = run("Bash", {"command": cmd})
            self.assertFalse(denied(out), f"false positive: {cmd!r}")

    def test_writes_in_inline_code_stay_denied(self):
        for cmd in (
            f"python3 - <<'PY'\nopen('{REGISTRY}','w').write('{{}}')\nPY",
            f"python3 -c \"import os; os.remove('{CACHE}/a.py')\"",
            f"python3 -c \"import shutil; shutil.rmtree('{CACHE}')\"",
            f"python3 -c \"import shutil; shutil.copy('/tmp/a', '{CACHE}/a.py')\"",
            f"python3 -c \"from pathlib import Path; Path('{CACHE}/a.py').write_text('x')\"",
            f"python3 -c \"import os; open(os.path.expanduser('{REGISTRY}'), 'w')\"",
            f"bash -c 'rm -rf {CACHE}'",
            f"bash -c 'echo x > {REGISTRY}'",
            f"bash <<'EOF'\nrm -rf {CACHE}\nEOF",
        ):
            _, out = run("Bash", {"command": cmd})
            self.assertTrue(denied(out), f"not denied: {cmd!r}")

    def test_review_findings_stay_denied(self):
        # independent review (gemini-3.8-flash, 2026-12-14), each checked against the real code
        for cmd in (
            f"cp /tmp/x {REGISTRY} # it's broken",                       # untokenisable cp
            f"cat <<'EOF' | bash\nrm -rf {CACHE}\nEOF",                    # heredoc piped to a shell
            f"python3 -c \"from pathlib import Path; Path('/tmp/e').replace('{REGISTRY}')\"",
            f"python3 -c \"open('{REGISTRY}', 'r+').write('{{}}')\"",
            f"python3 -c \"import shutil; shutil.copytree('/tmp/e', '{CACHE}/p', dirs_exist_ok=True)\"",
            f"python3 -c \"import shutil,os; shutil.copy('/tmp/e', os.path.join('{CACHE}', 'a'))\"",
            f"python3 -uc \"open('{REGISTRY}', 'w')\"",                    # bundled -uc flag
            f"eval \"rm -rf {CACHE}\"",
            f"cp --target-directory={CACHE} /tmp/e.py",
            f"cp -t{CACHE} /tmp/e.py",
        ):
            _, out = run("Bash", {"command": cmd})
            self.assertTrue(denied(out), f"not denied: {cmd!r}")

    def test_copy_out_of_cache_in_python_is_allowed(self):
        _, out = run("Bash", {"command": f"python3 -c \"import shutil; shutil.copy('{CACHE}/a.py', '/tmp/a.py')\""})
        self.assertFalse(denied(out))

    def test_ambiguous_mention_is_a_nudge_not_a_block(self):
        # untokenisable (stray quote) + cache path + a redirect elsewhere: Mistral's measured case
        cmd = f"python3 {CACHE}/audit-scan.py \"x > /tmp/audit-scan.log"
        rc, out = run("Bash", {"command": cmd})
        self.assertEqual(rc, 0)
        self.assertFalse(denied(out))
        self.assertTrue(nudged(out), out)
        self.assertIn("false positive", out["hookSpecificOutput"]["additionalContext"])

    def test_untokenisable_but_clearly_a_write_is_still_denied(self):
        for cmd in (f"echo it's > {REGISTRY}", f"rm -rf {CACHE} \"", f"tee {REGISTRY} <<< it's",
                    f"cp /tmp/x {REGISTRY} && echo \"unterminated",
                    f"sed -i '' s/a/b/ {CACHE}/f.py && echo \"x"):
            _, out = run("Bash", {"command": cmd})
            self.assertTrue(denied(out), f"not denied: {cmd!r}")

    def test_deny_reason_names_the_matched_target_and_says_reads_are_fine(self):
        _, out = run("Bash", {"command": f"cp /tmp/a {CACHE}/a.py"})
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn(f"{CACHE}/a.py", reason)
        self.assertIn("false positive", reason)
        self.assertIn("never split", reason.lower())

    def test_primer_says_reading_is_fine(self):
        text = GUARD.read_text()
        primer = [ln for ln in text.splitlines() if ln.startswith("PRIMER =")][0]
        self.assertIn("read", primer.lower())
        self.assertLessEqual(len(eval(primer.split("=", 1)[1])), 140)


class GuardOwnership(unittest.TestCase):
    """0.83.2 (user decision, 2026-12-14): a cache path is hard-denied only for a plugin the user
    OWNS (marketplace in LA_STATE_GUARD_OWNED_MARKETPLACES, default haiggoh, OR a source checkout
    found under LA_STATE_GUARD_SOURCE_ROOTS); third-party patches and housekeeping only nudge."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.roots = self._tmp.name
        self.env = {"LA_STATE_GUARD_SOURCE_ROOTS": self.roots}
        base = os.path.expanduser("~/.claude/plugins/cache")
        self.owned = f"{base}/haiggoh/zzz-owned/1.0"
        self.third = f"{base}/vendorco/zzz-vendor/1.0"

    def _checkout(self, name):
        d = Path(self.roots) / name / ".claude-plugin"
        d.mkdir(parents=True)
        (d / "plugin.json").write_text(json.dumps({"name": name}))
        return str(Path(self.roots) / name)

    def test_owned_edit_denied_third_party_edit_nudged(self):
        _, out = run("Edit", {"file_path": f"{self.owned}/a.py"}, self.env)
        self.assertTrue(denied(out))
        rc, out = run("Edit", {"file_path": f"{self.third}/a.py"}, self.env)
        self.assertFalse(denied(out))
        self.assertTrue(nudged(out), out)
        self.assertIn("source", out["hookSpecificOutput"]["additionalContext"].lower())

    def test_bash_content_writes_follow_ownership(self):
        for tpl in ("cp /tmp/x {d}/a.py", "sed -i '' s/a/b/ {d}/a.py", "echo x > {d}/a.py",
                    "tee {d}/a.py < /tmp/x"):
            _, out = run("Bash", {"command": tpl.format(d=self.owned)}, self.env)
            self.assertTrue(denied(out), f"owned not denied: {tpl}")
            _, out = run("Bash", {"command": tpl.format(d=self.third)}, self.env)
            self.assertFalse(denied(out), f"third-party wrongly denied: {tpl}")
            self.assertTrue(nudged(out), f"third-party not nudged: {tpl}")

    def test_housekeeping_in_an_owned_cache_is_a_nudge(self):
        for cmd in (f"rm -rf {self.owned}/__pycache__", f"rm -f {self.owned}/bin/x.pyc",
                    f"chmod +x {self.owned}/bin/run.sh"):
            _, out = run("Bash", {"command": cmd}, self.env)
            self.assertFalse(denied(out), f"housekeeping denied: {cmd}")
            self.assertTrue(nudged(out), f"housekeeping not nudged: {cmd}")

    def test_removing_or_moving_a_whole_version_dir_is_denied_for_everyone(self):
        for d in (self.owned, self.third, os.path.dirname(self.third), os.path.dirname(os.path.dirname(self.third))):
            for cmd in (f"rm -rf {d}", f"mv {d} /tmp/gone"):
                _, out = run("Bash", {"command": cmd}, self.env)
                self.assertTrue(denied(out), f"not denied: {cmd}")

    def test_registry_and_marketplaces_stay_denied_whoever_owns_them(self):
        for cmd in (f"echo x > {REGISTRY}", f"cp /tmp/x {os.path.dirname(REGISTRY)}/known_marketplaces.json",
                    f"rm -rf {os.path.dirname(REGISTRY)}/marketplaces/haiggoh"):
            _, out = run("Bash", {"command": cmd}, self.env)
            self.assertTrue(denied(out), cmd)

    def test_ownership_by_env_list_needs_no_checkout(self):
        env = dict(self.env, LA_STATE_GUARD_OWNED_MARKETPLACES="acme,widgets")
        base = os.path.expanduser("~/.claude/plugins/cache")
        _, out = run("Edit", {"file_path": f"{base}/acme/anything/2.0/a.py"}, env)
        self.assertTrue(denied(out))
        _, out = run("Edit", {"file_path": f"{base}/widgets/anything/2.0/a.py"}, env)
        self.assertTrue(denied(out))
        # the list REPLACES the default: haiggoh is then third-party unless a checkout exists
        _, out = run("Edit", {"file_path": f"{self.owned}/a.py"}, env)
        self.assertFalse(denied(out))
        self.assertTrue(nudged(out))

    def test_default_list_covers_haiggoh_with_no_checkout_present(self):
        # an empty source root: the marketplace list alone must still own every haiggoh plugin
        _, out = run("Edit", {"file_path": f"{self.owned}/a.py"}, self.env)
        self.assertTrue(denied(out))

    def test_ownership_by_source_checkout(self):
        src = self._checkout("zzz-vendor")            # a checkout exists although vendorco is not listed
        _, out = run("Edit", {"file_path": f"{self.third}/a.py"}, self.env)
        self.assertTrue(denied(out))
        self.assertIn(src, out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_deny_names_the_source_checkout_when_one_exists(self):
        src = self._checkout("zzz-owned")
        for tool, ti in (("Edit", {"file_path": f"{self.owned}/a.py"}),
                         ("Bash", {"command": f"cp /tmp/x {self.owned}/a.py"})):
            _, out = run(tool, ti, self.env)
            self.assertIn(src, out["hookSpecificOutput"]["permissionDecisionReason"], tool)

    def test_python_inline_write_follows_ownership(self):
        code_t = "import shutil; shutil.copy('/tmp/a', '{d}/a.py')"
        _, out = run("Bash", {"command": f"python3 -c \"{code_t.format(d=self.owned)}\""}, self.env)
        self.assertTrue(denied(out))
        _, out = run("Bash", {"command": f"python3 -c \"{code_t.format(d=self.third)}\""}, self.env)
        self.assertFalse(denied(out))
        self.assertTrue(nudged(out))

    def test_review2_shapes_stay_denied(self):
        # independent review #2 (stepfun family, 2026-12-14), each checked against the real code
        base = os.path.expanduser("~/.claude/plugins")
        o, t = self.owned, self.third
        for cmd in (
            f"echo '{{}}' > {base}/cache/../installed_plugins.json",       # .. laundering through cache/
            f"cp /tmp/x {base}/cache/../marketplaces/acme",
            f"python3 -c \"from pathlib import Path; Path('{base}/installed_plugins.json').open(mode='w')\"",
            f"rm -rf {t}/__pycache__/..",                                  # housekeeping name + ..
            f"rm {o}/__pycache__/../a.py",
            f"rm -rf {o}/{{a.py,__pycache__}}",                            # brace expansion
            f"sed --in-place s/a/b/ {o}/x.py",
            f"tar -xzf /tmp/new.tgz -C {o}",
            f"unzip /tmp/x.zip -d {o}",
            f"patch {o}/a.py < /tmp/fix.diff",
            f"find {o} -type f -delete",
            f"dd if=/tmp/x of={o}/a.py",
            f"cp /tmp/x {o}/a.py \"it's broken",                           # untokenisable, quoted tail
            f"python3 -c \"import shutil; shutil.copy(dst='{o}/a.py', src='/tmp/x')\"",
        ):
            _, out = run("Bash", {"command": cmd}, self.env)
            self.assertTrue(denied(out), f"not denied: {cmd!r}")

    def test_reads_that_look_like_those_shapes_stay_allowed(self):
        o = self.owned
        for cmd in (f"tar -czf /tmp/b.tgz -C {o} .", "unzip -l /tmp/x.zip", f"find {o} -name '*.py'",
                    f"dd if={o}/a.py of=/tmp/x", f"patch /tmp/a.py < {o}/fix.diff",
                    f"rm -rf {o}/bin/__pycache__"):
            _, out = run("Bash", {"command": cmd}, self.env)
            self.assertFalse(denied(out), f"wrongly denied: {cmd!r}")

    def test_unresolvable_file_path_is_denied_not_silently_allowed(self):
        _, out = run("Write", {"file_path": os.path.expanduser("~/.claude/plugins/installed_plugins.json") + "\x00"},
                     self.env)
        self.assertTrue(denied(out))

    def test_config_error_after_preflight_is_loud_not_a_silent_allow(self):
        import importlib.util
        import io
        from unittest import mock
        spec = importlib.util.spec_from_file_location("guard_mod", GUARD)
        g = importlib.util.module_from_spec(spec)
        sys.modules["guard_mod"] = g
        spec.loader.exec_module(g)
        with mock.patch.object(g, "decide", side_effect=g.ConfigError("gone")), \
                mock.patch("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            rc = g.main([])
        self.assertEqual(rc, 2)
        self.assertIn("gone", err.getvalue())

    def test_a_glob_or_variable_in_the_owner_segment_is_treated_as_owned(self):
        base = os.path.expanduser("~/.claude/plugins/cache")
        for tpl in ("cp /tmp/x {b}/*/zzz-vendor/1.0/a.py", "cp /tmp/x {b}/$MKT/zzz-vendor/1.0/a.py",
                    "cp /tmp/x {b}/{{haiggoh,other}}/zzz-vendor/1.0/a.py"):
            _, out = run("Bash", {"command": tpl.format(b=base)}, self.env)
            self.assertTrue(denied(out), tpl)

    def test_invalid_owner_list_aborts_loudly(self):
        for bad in ("", " , ", "bad name!", "a/b"):
            env = _default_env()
            env.pop("LA_STATE_GUARD_DISABLE", None)
            env["LA_STATE_GUARD_OWNED_MARKETPLACES"] = bad
            p = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(
                {"tool_name": "Bash", "tool_input": {"command": "ls"}}), capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 2, (bad, p.stdout, p.stderr))
            self.assertIn("LA_STATE_GUARD_OWNED_MARKETPLACES", p.stderr)

    def test_invalid_source_roots_abort_loudly(self):
        for bad in ("", "/nonexistent/zz-no-such-dir", f"{self.roots}:/nonexistent/zz-no-such-dir"):
            env = _default_env()
            env.pop("LA_STATE_GUARD_DISABLE", None)
            env["LA_STATE_GUARD_SOURCE_ROOTS"] = bad
            p = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(
                {"tool_name": "Bash", "tool_input": {"command": "ls"}}), capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 2, (bad, p.stdout, p.stderr))
            self.assertIn("LA_STATE_GUARD_SOURCE_ROOTS", p.stderr)

    def test_primer_states_the_owned_only_rule(self):
        primer = [ln for ln in GUARD.read_text().splitlines() if ln.startswith("PRIMER =")][0]
        value = eval(primer.split("=", 1)[1]).lower()
        self.assertLessEqual(len(value), 140)
        for word in ("read", "own", "report", "split"):
            self.assertIn(word, value)


if __name__ == "__main__":
    unittest.main()
