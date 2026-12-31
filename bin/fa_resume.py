#!/usr/bin/env python3
"""fa_resume.py — resolve a claude session id into what csl needs to resume it.

Turns a session id (or --continue) into a ResumeInfo: the transcript path, a
display title, the session kind (local | free_api | paid | unknown), the model
alias and effort it last ran on, the lane (local | remote), and — when the id
belongs to another folder — that folder, so csl can say "run csl from there".

Paid vs free is decided by the FREE_AGENTS_SESSION_IDENTITY marker (free
sessions write a claude-* spoof into message.model, so message.model only
names a PAID session, and only when no marker exists).

Library: resolve(), last_marker(), alias_for().
CLI: fa_resume.py --json <id> | fa_resume.py --continue --json

Environment:
  FA_RESUME_PROJECTS_ROOT   override the projects root (default ~/.claude/projects);
                            test-only convenience, documented here on purpose

Exit codes: 0 found (JSON on stdout) · 2 not found, or the id belongs to another
folder (message names that folder — run csl from there).
"""
import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from fa_transcript import MARKER_RE, load_records, message_text
from fa_capture import session_title


@dataclass
class ResumeInfo:
    session_id: str = ""
    path: Optional[Path] = None
    title: str = ""
    kind: str = "unknown"  # local | free_api | paid | unknown
    model_alias: Optional[str] = None
    display: str = ""
    effort: Optional[str] = None
    lane: Optional[str] = None  # local | remote | None
    other_cwd: Optional[str] = None


def last_marker(records) -> Optional[dict]:
    """The LAST system-record marker (a session resumed on another model gets a
    later transition marker, so the last one decides — identity_marker returns
    the first)."""
    result = None
    for _ln, rec in records:
        if rec.get("type") != "system":
            continue
        text = message_text(rec)
        if not text:
            continue
        m = MARKER_RE.search(text)
        if not m:
            continue
        try:
            raw = json.loads(m.group(2))
        except json.JSONDecodeError:
            continue
        result = raw
    return result


def _belongs_to(records, cwd: str) -> bool:
    return any(rec.get("cwd") == cwd for _ln, rec in records)


def _first_cwd(records) -> str:
    for _ln, rec in records:
        cwd = rec.get("cwd")
        if isinstance(cwd, str) and cwd:
            return cwd
    return ""


def _build(session_id: str, path: Path, records) -> ResumeInfo:
    info = ResumeInfo(session_id=session_id, path=path)
    title, _src = session_title(records, session_id)
    info.title = title or f"session {session_id[:8]}"
    marker = last_marker(records)
    if marker:
        kind = marker.get("session_kind") or "unknown"
        info.kind = {"local": "local", "free_api": "free_api"}.get(kind, kind)
        info.model_alias = marker.get("model_alias") or None
        info.effort = marker.get("effort") or None
        info.display = marker.get("actual_model_display") or marker.get("actual_model_id") or ""
        info.lane = {"local": "local", "free_api": "remote"}.get(info.kind)
    else:
        # No marker: a paid session, or a transcript that never ran through a free
        # launcher. Name it from the last assistant record's message.model.
        model = None
        for _ln, rec in records:
            if rec.get("type") == "assistant" and isinstance(rec.get("message"), dict):
                m = rec["message"].get("model")
                if isinstance(m, str) and m:
                    model = m
        if model:
            info.kind = "paid"
            info.display = model
            info.lane = "remote"
    return info


def resolve(session_id: Optional[str], cwd: str, *, continue_: bool = False,
            projects_root: Optional[Path] = None) -> ResumeInfo:
    root = Path(projects_root) if projects_root is not None else Path(
        os.environ.get("FA_RESUME_PROJECTS_ROOT") or Path.home() / ".claude" / "projects")
    if continue_:
        best = None  # (mtime, path, records)
        for p in root.glob("*/*.jsonl"):
            try:
                records, _bad = load_records(str(p))
            except OSError:
                continue
            if not _belongs_to(records, cwd):
                continue
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if best is None or mt > best[0]:
                best = (mt, p, records)
        if best is None:
            return ResumeInfo(session_id="")
        return _build(str(best[1].stem), best[1], best[2])
    if not session_id:
        return ResumeInfo(session_id="")
    hits = sorted(root.glob(f"*/{session_id}.jsonl"))
    if not hits:
        return ResumeInfo(session_id=session_id)
    path = hits[0]
    try:
        records, _bad = load_records(str(path))
    except OSError:
        records = []
    if not _belongs_to(records, cwd):
        return ResumeInfo(session_id=session_id, path=None, other_cwd=_first_cwd(records))
    return _build(session_id, path, records)


def alias_for(info: ResumeInfo, remote_rows) -> Optional[str]:
    """remote_rows: (alias, provider, model_id) tuples. The marker's model_alias
    wins; otherwise the (provider, actual_model_id) pair must match EXACTLY ONE
    row. The provider for old markers (no model_alias) is derived from the
    marker's provider_display, "Free API (NVIDIA)" -> nvidia — a display we
    cannot parse, or an ambiguous pair, preselects nothing (never guess)."""
    if info.model_alias:
        return info.model_alias
    if info.kind != "free_api" or not info.path:
        return None
    marker = None
    try:
        records, _bad = load_records(str(info.path))
    except OSError:
        return None
    marker = last_marker(records)
    if not marker:
        return None
    display = marker.get("provider_display") or ""
    if not (display.startswith("Free API (") and display.endswith(")")):
        return None
    provider = display[len("Free API ("):-1].lower()
    if provider in ("unknown provider", "unknown", ""):
        return None
    model_id = marker.get("actual_model_id") or ""
    matches = [alias for (alias, prov, mid) in remote_rows
               if prov.lower() == provider and mid == model_id]
    if len(matches) == 1:
        return matches[0]
    return None


def _main(argv):
    parser = argparse.ArgumentParser(
        prog="fa_resume.py",
        description="Resolve a claude session id for csl's resume flow.",
        epilog="Environment: FA_RESUME_PROJECTS_ROOT overrides the projects root "
               "(default ~/.claude/projects; test convenience).")
    parser.add_argument("session_id", nargs="?", help="claude session id (uuid)")
    parser.add_argument("--continue", dest="continue_", action="store_true",
                        help="resolve the newest transcript in the current folder")
    parser.add_argument("--json", action="store_true",
                        help="print the ResumeInfo as JSON (required for output)")
    args = parser.parse_args(argv)
    if not args.json:
        print("fa_resume.py: --json is required for output (see --help)", file=sys.stderr)
        return 2
    cwd = os.getcwd()
    info = resolve(args.session_id, cwd, continue_=args.continue_)
    if info.other_cwd is not None:
        print(f"session {info.session_id[:8]} belongs to {info.other_cwd} — "
              f"run csl from there", file=sys.stderr)
        return 2
    if not info.path:
        target = args.session_id or cwd
        print(f"session {str(target)[:8]} not found — resume runs from the "
              f"session's folder", file=sys.stderr)
        return 2
    print(json.dumps(info.__dict__, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
