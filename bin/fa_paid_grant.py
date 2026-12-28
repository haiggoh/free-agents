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
                estimate: dict | None, idle_s: int = IDLE_S, now: float | None = None,
                armed: dict | None = None) -> Path:
    """Write (or re-arm, overwriting) this session's grant; models None = any model, uncapped.
    `armed` records the bounds the FIRST arm set — a re-arm may reset spent caps but never raise them."""
    p = grant_path(session_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    now = time.time() if now is None else now
    body = json.dumps({"session_id": session_id, "source": source, "quote": quote,
                       "models": models, "armed": armed if armed is not None else models,
                       "estimate": estimate, "idle_s": idle_s,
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
                    return ("deny", f"{model} cap reached — re-arm with the same "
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


def revoked_path(session_id: str) -> Path:
    return grant_path(session_id).with_suffix(".revoked")


def revoke(session_id: str, now: float | None = None) -> bool:
    """End the grant AND leave a watermark: only the user's words typed after it can re-arm
    (second pass 2026-12-28: the old quote used to re-arm an uncapped grant)."""
    p = revoked_path(session_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"revoked_at": time.time() if now is None else now}) + "\n", encoding="utf-8")
    try:
        grant_path(session_id).unlink()
        return True
    except OSError:
        return False


def revoked_at(session_id: str) -> float | None:
    """The last revoke's time; an unreadable watermark is the newest possible (refuses every quote)."""
    p = revoked_path(session_id)
    if not p.exists():
        return None
    try:
        v = json.loads(p.read_text(encoding="utf-8"))["revoked_at"]
        return float(v)
    except (OSError, ValueError, KeyError, TypeError):
        return float("inf")


def _within(models: dict | None, bound: dict | None) -> bool:
    """True when `models` asks for no more than `bound` (None = any model, uncapped)."""
    if bound is None:
        return True
    return models is not None and all(
        m in bound and (bound[m] is None or (c is not None and c <= bound[m])) for m, c in models.items())


# --- provenance: the quote must be the USER's own words in a transcript ------------------------

import re  # noqa: E402

MIN_QUOTE = 12
# bare model names only count next to an agent-ish word ("sonnet agents", never "a sonnet about autumn")
PAID_RE = re.compile(r"\b(paid (sub)?agents?|native agents?|claude subagents?"
                     r"|(sonnet|opus|haiku|fable)\s+(agents?|subagents?|models?))\b")
# shortcut: keyword + negation regex, not intent parsing — upgrade if it misfires on real quotes.
# \w+n't covers every contraction (don't, shouldn't, won't …); "non" catches "non-paid agents"
NEGATION_RE = re.compile(r"\b(no|not|non|none|never|without|cannot|dont|cant|wont|\w+n't"
                         r"|didnt|doesnt|isnt|arent|wasnt|werent|shouldnt|wouldnt|couldnt|havent|hasnt"
                         r"|instead|neither|nor|off|zero|ban|banned|deny|denied|veto(?:es|ed|ing)?|refrain(?:s|ed|ing)?|forbid(?:s|den|ding)?|forbade"
                         r"|aborts?|aborted|aborting|avoids?|avoided|avoiding|avoidance|stops?|stopped|stopping"
                         r"|cancels?|cancell?ed|cancell?ing|cancellation|revoke[sd]?|revoking|disabled?|disables|disabling"
                         r"|skips?|skipped|skipping|quits?|quitting)\b"  # inflections, not stems: "quite" is no "quit"
                         r"|\?")  # review 2026-12-28: inflections count, and a question is never a request
# a removal verb aimed at the paid subject ("ignore/block/remove/drop the sonnet agents"); bare "block" or
# "ignore lint warnings" is no negation (QC 2026-12-28)
NEG_OBJ_RE = re.compile(r"\b(?:ignor\w*|block\w*|remov\w*|drop\w*|delet\w*|replac\w*|kill\w*|reject\w*"
                        r"|prohibit\w*|refus\w*|uninstall\w*|hold off|turn off|switch off)\s+(?:\w+\s+){0,2}?"
                        r"(?:paid|sonnet|opus|haiku|fable|native|claude|agents?|subagents?)\b")
FREE_ONLY_RE = re.compile(r"\b(?:stick|stuck|keep|kept|stay|stayed|only|just)\w*\s+(?:to\s+|with\s+|on\s+|use\s+)?"
                          r"(?:the\s+)?free\b")


def _negated(s: str) -> bool:
    return bool(NEGATION_RE.search(s) or NEG_OBJ_RE.search(s) or FREE_ONLY_RE.search(s))


# second pass 2026-12-28, user ruling "request verb needed": the SENTENCE holding the quote must ask
REQUEST_RE = re.compile(r"\b(use|using|run|running|spawn|spawning|launch|launching|try|allow|enable"
                        r"|go ahead|go with|please|start|dispatch|delegate|employ|switch to|bring in|fire up)\b")
# a question, "?" or not: opening with a question word, a wh-word before the quote, or an inverted
# auxiliary ("can we", "did it") before it (QC 2026-12-28: "btw how do i use …", "— can we use …")
QUESTION_START_RE = re.compile(r"(why|how|what|when|where|who|which|whose|did|does|do|is|are|was|were"
                               r"|can|could|would|should|will|shall|has|have|had|may|might)\b")
QUESTION_IN_RE = re.compile(r"\b(?:why|how|what|when|where|who|which|whose)\b"
                            r"|\b(?:did|does|do|is|are|was|were|can|could|would|should|will|shall|has|have|had|may|might)"
                            r"\s+(?:i|you|we|it|they|he|she|this|that|there|anyone|someone)\b")
_BOUNDARY = re.compile(r"[.!?](?=\s|$)")  # "foo.py" and "v0.5" are no sentence ends
# what a LATER negated message must mention to revoke (wider than PAID_RE: "stop, no more sonnet")
REVOKE_SUBJECT_RE = re.compile(r"\b(sonnet|opus|haiku|fable|paid|agents?|subagents?|sub-agents?|grant)\b")
# Tags are removed by ONE linear scan (review 2026-12-28 QC: the regex strippers backtracked
# cubically — 24 s on a 60 KB message — and mishandled nested, unclosed, prefixed and namespaced
# tags). Two views, both erring towards REFUSING:
#   negation view (_strip): only BALANCED harness spans go; everything else, the user's own
#     "<note>never</note>" included, stays — stripping can only ever remove a negation;
#   match view (_match_view): every tag span goes, an unclosed tag drops the rest of the message,
#     a stray close drops everything before it, and each gap becomes a separator so removed text
#     can never glue two words into the quote.
_HARNESS = r"(?:system-reminder|task-notification|cross-session-message|user-prompt-submit-hook|local-command-[\w-]+|command-[\w-]+)"
_HARNESS_NAME = re.compile(_HARNESS + r"\Z")
# the lookahead ends the name, and [^<>]* stops at the next "<": every scan from a "<" is bounded
TAG_TOKEN_RE = re.compile(r"<(/?)([A-Za-z][\w:.-]*)(?=[\s/>])[^<>]*>")
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))
PLAN_ROW_RE = re.compile(
    r"paid-subagents:\s*allowed(?P<opts>.*?)\s*[—–-]+\s*source-session:\s*(?P<sid>[\w-]+)"
    r"\s*[—–-]+\s*[\"“](?P<q>[^\"”]+)[\"”]")


