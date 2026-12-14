#!/usr/bin/env python3
"""PreToolUse guard: refuse hand-edits to Claude Code's tool-owned plugin state.

WHY THIS EXISTS (measured incident, 2026-09-25)
-----------------------------------------------
A remote free-API session pushed a plugin change without a version bump. Because
the install path is keyed on the version (~/.claude/plugins/cache/<owner>/<name>/<version>/),
`claude plugin update` had nowhere new to land and left the old copy in place. The
session misread that as "the sandbox blocks the plugin cache". It then rewrote
~/.claude/plugins/installed_plugins.json with the Write tool, using a file rebuilt from
partial `grep -A 10` views. Everything it had not seen was dropped (86 -> 30 entries). Its
"restore" was a second Write of the same reconstruction. The CLI later re-filled the file
from disk, so it LOOKED healthy (valid JSON, plausible count) while recording stale
versions, resurrected uninstalled plugins and lost install history.

The right move was never an edit: bump the version in the source repo, ship it, then
`claude plugin update` / `get-haiggoh apply`. Prose rules said as much and were not
followed; a PreToolUse deny is the mechanical half.

WHAT IT DOES
------------
Protected (under $CLAUDE_CONFIG_DIR or ~/.claude):
  plugins/installed_plugins.json, plugins/known_marketplaces.json,
  plugins/cache/**, plugins/marketplaces/**

  * Write / Edit / MultiEdit / NotebookEdit whose target resolves into a protected path -> deny.
  * Bash: the command is split into simple commands (quote-aware), and each is judged by its
    WRITE TARGET - a redirect target, the destination of cp/install/rsync/ln, every path of
    rm/mv/tee/chmod/..., the files of sed -i, git checkout/restore/reset in a protected repo, or an
    inline `python -c` that both names and opens protected state for writing. Relative paths are
    resolved against any `cd` earlier in the same command. Merely NAMING the cache - running a
    cached script, reading or copying out of it - is allowed (0.19.7; 0.19.5-0.19.6 denied any
    command containing a protected path and a write verb anywhere, which blocked harmless work).
  * Inline code (python -c, heredoc bodies) is denied only when a write call's OWN argument names
    protected state; `bash -c`/`eval`/shell-fed heredocs are parsed as shell. Code that mentions the
    registry beside a write it cannot be tied to (`p = '<registry>'; open(p, 'w')`) is ALLOWED WITH A
    NUDGE (additionalContext) - a documented trade-off of static analysis, not a hole to rely on.
  * Reads stay allowed (cat, grep, ls, json.load). A command that is ENTIRELY
    `claude plugin ...` or a get-haiggoh invocation is allowed - those are the owners.

Exit codes follow the PreToolUse contract: a JSON decision on stdout, exit 0. On any
internal error it fails OPEN (allows) - a guard that wedges every tool call when it
breaks is worse than the bug it prevents.

Environment:
  CLAUDE_CONFIG_DIR           config root to protect (default ~/.claude)
  LA_STATE_GUARD_DISABLE=1    turn the guard off (a deliberate, human-driven repair)
  LA_STATE_GUARD_OWNED_MARKETPLACES / LA_STATE_GUARD_SOURCE_ROOTS   who counts as OWNER (0.83.2, below)

OWNERSHIP SPLIT (0.83.2, user decision 2026-12-14)
--------------------------------------------------
Inside plugins/cache/<marketplace>/<plugin>/<version>/, a content write is denied only for a plugin
the user OWNS: its marketplace is in LA_STATE_GUARD_OWNED_MARKETPLACES (default haiggoh) OR a source
checkout <root>/<plugin>/.claude-plugin/plugin.json exists under LA_STATE_GUARD_SOURCE_ROOTS (default
~/ClaudeWorkspace). Either is enough, so the list still covers every owned plugin once a local clone
is gone. Always denied, whoever owns them: installed_plugins.json, known_marketplaces.json,
plugins/marketplaces/**, and rm/mv of a whole version dir (or the plugin/marketplace/cache dir).
Only nudged (allowed + additionalContext): edits to third-party cached plugins and housekeeping
(rm __pycache__/*.pyc/.DS_Store, chmod). The deny names the source checkout when one is found.
"""

# SessionStart primer (injected by hooks/offload-nudge.py's guards_section): one line, <= 140 chars.
PRIMER = "Cached plugin files: read/run freely; only edits to plugins you OWN are blocked. Blocked on a read? Report it, never split the path."

import json
import os
import re
import shlex
import sys


def lane_mark() -> str:
    """🦾 local / 📡 remote lane mark for the credit-moment prefix (fail-safe)."""
    try:
        bin_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")
        if bin_dir not in sys.path:
            sys.path.insert(0, bin_dir)
        from emoji_constants import lane_mark as _lm
        return _lm(os.environ)
    except Exception:
        return "📡"

