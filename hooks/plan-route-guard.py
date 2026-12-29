#!/usr/bin/env python3
"""plan-route-guard — PreToolUse guard: a PAID session cannot write a plan file whose tasks
lack a route tag.

Plan file: a .md under any docs/superpowers/plans/ or under $HOME/.claude/plans/ (any depth)
with >= 2 headings matching ^#{2,4} (Task|Step|Phase). Tags: free:dispatch | free:session |
free:handover | cloud:<checkable reason>, optional /<role> suffix; legacy local:/remote: count
as free:. A plan with zero free: tasks needs a `Routing:` line whose text holds no invalid
reason. Invalid cloud reasons (case-insensitive substring): tool use, tool-use, tools,
too hard, too complex, local is slow, slow, not delegatable.

The guard fires only on a paid session (ANTHROPIC_BASE_URL not localhost) with plan_check ON
(bin/cloud_session_env.py, FA_PLAN_CHECK; default ON). Every internal error FAILS OPEN (one
stderr line, exit 0) — the guard never blocks on its own failure.

Hook I/O: PreToolUse JSON on stdin; deny = the reason on stderr + exit 2.
--post-bash mode (PostToolUse on Bash): re-check the plan files a shell command may have
written (top-level *.md of the plans dir, named by path in the command or mtime within the
last 120 s; _ARCHIVED/ and _PLAYBOOKS/ are never scanned) and report violations as PostToolUse
additionalContext — advisory only, exit 0. Plans dir: $FA_PLANS_DIR if set (set to a missing
dir => stderr naming the var, exit 2), else ~/.claude/plans.
"""
from __future__ import annotations   # hooks run as bare python3 (macOS stock 3.9)

PRIMER = "plan_check ON: plan files need a free:/cloud: route tag on every task; opt out: set plan_check 0."

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# The lookbehind is the left boundary — not a word char and not a hyphen — so "toll-free:"
# is NOT a tag (ledger ruling 2026-11-28).
TAG_TOKEN_RE = re.compile(
    r"(?<![\w-])(free:dispatch|free:session|free:handover|local:[A-Za-z0-9_-]+"
    r"|remote:[A-Za-z0-9_-]+|cloud:)(/[A-Za-z0-9_-]+)?")
ANY_HEADING_RE = re.compile(r"^(#{1,6}) ")
TASK_HEADING_RE = re.compile(r"^#{2,4} (?:Task|Step|Phase)\b")
ROUTING_RE = re.compile(r"^Routing:\s*(.*)$")
INVALID_CLOUD = ("tool use", "tool-use", "tools", "too hard", "too complex",
                 "local is slow", "slow", "not delegatable")


@dataclass
class PlanReport:
    tasks: list                 # list[(heading, tag|None)]
    free_count: int
    routing_line: Optional[str]


def _tag_in_line(line: str) -> Optional[str]:
    m = TAG_TOKEN_RE.search(line)
    if not m:
        return None
    tag = m.group(0)
    if tag.startswith("cloud:"):
        rest = line[m.end():]
        nxt = TAG_TOKEN_RE.search(rest)
        # a cloud reason runs to the next route tag on the same line or to EOL (ledger ruling);
        # an empty reason stays "cloud:" and is invalid in _tag_kind
        reason = (rest[:nxt.start()] if nxt else rest).strip().rstrip(".,;:)]`'\"")
        tag = "cloud:" + reason.strip()
    return tag


def _tag_kind(tag: Optional[str]) -> str:
    if tag is None:
        return "none"
    if tag.startswith(("free:", "local:", "remote:")):
        return "free"
    reason = tag[len("cloud:"):].lower()
    if not reason.strip():
        return "invalid"
    for bad in INVALID_CLOUD:
        if bad in reason:
            return "invalid"
    return "cloud"


def parse_plan(text: str) -> Optional[PlanReport]:
    """Tasks = ^#{2,4} (Task|Step|Phase) headings. A task's tag is found on the heading line or
    in the section's first 3 non-empty lines; a nested Step/Phase without its own tag INHERITS
    the nearest enclosing tagged heading (ledger ruling: never block legitimate plans)."""
    lines = text.splitlines()
    tasks = []
    routing_line = None
    stack = []                       # (level, tag) of enclosing task headings
    # obs 0199: when the plan has ### Task headings, ## group headings (Phase/…) are
    # containers, not tasks — counting them forced tags onto plan-airtight's Phase 0,
    # and an untagged ### Task must not inherit a tag through such a container.
    min_level = 3 if any(re.match(r"^### Task\b", ln) for ln in lines) else 2
    for idx, line in enumerate(lines):
        hm = ANY_HEADING_RE.match(line)
        if hm:
            level = len(hm.group(1))
            if level == 1:
                stack = []
            else:
                while stack and stack[-1][0] >= level:
                    stack.pop()
            if level >= min_level and TASK_HEADING_RE.match(line):
                block = [line]
                nonempty = 0
                j = idx + 1
                while j < len(lines) and nonempty < 3 and lines[j].strip():
                    block.append(lines[j])
                    nonempty += 1
                    j += 1
                tag = None
                for bl in block:
                    tag = _tag_in_line(bl)
                    if tag:
                        break
                if tag is None:      # inherit the nearest enclosing tagged heading
                    for _lv, t in reversed(stack):
                        if t is not None:
                            tag = t
                            break
                tasks.append((line.strip(), tag))
                stack.append((level, tag))
            continue
        if routing_line is None:
            rm = ROUTING_RE.match(line)
            if rm:
                routing_line = rm.group(1).strip()
    if len(tasks) < 2:
        return None
    return PlanReport(tasks=tasks,
                      free_count=sum(1 for _h, t in tasks if _tag_kind(t) == "free"),
                      routing_line=routing_line)