def _norm(s: str, underscore: bool = True) -> str:
    """underscore=True (negation view) reads "not_allowed" as words; the MATCH view keeps "_" so an
    identifier (test_sonnet_agents) can never prove a quote (second pass 2026-12-28, finding 4)."""
    import unicodedata
    s = unicodedata.normalize("NFKC", s).translate(_ZERO_WIDTH)  # fullwidth "？" -> "?", no hidden chars
    s = s.translate(str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'", "ʼ": "'", "ʻ": "'", "′": "'", "“": '"', "”": '"',
                                   **({"_": " "} if underscore else {})}))
    return " ".join(s.lower().split())


def _sentence(text: str, start: int, end: int) -> tuple[str, str]:
    """(the sentence around [start, end), its part before start); a sentence ends at . ! ? + space/end."""
    lo = max((m.end() for m in _BOUNDARY.finditer(text, 0, start)), default=0)
    hi = next((m.start() for m in _BOUNDARY.finditer(text, end)), len(text))
    return re.sub(r"^\W+", "", text[lo:hi]), text[lo:start]


def _asks(text: str, start: int, end: int) -> bool:
    """True when the sentence holding [start, end) is a request and not a question."""
    s, before = _sentence(text, start, end)
    return bool(REQUEST_RE.search(s)) and not QUESTION_START_RE.match(s) and not QUESTION_IN_RE.search(before)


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


