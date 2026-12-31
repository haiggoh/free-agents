#!/usr/bin/env python3
"""fa_lineage.py — takeover lineage journal: who walled, who was launched, who drives.

One append-only JSONL journal per lineage at <takeover root>/lineage/<root-sid>.jsonl.
It is INFORMATION, never a lock: the guarantee lives in the launch gate (fa-takeover auto),
which folds this journal with driver(). Every line is written with ONE os.write on an
O_APPEND fd (< PIPE_BUF), so concurrent writers never interleave; a truncated or garbage
line is skipped on read and never blocks a launch.

Usage: fa_lineage.py [--help] | show SID   (prints the ## Lineage section, read-only; SID may be a
                                  root, a successor or an 8-char prefix — resolved to its lineage;
                                  exit 1 when no journal names it, 2 when a prefix is ambiguous)
       fa_lineage.py watch SID   (inbox watcher a successor runs with run_in_background: exits 0
                                  on mail in <root>/inbox/SID/, 1 after 12 h)
Env:   FA_TAKEOVER_DIR (takeover root override; invalid aborts loudly), XDG_STATE_HOME, HOME
       (session liveness: $HOME/.claude/sessions/*.json),
       FA_COST_LEDGER_DIR (default ~/.claude/cost-ledger; set-but-relative aborts loudly),
       FA_HOLD_POLL_S / FA_HOLD_QUIET_S / FA_HOLD_CAP_S (30 / 300 / 600; set-but-invalid aborts
       loudly — see hold_tunables)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

USAGE = "usage: fa_lineage.py [--help] | show ROOT_SID | watch SID | verify-source SOURCE_SID"
MAX_LINE_BYTES = 4000  # < PIPE_BUF (4096 on macOS): one write stays atomic under O_APPEND
_WALL_HINT = re.compile(r"\(sk-\.\.\.([A-Za-z0-9]{4})\)")


def _now_z() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def journal_path(root, lineage_root: str) -> Path:
    _safe_sid(lineage_root)   # review-focus item 6: no traversal through a per-session path
    return Path(root) / "lineage" / f"{lineage_root}.jsonl"


def append(root, lineage_root: str, event: dict) -> dict:
    """Append one event (adds "ts" when absent). One os.write; file 0600, dir 0700.
    An encoded line over MAX_LINE_BYTES raises ValueError (nothing written)."""
    ev = dict(event)
    ev.setdefault("ts", _now_z())
    data = (json.dumps(ev, ensure_ascii=True, sort_keys=True) + "\n").encode("ascii")
    if len(data) > MAX_LINE_BYTES:
        raise ValueError(f"lineage event too large ({len(data)} bytes > {MAX_LINE_BYTES})")
    p = journal_path(root, lineage_root)
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    fd = os.open(str(p), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return ev


def read(root, lineage_root: str) -> list:
    """Every parseable dict line in order; garbage/truncated lines skipped; missing file -> []."""
    try:
        raw = journal_path(root, lineage_root).read_bytes()
    except OSError:
        return []
    out = []
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def driver(events):
    """Fold: launch -> successor; recovered -> sid; the first wall sets the walled sid when
    nothing earlier did; launch_failed (verify proved NOT_STARTED) of the CURRENT driver reverts
    to whoever drove before that launch, skipping predecessors whose own launch also failed — a
    session that never started must never drive. A later launch/recovered of a sid clears its
    failure. Nothing else moves it."""
    # A stack of drivers, not a predecessor map: a relaunch must never overwrite who drove
    # before it (review F1: S1, S2, S1 relaunched, then failures must still unwind to the root).
    stack = []
    failed = set()  # sids whose newest launch verify proved NOT_STARTED
    for ev in events:
        k = ev.get("kind")
        sid = ev.get("successor") if k in ("launch", "launch_failed") else ev.get("sid")
        if not sid:
            continue
        if k in ("launch", "recovered"):
            failed.discard(sid)
            if not stack or stack[-1] != sid:
                stack.append(sid)
        elif k == "launch_failed":
            failed.add(sid)
            while stack and stack[-1] in failed:
                stack.pop()
        elif k == "wall" and not stack:
            stack.append(sid)
    return stack[-1] if stack else None


def gate(events, walled_sid: str, is_alive):
    """The launch decision: ("deliver", driver) iff the lineage's driver is a sid other than the
    walled one AND is alive; else ("launch", None). A closed successor never blocks a launch."""
    d = driver(events)
    if d and d != walled_sid and is_alive(d):
        return "deliver", d
    return "launch", None


def resumable(events, walled_sid: str, is_alive):
    """0.76.0 part B: the successor a re-walled source should hand the work back to — the
    successor of the last launch BEFORE the last recovered{sid: walled_sid}, iff no launch
    follows that recovery (nobody took over since), it is not the walled sid, and it is alive."""
    rec = max((i for i, e in enumerate(events)
               if e.get("kind") == "recovered" and e.get("sid") == walled_sid), default=None)
    if rec is None or any(e.get("kind") == "launch" for e in events[rec + 1:]):
        return None
    prev = next((e.get("successor") for e in reversed(events[:rec])
                 if e.get("kind") == "launch" and e.get("successor")), None)
    if not prev or prev == walled_sid or not is_alive(prev):
        return None
    return prev


def members(events) -> list:
    """Every sid named by wall / launch / recovered, first-seen order."""
    seen = []
    for ev in events:
        k = ev.get("kind")
        sid = ev.get("successor") if k == "launch" else ev.get("sid") if k in ("wall", "recovered") else None
        if isinstance(sid, str) and sid and sid not in seen:
            seen.append(sid)
    return seen


def lineage_root_for(root, source_sid: str) -> str:
    """The lineage a session belongs to: the journal whose `launch` names it as successor,
    else its own id (it is a root)."""
    try:
        files = sorted((Path(root) / "lineage").glob("*.jsonl"))
    except OSError:
        files = []
    for f in files:
        for ev in read(root, f.stem):
            if ev.get("kind") == "launch" and ev.get("successor") == source_sid:
                return f.stem
    return source_sid


def resolve_lineage(root, arg: str) -> str:
    """The lineage root whose journal `show` must read for ARG — a full id, an 8-char prefix (what
    notices carry), a root, a successor, or a session named only by wall/recovered (a forked one).
    Reading lineage/<ARG>.jsonl by literal name printed an EMPTY table with exit 0 for every prefix
    and every non-root sid, so live double driving looked absent (2026-12-24, bcb8b177). Raises
    LookupError naming the problem when nothing matches or a prefix is ambiguous — never an empty
    lineage. An unsafe ARG raises ValueError from journal_path's own _safe_sid."""
    journal_path(root, arg)  # validates ARG (unsafe -> ValueError) before any scan
    try:
        files = sorted((Path(root) / "lineage").glob("*.jsonl"))
    except OSError:
        files = []
    found = {}  # full sid -> {journal stem: ts of the newest event in it naming that sid}
    for f in files:
        try:
            events = read(root, f.stem)
        except ValueError:  # a stray file whose name is no safe sid
            continue
        if not events:  # empty or unreadable journal names nobody (review F2: never an empty table)
            continue
        named = {f.stem: max((e.get("ts") or "" for e in events), default="")}
        for e in events:
            k = e.get("kind")
            s = e.get("successor") if k == "launch" else e.get("sid") if k in ("wall", "recovered") else None
            if isinstance(s, str) and s:
                named[s] = max(named.get(s, ""), e.get("ts") or "")
        for s, t in named.items():
            if s.startswith(arg):
                found.setdefault(s, {})[f.stem] = t
    if arg in found:  # an exact id beats every longer id it prefixes (review F6)
        found = {arg: found[arg]}
    if not found:
        raise LookupError(f"no lineage journal names {arg!r} under {Path(root) / 'lineage'}")
    if len(found) > 1:
        raise LookupError(f"ambiguous session id {arg!r}: matches "
                          + ", ".join(sorted(s[:13] for s in found)) + " — pass more characters")
    sid, stems = next(iter(found.items()))
    launched_in = lineage_root_for(root, sid)
    if launched_in != sid:  # a launch decides membership, even over the sid's own file (review F1)
        return launched_in
    if sid in stems:  # it is a lineage root itself
        return sid
    # named only by wall/recovered (a fork): the journal that named it LAST, stem as a deterministic
    # tie-break (review F4/F5: file mtime tracks any event, not this sid's membership)
    return max(stems, key=lambda s: (stems[s], s))