PLANS_DIR_ENV = "FA_PLANS_DIR"


def plans_dir(env) -> str:
    """The plans dir: $FA_PLANS_DIR when set (tests, --post-bash), else ~/.claude/plans."""
    override = env.get(PLANS_DIR_ENV)
    if override:
        return override
    home = os.path.realpath(os.path.expanduser(str(env.get("HOME") or "~")))
    return os.path.join(home, ".claude", "plans")


def is_plan_path(path: str, home: str, plans: Optional[str] = None) -> bool:
    if not path or not path.endswith(".md"):
        return False
    p = os.path.realpath(os.path.abspath(path)) + os.sep
    if plans is None:
        plans = os.path.join(home, ".claude", "plans")
    if p.startswith(os.path.realpath(plans) + os.sep):
        return True
    return ("docs" + os.sep + "superpowers" + os.sep + "plans" + os.sep) in p


def _behind_paid_proxy(base_url, env=None) -> bool:
    """0.105.36: a loopback URL served by a LIVE local proxy to a paid gateway (the broker's
    llm-proxies/<port>.json) is not free. Fail-open: no reader beside us = the old loopback rule."""
    try:
        bin_dir = str(Path(__file__).resolve().parent.parent / "bin")
        if bin_dir not in sys.path:
            sys.path.insert(0, bin_dir)
        import fa_local_proxy
        return fa_local_proxy.paid_proxy(base_url, env) is not None
    except Exception:
        return False


def _is_free(base_url, env=None) -> bool:
    """Same rule as hooks/cloud-agent-intercept.py:is_free_session (the parity test pins both;
    hook files have dashes, so they are loaded by path, not imported)."""
    if not base_url:
        return False
    try:
        from urllib.parse import urlparse
        host = urlparse(str(base_url)).hostname or ""
        loopback = host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
    except Exception:
        return False
    return loopback and not _behind_paid_proxy(base_url, env)


def _plugin_root(env) -> str:
    return env.get("CLAUDE_PLUGIN_ROOT") or str(Path(__file__).resolve().parent.parent)


def _plan_check_on(env) -> bool:
    """ON by default; FA_PLAN_CHECK=0 turns it off. A missing cloud_session_env module means ON;
    a corrupt settings file FAILS OPEN (one stderr line, treated as off — never block)."""
    try:
        bin_dir = os.path.join(_plugin_root(env), "bin")
        if bin_dir not in sys.path:
            sys.path.insert(0, bin_dir)
        import cloud_session_env as cse
    except Exception:
        return True
    try:
        cse._read_strict()
    except Exception as exc:
        print(f"plan-route-guard: settings unreadable ({exc.__class__.__name__}); failing open",
              file=sys.stderr)
        return False
    try:
        return bool(cse.plan_check(env))
    except Exception as exc:
        print(f"plan-route-guard: plan_check failed ({exc.__class__.__name__}); failing open",
              file=sys.stderr)
        return False


def _deny(variant: str, offending: list, env) -> str:
    lines = [f"🧭 free-agents plan_check: {variant}"]
    for h in offending:
        lines.append(f"  - {h}")
    lines.append("Tag each task: free:dispatch | free:session | free:handover "
                 "| cloud:<checkable reason>")
    lines.append(f"Opt out: python3 {_plugin_root(env)}/bin/cloud_session_env.py set plan_check 0")
    return "\n".join(lines)


def decide(path: str, text: str, env) -> Optional[str]:
    """The deny reason for writing `text` to `path` in this session, or None to allow."""
    if _is_free(env.get("ANTHROPIC_BASE_URL"), env):
        return None
    if not _plan_check_on(env):
        return None
    home = os.path.realpath(os.path.expanduser(str(env.get("HOME") or "~")))
    if not is_plan_path(path, home, plans_dir(env)):
        return None
    report = parse_plan(text)
    if report is None:
        return None
    offending = []
    saw_invalid = False
    for heading, tag in report.tasks:
        kind = _tag_kind(tag)
        if kind == "invalid":
            saw_invalid = True
            offending.append(heading)
        elif kind == "none":
            offending.append(heading)
    if offending:
        variant = ("this plan uses an invalid cloud reason" if saw_invalid
                   else "this plan has tasks without a route tag")
        return _deny(variant, offending, env)
    if report.free_count == 0:
        rl = (report.routing_line or "").lower()
        if report.routing_line is None or any(bad in rl for bad in INVALID_CLOUD):
            return _deny("this plan has no free: task and no valid Routing: line",
                         [h for h, _t in report.tasks], env)
    return None