USAGE = """guard-tool-owned-state.py - PreToolUse guard against hand-editing plugin state

Reads a PreToolUse hook payload as JSON on stdin and denies Write/Edit/Bash calls that
would modify installed_plugins.json, known_marketplaces.json, plugins/cache or
plugins/marketplaces. Those are owned by `claude plugin` (and get-haiggoh).

Usage:
  guard-tool-owned-state.py              read a hook payload on stdin (normal use)
  guard-tool-owned-state.py --help       show this help
  guard-tool-owned-state.py --self-test  run built-in cases, print PASS/FAIL, exit 1 on failure

Environment:
  CLAUDE_CONFIG_DIR           config root to protect (default ~/.claude)
  LA_STATE_GUARD_DISABLE=1    turn the guard off
  LA_STATE_GUARD_OWNED_MARKETPLACES   comma list of marketplaces whose cached plugins are YOURS
                              (default haiggoh); set-but-invalid aborts (exit 2) naming it
  LA_STATE_GUARD_SOURCE_ROOTS colon list of dirs searched for <root>/<plugin>/.claude-plugin/plugin.json;
                              a plugin with a source checkout is owned too (default ~/ClaudeWorkspace)

A plugin cache write is DENIED for an owned plugin's files, any whole version dir (or above), and the
registry/marketplaces; it is only NUDGED (allowed with a note) for third-party plugins and housekeeping
(rm __pycache__/*.pyc, chmod).
"""

FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}

# Matched against the raw command text, so ~, $HOME and absolute spellings all hit.
PROTECTED_IN_CMD = re.compile(
    r"plugins/(installed_plugins\.json|known_marketplaces\.json|cache(/|\b)|marketplaces(/|\b))"
)
WRITE_SHAPED = re.compile(
    r"(>|\btee\b|\bcp\b|\bmv\b|\brm\b|\brsync\b|\bln\b|\bsed\s+(-\w*\s+)*-i|\bperl\s+-\w*i"
    r"|\btruncate\b|\bchmod\b|\bchown\b|\binstall\b|\bgit\s+(checkout|restore|reset|clean)\b"
    r"|open\([^)]*['\"][wax+]|\.write_text\(|\.write\(|json\.dump\(|shutil\.|os\.(remove|unlink|rename|replace))"
)
# The owners. Only allowed when they are the WHOLE command, so `claude plugin list; cp x ...` fails.
SANCTIONED = re.compile(
    r"^\s*(claude\s+plugin\b|\S*get-haiggoh(\.py)?\s|\S*python3?\s+\S*get-haiggoh\.py\b)"
)
CHAINING = re.compile(r"[;&|`\n]|\$\(")
# Redirects that write nowhere protected: fd dups (2>&1) and /dev/null. Stripped before the
# write check so `cat installed_plugins.json 2>/dev/null` stays a read.
HARMLESS_REDIRECT = re.compile(r"\d*>>?\s*(&\d+|/dev/null)")
# Any redirect with its target (`> t`, `>> t`, `2> t`, `&> t`) — used to strip the ones whose
# target is NOT protected state before judging a heredoc body.
REDIRECT_TOKEN = re.compile(r"&?\d*>>?\s*([^\s;&|]+)")

REASON = (
    "{mark} free-agents: BLOCKED — {what}{detail} is Claude Code's tool-owned plugin "
    "state and is written only by `claude plugin ...` (or get-haiggoh). Never hand-edit it: a "
    "rewrite from a partial view silently drops entries (incident 2026-09-25). If an update did "
    "not land, the usual cause is a MISSING VERSION BUMP - bump it in the source repo, commit, "
    "push/merge/tag, then run `get-haiggoh apply` or `claude plugin update <name>` and confirm "
    "the recorded version moved. A sandbox refusal here is a sign the approach is wrong, not an "
    "obstacle to route around. If the registry is genuinely corrupt, stop and ask the user. "
    "Only WRITES are blocked: reading, listing or running a cached script is fine. If you were "
    "only reading, this is a false positive - report it to the user and do NOT disguise the path "
    "(never split or concatenate it to get past the guard).{src}"
)
NUDGE_SOFT = (
    "{mark} free-agents NOTE: this writes into a cached plugin copy that is housekeeping or a plugin "
    "you do not own, so it was ALLOWED. A cached copy is overwritten by the next `claude plugin "
    "update`: a change you want to keep belongs in the plugin's SOURCE repo (bump its version, ship, "
    "update).{src} Writes to installed_plugins.json / marketplaces, and removing a whole version "
    "dir, stay blocked."
)
NUDGE = (
    "{mark} free-agents NOTE: this command mentions plugin-cache/registry state alongside a "
    "write-shaped token, but no write TARGET could be shown to be protected state, so it was "
    "ALLOWED. Do not write into plugins/cache or installed_plugins.json (edit the source repo, "
    "bump its version, `claude plugin update`). If a later call is blocked while you are only "
    "reading, that is a false positive: report it, never split or hide the path."
)


