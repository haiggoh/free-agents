#!/usr/bin/env python3
"""budget-wall-capture.py — deterministic budget-wall takeover capture (worker).

Classifies a StopFailure payload (Receipt 1 Q1 keys) and ONLY when it is a budget wall
on a non-loopback endpoint builds ONE takeover package (idempotent per session_id +
error line, via <root>/.seen). It NEVER launches a successor.

Timing (measured 2026-11-19, probes q1hook7/8/9, engine 2.1.327): at StopFailure the
engine gives EVERY hook (they run in parallel — measured 2026-11-20) a ~100 ms window
and kills everything it spawns
(same-group and setsid grandchildren alike died before their first write; "setsid" here
means a child detached with Python's os.setsid() — macOS ships no `setsid` command, it is a
Linux util-linux tool, so portable code detaches with os.setsid() or perl POSIX::setsid). So the
StopFailure hook is budget-wall-spool.sh (instant `cat` into <root>/.pending/), and THIS
script runs at SessionStart — which has full time (Q1/Q2 cat-hook captures prove it) —
via `--pending`:

Usage: python3 budget-wall-capture.py [--help] [--pending]   # default: read one payload on stdin
  --pending  process every spooled payload in <root>/.pending/ (the StopFailure window)
Env: FA_TAKEOVER_DIR (state root; invalid aborts loudly), FA_TAKEOVER_ROUTE (route alias;
default: first live alias of config/session-preferences.json order), FA_TAKEOVER_ALLOW_LOOPBACK=1 (probe override:
allow a loopback endpoint — used only by the hermetic delivery probe), ANTHROPIC_BASE_URL
(the session's endpoint; loopback endpoints are ignored).

Emits one user-visible line as a systemMessage JSON on stdout and always appends it to
<root>/hook.log. Everything fails open — exit 0, always.
"""
from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import emoji_constants
import fa_capture
import fa_lineage
import fa_local_proxy
import fa_transcript

# D2: every notice line carries the free-agents mark (📡), never cost-tracker's 💸.
NOTICE_PREFIX = f"{emoji_constants.SESSION_EMOJI_FREE_API_STR} free-agents: budget wall — "

USAGE = ("budget-wall-capture.py — budget-wall takeover capture (worker; runs at SessionStart "
         "via --pending because the StopFailure window is ~100 ms — measured). "
         "Usage: python3 budget-wall-capture.py [--help] [--pending] [--from-watcher]   "
         "  --from-watcher  with --pending: notices go to fa_notify + hook.log, not a systemMessage "
         "(the launchd WatchPaths agent, takeover_watch.py, runs this)   "
         "  --watchdog-replay FILE  package a kept swapped-wall spool as a takeover without asking "
         "keyswitch again (fa-auto-continue.py's watchdog runs this)   "
         "Env: FA_TAKEOVER_DIR, FA_TAKEOVER_ROUTE, FA_TAKEOVER_ALLOW_LOOPBACK, ANTHROPIC_BASE_URL, "
         "FA_KEYSWITCH_BIN (override the key-rotation helper; set-but-missing aborts loudly: no package), "
         "FA_KEYSWITCH_TIMEOUT_S (consult timeout, default 5, must be in [2, 5]; invalid aborts "
         "loudly: no package, payload parked in .failed/; under --from-watcher a timed-out or "
         "erroring consult is retried up to 3 times at 20 s each before failing open), "
         "FA_ENSURE_WATCHER (0/1, default 1; 0 = test fence: never install/uninstall the launchd "
         "agent from the SessionStart hook), FA_AUTO_CONTINUE / FA_SWAP_WATCHDOG (0/1, default 1: "
         "start fa-auto-continue.py on a swapped wall; any other value is logged and starts nothing).")

_FROM_WATCHER = False  # set by main() when --from-watcher is passed


def _try_parse_spool(f: Path):
    """(endpoint, raw) when the spool file parses as JSON, else None (partial write). The
    result is a _Spool: the same 2-tuple, with the 0.72.1 headers from the SAME read."""
    try:
        text = f.read_text(encoding="utf-8")
        endpoint, raw = _parse_spool(text)
        json.loads(raw)
        out = _Spool((endpoint, raw))
        out.headers = _split_headers(text)[0]
        return out
    except Exception:
        return None


def _is_loopback(url: str) -> bool:
    return fa_transcript.is_loopback_url(url)


# 0.71.0 Task 1: consult the key-switch helper before claiming a wall (never imports its code).
KEYSWITCH_BIN_ENV = "FA_KEYSWITCH_BIN"
KEYSWITCH_TIMEOUT_ENV = "FA_KEYSWITCH_TIMEOUT_S"
DEFAULT_KEYSWITCH_TIMEOUT_S = 5.0  # 0.77.0: keyswitch 0.3.0 reads the gateway (2 s) + the gateway CLI (~0.5 s/call)
KEYSWITCH_TIMEOUT_RANGE = (2.0, 5.0)
# 0.84.5: the launchd watcher has no user waiting, so a consult that failed open (timeout,
# OSError, rc 1/2) is retried with a longer bound before a successor launches. Incident
# 2026-12-16: a burst of walls timed every 5 s consult out while another key still had headroom.
WATCHER_CONSULT_ATTEMPTS = 3
WATCHER_CONSULT_TIMEOUT_S = 20.0
WATCHER_CONSULT_BACKOFF_S = 2.0