def key_hint(token: str) -> str:
    """Last 4 characters of a token — never more (cost-tracker key_identity rule)."""
    return token[-4:] if isinstance(token, str) and len(token) >= 8 else ""


def wall_key_hint(wall_text: str) -> str:
    m = _WALL_HINT.search(wall_text or "")
    return m.group(1) if m else ""


def reset_passed(wall_ts: datetime, now: datetime, propagation_min: int = 10) -> bool:
    """now >= the first 00:00 UTC strictly after the wall + propagation_min."""
    w = wall_ts.astimezone(timezone.utc)
    midnight = datetime(w.year, w.month, w.day, tzinfo=timezone.utc) + timedelta(days=1)
    return now.astimezone(timezone.utc) >= midnight + timedelta(minutes=propagation_min)


def classify_revival(own_hint: str, wall_hint: str, wall_ts, now) -> str:
    if reset_passed(wall_ts, now) or (own_hint and wall_hint and own_hint != wall_hint):
        return "true_recovery"
    return "short_revival"


def live_name(sid, sessions_dir: Path):
    """Name of a live session with this id, else None (copied from 0.74.5's _live_name, the ONE
    liveness rule): ANY live pid file for the id means alive; pid <= 0 never counts."""
    if not sid:
        return None
    try:
        files = list(Path(sessions_dir).glob("*.json"))
    except OSError:
        files = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("sessionId") != sid:
            continue
        pid = d.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            continue
        try:
            os.kill(pid, 0)
        except OSError:
            continue
        return d.get("name") or "unnamed"
    return None