def config_root():
    return os.path.realpath(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"))


def protected_file(path):
    """True if an absolute/~ file path falls inside protected plugin state."""
    if not path:
        return False
    p = os.path.realpath(os.path.expanduser(path))
    plugins = os.path.join(config_root(), "plugins")
    if p in (os.path.join(plugins, "installed_plugins.json"),
             os.path.join(plugins, "known_marketplaces.json")):
        return True
    for sub in ("cache", "marketplaces"):
        d = os.path.join(plugins, sub)
        if p == d or p.startswith(d + os.sep):
            return True
    return False


# Verbs whose DESTINATION is the last non-option argument (or `-t DIR`).
DEST_VERBS = {"cp", "install", "rsync", "ln", "ditto"}
# Verbs that modify EVERY path argument they are given. `mv` is here, not above: moving a file
# OUT of the cache removes it from the cache, so its sources count too.
MODIFY_VERBS = {"rm", "rmdir", "unlink", "mv", "truncate", "chmod", "chown", "touch", "mkdir", "tee"}
INPLACE_VERBS = {"sed", "perl", "ruby"}          # only with -i
INLINE_INTERPRETERS = {"python", "python3", "perl", "ruby", "node", "sh", "bash", "zsh"}
PREFIX_WORDS = {"!", "sudo", "command", "builtin", "exec", "nohup", "time", "env"}
OPERATORS = {";", "&&", "||", "|", "&", "\n", "(", ")", "|&"}
SHELLS = {"sh", "bash", "zsh"}
# A call that WRITES is judged by its OWN arguments naming protected state, not by co-occurrence.
CALL_OPEN = re.compile(r"\bopen\(")
CALL_PATH_WRITE = re.compile(r"\.(write_text|write_bytes|unlink|rmdir|touch|mkdir|rename|replace|symlink_to|hardlink_to)\(")
DEST_IN_ARGS = {"rename", "replace", "symlink_to", "hardlink_to"}   # the ARGUMENT is the destination
CALL_MODIFY = re.compile(r"\b(os\.(remove|unlink|rename|replace|rmdir|removedirs|truncate|chmod|mkdir|makedirs)"
                         r"|shutil\.(rmtree|move|copyfile|copy2|copy|copytree))\(")
WRITE_MODE = re.compile(r"""['"]([wax][b+t]*|r[bt]?\+[bt]*)['"]|mode\s*=\s*['"]([wax]|r[bt]?\+)""")
INLINE_WRITE = re.compile(
    r"open\([^)]*['\"][wax+]|\.write_text\(|\.write\(|json\.dump\(|shutil\.|os\.(remove|unlink|rename|replace)"
    r"|>|\bcp\b|\bmv\b|\brm\b|\btee\b|-i\b"
)


OWNER_ENV = "LA_STATE_GUARD_OWNED_MARKETPLACES"
ROOTS_ENV = "LA_STATE_GUARD_SOURCE_ROOTS"
NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
TAIL = re.compile(r"plugins/(installed_plugins\.json|known_marketplaces\.json"
                  r"|marketplaces(?:/[^\s'\"`;&|]*)?|cache(?:/[^\s'\"`;&|)]*)?)")
LEVELS = {None: 0, "soft": 1, "deny": 2}


class ConfigError(Exception):
    """A guard setting that is SET but invalid: the guard aborts loudly instead of guessing."""


def _max(a, b):
    return a if LEVELS[a] >= LEVELS[b] else b


def owned_marketplaces():
    raw = os.environ.get(OWNER_ENV)
    if raw is None:
        return {"haiggoh"}
    names = [n.strip() for n in raw.split(",") if n.strip()]
    if not names or any(not NAME_OK.fullmatch(n) for n in names):
        raise ConfigError(f"{OWNER_ENV}={raw!r} is not a comma list of marketplace names")
    return set(names)


def source_roots():
    raw = os.environ.get(ROOTS_ENV)
    if raw is None:
        return [os.path.expanduser("~/ClaudeWorkspace")]
    roots = [os.path.expanduser(r) for r in raw.split(":") if r.strip()]
    if not roots or any(not os.path.isdir(r) for r in roots):
        raise ConfigError(f"{ROOTS_ENV}={raw!r} must be a colon list of existing directories")
    return roots


def source_checkout(plugin):
    """Path of the user's source checkout of a plugin, or ''."""
    if not NAME_OK.fullmatch(plugin or ""):
        return ""
    for root in source_roots():
        cand = os.path.join(root, plugin)
        if os.path.isfile(os.path.join(cand, ".claude-plugin", "plugin.json")):
            return cand
    return ""


def _tail_level(tail, whole, house):
    """Severity of one write whose target is plugins/<tail>: "deny", "soft" or None."""
    if not tail.startswith("cache"):
        return "deny"                                  # registry files and plugins/marketplaces/**
    parts = [x for x in tail.split("/")[1:] if x]      # after "cache": marketplace, plugin, version, ...
    if ".." in parts or len(parts) <= 1 or (whole and len(parts) <= 3):
        return "deny"                                  # the cache dir, a marketplace dir, a whole version dir
    mkt, plugin = parts[0], parts[1]
    if re.search(r"[*?\[${]", mkt + plugin):            # a glob/variable may stand for an owned plugin
        return "deny"
    owned = mkt in owned_marketplaces() or bool(source_checkout(plugin))
    return "soft" if (house or not owned) else "deny"


def _collapse(c):
    """Resolve '/x/..' and '/./' textually, so cache/../registry cannot launder a target."""
    prev = None
    while prev != c:
        prev = c
        c = re.sub(r"/(?!\.\.(?:/|$))[^/]+/\.\.(?=/|$)", "", c, count=1).replace("/./", "/")
    return c


def _is_housekeeping(arg):
    """The argument itself is a __pycache__/.pyc/.DS_Store path (never a brace or '..' trick)."""
    n = _collapse(arg).strip(" '\"")
    base = n.rstrip("/").rsplit("/", 1)[-1]
    return base in ("__pycache__", ".DS_Store") or base.endswith(".pyc")


def _judge(text, cwd="", whole=False, house=False):
    """Worst severity among the protected-state paths named in text. whole=True: the write removes or
    moves the path itself (rm/mv), so a whole version dir counts; house=True: housekeeping on it."""
    cands = [text]
    if cwd and text and not text.startswith(("/", "~", "$")):
        cands.append(cwd.rstrip("/") + "/" + text)
    cands += [_collapse(c) for c in cands if ".." in c or "/./" in c]
    worst = None
    for c in cands:
        for m in TAIL.finditer(c):
            worst = _max(worst, _tail_level(m.group(1), whole, house))
    return worst


def _protected(tok, cwd=""):
    """A token names protected state: directly, or as a relative path resolved against a cd'd dir."""
    if PROTECTED_IN_CMD.search(tok):
        return True
    if cwd and tok and not tok.startswith(("/", "~", "$")):
        return bool(PROTECTED_IN_CMD.search(cwd.rstrip("/") + "/" + tok))
    return False


def _call_args(code, start):
    """Text of a call's argument list: from just after its '(' (at start) to the matching ')'."""
    depth, quote = 1, ""
    for i in range(start, len(code)):
        c = code[i]
        if quote:
            if c == quote and code[i - 1] != "\\":
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return code[start:i]
    return code[start:]


def _top_args(args):
    """Split an argument list on its top-level commas (quotes and nesting respected)."""
    parts, depth, quote, cur = [], 0, "", ""
    for c in args:
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += c
    return parts + [cur]


def _inline_writes_protected(code):
    """Severity ("deny"/"soft"/None) of inline (non-shell) code whose write call's OWN argument names
    protected state. Mentioning the registry next to an unrelated write (print('->'), json.dump to
    /tmp) is a read."""
    worst = None
    for m in CALL_OPEN.finditer(code):
        args = _call_args(code, m.end())
        if WRITE_MODE.search(args):
            worst = _max(worst, _judge(args))
            if code[max(0, m.start() - 1):m.start()] == ".":      # Path('x').open('w'): receiver is before
                worst = _max(worst, _judge(code[max(0, m.start() - 300):m.start()].rsplit("\n", 1)[-1]))
    for m in CALL_MODIFY.finditer(code):
        args = _call_args(code, m.end())
        if m.group(0).startswith("shutil.copy"):      # copying FROM the cache is a read: only the
            tops = _top_args(args)                                                    # destination counts
            kw = [a.split("=", 1)[1] for a in tops if re.match(r"\s*dst\s*=", a)]
            pos = [a for a in tops if not re.match(r"\s*\w+\s*=[^=]", a)]
            for d in (kw or pos[-1:]):
                worst = _max(worst, _judge(d))
        else:
            house = m.group(0).startswith("os.chmod") or ("," not in args and _is_housekeeping(args))
            worst = _max(worst, _judge(args, whole=True, house=house))
    for m in CALL_PATH_WRITE.finditer(code):          # Path('x').write_text(...): receiver is before
        line = code[max(0, m.start() - 300):m.start()].rsplit("\n", 1)[-1]
        worst = _max(worst, _judge(line))
        if m.group(1) in DEST_IN_ARGS:
            worst = _max(worst, _judge(_call_args(code, m.end())))
    return worst


def _segments(cmd):
    """Split into simple commands, quote-aware. Returns None when the text cannot be tokenised."""
    try:
        lex = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        return None
    segs, cur = [], []
    for t in toks:
        if t in OPERATORS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _segment_writes(seg, cwd):
    """Severity ("deny"/"soft"/None) of this one simple command's writes to protected state.
    Also returns the new cwd."""
    # Redirect targets: `> file`, `>> file`, `2> file` (shlex splits the operator off).
    worst = None
    words = []
    i = 0
    while i < len(seg):
        t = seg[i]
        if t in (">", ">>", ">|") or re.fullmatch(r"\d*>>?", t):
            target = seg[i + 1] if i + 1 < len(seg) else ""
            if target.startswith("&") or target == "/dev/null":
                i += 2
                continue
            worst = _max(worst, _judge(target, cwd))
            i += 2
            continue
        if t in ("<", "<<", "<<<"):
            i += 2
            continue
        words.append(t)
        i += 1
    # Strip prefixes and VAR=value assignments to find the real verb.
    while words and (words[0] in PREFIX_WORDS or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0])):
        words = words[1:]
    if not words:
        return worst, cwd
    verb, args = os.path.basename(words[0]), words[1:]
    line = " ".join(words)
    if SANCTIONED.match(line):
        return worst, cwd
    if verb == "cd":
        # Track the directory as text; only the "plugins/..." suffix matters for the check.
        tgt = args[0] if args else ""
        if not tgt or tgt.startswith(("/", "~", "$")):
            return worst, tgt
        return worst, (cwd.rstrip("/") + "/" + tgt) if cwd else tgt
    paths = [a for a in args if not a.startswith("-")]

    def hits(cands, whole=False):
        lv = worst
        for a in cands:
            house = verb == "chmod" or (verb in ("rm", "rmdir", "unlink") and _is_housekeeping(a))
            lv = _max(lv, _judge(a, cwd, whole=whole, house=house))
        return lv

    if verb in DEST_VERBS:
        glued = [a.split("=", 1)[1] if a.startswith("--target-directory=") else a[2:]
                 for a in args if a.startswith("--target-directory=") or re.match(r"-t.", a)]
        if glued:
            return hits(glued), cwd
        if "-t" in args and args.index("-t") + 1 < len(args):
            return hits([args[args.index("-t") + 1]]), cwd
        return (hits(paths[-1:]) if len(paths) >= 2 else worst), cwd
    if verb in MODIFY_VERBS:
        return hits(paths, whole=verb in ("rm", "rmdir", "unlink", "mv")), cwd
    if verb in INPLACE_VERBS and any(re.fullmatch(r"-\w*i\w*", a) or a.startswith(("-i", "--in-place"))
                                     for a in args):
        return hits(paths), cwd
    if verb == "patch":
        return hits(paths), cwd
    if verb == "dd":
        return hits([a[3:] for a in args if a.startswith("of=")]), cwd
    if verb == "find" and "-delete" in args:
        return hits(paths, whole=True), cwd
    if verb in ("tar", "unzip"):                      # only EXTRACTING writes: its destination dir
        extract = verb == "unzip" or any(re.fullmatch(r"-\w*x\w*", a) or a == "--extract" for a in args) \
            or bool(args and re.fullmatch(r"[xX]\w*", args[0]))
        if extract:
            dests = []
            for i, a in enumerate(args):
                if a in ("-C", "-d", "--directory") and i + 1 < len(args):
                    dests.append(args[i + 1])
                elif a.startswith("--directory="):
                    dests.append(a.split("=", 1)[1])
                elif re.fullmatch(r"-[Cd].+", a):
                    dests.append(a[2:])
            return hits(dests or ([cwd + "/x"] if cwd else [])), cwd
    if verb == "git" and any(a in ("checkout", "restore", "reset", "clean", "rm", "mv") for a in args):
        return hits(args, whole=True), cwd
    if verb == "eval":                                # eval's words ARE a shell script
        return _max(worst, _from_verdict(bash_verdict(" ".join(args)))), cwd
    if verb in INLINE_INTERPRETERS:
        flag = [i for i, a in enumerate(args)
                if re.fullmatch(r"-\w*c" if verb in SHELLS else r"-\w*[ce]", a)]
        if flag:
            code = " ".join(args[flag[0] + 1:])
            if verb in SHELLS:                        # a -c script IS shell: judge its write targets
                return _max(worst, _from_verdict(bash_verdict(code))), cwd
            return _max(worst, _inline_writes_protected(code)), cwd
    return worst, cwd