def _remove_tags(text: str, eligible, strict: bool, sep: str) -> str:
    """One pass over the tag tokens; a per-name open count keeps every close O(1) amortised."""
    cut, stack, opened = [], [], {}
    for m in TAG_TOKEN_RE.finditer(text):
        name = m.group(2).lower()
        if not eligible(name):
            continue
        if not m.group(1):                      # an opening tag
            if m.group(0).endswith("/>"):
                cut.append((m.start(), m.end()))
            else:
                stack.append((name, m.start()))
                opened[name] = opened.get(name, 0) + 1
        elif opened.get(name):                  # closes the innermost open tag of that name
            while True:
                n, start = stack.pop()
                opened[n] -= 1
                if n == name:
                    cut.append((start, m.end()))
                    break
        elif strict:                            # a stray close: the message began inside a block
            cut.append((0, m.end()))
    if strict and stack:                        # an unclosed tag: its block runs to the end
        cut.append((stack[0][1], len(text)))
    if not cut:
        return text
    out, pos = [], 0
    for start, end in sorted(cut):
        if end <= pos:
            continue
        out.append(text[pos:max(pos, start)])
        out.append(sep)
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _match_view(text: str) -> str:
    """Text inside ANY tag never proves a request; a removed span leaves a separator token."""
    return _remove_tags(text, lambda n: True, True, " \x00 ")


def _strip(text: str) -> str:
    """The negation view: only balanced harness spans are removed."""
    return _remove_tags(text, lambda n: bool(_HARNESS_NAME.match(n)), False, " ")


def _ts(r: dict) -> float | None:
    """A record's UTC time; missing, unparsable or naive (no zone: would read as local time) -> None."""
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(str(r["timestamp"]).replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError):
        return None
    return None if dt.tzinfo is None else dt.timestamp()


def user_texts(transcript: Path, after: float | None = None):
    """Yield the USER's own typed text, RAW (check_quote builds its two tag-stripped views from it,
    so a removed span always leaves a separator): prompt records and mid-turn queued messages. Never assistant text, tool output, AskUserQuestion answers
    (their option labels are model-authored), or isMeta records (skill bodies)."""
    with open(transcript, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue  # a blank line is no record (QC: a trailing newline refused every grant)
            try:
                r = json.loads(line)
            except ValueError:
                yield None  # unreadable (e.g. truncated): check_quote fails closed if it follows the request
                continue
            if not isinstance(r, dict):
                continue
            if after is not None:
                ts = _ts(r)
                if ts is None:
                    if r.get("type") in ("user", "queue-operation"):
                        yield None  # undated after a revoke: cannot place it, so it fails closed after a match
                    continue
                if ts <= after:
                    continue  # typed before the last revoke: spent consent
            if r.get("type") == "queue-operation":
                # queued records also carry harness/peer text (<task-notification>,
                # <cross-session-message>, <system-reminder>): strip it like a prompt's
                if isinstance(r.get("content"), str):
                    yield r["content"]
                continue
            msg = r.get("message")
            # isCompactSummary: the harness's model-written recap of the session (it re-quotes the
            # user's old words and is full of "never"/"not") — never the user's own typing
            if r.get("type") != "user" or r.get("isMeta") or r.get("isCompactSummary") \
                    or (isinstance(msg, dict) and (msg.get("isMeta") or msg.get("isCompactSummary"))):
                continue
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, str):
                yield content
            elif isinstance(content, list):
                # ONE text per message: a negation in another block of the same message counts
                # (joined BEFORE stripping, so an injection split across blocks is still removed)
                yield ("\n".join(b["text"] for b in content
                                        if isinstance(b, dict) and b.get("type") == "text"
                                        and isinstance(b.get("text"), str)))