def parse_ts(value):
    """An ISO-8601 ts (journal `ts`/`cap_at`) -> aware datetime, else None (never raises)."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# ─── 0.75.0 Task 5: the premature-wall hold ───────────────────────────────────
# A wall whose key is still spending TODAY is probably an early stop, not a budget wall.
# The evidence is cost-tracker's ledger: FA_COST_LEDGER_DIR/<session_id>, one line per
# snapshot, "<utc_date> <cum_usd> ... k=<hint>".

LEDGER_DIR_ENV = "FA_COST_LEDGER_DIR"
EXIT_HELD = 7  # shared with fa-takeover / budget-wall-capture: the hold ran, nothing launched
HOLD_TUNABLES = (("poll", 30, "FA_HOLD_POLL_S"), ("quiet", 300, "FA_HOLD_QUIET_S"),
                 ("cap", 600, "FA_HOLD_CAP_S"), ("ack", 300, "FA_DELTA_ACK_S"))
SNAPSHOT_MAX_SIDS = 20  # a `held` line must stay under MAX_LINE_BYTES


def _tunable(name: str, default: int) -> int:
    """An explicit-but-invalid value aborts LOUDLY naming the variable (never a silent default:
    a mistuned hold would release the successor too early or hold it forever)."""
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        v = int(raw)
    except ValueError:
        v = 0
    if v <= 0:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}")
    return v


def hold_tunables() -> dict:
    return {k: _tunable(env, d) for k, d, env in HOLD_TUNABLES}


def ledger_dir() -> Path:
    """$FA_COST_LEDGER_DIR, else ~/.claude/cost-ledger. Set-but-relative aborts loudly."""
    raw = os.environ.get(LEDGER_DIR_ENV)
    if raw:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            raise ValueError(f"{LEDGER_DIR_ENV} must be an absolute path, got {raw!r}")
        return p
    return Path(os.environ.get("HOME") or Path.home()) / ".claude" / "cost-ledger"


def read_ledger(ledger_dir, today: str) -> dict:
    """{sid: (cumulative, key_hint)}: each ledger file's LAST line dated `today`.

    Any line that does not start with `today` and a number is skipped (a corrupt line never
    holds a launch); a missing/unreadable dir is no evidence, not an error.
    """
    out = {}
    try:
        files = [f for f in sorted(Path(ledger_dir).iterdir()) if f.is_file()]
    except OSError:
        return {}
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in raw.splitlines():
            parts = line.split()
            if len(parts) < 2 or parts[0] != today:
                continue
            try:
                cum = float(parts[1])
            except ValueError:
                continue
            hint = next((t[2:] for t in parts[2:] if t.startswith("k=")), "")
            out[f.name] = (cum, hint)
    return out


def same_key_others(ledger, hint, exclude_sid) -> dict:
    """Every OTHER session still spending on this key today: {sid: cumulative}."""
    if not hint:
        return {}  # an unknown hint is no evidence — it never holds a launch
    return {sid: v[0] for sid, v in ledger.items() if sid != exclude_sid and v[1] == hint}


def wall_hint_for(events, tk) -> str:
    """The key_hint of the `wall` of THIS package (Task 2 writes tk); "" when unknown."""
    for ev in reversed(events):
        if ev.get("kind") == "wall" and ev.get("tk") == tk and ev.get("key_hint"):
            return ev["key_hint"]
    return ""


def first_wall_ts(events, tk):
    """The FIRST `wall` ts of this package — the hold's cap counts from it."""
    for ev in events:
        if ev.get("kind") == "wall" and ev.get("tk") == tk:
            return parse_ts(ev.get("ts"))
    return None


def newest_tk(events):
    """The newest package named by a `wall` with a tk — what a release launches."""
    tk = None
    for ev in events:
        if ev.get("kind") == "wall" and isinstance(ev.get("tk"), str) and ev["tk"]:
            tk = ev["tk"]
    return tk


def overdue(events, now) -> list:
    """Holds past their cap with no release/cancel: [("hold", tk)] — the SessionStart backstop.
    (Task 6 adds ("ack", delta_id); nothing else is overdue yet.)"""
    closed = {e.get("tk") for e in events if e.get("kind") in ("released", "cancelled")}
    out = []
    for ev in events:
        tk = ev.get("tk")
        if ev.get("kind") != "held" or not tk or tk in closed:
            continue
        cap = parse_ts(ev.get("cap_at"))
        if cap is not None and now >= cap:
            out.append(("hold", tk))
    return out


# ─── 0.75.0 Task 6: delta delivery to a live successor ───────────────────────

def build_delta(manifest) -> tuple:
    """(markdown, token_estimate) of the source transcript's records AFTER
    manifest["source"]["line_count"], rendered like fa_capture's entries. Never raises:
    a delta failure must not block the gate (the caller then force-launches)."""
    try:
        import fa_capture
        import fa_transcript
        src = manifest.get("source") if isinstance(manifest, dict) else None
        src = src if isinstance(src, dict) else {}
        tp, lc = src.get("transcript_path"), src.get("line_count") or 0
        if not tp or not os.path.isfile(str(tp)):
            return "", 0
        records, _malformed = fa_transcript.load_records(str(tp))
        tail = [r for r in records if isinstance(r[0], int) and r[0] > lc]
        body = "\n\n".join(f"({role}, line {ln})\n{t}" for ln, role, t in delta_entries(tail))
        src8 = str(src.get('session_id') or '')[:8]
        # 0.76.0 part A: the role travels with every delta, also an empty one — a successor
        # told to stand down by an unjournalled message must still learn that it drives
        md = (f"## Delta from source {src8} (records after line {lc})\n\n"
              f"{DELTA_ROLE.format(src8=src8)}\n\n{body}\n")
        return md, fa_capture.estimate_tokens(md)
    except Exception:
        return "", 0