def _keyswitch_timeout_s() -> float:
    """FA_KEYSWITCH_TIMEOUT_S, default 5 s; set but not a number in [2, 5] aborts loudly."""
    raw = os.environ.get(KEYSWITCH_TIMEOUT_ENV)
    if raw is None or raw == "":
        return DEFAULT_KEYSWITCH_TIMEOUT_S
    lo, hi = KEYSWITCH_TIMEOUT_RANGE
    try:
        v = float(raw)
    except ValueError:
        raise ValueError(f"{KEYSWITCH_TIMEOUT_ENV} must be a number in [{lo:g}, {hi:g}], got {raw!r}") from None
    if not (lo <= v <= hi):
        raise ValueError(f"{KEYSWITCH_TIMEOUT_ENV}={raw!r} out of range [{lo:g}, {hi:g}]")
    return v


def _resolve_keyswitch_bin():
    """FA_KEYSWITCH_BIN when set (set-but-missing/non-executable aborts loudly), else PATH,
    else $HOME/.local/bin (0.77.0, F2: the launchd watcher's PATH lacks ~/.local/bin)."""
    override = os.environ.get(KEYSWITCH_BIN_ENV)
    if override:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            raise ValueError(f"{KEYSWITCH_BIN_ENV}={override!r} is not an executable file")
        return override
    found = shutil.which("joyia-keyswitch")
    if found:
        return found
    local = os.path.join(os.path.expanduser("~"), ".local", "bin", "joyia-keyswitch")
    return local if os.path.isfile(local) and os.access(local, os.X_OK) else None