def _apply_edits(file_path, edits) -> Optional[str]:
    try:
        text = Path(file_path).read_text(encoding="utf-8")
    except Exception:
        return None
    for e in edits:
        old, new = e.get("old_string"), e.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str):
            return None
        if e.get("replace_all"):
            text = text.replace(old, new)
        else:
            if old not in text:
                return None
            text = text.replace(old, new, 1)
    return text


def resulting_text(tool_name: str, tool_input: dict) -> Optional[str]:
    """The file content AFTER the call: Write -> content; Edit/MultiEdit -> current file with
    the edits applied (replace_all honoured). Unreadable or irrelevant -> None (allow)."""
    if tool_name == "Write":
        c = tool_input.get("content")
        return c if isinstance(c, str) else None
    if tool_name == "Edit":
        return _apply_edits(tool_input.get("file_path"), [tool_input])
    if tool_name == "MultiEdit":
        edits = tool_input.get("edits")
        if not isinstance(edits, list):
            return None
        return _apply_edits(tool_input.get("file_path"), edits)
    return None


def _named_in_command(path: Path, command: str, env) -> bool:
    """The command text names this plan file by path (absolute, home-relative, ~/…, or bare)."""
    s = str(path)
    if s in command:
        return True
    home = os.path.expanduser(str(env.get("HOME") or "~"))
    try:
        rel = os.path.relpath(s, home)
    except ValueError:            # different drive/root — no relative form
        rel = None
    if rel is not None and (rel in command or ("~/" + rel) in command):
        return True
    return path.name in command


def _post_bash(env) -> int:
    """PostToolUse on Bash: advise on plan files the command may have written. Advisory only
    (PostToolUse cannot block): violations go out as additionalContext JSON, exit 0."""
    override = env.get(PLANS_DIR_ENV)
    if override is not None and not os.path.isdir(override):
        print(f"plan-route-guard: {PLANS_DIR_ENV} is set but is not a directory: {override}",
              file=sys.stderr)
        return 2
    if not _plan_check_on(env):   # check off (or a free session): never scan the plans dir
        return 0
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
            return 0
        inp = payload.get("tool_input") or {}
        if not isinstance(inp, dict):
            return 0
        command = inp.get("command")
        if not isinstance(command, str) or not command.strip():
            return 0
        now = time.time()
        reasons = []
        # top-level *.md only — _ARCHIVED/ and _PLAYBOOKS/ live in subdirs and are never scanned
        for p in sorted(Path(plans_dir(env)).glob("*.md")):
            if not p.is_file():
                continue
            try:
                recent = 0 <= (now - p.stat().st_mtime) <= 120   # a future mtime is not "recent"
            except OSError:
                recent = False
            if not (recent or _named_in_command(p, command, env)):
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except Exception:
                continue
            reason = decide(str(p), text, env)   # the same check the Write/Edit route runs
            if reason:
                reasons.append(reason)
        if reasons:
            sys.stdout.write(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": "\n\n---\n\n".join(reasons)}}) + "\n")
            sys.stdout.flush()
        return 0
    except Exception as exc:
        print(f"plan-route-guard: internal error ({exc.__class__.__name__}); failing open",
              file=sys.stderr)
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="plan-route-guard.py",
        description="PreToolUse guard: a paid session cannot write a plan file whose tasks "
                    "lack a free:/cloud: route tag (plan_check setting, default ON). Fails "
                    "open on any internal error; deny = reason on stderr + exit 2. "
                    "--post-bash: PostToolUse mode for Bash commands — re-check plan files "
                    "the command may have written (top-level *.md of the plans dir, named by "
                    "path or mtime within 120 s) and report violations as PostToolUse "
                    "additionalContext (advisory, exit 0; exit 2 only when "
                    f"{PLANS_DIR_ENV} is set to a missing directory).")
    ap.add_argument("--post-bash", action="store_true",
                    help="PostToolUse mode: read a Bash payload on stdin and advise on plan "
                         "files the command may have written (plans dir: $" + PLANS_DIR_ENV +
                         " if set, else ~/.claude/plans)")
    args = ap.parse_args()
    if args.post_bash:
        return _post_bash(dict(os.environ))
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return 0
        inp = payload.get("tool_input") or {}
        if not isinstance(inp, dict):
            return 0
        text = resulting_text(str(payload.get("tool_name") or ""), inp)
        if text is None:
            return 0
        reason = decide(str(inp.get("file_path") or ""), text, dict(os.environ))
        if reason:
            print(reason, file=sys.stderr)
            return 2
        return 0
    except Exception as exc:
        print(f"plan-route-guard: internal error ({exc.__class__.__name__}); failing open",
              file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