def _from_verdict(verdict):
    """A nested bash_verdict() as a severity: only a SOFT nudge keeps its meaning; an ambiguous one
    inside a -c script is not a write target."""
    level, kind = verdict
    return "deny" if level == "deny" else ("soft" if level == "nudge" and kind == "soft" else None)


# Cheap pre-filter: a command can only touch plugin state if it names it, or names a directory
# ABOVE it that a later relative path could reach (`cd ~/.claude/plugins && rm -rf cache/x`).
MENTIONS_STATE = re.compile(r"\.claude\b|plugins\b|installed_plugins|known_marketplaces|CLAUDE_CONFIG_DIR")


HEREDOC_START = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _split_heredocs(cmd):
    """Return (shell_text, [heredoc bodies]) with each body cut out of the shell text.

    WHY. A heredoc body is DATA to the shell, not shell syntax, so its quotes must not reach the
    tokeniser. Prose inside one routinely has an odd number of apostrophes ("LiteLLM's", "it's"),
    which made shlex raise, which sent EVERY such command to the whole-text fallback -- and that
    fallback denied a sed on a SOURCE repo's .claude-plugin/plugin.json (false positive,
    2026-09-26). Bodies are still checked, as inline code, by the caller.
    """
    lines = cmd.split("\n")
    shell, bodies, i = [], [], 0
    while i < len(lines):
        line = lines[i]
        shell.append(line)
        tags = [m.group(2) for m in HEREDOC_START.finditer(line)]
        i += 1
        for tag in tags:
            body = []
            while i < len(lines) and lines[i].strip() != tag:
                body.append(lines[i])
                i += 1
            i += 1                                     # skip the terminator line
            bodies.append(("\n".join(body), line))
    return "\n".join(shell), bodies