def check_quote(quote: str, transcript: Path, after: float | None = None) -> str | None:
    """None when the quote is proven to be the user's request for paid agents; else the refusal."""
    q = _norm(quote or "", underscore=False).rstrip(" .!")
    if _BOUNDARY.search(q):
        return "quote spans more than one sentence — pass the one sentence that asks"
    if len(q) < MIN_QUOTE:
        return f"quote too short (< {MIN_QUOTE} chars) — pass the user's exact sentence"
    if not PAID_RE.search(q):
        return "quote does not ask for paid agents (sonnet/opus/haiku/fable/paid agents)"
    if _negated(_norm(quote or "")):
        return "quote contains a negation (no/not/never/without/avoid/stop/instead/…n't) — not a request"
    # word-anchored: "sonnet agents" must not match inside "non-sonnet agents"
    q_re = re.compile(r"(?<![\w-])" + re.escape(q) + r"(?![\w-])")
    negated = found = mention = False
    for text in user_texts(transcript, after):
        if text is None:
            if found:
                return "the transcript has an unreadable line after the request — cannot rule out a revocation"
            continue
        # both views from the RAW text; a line break ends a sentence in the match view
        nt, mt = _norm(_strip(text)), _norm(_match_view(text).replace("\n", " . "), underscore=False)
        if found:
            # review 2026-12-28: a LATER message that talks about paid agents with a negation
            # ("stop, no more sonnet agents") revokes the earlier request
            if REVOKE_SUBJECT_RE.search(nt) and _negated(nt):
                return "the user later revoked it (a later message negates paid agents) — not a request"
            continue
        hits = list(q_re.finditer(mt))
        if hits:
            if not any(_asks(mt, h.start(), h.end()) for h in hits):  # QC: any occurrence may be the request
                mention = True  # a bare mention or a question asks nothing; another message may
                continue
            # a negated sentence must not donate a non-negated substring ("don't use sonnet
            # agents" must not prove "use sonnet agents") — check the containing message too,
            # but keep scanning: another typed message may state the request cleanly
            if _negated(nt):
                negated = True
                continue
            found = True
    if found:
        return None
    if negated:
        return ("the user's message containing the quote contains a negation "
                "(no/not/never/without/avoid/stop/instead/…n't) — not a request")
    if mention:
        return ("the user's sentence containing the quote does not ask for anything (no use/run/spawn/"
                "launch/try/allow/please/go ahead, or it is a question) — not a request")
    return f"quote not found in the user's own messages of {transcript.name}"


def parse_plan_row(text: str) -> dict | None:
    m = PLAN_ROW_RE.search(text or "")
    if not m:
        return None
    opts = m.group("opts")
    if not re.fullmatch(r"(?:[\s,;]*(?:model:\s*(?:sonnet|opus|haiku|fable)\b|calls:\s*[1-9]\d*\b))*[\s,;]*", opts):
        raise ValueError(f"unparsable paid-subagents options {opts.strip()!r} — use model: <sonnet|opus|haiku|fable> "
                         "and calls: <N >= 1>")  # QC 2026-12-28: an unread token silently widened to any model
    models = re.findall(r"model:\s*([a-z]+)", opts) or None
    calls = re.search(r"calls:\s*(\d+)", opts)
    return {"models": models, "calls": int(calls.group(1)) if calls else None,
            "source_session": m.group("sid"), "quote": m.group("q").strip()}


# --- CLI -----------------------------------------------------------------------------------------

import argparse  # noqa: E402

EPILOG = """\
Arm it ONLY when the user explicitly asked for paid agents, with their exact words — never paraphrase.
Chat:  fa_paid_grant.py --quote '<user's words>' [--model sonnet --calls 3]
Plan:  fa_paid_grant.py --plan <plan.md>   (row: paid-subagents: allowed [model: M] [calls: N]
       — source-session: <sid> — "<user's words>"; the quote is proven in THAT session)
Caps are optional. --calls N is an ESTIMATED MINIMUM, stored as max(2N, N+4); --calls-exact N is the
user's own exact number. Re-arming with the same verified quote is allowed (logged as rearm).

Environment:
  CLAUDE_CODE_SESSION_ID  the session the grant is for (required)
  FA_TRANSCRIPTS_DIR      transcripts root (default ~/.claude/projects); set-but-missing aborts
  FA_FALLBACK_MARK_DIR    grant/mark dir (default ~/.claude/free-agents/paid-fallback)
Exit: 0 ok · 1 refused (provenance) / no grant to show · 2 usage or environment error"""


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="fa_paid_grant.py", epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Per-session paid-agent grant: let THIS session use native paid subagents after "
                    "the user's verified request, without the global `route agent paid` switch.")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--quote", help="the user's verbatim words asking for paid agents")
    src.add_argument("--plan", help="airtight plan whose authority matrix has a paid-subagents: row")
    src.add_argument("--show", action="store_true", help="print this session's grant")
    src.add_argument("--revoke", action="store_true", help="end this session's grant")
    ap.add_argument("--model", action="append", default=[], choices=MODELS,
                    help="limit to this model (repeatable; pairs with --calls/--calls-exact in order)")
    caps = ap.add_mutually_exclusive_group()
    caps.add_argument("--calls", action="append", type=int, default=[],
                      help="ESTIMATED minimum calls per --model; stored with headroom max(2N, N+4)")
    caps.add_argument("--calls-exact", action="append", type=int, default=[],
                      help="exact cap per --model, no headroom (the user's own number)")
    ap.add_argument("--idle-hours", type=float, default=IDLE_S / 3600,
                    help="grant ends after this long with no paid call (sliding; default 4)")
    return ap