def delta_entries(tail) -> list:
    """(line, role, text) for a delta: fa_capture's assistant/user entries PLUS cross-session
    peer messages. A live peer record is harness-flagged (isMeta, origin.kind "peer",
    promptSource "system"), so the capture renderer drops it as an injection — right for
    instructions, wrong for a delta: peer receipts are exactly what a successor must see
    (12-26: 4.5 h of receipts never reached one)."""
    import fa_capture
    import fa_transcript
    out = list(fa_capture._recent_entries(tail))
    for ln, rec in tail:
        origin = rec.get("origin") if isinstance(rec, dict) else None
        if rec.get("type") == "user" and isinstance(origin, dict) and origin.get("kind") == "peer":
            text = origin.get("body") or fa_transcript.message_text(rec)
            if isinstance(text, str) and text.strip():
                # parens in a session title would break truncate_delta's "(peer <name>, line N)" split
                name = str(origin.get("name") or origin.get("from") or "?")
                out.append((ln, "peer " + name.replace("(", "[").replace(")", "]"), text))
    return sorted(out, key=lambda e: e[0])


_XMSG_BODY = re.compile(r"<cross-session-message\b[^>]*>(.*?)</cross-session-message>", re.S)


def _same_message(prompt: str, text: str) -> bool:
    """True when transcript entry `text` IS the arriving `prompt`: the prompt is inside the entry, or the
    entry is exactly the peer body the prompt wraps. Never a bare substring the other way round
    (review 2026-12-28 P2-9: a tail entry "ok" swallowed every prompt containing "ok")."""
    p, t = prompt.strip(), (text or "").strip()
    if not t:
        return False
    if p in t:
        return True
    body = _XMSG_BODY.search(p)
    return bool(body) and body.group(1).strip() == t


def revival_delta(transcript_path, src_sid: str, after_line: int, prompt: str = "") -> str:
    """0.105.x: the records a SHORT revival brought to the walled source — every entry after
    its latest wall line, plus the prompt arriving now (it may not be written yet). "" when
    nothing new. Capped at REVIVAL_DELTA_MAX_TOKENS, newest kept. Never raises."""
    try:
        import fa_capture
        import fa_transcript
        entries = []
        if transcript_path and os.path.isfile(str(transcript_path)):
            records, _m = fa_transcript.load_records(str(transcript_path))
            tail = [r for r in records if isinstance(r[0], int) and r[0] > (after_line or 0)]
            entries = delta_entries(tail)
        if isinstance(prompt, str) and prompt.strip() and \
                not any(_same_message(prompt, t) for _l, _r, t in entries):
            entries.append(("now", "arriving", prompt))
        if not entries:
            return ""
        blocks = [f"({role}, line {ln})\n{t}" for ln, role, t in entries]
        kept, total = [], 0
        for b in reversed(blocks):                       # newest first until the cap
            total += fa_capture.estimate_tokens(b)
            if kept and total > REVIVAL_DELTA_MAX_TOKENS:
                break
            kept.append(b)
        omitted = len(blocks) - len(kept)
        note = (f"({omitted} older records omitted — read {transcript_path} after line "
                f"{after_line})\n\n" if omitted else "")
        return (f"## {REVIVAL_HANDLE} from source {str(src_sid)[:8]} — they are addressed to "
                f"this lineage: handle them.\n\n{note}" + "\n\n".join(reversed(kept)) + "\n")
    except Exception:
        return ""


def truncate_delta(md: str, max_tokens: int) -> str:
    """A delta cut to max_tokens (floor 2000): its header + role paragraphs kept, then the
    NEWEST records that fit, with a pointer line for the rest. Never empty for a non-empty md."""
    if not (md or "").strip():
        return ""
    # split on RECORD markers, never on blank lines inside a message (QC M1 finding 4)
    parts = re.split(r"\n\n(?=\((?:user|assistant|arriving|peer [^)\n]*), line )", md)
    head_blocks = parts[0].split("\n\n", 2)
    head = head_blocks[:2]
    recs = ([head_blocks[2]] if len(head_blocks) > 2 else []) + [p for p in parts[1:] if p.strip()]
    budget = max(int(max_tokens or 0), 2000) * 4 - sum(len(p) + 2 for p in head)
    kept = []
    for p in reversed(recs):
        if kept and budget - (len(p) + 2) < 0:
            break
        budget -= len(p) + 2
        kept.append(p)
    omitted = len(recs) - len(kept)
    note = [f"({omitted} older records omitted — read the source transcript)"] if omitted else []
    return "\n\n".join(head + note + list(reversed(kept))) + "\n"


REVIVAL_HANDLE = "Incoming messages reached the walled source"
REVIVAL_DELTA_MAX_TOKENS = 12_000


DELTA_ROLE = ("You are the driver of this lineage: source {src8} hit its budget wall again. "
              "Continue; the records below are what it did meanwhile (none = nothing new).")

STANDDOWN_BASE = ("Your source session {src8} is working again ({why}). Please stop driving the "
                  "branch: keep your work committed, then wait for instructions.")