def _strip_unprotected_redirects(text):
    """Remove `> t` / `>> t` / `2> t` / `&> t` whose target is NOT protected plugin state
    (fd dups and /dev/null too). A redirect to a PROTECTED path stays, so the write check
    still sees it."""
    def repl(m):
        tgt = m.group(1)
        if tgt.startswith("&") or tgt == "/dev/null" or not _protected(tgt):
            return " "
        return m.group(0)
    return REDIRECT_TOKEN.sub(repl, text)


FALLBACK_DENY = re.compile(
    r"\b(rm|rmdir|unlink|mv|truncate|chmod|chown|touch|mkdir|tee)\b[^;&|\n]*"
    r"plugins/(installed_plugins\.json|known_marketplaces\.json|cache\b|marketplaces\b)\S*"
)
FALLBACK_DEST_DENY = re.compile(
    r"\b(cp|install|rsync|ln|ditto)\b[^;&|\n]*\s\S*"
    r"plugins/(installed_plugins\.json|known_marketplaces\.json|cache\b|marketplaces\b)\S*\s*(?=[;&|\n#\"']|$)"
    r"|\b(sed|perl)\s+-\w*i\b[^;&|\n]*"
    r"plugins/(installed_plugins\.json|known_marketplaces\.json|cache\b|marketplaces\b)\S*"
)
INLINE_CALL = re.compile(r"\b(python3?|perl|ruby|node|ba?sh|zsh|sh)\s+(-\w+\s+)*-\w*[ce]\b")


