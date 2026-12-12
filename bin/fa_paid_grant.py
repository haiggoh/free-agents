#!/usr/bin/env python3
"""fa_paid_grant.py — a per-session paid-agent grant, armed only by the USER's verified words.

On a paid session cloud-agent-intercept.py redirects native Agent/Workflow calls to free lanes. The
global opt-out (`cloud_session_env.py set route agent paid`) lives in settings.json env and so turns
the guard off for EVERY session. A grant is the scoped bridge: ONE session, a sliding idle window
(default 4 h after the last paid call), and an OPTIONAL per-model call cap. It is written only after
the user's verbatim quote is proven from a session transcript (chat route) or from the source
session an airtight plan's `paid-subagents:` authority row names (plan route).

Spec: docs/superpowers/specs/2026-12-12-paid-agent-grant-design.md
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fa_fallback_mark as fm  # noqa: E402

IDLE_S = 4 * 3600
MODELS = ("sonnet", "opus", "haiku", "fable")


def grant_path(session_id: str) -> Path:
    return fm.mark_path(session_id).with_suffix(".grant.json")


def buffered_cap(estimate: int) -> int:
    """A cap set from an ESTIMATE gets generous headroom built in (user, 2026-12-12)."""
    return max(2 * estimate, estimate + 4)


def write_grant(session_id: str, *, source: str, quote: str, models: dict | None,
                estimate: dict | None, idle_s: int = IDLE_S, now: float | None = None) -> Path:
    """Write (or re-arm, overwriting) this session's grant; models None = any model, uncapped."""
    p = grant_path(session_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    now = time.time() if now is None else now
    body = json.dumps({"session_id": session_id, "source": source, "quote": quote,
                       "models": models, "estimate": estimate, "idle_s": idle_s,
                       "granted_at": now, "last_used_at": now}, indent=1) + "\n"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(p, 0o600)
    return p


def _valid(doc, session_id: str, now: float) -> bool:
    return (isinstance(doc, dict) and doc.get("session_id") == session_id
            and isinstance(doc.get("last_used_at"), (int, float))
            and now - doc["last_used_at"] <= doc.get("idle_s", IDLE_S)
            and (doc.get("models") is None or isinstance(doc.get("models"), dict)))


def read_grant(session_id: str, now: float | None = None) -> dict | None:
    """The session's live grant, or None — corrupt, foreign or idle-expired is ABSENT, never permission."""
    try:
        doc = json.loads(grant_path(session_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if _valid(doc, session_id, time.time() if now is None else now) else None


def _log(doc: dict, tool_name: str, model, now: float, event: str = "use") -> None:
    try:
        with open(fm.mark_dir() / "grants.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(now))} {event} "
                     f"session={doc.get('session_id')} tool={tool_name} model={model or '-'} "
                     f"source={doc.get('source')}\n")
    except OSError:
        pass


def use_grant(session_id: str, tool_name: str, model: str | None,
              now: float | None = None) -> tuple[str, str] | None:
    """Spend the grant for one Agent/Workflow call. None = no live grant (normal guard);
    ("allow", info) / ("deny", reason). Serialised with flock so parallel calls cannot overspend."""
    p = grant_path(session_id)
    try:
        fd = os.open(p, os.O_RDWR)
    except OSError:
        return None
    with os.fdopen(fd, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        now = time.time() if now is None else now
        try:
            doc = json.loads(fh.read())
        except ValueError:
            return None
        if not _valid(doc, session_id, now):
            return None
        models = doc.get("models")
        if models is not None and tool_name == "Agent":
            if model not in models:
                return ("deny", "pass model: " + "|".join(sorted(models)))
            left = models[model]
            if left is not None:
                if left <= 0:
                    return ("deny", f"paid-agent grant: {model} cap reached — re-arm with the same "
                                    f"verified quote (fa_paid_grant.py --quote …) if more calls are needed")
                models[model] = left - 1
        doc["last_used_at"] = now
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps(doc, indent=1) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
        _log(doc, tool_name, model, now)
        return ("allow", f"paid-agent grant ({doc.get('source')})")


def revoke(session_id: str) -> bool:
    try:
        grant_path(session_id).unlink()
        return True
    except OSError:
        return False


# --- provenance: the quote must be the USER's own words in a transcript ------------------------

import re  # noqa: E402

MIN_QUOTE = 12
PAID_RE = re.compile(r"\b(sonnet|opus|haiku|fable|paid (sub)?agents?|native agents?"
                     r"|claude subagents?)\b")
# shortcut: keyword + negation regex, not intent parsing — upgrade if it misfires on real quotes.
NEGATION_RE = re.compile(r"\b(no|not|don't|dont|never|without|avoid)\b")
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
PLAN_ROW_RE = re.compile(
    r"paid-subagents:\s*allowed(?P<opts>.*?)\s*[—–-]+\s*source-session:\s*(?P<sid>[\w-]+)"
    r"\s*[—–-]+\s*[\"“](?P<q>[^\"”]+)[\"”]")


def _norm(s: str) -> str:
    s = s.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'}))
    return " ".join(s.lower().split())


def transcripts_root() -> Path:
    env = os.environ.get("FA_TRANSCRIPTS_DIR")
    if env:
        if not Path(env).is_dir():
            raise SystemExit(f"fa_paid_grant: FA_TRANSCRIPTS_DIR={env} is not a directory")
        return Path(env)
    return Path.home() / ".claude" / "projects"


def find_transcript(session_id: str) -> Path | None:
    if not session_id or "/" in session_id or session_id.startswith("."):
        return None
    hits = sorted(transcripts_root().glob(f"*/{session_id}.jsonl"))
    return hits[0] if hits else None


def user_texts(transcript: Path):
    """Yield the USER's own text: typed prompts (minus hook-injected <system-reminder> spans),
    mid-turn queued messages, and AskUserQuestion answers. Never assistant text, tool output or
    isMeta records (skill bodies)."""
    with open(transcript, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            if r.get("type") == "queue-operation":
                if isinstance(r.get("content"), str):
                    yield r["content"]
                continue
            if r.get("type") != "user" or r.get("isMeta"):
                continue
            tur = r.get("toolUseResult")
            if isinstance(tur, dict) and isinstance(tur.get("answers"), dict) \
                    and isinstance(tur.get("questions"), list):
                yield from (a for a in tur["answers"].values() if isinstance(a, str))
                continue
            msg = r.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, str):
                yield REMINDER_RE.sub("", content)
            elif isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                        yield REMINDER_RE.sub("", b["text"])


def check_quote(quote: str, transcript: Path) -> str | None:
    """None when the quote is proven to be the user's request for paid agents; else the refusal."""
    q = _norm(quote or "")
    if len(q) < MIN_QUOTE:
        return f"quote too short (< {MIN_QUOTE} chars) — pass the user's exact sentence"
    if not PAID_RE.search(q):
        return "quote does not ask for paid agents (sonnet/opus/haiku/fable/paid agents)"
    if NEGATION_RE.search(q):
        return "quote contains a negation (no/not/don't/never/without/avoid) — not a request"
    for text in user_texts(transcript):
        if q in _norm(text):
            return None
    return f"quote not found in the user's own messages of {transcript.name}"


def parse_plan_row(text: str) -> dict | None:
    m = PLAN_ROW_RE.search(text or "")
    if not m:
        return None
    models = re.findall(r"model:\s*([a-z]+)", m.group("opts")) or None
    calls = re.search(r"calls:\s*(\d+)", m.group("opts"))
    return {"models": models, "calls": int(calls.group(1)) if calls else None,
            "source_session": m.group("sid"), "quote": m.group("q").strip()}