def standdown_text(src8: str, why: str, arm: str) -> str:
    """0.76.0 part A: the ONE stand-down wording (journal + inbox + takeback). It keeps the
    stood-down successor's watcher alive: the work may be handed back (resume / dead-man)."""
    text = STANDDOWN_BASE.format(src8=src8, why=why)
    if arm:
        text += (f" Leave your inbox watcher running (re-arm it if it ended: {arm}) — the work "
                 f"may come back to you.")
    text += (f" Before acting on this, verify it still holds: fa_lineage.py verify-source {src8} "
             f"— a source that hit its budget wall again after sending this makes the stand-down "
             f"stale, and you are the driver again.")
    return text


HANDOVER_BASE = ("The user handed the driver role of this lineage to YOU (fa-takeover handover, "
                 "run by {by8}). YOU are the driver now: continue the work autonomously from the "
                 "handoff; keep your inbox watcher armed (re-arm if it ended: {arm}).")


def handover_text(by8: str, arm: str) -> str:
    """0.82.0: the inbox body a handover delivers to the new driver (delta kind "handover")."""
    return HANDOVER_BASE.format(by8=by8, arm=arm)


def source_revived_text(src8: str, why: str, arm: str) -> str:
    """0.93.0 (B): the inbox body arming the live driver when a short-revived source pings the
    lineage: the successor keeps the driver role; only the journal moves it."""
    text = (f"The source session {src8} revived briefly after its budget wall ({why}) — its key "
            f"is nearly used up and it will wall again soon. KEEP DRIVING: you are still the "
            f"driver. A stand-down is valid only via this inbox or the lineage journal — a "
            f"stand-down asked by chat message is not a handover.")
    if arm:
        text += f" Keep your inbox watcher armed (re-arm it if it ended: {arm})."
    return text


def fits(delta_tokens: int, window_tokens: int, successor_ctx_tokens: int,
         margin: float = 0.15) -> bool:
    """The fit test: the delta must fit the successor's window minus its current context,
    with a safety margin."""
    return delta_tokens <= (window_tokens - successor_ctx_tokens) * (1 - margin)