def bash_verdict(cmd):
    """(level, kind). level: "deny" | "nudge" | None. A deny is a write TARGET that is protected state
    (registry, marketplaces, a whole version dir, an OWNED plugin's files). A nudge is allowed with a
    note: kind "soft" = a write to a third-party cached plugin or housekeeping; kind "ambiguous" = the
    command mentions protected state next to a write-shaped token but no target could be shown."""
    if not MENTIONS_STATE.search(cmd):
        return None, ""
    shell, bodies = _split_heredocs(cmd)
    worst = None
    # A heredoc body fed to a shell is shell; fed to anything else it is inline code, judged by
    # its write calls' own arguments (never by a `->` or a /tmp dump sitting next to a mention).
    for body, header in bodies:
        if re.search(r"(?<![\w./-])(ba|z|da)?sh(?![\w.-])", header):
            worst = _max(worst, _from_verdict(bash_verdict(body)))
        else:
            worst = _max(worst, _inline_writes_protected(body))
        if worst == "deny":
            return "deny", ""
    segs = _segments(shell)
    if segs is None:
        # Untokenisable (an unbalanced quote in the shell text itself). Deny only what is clearly
        # a write to protected state; a mere co-occurrence is a nudge, not a block.
        text = HARMLESS_REDIRECT.sub(" ", shell)
        lv = worst
        for t in REDIRECT_TOKEN.findall(text):
            lv = _max(lv, _judge(t))
        for rx in (FALLBACK_DENY, FALLBACK_DEST_DENY):
            m = rx.search(text)
            if m:
                lv = _max(lv, _judge(m.group(0), whole=rx is FALLBACK_DENY))
        if lv == "deny":
            return "deny", ""
        if lv == "soft":
            return "nudge", "soft"
        if PROTECTED_IN_CMD.search(text) and WRITE_SHAPED.search(text):
            return "nudge", "ambiguous"
        return None, ""
    cwd = ""
    for seg in segs:
        lv, cwd = _segment_writes(seg, cwd)
        worst = _max(worst, lv)
        if worst == "deny":
            return "deny", ""
    if worst == "soft":
        return "nudge", "soft"
    # Not provably a write. A protected mention beside a write-shaped token inside inline code or a
    # heredoc is worth a reminder, not a refusal.
    if (bodies or INLINE_CALL.search(shell)) and PROTECTED_IN_CMD.search(cmd):
        text = _strip_unprotected_redirects(HARMLESS_REDIRECT.sub(" ", cmd))
        if INLINE_WRITE.search(text):
            return "nudge", "ambiguous"
    return None, ""


def bash_writes_state(cmd):
    return bash_verdict(cmd)[0] == "deny"


def _matched(cmd):
    """The first token naming protected state, for the deny message ('' when only reachable via cd)."""
    m = re.search(r"\S*" + PROTECTED_IN_CMD.pattern + r"\S*", cmd)
    return m.group(0).strip("'\"`;&|") if m else ""


def _source_hint(text):
    """' Edit the source checkout instead: <path>.' when text names a cached plugin that has one."""
    for m in re.finditer(r"plugins/cache/([^/\s'\"`;&|]+)/([^/\s'\"`;&|]+)", text):
        src = source_checkout(m.group(2))
        if src:
            return f" Edit the source checkout instead: {src}."
    return ""


def _file_level(path):
    """Severity of a Write/Edit target: "deny", "soft" or None."""
    try:
        if not protected_file(path):
            return None
        rel = os.path.relpath(os.path.realpath(os.path.expanduser(path)), os.path.join(config_root(), "plugins"))
        return _judge("plugins/" + rel)
    except (ValueError, OSError):                  # e.g. an embedded NUL: it cannot be judged, so refuse
        return "deny"


def decide(payload):
    """Return (allow, reason). allow with a non-empty reason is a NUDGE: allowed, with a note."""
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") or {}
    if tool in FILE_TOOLS:
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        level = _file_level(path)
        if level == "deny":
            return False, REASON.format(what=path, mark=lane_mark(), detail="", src=_source_hint(path))
        if level == "soft":
            return True, NUDGE_SOFT.format(mark=lane_mark(), src=_source_hint(path))
        return True, ""
    if tool == "Bash":
        cmd = ti.get("command") or ""
        level, kind = bash_verdict(cmd)
        if level == "deny":
            tok = _matched(cmd)
            return False, REASON.format(what="this command's target", mark=lane_mark(),
                                        detail=f" ({tok})" if tok else "", src=_source_hint(cmd))
        if level == "nudge":
            if kind == "soft":
                return True, NUDGE_SOFT.format(mark=lane_mark(), src=_source_hint(cmd))
            return True, NUDGE.format(mark=lane_mark())
        return True, ""
    return True, ""


