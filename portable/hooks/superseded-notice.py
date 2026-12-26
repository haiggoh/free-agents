#!/usr/bin/env python3
"""superseded-notice.py — UserPromptSubmit hook: keep a revived source and its takeover
successor from driving the same work, in BOTH directions.

Source side (0.74.5): tell a budget-walled session that was REVIVED after its successor launched
that it has been superseded, once per successor. Measured 2026-12-06: session 87ea7ac0 walled
08:07:49Z, successor launched 08:08:00Z, a background-task notification revived the source at
08:15:21Z and the two drove the same branch for 47 minutes. UserPromptSubmit also fires on
notification turns, which is that revival route. Warn-only (user decision 2026-12-06): no
automatic action.

Successor side (0.74.6): when THIS session is the launched successor of a package and its source
has recovered after the wall (a real reply after the last budget-wall record) and is alive now,
tell the successor to STAND DOWN, once per wall episode.

Source side reads <takeover root>/.launched/<session_id> (claim -> takeover id) and that
package's launch.json; a launch with window "none" (aborted/refused) means no successor exists.
Dedupe: <root>/.superseded-noticed/<session_id> holds the last noticed takeover id.
Successor side scans tk-*/launch.json for successor_session_id == me (skipping SUPERSEDED and
window "none" packages) and the source's transcript via fa_transcript.recovered_after_wall.
Dedupe: <root>/.stand-down-noticed/<succ_sid> holds the last noticed wall line.
Fail-open: every error path exits 0 and prints nothing.

Usage: superseded-notice.py [--help]   (hook payload JSON on stdin)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid => silent), XDG_STATE_HOME, HOME
       FA_KEY_IDENTITY  how this session's key is found when the token env is empty (Desktop 3P,
                        keyswitch helper): unset = cost-tracker's key_identity.py when installed
                        beside this plugin (soft dependency); a path = that key_identity.py;
                        0 = never probe. A set path that does not exist is named on stderr.
       (session liveness is read from $HOME/.claude/sessions/*.json)
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

USAGE = "usage: superseded-notice.py [--help]   (UserPromptSubmit payload JSON on stdin)"

# Host-only: bin/ exists only in the full plugin, not in portable/ (this hook is not registered
# there). A failed import must fail open, never break the prompt.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
try:
    import fa_capture  # the ONE takeover-root resolver
    import fa_transcript
    import fa_lineage
except Exception:
    fa_capture = None
    fa_transcript = None
    fa_lineage = None


def _bin_mods():
    """(fa_capture, fa_transcript), narrowed non-None; raises when bin/ is unavailable (portable)."""
    if fa_capture is None or fa_transcript is None:
        raise RuntimeError("fa bin modules unavailable (portable copy has no bin/)")
    return fa_capture, fa_transcript


def _ts(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _age(launched, now):
    t = _ts(launched)
    if t is None:
        return "at an unknown time"
    m = max(0, int((now - t).total_seconds() // 60))
    return f"{m} min ago" if m < 120 else f"{m // 60} h ago"


def _live_name(sid, sessions_dir: Path):
    """0.75.0 Task 4 ruling 2: the ONE liveness rule lives in fa_lineage — this stays as a thin
    alias so the 0.74.5 call sites and tests keep working."""
    if fa_lineage is None:
        return None
    return fa_lineage.live_name(sid, sessions_dir)


def _successor_status(succ, sessions_dir: Path) -> str:
    if not succ:
        return "successor session id unknown"
    name = _live_name(succ, sessions_dir)
    return f"successor {succ[:8]} alive: {name}" if name else f"successor {succ[:8]} ended"


def notice_for(payload, root: Path, sessions_dir: Path, now: datetime):
    """(notice text, takeover id) when this session was superseded and not yet told, else None.
    Pure: decides only, writes nothing."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    try:
        tk = (root / ".launched" / sid).read_text(encoding="utf-8").strip()
        if not tk or "/" in tk or tk.startswith("."):
            return None
        lj = json.loads((root / tk / "launch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(lj, dict) or lj.get("window") in (None, "", "none"):
        return None
    try:
        seen = (root / ".superseded-noticed" / sid).read_text(encoding="utf-8").strip()
    except OSError:
        seen = ""
    if seen == tk:
        return None
    succ = lj.get("successor_session_id")
    text = (f"⚠️ free-agents: this session ({sid[:8]}) hit a budget wall and was SUPERSEDED — "
            f"takeover {tk} launched a successor {_age(lj.get('launched_at'), now)} "
            f"({_successor_status(succ, sessions_dir)}). Before acting, check what the successor "
            f"already did — {root / tk / 'handoff.md'} and the repo's git log — and coordinate "
            f"with it by any channel; the driver role changes only through the lineage journal "
            f"(fa-takeover takeback / fa-takeover handover) — a stand-down asked by chat "
            f"message is not a handover. Shown once per successor.")
    return text, tk


def my_takeover(root: Path, sid: str):
    """(tk, manifest) of the newest launched, non-superseded package whose launch.json names sid
    as its successor, else None. Pure: decides only, writes nothing."""
    best, best_t = None, None
    fc, _ft = _bin_mods()
    for d in sorted(root.glob("tk-*")):
        if not d.is_dir() or fc.superseded_by(root, d.name):
            continue
        try:
            lj = json.loads((d / "launch.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(lj, dict) or lj.get("successor_session_id") != sid:
            continue
        if lj.get("window") in (None, "", "none"):  # aborted/refused launch: no successor exists
            continue
        t = _ts(lj.get("launched_at"))
        if best is None or (t is not None and (best_t is None or t > best_t)):
            best, best_t = d.name, t
    if best is None:
        return None
    try:
        m = json.loads((root / best / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return best, m if isinstance(m, dict) else {}


def standdown_for(payload, root: Path, sessions_dir: Path):
    """(text, tk, wall_line) when THIS session is the launched successor of a package whose source
    recovered after its budget wall and is alive now — and was not yet told, else None. Pure."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    found = my_takeover(root, sid)
    if found is None:
        return None
    tk, manifest = found
    src = manifest.get("source")
    src = src if isinstance(src, dict) else {}
    src_sid, tp = src.get("session_id"), src.get("transcript_path")
    if not isinstance(src_sid, str) or not src_sid or not isinstance(tp, str) or not tp:
        return None
    _fc, ft = _bin_mods()
    recovered, wall_line = ft.recovered_after_wall(tp)
    if not recovered or wall_line is None:
        return None
    name = _live_name(src_sid, sessions_dir)
    if name is None:  # source walled again or ended: the successor keeps the work
        return None
    try:
        seen = (root / ".stand-down-noticed" / sid).read_text(encoding="utf-8").strip()
    except OSError:
        seen = ""
    if seen == str(wall_line):
        return None
    text = (f"⚠️ free-agents: your takeover {tk} — the source session {src_sid[:8]} was revived "
            f"after its budget wall and is answering again (alive: {name}). STAND DOWN: finish only "
            f"the in-flight step, commit+push it, append ONE stand-down line (branches+shas, running "
            f"delegates, watchers, next action) to {root / tk / 'handoff.md'}, start nothing new. "
            f"Shown once per wall episode.")
    return text, tk, str(wall_line)


# --- 0.75.0 Task 4: revival classification from the lineage journal -------------------

NEARLY_USED_UP = ("Your budget key is nearly used up (an early stop happened). Committing your "
                  "work now would be a good idea.")
KEY_UNREADABLE = "(The key this session uses could not be read.)"


def _sid_of(payload):
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        return None
    return sid


def _journal_state(root: Path, sid: str, transcript_path=None):
    """(lineage, events, my_wall) — the journal path. my_wall = newest wall whose sid == sid;
    §4.1a.1 fallback: a wall whose uuid appears in THIS transcript (a resumed/forked transcript
    carries the wall record's uuid verbatim, so the id may have changed)."""
    if fa_lineage is None:
        return sid, [], None
    lineage = fa_lineage.lineage_root_for(root, sid)
    events = fa_lineage.read(root, lineage)
    walls = [e for e in events if e.get("kind") == "wall" and e.get("sid") == sid]
    if walls:
        return lineage, events, walls[-1]
    if transcript_path and fa_transcript is not None:
        try:
            records, _malformed = fa_transcript.load_records(str(transcript_path))
            uuids = {rec.get("uuid") for _ln, rec in records if rec.get("uuid")}
            for f in sorted((root / "lineage").glob("*.jsonl")):
                for e in fa_lineage.read(root, f.stem):
                    if e.get("kind") == "wall" and e.get("uuid") in uuids:
                        return f.stem, fa_lineage.read(root, f.stem), e
        except Exception:
            pass
    return lineage, events, None


def _is_member(root: Path, sid: str, transcript_path=None) -> bool:
    if fa_lineage is None:
        return False
    _lin, events, _w = _journal_state(root, sid, transcript_path)
    return bool(events) and sid in fa_lineage.members(events)


def _wall_key(wall: dict) -> str:
    return wall.get("uuid") or f'{wall.get("line")}:{wall.get("ts")}'


def _open_holds(events) -> list:
    closed = {e.get("tk") for e in events if e.get("kind") in ("released", "cancelled")}
    return [e["tk"] for e in events
            if e.get("kind") == "held" and e.get("tk") and e["tk"] not in closed]


def _key_identity_path():
    """cost-tracker's key_identity.py, or None. Soft dependency: without it only the key hint
    degrades (the notice then says the key could not be read)."""
    o = os.environ.get("FA_KEY_IDENTITY")
    if o == "0":
        return None
    if o:
        if Path(o).is_file():
            return Path(o)
        print(f"superseded-notice: FA_KEY_IDENTITY={o!r} does not exist; key probe skipped",
              file=sys.stderr)
        return None
    here = Path(__file__).resolve().parents[1]
    checkout = here.parent / "cost-tracker" / "bin" / "key_identity.py"   # sibling dev checkout
    if checkout.is_file():
        return checkout
    vers = []   # plugin cache: <cache>/<owner>/cost-tracker/<x.y.z>/bin — newest numeric wins
    for f in (here.parent.parent / "cost-tracker").glob("*/bin/key_identity.py"):
        try:
            vers.append((tuple(int(x) for x in f.parents[1].name.split(".")), f))
        except ValueError:
            continue   # not a version dir (e.g. a checkout's portable/)
    return max(vers)[1] if vers else None


def _own_key_hint(session_id=None, sessions_dir=None) -> str:
    """This session's key hint (last 4). Token env first; a Desktop 3P or keyswitch-helper
    session has none, so ask cost-tracker's probe (same one its statusline uses). With a
    session id on a new enough key_identity the probe is SESSION-SCOPED (live_key_for_session):
    a long-lived desktop process bills the key its process started with, so a keyswitch applied
    while the app kept running must not read as a new key (K10 guard, 2026-12-13)."""
    own = fa_lineage.key_hint(os.environ.get("ANTHROPIC_AUTH_TOKEN")
                              or os.environ.get("ANTHROPIC_API_KEY") or "")
    if own:
        return own
    path = _key_identity_path()
    if path is None:
        return ""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("free_agents_ct_key_identity", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        env = dict(os.environ)
        if sessions_dir is not None:   # QC2 2026-12-13: the probe's registry must be the SAME dir;
            env["COST_TRACKER_SESSIONS_DIR"] = str(sessions_dir)   # assign, not setdefault — a stale env value must not win
        if session_id and hasattr(mod, "live_key_for_session"):   # cost-tracker with the guard
            out = mod.live_key_for_session(env, session_id) or {}
            hint = out.get("hint") or ""
        else:   # older cost-tracker: the uncorrected probe (exact legacy behaviour)
            hint = (mod.probe_claude_cli(env) or {}).get("hint") or ""
    except Exception:
        return ""   # fail open: an unreadable key is reported, never a broken prompt
    return hint[-4:] if isinstance(hint, str) else ""


def classify_turn(root: Path, sid: str, sessions_dir: Path, now: datetime,
                  transcript_path=None, prompt: str = ""):
    """0.75.0 Task 4 source side: classify THIS session's revival once per wall; return the
    notice text or None. Appends revived/recovered/cancelled to the journal, writes the
    .revival-classified marker."""
    if fa_lineage is None:
        return None
    lineage, events, wall = _journal_state(root, sid, transcript_path)
    if wall is None:
        return None                      # no journal wall: the legacy .launched path handles it
    key = _wall_key(wall)
    try:
        if (root / ".revival-classified" / sid).read_text(encoding="utf-8").strip() == key:
            return None                  # once per wall
    except OSError:
        pass
    own = _own_key_hint(sid, sessions_dir)
    wall_ts = fa_lineage.parse_ts(wall.get("ts")) or now
    cls = fa_lineage.classify_revival(own, wall.get("key_hint") or "", wall_ts, now)
    if cls == "short_revival":
        fa_lineage.append(root, lineage, {"kind": "revived", "sid": sid, "class": "short"})
        parts = []
        drv = fa_lineage.driver(events)
        if drv and drv != sid and fa_lineage.live_name(drv, sessions_dir):
            # 0.93.0 poka-yoke (B): arm the driver through the tracked inbox instead of
            # prohibiting the untracked message route.
            try:
                body = fa_lineage.source_revived_text(
                    sid[:8], "short_revival", fa_lineage.arm_command(drv))
                # 0.105.x: what revived the source (usually a peer message) travels WITH the
                # note — a content-free "keep driving" left a successor idle for 4.5 h (12-26)
                extra = fa_lineage.revival_delta(transcript_path, sid, wall.get("line") or 0,
                                                 prompt)
                fa_lineage.deliver(root, lineage, drv, "sourcerevived",
                                   body + ("\n\n" + extra if extra else ""))
            except Exception:
                pass  # fail-open: the journal already classified; the prose still fires
            parts.append(f"⚠️ free-agents: this session ({sid[:8]}) hit a budget wall and was "
                         f"SUPERSEDED — its successor {drv[:8]} is driving; it has been armed "
                         f"against off-journal stand-down orders. To take the work back, run: "
                         f"fa-takeover takeback {sid[:8]}")
        if _open_holds(events):
            parts.append(NEARLY_USED_UP)
        if not own:
            parts.append(KEY_UNREADABLE)
        text = " ".join(parts) or None
    else:
        why = "new_key" if (own and wall.get("key_hint") and own != wall["key_hint"]) else "reset"
        drv_before = fa_lineage.driver(events)
        succ = drv_before if (drv_before and drv_before != sid
                              and fa_lineage.live_name(drv_before, sessions_dir)) else None
        fa_lineage.append(root, lineage, {"kind": "recovered", "sid": sid, "why": why})
        for tk in _open_holds(events):
            fa_lineage.append(root, lineage, {"kind": "cancelled", "tk": tk, "why": "recovered"})
        label = "new key" if why == "new_key" else "budget reset"
        text = (f"⚠️ free-agents: this session ({sid[:8]}) is working again ({label}) and is the "
                f"driver again.")
        if succ:
            # 0.75.0 (M3 F5): the stand-down reaches a live successor EXACTLY like a delta —
            # an inbox file the parked successor's armed watcher / PostToolUse hook drains and
            # acks — AND through the journal (its next UserPromptSubmit prints the text).
            body = fa_lineage.standdown_text(sid[:8], label, fa_lineage.arm_command(succ))
            try:
                fa_lineage.deliver(root, lineage, succ, "standdown", body)
            except Exception:
                pass  # fail-open: the journal already moved the driver; the hook text still fires
            text += f" Its successor {succ[:8]} was asked to stand down."
            text += (f" To hand the driver role straight back to {succ[:8]}, run: "
                     f"fa-takeover handover {succ[:8]}")
    _mark(root, ".revival-classified", sid, key)
    return text


def journal_standdown(root: Path, sid: str, now: datetime, transcript_path=None):
    """0.75.0 Task 4 successor side (replaces slice-1's any-revival trigger): when THIS session is
    a lineage member and the driver moved away from it (a newer recovered/launch), return the
    stand-down (recovered) or superseded (newer launch) text once per driver move."""
    if fa_lineage is None:
        return None
    lineage, events, _w = _journal_state(root, sid, transcript_path)
    if not events or sid not in fa_lineage.members(events):
        return None
    if fa_lineage.driver(events) == sid:
        return None
    mover = None
    for e in events:
        if e.get("kind") == "launch" and e.get("successor"):
            mover = ("launch", e)
        elif e.get("kind") == "recovered" and e.get("sid"):
            mover = ("recovered", e)
    if mover is None:
        return None
    kind, ev = mover
    ts = ev.get("ts") or ""
    try:
        if (root / ".stand-down-noticed" / sid).read_text(encoding="utf-8").strip() == ts:
            return None
    except OSError:
        pass
    if kind == "recovered":
        why = {"new_key": "new key", "reset": "budget reset",
               "manual": "manual take-back"}.get(ev.get("why") or "", ev.get("why") or "recovered")
        text = "⚠️ free-agents: " + fa_lineage.standdown_text(
            str(ev.get("sid") or "")[:8], why, fa_lineage.arm_command(sid))
    elif ev.get("route") == "handover":
        text = (f"⚠️ free-agents: the user handed the driver role to "
                f"{str(ev.get('successor') or '')[:8]} (fa-takeover handover) — this session "
                f"({sid[:8]}) is stood down. Keep your inbox watcher armed: "
                f"{fa_lineage.arm_command(sid)}")
    else:
        text = (f"⚠️ free-agents: this session ({sid[:8]}) is SUPERSEDED — a newer successor "
                f"{str(ev.get('successor') or '')[:8]} is driving now. Before acting, check "
                f"what it already did and coordinate with it.")
    _mark(root, ".stand-down-noticed", sid, ts)
    return text


def _mark(root: Path, subdir: str, name: str, content: str) -> None:
    d = root / subdir
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = d / f".{name}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content + "\n")
    os.replace(tmp, d / name)


def _emit(text: str) -> None:
    # ASCII JSON (any stdout encoding), printed BEFORE any marker: a failed print must not
    # burn the once-only notice; a failed mark only repeats it next prompt
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                        "additionalContext": text},
                                 "systemMessage": text}) + "\n")
    sys.stdout.flush()


def main(argv) -> int:
    if argv:
        if argv[0] in ("-h", "--help"):
            print((__doc__ or USAGE).strip())
            return 0
        print(f"superseded-notice.py: unknown argument: {argv[0]}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        fc, _ft = _bin_mods()
        root = fc.default_root()
        payload = json.loads(sys.stdin.read() or "null")
        sessions = Path.home() / ".claude" / "sessions"
        now = datetime.now(timezone.utc)
        sid = _sid_of(payload)
        tp = payload.get("transcript_path") if isinstance(payload, dict) else None
        tp = tp if isinstance(tp, str) and tp else None
        if fa_lineage is not None and sid:
            # 0.75.0 Task 7: the UserPromptSubmit (idle wake) turn drains the inbox first
            drained = fa_lineage.drain_inbox(root, sid)
            if drained:
                _emit("\n\n---\n\n".join(t for _d, t in drained))
                return 0
            # 0.75.0 Task 4: the journal path wins for lineage members
            pr = payload.get("prompt") if isinstance(payload, dict) else ""
            text = classify_turn(root, sid, sessions, now, tp, pr if isinstance(pr, str) else "")
            if text is None:
                text = journal_standdown(root, sid, now, tp)
            if text is not None:
                _emit(text)
                return 0
            if _is_member(root, sid, tp):
                return 0          # the journal decided; the legacy paths stay out
        hit = notice_for(payload, root, sessions, now)
        if hit is not None:
            text, tk = hit
            subdir, name, content = ".superseded-noticed", payload["session_id"], tk
        else:
            sd = standdown_for(payload, root, sessions)
            if sd is None:
                return 0
            text, tk, wall = sd
            subdir, name, content = ".stand-down-noticed", payload["session_id"], wall
        _emit(text)
        _mark(root, subdir, name, content)
    except Exception:  # fail-open: a notice is never worth a broken prompt
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
