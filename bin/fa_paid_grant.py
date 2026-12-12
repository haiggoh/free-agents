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