# (tool, input, expect_allow). The first four are the incident's literal shapes.
SELF_TESTS = [
    ("Write", {"file_path": "~/.claude/plugins/installed_plugins.json", "content": "{}"}, False),
    ("Bash", {"command": "! cp /tmp/installed_plugins.json ~/.claude/plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "cat ~/.claude/plugins/installed_plugins.json | python -c \"import json,sys; "
                         "d=json.load(sys.stdin); json.dump(d, open('/tmp/x','w'))\" "
                         "&& cp /tmp/x ~/.claude/plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "rm -rf ~/.claude/plugins/cache/haiggoh/audit-loose-ends/0.8.0"}, False),
    ("Edit", {"file_path": "~/.claude/plugins/cache/haiggoh/x/1.0.0/scripts/a.py"}, False),
    ("Edit", {"file_path": "~/.claude/plugins/known_marketplaces.json"}, False),
    ("Bash", {"command": "echo {} > $HOME/.claude/plugins/known_marketplaces.json"}, False),
    ("Bash", {"command": "sed -i '' s/0.8.0/0.8.1/ ~/.claude/plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "claude plugin list; cp x ~/.claude/plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "cat ~/.claude/plugins/installed_plugins.json | grep -A 10 audit"}, True),
    ("Bash", {"command": "python3 -c \"import json; print(len(json.load(open("
                         "'/Users/u/.claude/plugins/installed_plugins.json'))['plugins']))\""}, True),
    ("Bash", {"command": "ls -la ~/.claude/plugins/cache/haiggoh"}, True),
    ("Bash", {"command": "cat ~/.claude/plugins/installed_plugins.json 2>/dev/null | head"}, True),
    ("Bash", {"command": "grep -r version ~/.claude/plugins/cache/haiggoh 2>&1 | head"}, True),
    ("Bash", {"command": "cat ~/.claude/plugins/installed_plugins.json 2>&1 > ~/.claude/plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "claude plugin update audit-loose-ends@haiggoh"}, True),
    ("Bash", {"command": "python3 ~/ClaudeWorkspace/get-haiggoh/bin/get-haiggoh.py apply --only x"}, True),
    # 0.19.7: false positives measured live. Naming the cache is not writing it.
    ("Bash", {"command": "python3 ~/.claude/plugins/cache/haiggoh/p/1.0/scripts/scan.py > /tmp/out.txt"}, True),
    ("Bash", {"command": "~/.claude/plugins/cache/haiggoh/p/1.0/scripts/redact.py f.txt; rm /tmp/x"}, True),
    ("Bash", {"command": "cp ~/.claude/plugins/cache/haiggoh/p/1.0/a.py ~/work/a.py"}, True),
    ("Bash", {"command": "~/.claude/plugins/cache/haiggoh/p/1.0/audit.py --dir ~/m 2>&1 | tail -1; rm -f /tmp/p.py"}, True),
    ("Bash", {"command": "diff ~/.claude/plugins/installed_plugins.json /tmp/x > /tmp/d.txt"}, True),
    ("Bash", {"command": "echo 'mv is not run here: ~/.claude/plugins/cache/x'"}, True),
    # ...while the real write shapes stay denied, including ones hidden behind chaining or cd.
    ("Bash", {"command": "cp ~/work/a.py ~/.claude/plugins/cache/haiggoh/p/1.0/a.py"}, False),
    ("Bash", {"command": "cp -t ~/.claude/plugins/cache/haiggoh/p/1.0 ~/work/a.py"}, False),
    ("Bash", {"command": "mv ~/.claude/plugins/cache/haiggoh/p/1.0 /tmp/gone"}, False),
    ("Bash", {"command": "ls /tmp; tee ~/.claude/plugins/installed_plugins.json < /tmp/x"}, False),
    ("Bash", {"command": "cd ~/.claude/plugins/cache/haiggoh/p/1.0 && echo hi > a.py"}, False),
    ("Bash", {"command": "cd ~/.claude/plugins && rm -rf cache/haiggoh"}, False),
    ("Bash", {"command": "cd ~/.claude && cp /tmp/x plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "cd ~/.claude/plugins && cat installed_plugins.json > /tmp/copy.json"}, True),
    ("Bash", {"command": "python3 -c \"open('/Users/u/.claude/plugins/installed_plugins.json','w').write('{}')\""}, False),
    ("Bash", {"command": "sudo rm -rf ~/.claude/plugins/cache/haiggoh"}, False),
    ("Bash", {"command": "git -C ~/.claude/plugins/marketplaces/h checkout main"}, False),
    ("Write", {"file_path": "~/ClaudeWorkspace/audit-loose-ends/.claude-plugin/plugin.json"}, True),
    ("Read", {"file_path": "~/.claude/plugins/installed_plugins.json"}, True),
    # 2026-09-26 false positive: a heredoc body with an ODD number of apostrophes made shlex
    # raise, and the fallback denied a version bump on a SOURCE repo's manifest.
    ("Bash", {"command": "sed -i '' 's/0.19.9/0.19.10/' .claude-plugin/plugin.json\n"
                         "python3 - <<'PY'\nx = \"LiteLLM's adapter, the classifier's stop, ROADMAP's\"\n"
                         "open('CHANGELOG.md','w').write(x)\nPY"}, True),
    ("Bash", {"command": "echo it's done > ~/.claude/notes.txt"}, True),
    # ...and the real writes stay denied whichever path they take.
    ("Bash", {"command": "python3 - <<'PY'\n# it's\nopen('/Users/u/.claude/plugins/installed_plugins.json','w').write('{}')\nPY"}, False),
    ("Bash", {"command": "cat > ~/.claude/plugins/installed_plugins.json <<'EOF'\n{\"it's\": 1}\nEOF"}, False),
    ("Bash", {"command": "echo it's > ~/.claude/plugins/installed_plugins.json"}, False),
    # Read side of the rule: a command may NAME the cache/registry freely (run a cached
    # script, read a file) as long as no write TARGET is protected state.
    ("Bash", {"command": "cat > /tmp/x.sh <<'EOF'\necho hi\nEOF\nbash ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py"}, True),
    ("Bash", {"command": "cat ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py"}, True),
    ("Bash", {"command": "ls ~/.claude/plugins/cache/haiggoh/p/1.0/bin"}, True),
    ("Bash", {"command": "grep -n x ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py"}, True),
    ("Bash", {"command": "diff ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py /tmp/y"}, True),
    ("Bash", {"command": "bash ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py"}, True),
    # a heredoc BODY may mention a cache path and still only write /tmp
    ("Bash", {"command": "cat > /tmp/x.sh <<'EOF'\necho run ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py > /tmp/log\nEOF\nbash /tmp/x.sh"}, True),
    # ...while every write TARGET on protected state stays denied
    ("Bash", {"command": "echo x > ~/.claude/plugins/installed_plugins.json"}, False),
    ("Bash", {"command": "sed -i '' s/a/b/ ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py"}, False),
    ("Bash", {"command": "cp /tmp/a ~/.claude/plugins/cache/haiggoh/p/1.0/bin/s.py"}, False),
    ("Bash", {"command": "rm -rf ~/.claude/plugins/cache/haiggoh/p/1.0"}, False),
    ("Bash", {"command": "echo x | tee ~/.claude/plugins/known_marketplaces.json"}, False),
    ("Bash", {"command": "python3 -c \"open('/Users/u/.claude/plugins/known_marketplaces.json','w')\""}, False),
    # 0.83.2 ownership split: third-party edits and housekeeping are nudges (allowed), owned/whole-dir deny
    ("Edit", {"file_path": "~/.claude/plugins/cache/zz-vendorco/zz-nope/1.0/a.py"}, True),
    ("Bash", {"command": "rm -rf ~/.claude/plugins/cache/haiggoh/zz-nope/1.0/__pycache__"}, True),
    ("Bash", {"command": "chmod +x ~/.claude/plugins/cache/haiggoh/zz-nope/1.0/bin/run.sh"}, True),
    ("Bash", {"command": "rm -rf ~/.claude/plugins/cache/zz-vendorco/zz-nope/1.0"}, False),
    ("Edit", {"file_path": "~/.claude/plugins/cache/haiggoh/zz-nope/1.0/a.py"}, False),
]


def self_test():
    failures = 0
    for tool, ti, expect_allow in SELF_TESTS:
        allow, _ = decide({"tool_name": tool, "tool_input": ti})
        ok = allow == expect_allow
        failures += 0 if ok else 1
        shown = ti.get("command") or ti.get("file_path")
        print(f"{'PASS' if ok else 'FAIL'}  [{'allow' if allow else 'DENY '}] {tool:5} {shown}")
    print(f"\n{len(SELF_TESTS) - failures} passed, {failures} failed")
    return 1 if failures else 0


def main(argv):
    if "--help" in argv or "-h" in argv:
        print(USAGE)
        return 0
    if "--self-test" in argv:
        return self_test()
    unknown = [a for a in argv if a.startswith("-")]
    if unknown:
        sys.stderr.write(f"guard-tool-owned-state.py: unknown option {unknown[0]}\nTry --help.\n")
        return 2
    if os.environ.get("LA_STATE_GUARD_DISABLE") == "1":
        return 0
    try:
        owned_marketplaces()
        source_roots()
    except ConfigError as e:                     # set-but-invalid: abort loudly, never fall through
        sys.stderr.write(f"guard-tool-owned-state.py: invalid setting: {e}\n")
        return 2
    try:
        payload = json.load(sys.stdin)
        allow, reason = decide(payload)
    except ConfigError as e:                     # e.g. a source root vanished mid-session
        sys.stderr.write(f"guard-tool-owned-state.py: invalid setting: {e}\n")
        return 2
    except Exception:
        # Fail OPEN: never wedge a session because the guard itself broke.
        return 0
    if allow:
        if reason:                                   # a nudge: allowed, with a note in context
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                     "additionalContext": reason}}))
        return 0
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