def _spawn_detached(argv: list) -> None:
    """Start argv in its own session, no stdin, output to /dev/null (the child logs itself)."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)


def consult_keyswitch(payload: Path, timeout_s: float, log=None, attempts: int = 1,
                      retry_timeout_s: float = 0.0, backoff_s: float = 0.0) -> tuple:
    """Ask the key-switch helper `check --from-payload` about this wall.

    Returns (verdict, info). rc 0 -> swapped, rc 3 -> stop (Team=), rc 5 -> switch (0.77.0:
    keyswitch 0.3.0 pointed the gateway CLI at another key with headroom), rc 4 -> proceed (handover);
    absent binary, timeout, OSError and rc 1/2 -> proceed (fail-open), each with one log line
    when `log` is given. info = keyswitch 0.3.0's stdout JSON line {verdict, wall, key, route,
    headroom_usd}, or {} (an older keyswitch prints none).
    0.84.5: attempts > 1 retries ONLY the fail-open cases (timeout, OSError, rc 1/2), each retry
    bounded by retry_timeout_s, after backoff_s; an absent binary and rc 4 are answers, not retried.
    """
    def _log(msg):
        if log is not None:
            log(msg)
    bin_path = _resolve_keyswitch_bin()
    if bin_path is None:
        _log("keyswitch consult: no joyia-keyswitch on PATH — proceed (fail-open)")
        return "proceed", {}
    name = Path(payload).name
    for attempt in range(1, attempts + 1):
        t = timeout_s if attempt == 1 else max(timeout_s, retry_timeout_s)
        then = "fail-open" if attempt == attempts else f"retry {attempt + 1}/{attempts}"
        try:
            r = subprocess.run([bin_path, "check", "--from-payload", str(payload)],
                               capture_output=True, text=True, timeout=t)
        except subprocess.TimeoutExpired:
            _log(f"keyswitch consult {name}: timeout after {t:g}s — "
                 + ("proceed (fail-open)" if attempt == attempts else then))
        except OSError as e:
            _log(f"keyswitch consult {name}: {e!r} — "
                 + ("proceed (fail-open)" if attempt == attempts else then))
        else:
            rc = r.returncode
            info = _verdict_json(r.stdout) if rc in (0, 3, 4, 5) else {}
            wall = info.get("wall") or "?"
            if rc == 0:
                _log(f"keyswitch consult {name}: verdict=swapped rc=0 wall={wall}")
                return "swapped", info
            if rc == 3:
                return "stop", info
            if rc == 5:
                _log(f"keyswitch consult {name}: verdict=switch rc=5 wall={wall} key={info.get('key')}")
                return "switch", info
            if rc == 4:
                _log(f"keyswitch consult {name}: verdict=handover rc=4 wall={wall} — proceed")
                return "proceed", info
            _log(f"keyswitch consult {name}: verdict=proceed rc={rc} (error — {then})")
        if attempt < attempts:
            time.sleep(backoff_s)
    return "proceed", {}


_KS_FIELDS = ("verdict", "wall", "key", "route", "headroom_usd")


def _verdict_json(stdout: str) -> dict:
    """The LAST stdout line that is a JSON object with a verdict; {} when there is none."""
    for line in reversed((stdout or "").splitlines()):
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict) and "verdict" in doc:
            return {k: doc.get(k) for k in _KS_FIELDS}
    return {}


def _log(root: Path, msg: str) -> None:
    try:
        root.mkdir(parents=True, exist_ok=True)
        with open(root / "hook.log", "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


_MESSAGES: list = []  # flushed as ONE hook JSON object (two objects on stdout = unparseable)
_SEEN: set = set()    # D1: identical lines within one run emit once (order preserved)


def _notice(session_id, state: str, ref: str, next_step: str) -> str:
    return f"{NOTICE_PREFIX}{state} ({ref}) for session {str(session_id)[:8]}. {next_step}"


def _emit(root: Path, line: str) -> None:
    _log(root, line)
    if line in _SEEN:
        return
    _SEEN.add(line)
    _MESSAGES.append(line)
    if _FROM_WATCHER:
        # the watcher has no session to show a systemMessage — notify + hook.log carry it
        try:
            import fa_notify
            fa_notify.notify("free-agents: budget wall", line, caller="budget-wall-capture.py")
        except Exception:
            pass


def _flush() -> None:
    _SEEN.clear()
    if not _MESSAGES:
        return
    if _FROM_WATCHER:
        for line in _MESSAGES:  # plain lines -> the agent's watch.log
            try:
                print(line)
            except Exception:
                pass
    else:
        text = "\n".join(_MESSAGES)
        try:
            print(json.dumps({"systemMessage": text}))
        except Exception:
            try:
                print(text, file=sys.stderr)
            except Exception:
                pass  # the engine's pipes are gone; the hook.log lines are the record
    _MESSAGES.clear()


SPOOL_ENDPOINT = "#fa-endpoint "
SPOOL_ENDPOINT_UNSET = "#fa-endpoint-unset"
# 0.72.1: the WALLED session's FA_NO_TAKEOVER and TMPDIR, recorded by the spool hook for the same
# reason as the endpoint — the --pending / watcher legs run in another process without that env.
SPOOL_HEADERS = {"#fa-no-takeover ": "no_takeover", "#fa-tmpdir ": "tmpdir",
                 # 0.77.0: launch route/profile markers (an unknown header would stay in raw)
                 "#fa-keyswitch-session ": "keyswitch_session",
                 "#fa-launch-profile ": "launch_profile", "#fa-launch-via ": "launch_via",
                 "#fa-hc-terminal ": "hc_terminal", "#fa-hc-ppid ": "hc_ppid"}


def _split_headers(text: str):
    """(headers dict, text without those lines). Scans EVERY leading '#'-line (the header block
    before the JSON payload), so header order never matters; other '#fa-' lines stay in place."""
    lines = text.split("\n")
    headers, keep = {}, []
    in_header = True
    for ln in lines:
        if in_header and ln.startswith("#"):
            for prefix, key in SPOOL_HEADERS.items():
                if ln.startswith(prefix):
                    if key not in headers:
                        headers[key] = ln[len(prefix):].strip()  # first occurrence wins:
                    break  # an injected duplicate header must not flip the marker
            else:
                keep.append(ln)
            continue
        in_header = False
        keep.append(ln)
    return headers, "\n".join(keep)


def _spool_marker(text: str):
    return _split_headers(text)[0].get("no_takeover")


class _Spool(tuple):
    """(endpoint, raw) — the pinned 2-tuple — plus the 0.72.1 headers as an attribute, so the
    spool file is read ONCE (QC 2026-12-06: a second read could vanish or fail to decode)."""
    headers: dict = {}


def _temp_roots(walled_tmpdir=None) -> list:
    """The walled session's temp root: its spooled TMPDIR when known, else this process's
    $TMPDIR, plus macOS's per-user temp dir asked directly (launchd may run the watcher without
    TMPDIR). NEVER tempfile.gettempdir(): without TMPDIR it falls back to /tmp (measured
    2026-12-06), which is not the user's temp root. A root of '', '/', '/tmp' (the fallback),
    or $HOME / any ancestor of it is never used — the last would make every session a probe
    (review 2026-12-06: real projects live under $HOME)."""
    try:
        import pwd
        home = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)  # real home, not $HOME
    except Exception:
        home = os.path.realpath(os.path.expanduser("~"))
    roots = set()
    t = walled_tmpdir or os.environ.get("TMPDIR")
    if t:
        roots.add(os.path.realpath(t))
    try:
        out = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True,
                             text=True, timeout=5).stdout.strip()
        if out:
            roots.add(os.path.realpath(out))
    except (OSError, subprocess.SubprocessError):
        pass

    def usable(r):
        if r in ("", os.sep, "/tmp", "/private/tmp"):
            return False
        try:
            if r == home or os.path.commonpath([r, home]) == r:
                return False
        except ValueError:
            return False
        return True

    return sorted(r for r in roots if usable(r))


def _throwaway_reason(payload: dict, no_takeover, records: list, walled_tmpdir=None):
    """Why this walled session is a throwaway/probe that must get no successor, or None.
    FA_NO_TAKEOVER=1 is the launcher's explicit opt-out; any value other than 1/0 also opts
    out, loudly (a typo still signals intent). Otherwise a cwd under the user's temp root
    (dogfood/probe projects live there) counts. No cwd anywhere -> not throwaway. An EMPTY
    marker is unset (an exported-but-empty variable must not silently disable takeovers)."""
    if no_takeover not in (None, "", "0"):
        if no_takeover == "1":
            return "FA_NO_TAKEOVER=1"
        return f"FA_NO_TAKEOVER={no_takeover!r} invalid (use 1 or 0) — treated as opt-out"
    cwd = payload.get("cwd") or next((r.get("cwd") for _ln, r in records if r.get("cwd")), None)
    if not cwd or not os.path.isabs(str(cwd)):
        # no cwd anywhere, or a relative one (it would resolve against the CONSUMER's cwd):
        # fail toward the successor, never toward a lost one (review 2026-12-06)
        return None
    real = os.path.realpath(str(cwd))
    for root in _temp_roots(walled_tmpdir):
        if real == root or real.startswith(root.rstrip(os.sep) + os.sep):
            return f"cwd under $TMPDIR ({cwd})"
    return None


def _parse_spool(text: str):
    """(endpoint, payload_raw). The spool hook records the DYING session's
    ANTHROPIC_BASE_URL as a header line, because this worker runs in the NEXT session,
    whose own endpoint says nothing about where the wall happened (PR #7 review: a
    free-lane next session on 127.0.0.1 silently dropped the wall). endpoint is "" when
    unset or not recorded — the wall text itself is only ever produced by a paid gateway."""
    _headers, text = _split_headers(text)  # 0.72.1 header lines: read via _Spool.headers
    first, _, rest = text.partition("\n")
    if first.startswith(SPOOL_ENDPOINT):
        return first[len(SPOOL_ENDPOINT):].strip(), rest
    if first.strip() == SPOOL_ENDPOINT_UNSET:
        return "", rest
    return "", text


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(USAGE)
        return 0
    if "--watchdog-replay" in argv:
        i = argv.index("--watchdog-replay")
        target = argv[i + 1] if i + 1 < len(argv) else None
        if not target or not Path(target).is_file() or len(argv) != 2:
            print(f"budget-wall-capture.py: --watchdog-replay needs one existing spool file", file=sys.stderr)
            print(USAGE, file=sys.stderr)
            return 2
        return _watchdog_replay(Path(target))
    unknown = [a for a in argv if a not in ("--pending", "--from-watcher")]
    if unknown:
        print(f"budget-wall-capture.py: unknown argument: {unknown[0]}", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    global _FROM_WATCHER
    _FROM_WATCHER = "--from-watcher" in argv
    if "--pending" in argv:
        # SessionStart mode: process every spooled StopFailure payload (full time here)
        try:
            root = fa_capture.default_root()
        except Exception as e:
            try:
                print(f"budget-wall-capture: {e}", file=sys.stderr)
            except Exception:
                pass
            return 0
        # pre-create .pending here (full time available) so the StopFailure spool hook
        # needs ZERO forks in its ~100 ms window (final review finding 8)
        try:
            (root / ".pending").mkdir(parents=True, exist_ok=True)
            os.chmod(root / ".pending", 0o700)  # payloads hold the last assistant message
        except Exception:
            pass
        pending = root / ".pending"
        if pending.is_dir():
            for f in sorted(pending.glob("*.json")):
                parsed = _try_parse_spool(f)
                if parsed is None:
                    # Review Focus 1: WatchPaths fires on CREATE — the spool hook may still be
                    # writing. A FRESH partial is retried briefly, then LEFT in place (never
                    # unlinked); only an ANCIENT (>= 10 min) unparseable file moves to .failed/.
                    try:
                        age = time.time() - f.stat().st_mtime
                    except OSError:
                        continue  # M5 F2: a concurrent consumer took the spool mid-retry
                    if age < 30:
                        deadline = time.time() + 5
                        while time.time() < deadline:
                            time.sleep(0.5)
                            parsed = _try_parse_spool(f)
                            if parsed is not None:
                                break
                    if parsed is None:
                        if age >= 600:
                            try:
                                failed = root / ".failed"
                                failed.mkdir(parents=True, exist_ok=True)
                                os.chmod(failed, 0o700)
                                f.rename(failed / f.name)
                                _log(root, f"budget-wall-capture: unparseable spool parked at "
                                           f"{failed / f.name}")
                            except Exception:
                                pass
                        continue
                endpoint, raw = parsed
                hdrs = getattr(parsed, "headers", {})  # from the SAME read as endpoint/raw
                status = _capture_from(raw, endpoint, spool_path=f,
                                       no_takeover=hdrs.get("no_takeover"),
                                       walled_tmpdir=hdrs.get("tmpdir"),
                                       launch={"profile": hdrs.get("launch_profile"),
                                               "via": hdrs.get("launch_via"),
                                               "hc_terminal": hdrs.get("hc_terminal"),
                                               "hc_ppid": hdrs.get("hc_ppid")})
                try:
                    if status == "error":
                        # keep the evidence: an exception must not delete the only record of
                        # the wall (PR #7 review). Parked, not retried at every start.
                        failed = root / ".failed"
                        failed.mkdir(parents=True, exist_ok=True)
                        os.chmod(failed, 0o700)
                        f.rename(failed / f.name)
                        _log(root, f"budget-wall-capture: payload kept at {failed / f.name}")
                    else:
                        f.unlink()
                except Exception:
                    pass
        # Task 5: release any hold that outlived its cap while no watcher was running.
        _release_overdue(root)
        if not _FROM_WATCHER:
            # 0.71.0 Task 4: the opt-out setting governs the watcher at EVERY session start
            # (NOT the --from-watcher path — launchd has no session to show a notice).
            # FA_ENSURE_WATCHER=0 is the test fence: hook tests must never reach the real
            # launchctl (their HOME is a tmp dir, so a "missing" agent would look installable).
            try:
                raw = os.environ.get("FA_ENSURE_WATCHER")
                if raw not in (None, "", "0", "1"):
                    raise ValueError(f"FA_ENSURE_WATCHER must be 0 or 1, got {raw!r}")
                if raw != "0":
                    import session_menu_state
                    import takeover_watch
                    enabled = session_menu_state.auto_takeover_enabled(
                        config_dir=session_menu_state.config_dir())
                    notice = takeover_watch.ensure_watcher(enabled)
                    if notice:
                        _emit(root, notice)
            except ValueError as e:
                # an invalid explicit setting aborts this step loudly, never breaks the hook
                _log(root, f"budget-wall-capture: ensure_watcher skipped (invalid setting): {e}")
            except Exception as e:
                _log(root, f"budget-wall-capture: ensure_watcher failed, SessionStart continues: {e!r}")
        _flush()
        return 0
    try:
        raw = sys.stdin.read()
    except Exception:
        return 0
    _capture_from(raw, os.environ.get("ANTHROPIC_BASE_URL", ""),  # stdin = same session
                  no_takeover=os.environ.get("FA_NO_TAKEOVER"),
                  launch={"profile": os.environ.get("CLAUDE_PROJECTS_PROFILE") or None,
                          "via": os.environ.get("CLAUDE_PROJECTS_VIA") or None,
                          "hc_terminal": os.environ.get("HC_TERMINAL_ID") or None,
                          "hc_ppid": str(os.getppid())})
    _flush()
    return 0


def _watchdog_replay(f: Path) -> int:
    """fa-auto-continue's watchdog: a swapped wall whose session never answered gets the takeover
    an unswapped wall would have got — the same _capture_from path, keyswitch not asked again."""
    parsed = _try_parse_spool(f)
    if parsed is None:
        print(f"budget-wall-capture.py: {f} is not a readable spool", file=sys.stderr)
        return 1
    endpoint, raw = parsed
    hdrs = getattr(parsed, "headers", {})
    status = _capture_from(raw, endpoint, spool_path=f, no_takeover=hdrs.get("no_takeover"),
                           walled_tmpdir=hdrs.get("tmpdir"),
                           launch={"profile": hdrs.get("launch_profile"), "via": hdrs.get("launch_via"),
                                   "hc_terminal": hdrs.get("hc_terminal"), "hc_ppid": hdrs.get("hc_ppid")},
                           skip_consult=True)
    if status != "error":
        try:
            f.unlink()
        except OSError:
            pass
    _flush()
    return 1 if status == "error" else 0


def _journal_wall(root, pkg, session_id, err_line, wall_text, records) -> None:
    """0.75.0: one `wall` event per packaged wall (after the .seen claim, so a re-spooled wall
    appends nothing). Never breaks the capture: a journal failure is logged only."""
    try:
        rec = next((r for ln, r in records if ln == err_line), None) or {}
        m = re.search(r"Current cost:\s*([0-9.]+)", wall_text or "")
        fa_lineage.append(root, pkg.manifest.get("lineage_root") or session_id, {
            "kind": "wall", "sid": session_id, "key_hint": fa_lineage.wall_key_hint(wall_text),
            "line": err_line, "uuid": rec.get("uuid"), "cost": float(m.group(1)) if m else None,
            "tk": pkg.takeover_id})
    except Exception as e:
        _log(root, f"budget-wall-capture: lineage journal append failed: {e!r}")


def _load_takeover_hold():
    """The hyphenated bin/takeover-hold.py cannot be `import`ed (F4: 1 332 ModuleNotFoundError
    lines in hook.log, the backstop never ran). Load it by path, once, as `takeover_hold`."""
    mod = sys.modules.get("takeover_hold")
    if mod is not None:
        return mod
    import importlib.machinery
    import importlib.util
    path = str(Path(__file__).resolve().parent / "takeover-hold.py")
    loader = importlib.machinery.SourceFileLoader("takeover_hold", path)
    spec = importlib.util.spec_from_file_location("takeover_hold", path, loader=loader)
    assert spec is not None and spec.loader is not None, path
    mod = importlib.util.module_from_spec(spec)
    sys.modules["takeover_hold"] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop("takeover_hold", None)
        raise
    return mod


def _release_overdue(root, *, run=None, now=None) -> None:
    """0.75.0 Task 5: the hold's BACKSTOP — release every hold past its cap, exactly as the
    watcher would (why="backstop"). Called at SessionStart (--pending) and after every
    capture, so a hold never depends on the detached watcher having survived.
    `now` is the test seam (M2: the backstop must be clock-injectable like the watcher is).
    Fail-open: a release failure is logged only and never breaks the capture."""
    try:
        takeover_hold = _load_takeover_hold()
        at = now or datetime.now(timezone.utc)
        for f in sorted((root / "lineage").glob("*.jsonl")):
            for kind, tk in fa_lineage.overdue(fa_lineage.read(root, f.stem), at):
                if kind == "hold":
                    takeover_hold.release_hold(root, f.stem, tk, "backstop", run=run)
    except Exception as e:
        _log(root, f"budget-wall-capture: overdue hold release failed: {e!r}")


def _capture_from(raw: str, endpoint: str, spool_path=None, no_takeover=None,
                  walled_tmpdir=None, launch=None, skip_consult=False) -> str:
    """Returns "skip" (not a wall / not applicable), "done" (packaged, refused or already
    claimed) or "error" (an exception: the caller keeps the payload)."""
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return "skip"
    except Exception:
        return "skip"
    session_id = payload.get("session_id") or "unknown"
    transcript_path = payload.get("transcript_path")
    text = payload.get("last_assistant_message") or ""

    # classify: the payload's error text is primary; the transcript's LAST API error is
    # the fallback (the hook never fired, or the text is only a generic error record).
    # A specific non-budget kind (overloaded, rate_limit) is never relabelled budget_wall.
    errs = []
    records = []
    if transcript_path:
        try:
            records, _malformed = fa_transcript.load_records(transcript_path)
            errs = fa_transcript.api_errors(records)
        except Exception:
            errs, records = [], []
    kind = fa_transcript.classify_api_error(text)
    err_line = None
    if kind == "other" and errs:
        kind = errs[-1].kind
        err_line = errs[-1].line
    if kind != "budget_wall":
        return "skip"  # not a budget wall: stay silent, package nothing
    walls = [e for e in errs if e.kind == "budget_wall"]
    if walls:
        err_line = walls[-1].line  # ref the wall record in the manifest reason

    if _is_loopback(endpoint) and os.environ.get("FA_TAKEOVER_ALLOW_LOOPBACK") != "1":
        if fa_local_proxy.paid_proxy(endpoint):
            pass  # a live local-proxy descriptor: this loopback IS the fa-broker proxying a
                  # paid gateway — a wall there is real, package it (the broker went live
                  # 2026-12-29 and every Desktop wall since was silently skipped)
        else:
            return "skip"  # the WALLED session ran on a probe/fake upstream: never package

    try:
        root = fa_capture.default_root()
    except Exception as e:
        # an invalid explicit override must not vanish silently: it cannot go to the
        # named root, so fall back to stderr (best effort) and give up quietly
        try:
            print(f"budget-wall-capture: {e}", file=sys.stderr)
        except Exception:
            pass
        return "error"
    if not transcript_path:
        _emit(root, _notice(session_id, "capture refused", "transcript_missing",
                            "Nothing was launched. See hook.log for why."))
        _log(root, f"budget-wall-capture: payload for session {session_id} has no transcript_path")
        return "done"

    # 0.71.0 Task 1: a Team= pooled wall has no free-key remedy — skip it even when
    # keyswitch is absent. Scan the payload text AND every transcript API error record
    # (a Team= record may be classified other while the last wall is budget_wall).
    if "Team=" in text or any("Team=" in e.text for e in errs):
        _log(root, f"budget-wall-capture: Team= wall for session {session_id} — "
                   f"skipped (pooled, no free-key remedy)")
        return "skip"

    # 0.72.1: a throwaway/probe session (launcher opt-out, or a $TMPDIR project) gets no
    # successor — checked BEFORE keyswitch and the claim, so a probe consumes neither.
    reason = _throwaway_reason(payload, no_takeover, records, walled_tmpdir=walled_tmpdir)
    if reason:
        _log(root, f"budget-wall-capture: skipped: throwaway session ({reason}) for session "
                   f"{session_id} — nothing packaged")
        return "skip"

    # 0.71.0 Task 1: consult the key-switch helper BEFORE the O_EXCL claim. swapped/stop -> no
    # package at all; proceed (or any fail-open) -> today's path unchanged.
    wall_id = f"{session_id}-{err_line if err_line is not None else 'stop'}"
    tmp_spool = None
    spool = Path(spool_path) if spool_path is not None else None
    # The watchdog's copy is taken from bytes read NOW: a concurrent consumer may unlink the spool
    # while this one waits on keyswitch (2026-12-24, hook.log L4926: FileNotFoundError, no watchdog).
    try:
        spool_bytes = spool.read_bytes() if spool is not None else None
    except OSError:
        spool_bytes = None
    if spool is None:  # stdin mode: keyswitch reads a file, so hand it a temp copy
        fd, tmp_name = tempfile.mkstemp(suffix=".json", prefix=".ks-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        tmp_spool = Path(tmp_name)
        spool = tmp_spool
    try:
        try:
            if skip_consult:  # watchdog replay: the swap already happened and did not revive
                verdict, ks_info = "proceed", {}
                _log(root, f"watchdog replay for wall {wall_id}: keyswitch consult skipped")
            else:
                retry = {"attempts": WATCHER_CONSULT_ATTEMPTS,
                         "retry_timeout_s": WATCHER_CONSULT_TIMEOUT_S,
                         "backoff_s": WATCHER_CONSULT_BACKOFF_S} if _FROM_WATCHER else {}
                verdict, ks_info = consult_keyswitch(spool, _keyswitch_timeout_s(),
                                                log=lambda m: _log(root, m), **retry)
        except ValueError as e:
            _log(root, f"budget-wall-capture: keyswitch consult refused: {e}")
            _emit(root, _notice(session_id, "keyswitch consult refused", "config",
                                f"Nothing was launched ({e}). See hook.log."))
            return "error"
        auto = os.environ.get("FA_AUTO_CONTINUE") or "1"
        watch = os.environ.get("FA_SWAP_WATCHDOG") or "1"
        bad = [f"{n}={v!r}" for n, v in (("FA_AUTO_CONTINUE", auto), ("FA_SWAP_WATCHDOG", watch))
               if v not in ("0", "1")]
        if verdict == "swapped" and bad:
            _log(root, f"{', '.join(bad)} is invalid (0 or 1) — auto-continue/watchdog NOT started "
                       f"for wall {wall_id}")
        if verdict == "swapped" and not bad and watch == "1":
            # user 2026-12-24 "Build the watchdog": keep this wall's spool so a takeover can be
            # replayed through this same path if the swap does not revive the session
            try:
                wdir = root / "auto-continue" / "watch"
                wdir.mkdir(parents=True, exist_ok=True)
                os.chmod(wdir, 0o700)
                kept = wdir / f"{wall_id}.json"
                body = spool_bytes or f"#fa-endpoint {endpoint}\n{raw}\n".encode()
                fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(body)
            except OSError as e:
                _log(root, f"watchdog spool keep FAILED for wall {wall_id}: {e!r}")
        if verdict == "swapped" and not bad and "1" in (auto, watch):
            # user 2026-12-24 "Build auto-continue": wake the walled turn once the helper serves
            # the new key (fa-auto-continue re-checks everything before it sends)
            try:
                _spawn_detached([sys.executable, str(Path(__file__).resolve().parent / "fa-auto-continue.py"),
                                 "run", "--session", str(session_id), "--wall-id", wall_id,
                                 "--transcript", str(transcript_path)])
                _log(root, f"auto-continue spawned for wall {wall_id}")
            except OSError as e:
                _log(root, f"auto-continue spawn FAILED for wall {wall_id}: {e!r}")
        if verdict == "swapped" and ks_info.get("key"):
            # D7: the lean helper already serves the new key — this window continues as is
            left = ks_info.get("headroom_usd")
            _log(root, f"keyswitch verdict swapped for wall {wall_id} — key "
                       f"{ks_info['key']}, no package")
            # Measured 2026-12-24 (748a88f9): a running Desktop process keeps the OLD key; only a
            # prompt typed in its window (a new process) carried the new one.
            then = (" — type a message in this session's Desktop window to continue (messages from "
                    "other sessions do not pick up the new key)."
                    if ks_info.get("route") == "desktop"
                    else " — continue in this window with your next message.")
            _emit(root, _notice(session_id, "no takeover (keyswitch switched key)", wall_id,
                                f"Now on key {ks_info['key']}"
                                + (f" (${left:.2f} left)" if isinstance(left, (int, float)) else "")
                                + then))
            return "done"
        if verdict in ("swapped", "stop"):
            _log(root, f"keyswitch verdict {verdict} for wall {wall_id} — no package")
            _emit(root, _notice(session_id, f"no takeover (keyswitch: {verdict})", wall_id,
                                "Another key takes over, or the wall is team-pooled. See hook.log."))
            return "done"
    finally:
        if tmp_spool is not None:
            try:
                tmp_spool.unlink()
            except OSError:
                pass

    seen_dir = root / ".seen"
    seen = seen_dir / f"{session_id}-{err_line if err_line is not None else 'stop'}"
    # ATOMIC claim (O_EXCL): two sessions starting at once must not both package one wall
    try:
        seen_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(seen_dir, 0o700)
        fd = os.open(str(seen), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        # D1: an already-claimed wall emits NOTHING on stdout — the old code re-emitted the
        # ready/refused line for EVERY further spooled payload of the same wall (hook.log only).
        # An empty claim = another session is capturing this wall right now: say nothing.
        _log(root, f"already claimed {seen.name}")
        return "done"
    except Exception as e:
        _log(root, f"budget-wall-capture: cannot claim {seen}: {e!r}")
        return "error"

    def _settle(text):
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")

    try:
        route = fa_capture.resolve_takeover_route(os.environ.get("FA_TAKEOVER_ROUTE") or None)
        reason = (f"budget wall — API error at transcript line "
                  f"{err_line if err_line is not None else 'stop'} (session {session_id})")
        old = fa_capture.latest_package_for_session(root, session_id)  # before writing: newest wins
        # D4/D6: read the opt-out once, at run time. An invalid FA_AUTO_TAKEOVER aborts the
        # auto path LOUDLY (hook.log + notice) and never falls through to enabled.
        try:
            import session_menu_state
            # R1-A: ONE call-time resolver (canonical FREE_AGENTS_CONFIG_DIR, alias agrees or aborts)
            cfg_dir = session_menu_state.config_dir()
            auto_enabled = session_menu_state.auto_takeover_enabled(config_dir=cfg_dir)
            auto_err = None
        except ValueError as e:
            auto_enabled, auto_err = False, str(e)
        except Exception:
            auto_enabled, auto_err = False, None
        # D6: a package that will be AUTO-launched is built in continue mode (the successor
        # continues autonomously); the manual path keeps reconcile-then-WAIT.
        pkg = fa_capture.build_package(
            transcript_path, cwd=payload.get("cwd") or os.getcwd(),
            dest_route=route.alias, dest_window_tokens=route.window_tokens,
            base_overhead_tokens=fa_capture.DEFAULT_BASE_OVERHEAD_TOKENS,
            reason=reason, scanner=fa_capture.require_scanner(), allow_findings=False,
            mode="continue" if auto_enabled else "reconcile", root=root)
        # 0.77.0: fa-takeover auto reads the wall verdict + launch route from the manifest
        pkg.manifest["keyswitch"] = ks_info
        pkg.manifest["launch"] = {"profile": (launch or {}).get("profile") or None,
                                  "via": (launch or {}).get("via") or None}
        try:  # the user's Herdr tab space, so the successor opens there (fail-open)
            space = fa_capture.herdr_space((launch or {}).get("hc_terminal"),
                                           (launch or {}).get("hc_ppid"))
        except ValueError as e:
            space = None
            _log(root, f"budget-wall-capture: Herdr lookup skipped (invalid setting): {e}")
        pkg.manifest["herdr"] = {"space": space} if space else None
        out = fa_capture.write_package(pkg, root)
        _settle(pkg.takeover_id)
        _journal_wall(root, pkg, session_id, err_line, walls[-1].text if walls else text, records)
        if old and old != pkg.takeover_id:
            fa_capture.mark_superseded(root, old, pkg.takeover_id)
        # D3: when the auto-takeover setting is ON, launch the deterministic successor now
        # (fail-open: any error keeps the manual path). `fa-takeover auto` is the single
        # launch decision point (opt-out / claim / superseded all checked there).
        auto_ran = False
        auto_held = ""
        if auto_enabled:
            try:
                r = subprocess.run([sys.executable,
                                    str(Path(__file__).resolve().parent / "fa-takeover"),
                                    "auto", pkg.takeover_id],
                                   capture_output=True, text=True, timeout=60)
                auto_ran = r.returncode == 0
                if r.returncode == fa_lineage.EXIT_HELD:
                    # 0.75.0 Task 5: a premature-wall hold is running unless/until the watcher
                    # releases it — that IS the outcome, not a failure
                    out = r.stdout.strip().splitlines()
                    auto_held = out[-1].removeprefix("fa-takeover: ").strip() if out else ""
                if not auto_ran and r.stderr.strip():
                    _log(root, "fa-takeover auto: " + r.stderr.strip().splitlines()[-1])
            except Exception as e:
                _log(root, f"auto path failed open: {e!r}")
        elif auto_err:
            _log(root, f"auto path aborted loudly: {auto_err}")
        if auto_held:
            _emit(root, _notice(session_id, "takeover held", route.alias, auto_held))
        elif auto_ran:
            _emit(root, _notice(session_id, "successor launched", route.alias,
                                f"Verify: fa-takeover verify {pkg.takeover_id}"))
        else:
            if auto_err:
                extra = f"{auto_err} — see hook.log"
            elif auto_enabled:
                # code-review (important): auto is ON but the launch was refused (claim held,
                # superseded, window-open failure, timeout) — never blame the csl setting
                extra = "auto-launch refused (see hook.log)"
            else:
                extra = "auto-launch off (csl)"
            _emit(root, _notice(session_id, "takeover package ready", route.alias,
                                f"Nothing was launched ({extra}). "
                                f"Run: fa-takeover launch {pkg.takeover_id}"))
        _log(root, f"package: {out}")
        # Task 5: AFTER this capture's own launch, so the newest package is launched by the
        # path that reports on it — the backstop only ends a hold that would otherwise linger.
        _release_overdue(root)
        return "done"
    except fa_capture.CaptureRefused as e:
        _settle(f"refused:{e.code}")
        _log(root, f"budget-wall-capture: refused ({e.code}): {e.message}")
        hint = ""
        if e.code == "secret_findings":
            # Review Focus 5: the refusal names the manual override, never a silent dead end
            hint = f" Manual override: fa-takeover capture {session_id} --allow-findings."
        _emit(root, _notice(session_id, "capture refused", e.code,
                            f"Nothing was launched.{hint} See hook.log for why."))
        return "done"
    except Exception as e:
        _log(root, f"budget-wall-capture: exception: {e!r}")
        try:
            os.close(fd)  # may already be closed by _settle
        except OSError:
            pass
        try:
            seen.unlink()  # release the claim so a later manual/next run can retry
        except OSError:
            pass
        return "error"  # fail-open: the session teardown must never stall


if __name__ == "__main__":
    sys.exit(main())
