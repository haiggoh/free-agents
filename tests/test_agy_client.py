"""agy client helpers: usage parsing, envelope parsing, sign-in URL redaction (Plan A Task 1).

The eligibility error agy prints carries a Google sign-in URL with a token; nothing we keep may
contain it (Plan A Review Focus 1). Fixture texts are the live formats measured 2026-12-21.
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))

import agy_client as ac  # noqa: E402

READY_STDOUT = "Gemini Models\tWeekly Limit Remaining\t98%\t2026-12-28T00:01:03Z\n"
ELIGIBILITY_STDERR = (
    "Error: Eligibility check failed: Your current account is not eligible for Antigravity. "
    "Verify your account to continue.\n\nPlease verify your account in your browser to continue:\n"
    "https://accounts.google.com/v3/signin/continue?plt=SECRET123&continue=x\n")


class ParseUsage(unittest.TestCase):
    def test_parse_usage_ready(self):
        s = ac.parse_usage(READY_STDOUT, "", 0)
        self.assertEqual(s.state, "ready")
        self.assertEqual(s.remaining_pct, 98)
        self.assertEqual(s.reset, "2026-12-28T00:01:03Z")

    def test_parse_usage_not_eligible(self):
        s = ac.parse_usage("", ELIGIBILITY_STDERR, 1)
        self.assertEqual(s.state, "not_eligible")

    def test_error_text_never_keeps_signin_url(self):
        s = ac.parse_usage("", ELIGIBILITY_STDERR, 1)
        self.assertNotIn("SECRET123", s.detail)
        self.assertNotIn("accounts.google.com", s.detail)
        two = "see https://accounts.google.com/a?plt=ONE and https://accounts.google.com/b?plt=TWO end"
        r = ac.redact(two)
        self.assertNotIn("accounts.google.com", r)
        self.assertNotIn("ONE", r)
        self.assertEqual(r.count("<sign-in link removed>"), 2)

    def test_parse_usage_not_signed_in(self):
        s = ac.parse_usage("", "Error: not signed in. Please sign in with agy login.\n", 1)
        self.assertEqual(s.state, "not_signed_in")


class AgyBin(unittest.TestCase):
    def test_agy_bin_override_missing_aborts(self):
        with self.assertRaises(ValueError) as cm:
            ac.agy_bin({"AGY_BIN": "/nonexistent/agy"})
        self.assertIn("AGY_BIN", str(cm.exception))

    def test_agy_bin_missing_binary_returns_none(self):
        self.assertIsNone(ac.agy_bin({"PATH": ""}))

    def test_agy_bin_env_path_finds_stub(self):
        td = tempfile.mkdtemp(prefix="agy-path-")
        stub = Path(td) / "agy"
        stub.write_text("#!/bin/sh\ntrue\n")
        stub.chmod(0o755)
        self.assertEqual(ac.agy_bin({"PATH": td}), str(stub))


class Usage(unittest.TestCase):
    def test_usage_timeout_is_unreachable(self):
        td = tempfile.mkdtemp(prefix="agy-timeout-")
        stub = Path(td) / "agy"
        stub.write_text("#!/bin/sh\nsleep 5\n")
        stub.chmod(0o755)
        t0 = time.monotonic()
        s = ac.usage({"AGY_BIN": str(stub), "PATH": "/usr/bin:/bin"}, timeout_s=0.5)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(s.state, "unreachable")

    def test_usage_not_installed(self):
        self.assertEqual(ac.usage({"PATH": ""}).state, "not_installed")

    def test_usage_parses_ready_from_stub(self):
        td = tempfile.mkdtemp(prefix="agy-ready-")
        stub = Path(td) / "agy"
        stub.write_text(
            "#!/bin/sh\nprintf 'Gemini Models\\tWeekly Limit Remaining\\t98%%"
            "\\t2026-12-28T00:01:03Z\\n'\n")
        stub.chmod(0o755)
        s = ac.usage({"AGY_BIN": str(stub), "PATH": "/usr/bin:/bin"})
        self.assertEqual(s.state, "ready")
        self.assertEqual(s.remaining_pct, 98)


class ParseEnvelope(unittest.TestCase):
    def test_parse_envelope_success(self):
        env = json.dumps({"status": "SUCCESS", "response": "the answer"})
        self.assertEqual(ac.parse_envelope(env), "the answer")

    def test_parse_envelope_failure_redacts(self):
        env = json.dumps({"status": "ERROR",
                          "error": "see https://accounts.google.com/x?plt=SECRET9"})
        with self.assertRaises(ac.AgyError) as cm:
            ac.parse_envelope(env)
        self.assertNotIn("accounts.google.com", str(cm.exception))
        self.assertNotIn("SECRET9", str(cm.exception))

    def test_parse_envelope_not_json_redacts(self):
        with self.assertRaises(ac.AgyError):
            ac.parse_envelope("boom https://accounts.google.com/y?plt=S3")



class SuccessRedaction(unittest.TestCase):
    def test_success_response_never_keeps_a_signin_url(self):
        """M1 review R1 (Global Constraint: strip it from EVERY message we keep): a SUCCESS
        answer that carries a sign-in URL (a verify prompt, an echo) is redacted too."""
        env = json.dumps({"status": "SUCCESS",
                          "response": "verify: https://accounts.google.com/v3/signin?plt=SECRET9 ok"})
        out = ac.parse_envelope(env)
        self.assertNotIn("accounts.google.com", out)
        self.assertNotIn("SECRET9", out)
        self.assertIn("ok", out)

def test_the_cache_is_stamped_when_the_probe_answers_not_before_it(tmp_path, monkeypatch):
    """Review 2026-12-28 P3-12: `now` was read before the lock wait and the (up to 20 s) probe, so the
    entry was stamped that much early and expired early -- a sixth of the 120 s not-ready TTL."""
    clock = [1000.0]
    monkeypatch.setattr(ac.time, "time", lambda: clock[0])

    def slow_probe(env):
        clock[0] += 20.0  # the probe takes 20 s
        return ac.UsageStatus("not_ready", None, None, "probe")
    monkeypatch.setattr(ac, "usage", slow_probe)
    ac.usage_cached({"FA_STATE_DIR": str(tmp_path)})
    stamped = json.loads((tmp_path / "agy-usage.json").read_text())["cached_at"]
    assert stamped == 1020.0, f"cache stamped at {stamped}, before the probe answered"


if __name__ == "__main__":
    unittest.main()