def _models(ap, names, est, exact):
    """Build the models map (None = any model, uncapped) and the estimate record."""
    counts = est or exact
    if counts and len(counts) != len(names):
        ap.error("--calls/--calls-exact needs exactly one value per --model")
    if any(n < 1 for n in counts):
        ap.error("call counts must be >= 1")
    if len(set(names)) != len(names):
        ap.error("each --model at most once")
    if not names:
        return None, None
    if not counts:
        return {m: None for m in names}, None
    if est:
        return {m: buffered_cap(n) for m, n in zip(names, est)}, dict(zip(names, est))
    return dict(zip(names, exact)), None


def _describe(g: dict) -> str:
    models = g.get("models")
    if models is None:
        what = "any model, no call cap"
    else:
        est = g.get("estimate") or {}
        what = ", ".join(
            f"{m} ({'no cap' if c is None else (f'estimate {est[m]} → cap {c}' if m in est else f'cap {c}')})"
            for m, c in models.items())
    return f"session {g['session_id']}: {what}, idle {g['idle_s'] / 3600:g}h, source {g['source']}"


def main(argv=None) -> int:
    ap = _parser()
    a = ap.parse_args(argv)
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        ap.error("CLAUDE_CODE_SESSION_ID is not set — the grant must name the session it is for")
    if a.show:
        g = read_grant(sid)
        print(f"grant: {_describe(g)}" if g else f"no live grant for session {sid}")
        return 0 if g else 1
    if a.revoke:
        print("revoked" if revoke(sid) else "no grant to revoke")
        return 0
    if not (a.quote or a.plan):
        ap.error("one of --quote, --plan, --show, --revoke is required")
    import math
    if not math.isfinite(a.idle_hours) or int(a.idle_hours * 3600) < 1:
        ap.error("--idle-hours too small (idle_s must be >= 1)")
    try:
        if a.plan:
            try:
                row = parse_plan_row(Path(a.plan).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:  # ValueError: not UTF-8, or unparsable row options
                ap.error(f"cannot read plan {a.plan}: {exc}")
            if row is None:
                ap.error(f"{a.plan} has no `paid-subagents: allowed … source-session: … \"…\"` row")
            row_names = row["models"] or []
            if row["calls"] and not row_names:
                ap.error("the plan row sets calls: without model:")
            bad = [m for m in row_names if m not in MODELS]
            if bad:
                ap.error(f"unknown model in plan row: {bad}")
            bound, row_est = _models(ap, row_names, [row["calls"]] * len(row_names) if row["calls"] else [], [])
            names = a.model or row_names
            if a.calls or a.calls_exact:
                models, estimate = _models(ap, names, a.calls, a.calls_exact)
            else:
                models, estimate = _models(ap, names, [row["calls"]] * len(names) if row["calls"] else [], [])
            if not _within(models, bound):  # second pass 2026-12-28: flags may narrow the row, never widen it
                ap.error("--model/--calls cannot widen the plan row's paid-subagents bounds")
            quote, src_sid, source = row["quote"], row["source_session"], f"plan:{a.plan}"
        else:
            quote, src_sid, source = a.quote, sid, "chat"
            models, estimate = _models(ap, a.model, a.calls, a.calls_exact)
        transcript = find_transcript(src_sid)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise
    if transcript is None:
        print(f"fa_paid_grant: refused — no transcript for session {src_sid}", file=sys.stderr)
        return 1
    marks = [w for w in (revoked_at(sid), revoked_at(src_sid)) if w is not None]  # QC: the source session's revoke counts
    why = check_quote(quote, transcript, after=max(marks) if marks else None)
    if why:
        print(f"fa_paid_grant: refused — {why}", file=sys.stderr)
        return 1
    old = read_grant(sid)
    armed = old.get("armed") if old is not None else None
    if armed is not None:
        # a re-arm may reset a SPENT cap (checkpoint, not wall) but never raise or remove the
        # bounds the first arm set — those numbers are model-passed, not user-verified
        if not _within(models, armed):
            ap.error("re-arm cannot raise or remove the armed cap — keep the same bounds or "
                     "revoke first")
    rearm = grant_path(sid).exists()
    write_grant(sid, source=source, quote=quote, models=models, estimate=estimate,
                idle_s=int(a.idle_hours * 3600), armed=armed)
    g = read_grant(sid)
    if g and rearm:
        _log(g, "-", None, time.time(), event="rearm")
    print(f"granted: {_describe(g) if g else sid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