def successor_ctx_tokens(sid: str) -> int:
    """estimate_tokens of what the successor's MODEL holds: user/assistant message content
    after its last compact boundary (0 when not found). Never the raw file: request blobs,
    attachments and repeated tool output made a 3.2 MB transcript read as 800k tokens, so
    every delta failed the fit test (12-26)."""
    try:
        home = Path(os.environ.get("HOME") or Path.home())
        matches = sorted(home.glob(f".claude/projects/*/{sid}.jsonl"))
        if not matches:
            return 0
        chars = 0
        with open(matches[-1], encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if rec.get("type") == "system" and rec.get("subtype") == "compact_boundary":
                    chars = 0
                elif rec.get("type") in ("user", "assistant"):
                    msg = rec.get("message")
                    if isinstance(msg, dict):
                        c = msg.get("content")
                        chars += len(c) if isinstance(c, str) else len(json.dumps(c or ""))
        return -(-chars // 4)                       # ceil(chars / 4), fa_capture's rule
    except Exception:
        return 0


def _safe_sid(sid: str) -> str:
    """Every NEW per-session-id path (review-focus item 6): a sid containing "/" or starting
    with "." can escape <root>/inbox/<sid>/ or the marker dirs — reject loudly."""
    if not isinstance(sid, str) or not sid or "/" in sid or sid.startswith("."):
        raise ValueError(f"unsafe session id for a per-session path: {sid!r}")
    return sid


def deliver(root, lineage_root: str, to_sid: str, kind: str, body: str) -> str:
    """Write <root>/inbox/<to_sid>/<delta_id>.md (0600), append delta{to,delta_id,path,tokens},
    spawn takeover-hold.py --await-ack detached. Returns delta_id (time-ns hex)."""
    to_sid = _safe_sid(to_sid)
    delta_id = format(time.time_ns(), "x")
    d = Path(root) / "inbox" / to_sid
    d.mkdir(mode=0o700, parents=True, exist_ok=True)  # 0.75.1: the dir exists after any delta
    p = d / f"{delta_id}.md"
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    import fa_capture
    tokens = fa_capture.estimate_tokens(body)
    append(root, lineage_root, {"kind": "delta", "to": to_sid, "delta_id": delta_id,
                                "path": str(p), "tokens": tokens, "what": kind})
    # a stand-down or handover needs no no-ack fallback: the journal already moved the
    # driver, and a force-launch here would start a second driver beside it (0.82.0)
    if kind not in ("standdown", "handover", "sourcerevived") and os.environ.get("FA_HOLD_SPAWN") != "0":  # test seam
        import subprocess
        log = open(Path(root) / "hold.log", "a", encoding="utf-8")
        try:
            subprocess.Popen([sys.executable,
                              str(Path(__file__).resolve().parent / "takeover-hold.py"),
                              "--await-ack", lineage_root, delta_id],
                             start_new_session=True, stdout=log, stderr=log)
        finally:
            log.close()
    return delta_id


def drain_inbox(root, sid: str) -> list:
    """[(delta_id, text)] for every <root>/inbox/<sid>/*.md — then append ack{sid,delta_id} and
    move the file to inbox/<sid>/done/. Shared by the PostToolUse hook (busy turn) and the
    UserPromptSubmit drain (idle wake turn)."""
    out = []
    _safe_sid(sid)
    d = Path(root) / "inbox" / sid
    try:
        files = sorted(d.glob("*.md"))
    except OSError:
        return out
    lineage = lineage_root_for(root, sid)
    done = d / "done"
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        delta_id = p.stem
        append(root, lineage, {"kind": "ack", "sid": sid, "delta_id": delta_id})
        try:
            done.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.replace(p, done / p.name)
        except OSError:
            pass
        out.append((delta_id, text))
    return out


def ack_pending_deltas(root, lineage_root: str, sid: str, why: str = "superseded") -> int:
    """Ack every journal delta addressed to sid that has no ack yet, stamping why.

    Call when the machinery supersedes sid: it will never drain its own inbox, and the
    resume-interrupted SessionStart hook reports an un-acked delta forever (measured
    2026-12-21: 18 permanent side-note lines, all dead bookkeeping).
    Returns the number of acks appended. (0.92.3 ack-on-supersede.)"""
    events = read(root, lineage_root)
    acked = {e.get("delta_id") for e in events if e.get("kind") == "ack"}
    n = 0
    for e in events:
        did = e.get("delta_id")
        if e.get("kind") == "delta" and e.get("to") == sid and did and did not in acked:
            append(root, lineage_root, {"kind": "ack", "sid": sid, "delta_id": did, "why": why})
            acked.add(did)
            n += 1
    return n


# ─── 0.76.0: the inbox watcher a successor arms at launch (replaces the Stop hook) ─────

WATCH_DEADLINE_S = 43200   # 12 h: a background task the session started; its exit wakes the session
WATCH_POLL_S = 20
WATCH_STALL_EVERY = 3      # the stall check (dead-man, Task 6) runs every 3rd poll


def arm_command(sid: str) -> str:
    """The exact command a successor runs with run_in_background to arm its inbox watcher.
    FA_LINEAGE_BIN overrides the watcher path: the checkout-root path here used to ride in
    the takeover's TYPED launch line, whose tty budget (1000 bytes) then measured the length
    of the checkout path — long checkouts got their successor window refused (0.87.0)."""
    bin_path = os.environ.get("FA_LINEAGE_BIN") or Path(__file__).resolve()
    return f'python3 "{bin_path}" watch {_safe_sid(sid)}'


def watch(root, sid: str, *, deadline_s: int = WATCH_DEADLINE_S, poll_s: int = WATCH_POLL_S,
          now=time.monotonic, sleep=time.sleep, stall_check=None) -> int:
    """Poll <root>/inbox/<sid>/*.md (depth 1; done/ never counts). Mail -> print the INBOX line
    (it names the re-arm command, since this process exits) and return 0. stall_check() runs every
    WATCH_STALL_EVERY polls; a non-None string is printed and returns 0. Deadline -> 1."""
    d = Path(root) / "inbox" / _safe_sid(sid)
    start, polls = now(), 0
    while True:
        try:
            n = sum(1 for _ in d.glob("*.md"))
        except OSError:
            n = 0
        if n:
            print(f"INBOX: {n} message(s) for {sid[:8]} — shown on your next turn. Afterwards "
                  f"re-arm with run_in_background: {arm_command(sid)}")
            return 0
        if stall_check is not None and polls and polls % WATCH_STALL_EVERY == 0:
            msg = stall_check()
            if msg:
                print(msg)
                return 0
        if now() - start >= deadline_s:
            print("INBOX-WATCH: no message in 12 h — watcher ended.")
            return 1
        sleep(poll_s)
        polls += 1


def transcript_for(sid: str):
    """Newest $HOME/.claude/projects/*/<sid>.jsonl, else None."""
    home = Path(os.environ.get("HOME") or Path.home())
    matches = sorted(home.glob(f".claude/projects/*/{_safe_sid(sid)}.jsonl"),
                     key=lambda p: p.stat().st_mtime)
    return str(matches[-1]) if matches else None


def _scan_budget_s() -> float:
    """Time budget of the short-id prefix scan. FA_VERIFY_SOURCE_SCAN_S overrides the default
    5 s; set-but-invalid raises (verify_source turns that into a loud SOURCE-UNKNOWN)."""
    raw = os.environ.get("FA_VERIFY_SOURCE_SCAN_S")
    if raw is None:
        return 5.0
    try:
        v = float(raw)
    except ValueError:
        v = -1.0
    if not v >= 0:  # also rejects nan
        raise ValueError(f"FA_VERIFY_SOURCE_SCAN_S={raw!r} is not a number >= 0 (seconds)")
    return v


def _transcript_for_prefix(sid: str):
    """transcript_for first; a short id (e.g. the src8 a stand-down carries) resolves by
    filename prefix. The scan is BOUNDED: project dirs newest-first, give up at the budget
    (a stand-down check must never hang — ~/.claude/projects once held 7.5k dirs and the
    unbounded glob took 1.4 s warm, >60 s loaded). Timed out reads as 'not found'.
    shortcut: the first project dir (newest by mtime) holding a match wins, and a single
    scandir call is not interruptible — upgrade if one prefix ever spans several projects."""
    tp = transcript_for(sid)
    if tp or len(sid) >= 36:
        return tp
    _safe_sid(sid)
    deadline = time.monotonic() + _scan_budget_s()
    home = Path(os.environ.get("HOME") or Path.home())
    try:
        with os.scandir(home / ".claude" / "projects") as it:
            dirs = sorted((e for e in it if e.is_dir()), key=lambda e: e.stat().st_mtime,
                          reverse=True)
    except OSError:
        return None
    for d in dirs:
        if time.monotonic() >= deadline:
            return None
        try:
            with os.scandir(d.path) as it:
                hits = [e for e in it if e.name.startswith(sid) and e.name.endswith(".jsonl")]
        except OSError:
            continue
        if hits:
            return max(hits, key=lambda e: e.stat().st_mtime).path
    return None


def _journal_recovery_after(src_sid: str, wall_ts):
    """The newest journal `recovered` event for exactly src_sid (the FULL id — the caller passes
    the resolved transcript's stem, never the notice's 8-char prefix, so two sessions sharing a
    prefix cannot vouch for each other) stamped at or after wall_ts, else None. The journal is the
    second witness: a source resumed mid-turn has no finished assistant reply in its transcript
    yet, but its recovery is journalled at once (incident 2026-12-19, d4cd2655). An unknown wall
    time proves nothing."""
    if wall_ts is None or not src_sid:
        return None
    import fa_capture
    floor = wall_ts.replace(microsecond=0)  # journal ts has 1 s resolution (review F5)
    best = None
    for f in (Path(fa_capture.default_root()) / "lineage").glob("*.jsonl"):
        try:
            events = read(f.parent.parent, f.stem)
        except ValueError:  # a stray file whose name is no safe sid: skip it, judge the rest
            continue
        for ev in events:
            sid, t = ev.get("sid"), parse_ts(ev.get("ts"))
            if (ev.get("kind") == "recovered" and sid == src_sid
                    and t is not None and t >= floor and (best is None or t > best[0])):
                best = (t, ev)
    return best[1] if best else None


def verify_source(src_sid: str) -> str:
    """The stand-down staleness check (incident 2026-12-16, mp-0-12-tui): a stand-down is
    only good while its SOURCE can still act. Reads the source transcript TAIL — a trailing
    budget wall with no real reply after it (fa_transcript.recovered_after_wall) means the
    source walled again AFTER sending the stand-down: the notice is stale and the addressed
    session is the driver again. Mid-transcript evidence (the user's pick, earlier activity)
    proves the decision, never the source's capacity. Never raises."""
    try:
        import fa_transcript
        _safe_sid(src_sid)
        tp = _transcript_for_prefix(src_sid)
        if not tp:
            return (f"SOURCE-UNKNOWN: no transcript for {src_sid[:8]} — do NOT stand down "
                    f"on this notice alone.")
        recovered, wall_line = fa_transcript.recovered_after_wall(tp)
        records, _malformed = fa_transcript.load_records(tp)
        last_ts = None
        for _ln, rec in records:
            t = parse_ts(rec.get("timestamp"))
            if t is not None:
                last_ts = t
        if recovered or wall_line is None:
            age = (f"last record {(datetime.now(timezone.utc) - last_ts).total_seconds():.0f}s ago"
                   if last_ts else "last record age unknown")
            return (f"SOURCE-ACTIVE: no unanswered budget wall at the tail of {src_sid[:8]}'s "
                    f"transcript ({age}) — the stand-down stands.")
        wall_ts = next((parse_ts(r.get("timestamp")) for ln, r in records if ln == wall_line), None)
        rec = _journal_recovery_after(Path(tp).stem, wall_ts)  # the FULL sid: no prefix collision
        if rec is not None:
            return (f"SOURCE-ACTIVE: the lineage journal records {src_sid[:8]} recovered "
                    f"(why={rec.get('why') or '?'}) at {rec.get('ts')}, after its last wall — the "
                    f"transcript has no finished reply yet (mid-turn); the stand-down stands.")
        return (f"SOURCE-WALLED: {src_sid[:8]} hit its budget wall at "
                f"{wall_ts.isoformat() if wall_ts else 'an unknown time'} and never replied after "
                f"it — this stand-down is STALE: the source cannot act, YOU are the driver again. "
                f"Continue the work; re-arm your inbox watcher.")
    except Exception as e:  # a broken check must never stand anyone down or block a resume
        return (f"SOURCE-UNKNOWN: verify-source failed ({e}) — do NOT stand down on this "
                f"notice alone.")


def stall_grace_s() -> int:
    """The dead-man grace: AFTER the hold cap, so a captured wall is always resumed (part B)
    before the stood-down successor resumes itself (part C)."""
    return hold_tunables()["cap"] + 120


def driver_stalled(root, sid: str, now: datetime, grace_s: int, transcript_for=transcript_for):
    """0.76.0 part C — the dead-man check of a STOOD-DOWN successor `sid`. Returns the resume
    text (after journalling launch{route:"resume-self"}) iff: the lineage driver d is not sid;
    sid is exactly the successor d stood down (resumable); d's transcript ends on a budget wall
    (no real reply after it) at least grace_s old; and no launch/recovered is newer than that
    wall. A driver that ended NORMALLY (no wall last) never triggers it. Never raises."""
    try:
        import fa_transcript
        lineage = lineage_root_for(root, sid)
        events = read(root, lineage)
        d = driver(events)
        if not d or d == sid or resumable(events, d, lambda s: s == sid) != sid:
            return None
        tp = transcript_for(d)
        if not tp:
            return None
        recovered, wall_line = fa_transcript.recovered_after_wall(tp)
        if recovered or wall_line is None:
            return None
        records, _m = fa_transcript.load_records(tp)
        wall_ts = next((parse_ts(r.get("timestamp")) for ln, r in records if ln == wall_line), None)
        if wall_ts is None or (now - wall_ts).total_seconds() < grace_s:
            return None
        if any(e.get("kind") in ("launch", "recovered") and (parse_ts(e.get("ts")) or wall_ts) > wall_ts
               for e in events):
            return None
        newer = [e for e in events if e.get("kind") == "wall" and e.get("sid") == d and e.get("tk")
                 and (parse_ts(e.get("ts")) or now) >= wall_ts - timedelta(minutes=1)]
        handoff = Path(root) / newer[-1]["tk"] / "handoff.md" if newer else None
        read_this = str(handoff) if handoff is not None and handoff.is_file() else tp
        append(root, lineage, {"kind": "launch", "tk": newest_tk(events) or "", "successor": sid,
                               "route": "resume-self"})
        return (f"DRIVER-STALLED: {d[:8]} hit its budget wall at {wall_ts.isoformat()} and nothing "
                f"took over in {grace_s} s — YOU are the driver again. Read {read_this}, reconcile "
                f"with the branch's git log, then continue autonomously. Re-arm: {arm_command(sid)}")
    except Exception:
        return None


def render_lineage_section(events, is_alive) -> str:
    """Markdown `## Lineage`: one row per member, then one line per event."""
    drv = driver(events)
    parent, role, last_wall = {}, {}, None
    for ev in events:
        k = ev.get("kind")
        if k == "wall" and ev.get("sid"):
            last_wall = ev["sid"]
            role.setdefault(ev["sid"], "source")
        elif k == "launch" and ev.get("successor"):
            role.setdefault(ev["successor"], "successor")
            parent.setdefault(ev["successor"], last_wall)
    rows = ["## Lineage", "",
            "Every session below belongs to ONE takeover lineage. Only the driver should drive the work.",
            "", "| session | role | parent | state | |", "|---|---|---|---|---|"]
    for sid in members(events):
        par = parent.get(sid)
        rows.append(f"| {sid[:8]} | {role.get(sid, 'source')} | {par[:8] if par else '-'} | "
                    f"{'alive' if is_alive(sid) else 'ended'} | {'<- driver' if sid == drv else ''} |")
    rows += ["", "History:"]
    for ev in events:
        rest = ", ".join(f"{k}={str(v)[:8] if k in ('sid', 'successor', 'to', 'by') else v}"
                         for k, v in sorted(ev.items()) if k not in ("kind", "ts", "line"))
        rows.append(f"- {ev.get('ts', '?')} {ev.get('kind', '?')} {rest}".rstrip())
    return "\n".join(rows) + "\n"


def main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        if argv:
            print((__doc__ or USAGE).strip())
            return 0
        print(USAGE, file=sys.stderr)
        return 2
    if argv[0] not in ("show", "watch", "verify-source") or len(argv) != 2:
        print(f"fa_lineage.py: unknown arguments: {' '.join(argv)}\n{USAGE}", file=sys.stderr)
        return 2
    if argv[0] == "verify-source":
        try:
            _safe_sid(argv[1])
        except ValueError as e:
            print(f"fa_lineage.py: {e}\n{USAGE}", file=sys.stderr)
            return 2
        print(verify_source(argv[1]))
        return 0
    if argv[0] == "watch":
        try:
            _safe_sid(argv[1])
        except ValueError as e:
            print(f"fa_lineage.py: {e}\n{USAGE}", file=sys.stderr)
            return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fa_capture
    try:
        root = fa_capture.default_root()
    except ValueError as e:
        print(f"fa_lineage.py: {e}", file=sys.stderr)
        return 2
    if argv[0] == "watch":
        try:
            grace = stall_grace_s()
        except ValueError as e:
            print(f"fa_lineage.py: {e}", file=sys.stderr)
            return 2
        return watch(root, argv[1], stall_check=lambda: driver_stalled(
            root, argv[1], datetime.now(timezone.utc), grace))
    try:
        lineage = resolve_lineage(root, argv[1])
    except ValueError as e:  # unsafe sid
        print(f"fa_lineage.py: {e}\n{USAGE}", file=sys.stderr)
        return 2
    except LookupError as e:
        print(f"fa_lineage.py: {e}", file=sys.stderr)
        return 2 if str(e).startswith("ambiguous") else 1
    if lineage != argv[1]:
        print(f"fa_lineage.py: {argv[1]} resolved to lineage {lineage}", file=sys.stderr)
    sessions = Path(os.environ.get("HOME") or Path.home()) / ".claude" / "sessions"
    print(render_lineage_section(read(root, lineage), lambda s: live_name(s, sessions) is not None), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
