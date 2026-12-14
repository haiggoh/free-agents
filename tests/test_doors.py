#!/usr/bin/env python3
"""Door contracts for the floor rollout (Task 7, plan 2026-12-09-floor-rollout-plan):
hooks.json routes every command through bin/fa-door --hook, and each door at a no-CLT base
floor prints ONE reason on stdout (exit 0, never a download) instead of CRASHing on
`env: python3: No such file or directory` or exiting SILENT (exit 0, no output).

Framework-free like the CLI's other suites. Usage: python3 tests/test_doors.py
Run by hand for the floor receipt; the suite's test_cmd adds it too.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOOR = os.path.join(ROOT, "bin", "fa-door")
MODERN_BASH = "/opt/homebrew/bin/bash"   # root-free modern bash route on this machine

# A hook door whose entry is off unless a launcher sets its session id — the shell guard
# stays in hooks.json, so the test must set the var for the door path to run at all.
GUARDED_VARS = {"LA_MEMGUARD_SESSION_ID": "doors"}

PAYLOAD = '{"session_id":"doors-doors","hook_event_name":"SessionStart"}'


def hooks_json_commands():
    with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
        doc = json.load(f)
    return [h["command"] for evs in doc["hooks"].values() for e in evs
            for h in e.get("hooks", [])]


def _no_python_env(home):
    """Worst spawner PATH: /usr/bin:/bin with DEVELOPER_DIR=/nonexistent makes
    /usr/bin/python3 Apple's unusable installer shim, which the door must never execute.
    A stub `curl` records any download attempt (Do-not 9: a non-interactive door never
    downloads). HOME/TMPDIR are isolated so no private door-kit uv is reused."""
    stub = os.path.join(home, "stub-bin")
    os.makedirs(stub, exist_ok=True)
    curl = os.path.join(stub, "curl")
    with open(curl, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\ntouch "$0.was-called"\n')
    os.chmod(curl, 0o755)
    env = {"PATH": stub + ":/usr/bin:/bin", "DEVELOPER_DIR": "/nonexistent",
           "HOME": home, "TMPDIR": home, "LA_MEMGUARD_SESSION_ID": "doors"}
    return env, os.path.join(stub, "curl.was-called")


def _run(argv, env, stdin_text=None):
    return subprocess.run(argv, input=stdin_text, capture_output=True, text=True,
                          env=env, cwd=ROOT, timeout=120)


def _is_python_entry(cmd):
    return ".py" in cmd


def test_hooks_json_routes_through_the_door():
    cmds = hooks_json_commands()
    if not cmds:
        return ["hooks.json registers no hook commands"]
    # ONE pinned exception: budget-wall-spool.sh runs under `bash` DIRECTLY (no sh wrapper
    # fork) because StopFailure's ~100 ms teardown window is measured and fork-free
    # (test_budget_wall_hook.py::test_hooks_json_registers_once) — the script is its own
    # door: pure bash builtins, works at the base floor, prints one all-clear per session.
    allowed_direct = ('bash "${CLAUDE_PLUGIN_ROOT}/hooks/budget-wall-spool.sh"',)
    bad = []
    for c in cmds:
        body = c[len("[ -z \"${LA_MEMGUARD_SESSION_ID:-}\" ] || "):] \
            if c.startswith("[ -z ") else c
        if body in allowed_direct:
            continue
        if not body.startswith('sh "${CLAUDE_PLUGIN_ROOT}/bin/fa-door" --hook '):
            bad.append(c)
    if bad:
        return ["every hooks.json command must route through the door wrapper: %r" % bad]
    return []


def test_every_hook_command_at_base_floor():
    """The exact hooks.json commands at the no-CLT base floor: exit 0 (a hook never
    breaks the session) with ONE non-empty stdout line — a reason naming the dependency
    and its root-free route for Python doors, an all-clear line for a legit no-op.
    Distinct ENTRIES are probed once each: a repeated entry shares its once-per-session
    marker, so its second occurrence is deliberately silent (tested separately)."""
    home = tempfile.mkdtemp()
    env, curl_flag = _no_python_env(home)
    problems = []
    seen_entries = set()
    for cmd in hooks_json_commands():
        real = cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT)
        m = re.search(r'fa-door" --hook "([^"]+)"', real)
        entry = m.group(1) if m else real
        if entry in seen_entries:
            continue
        seen_entries.add(entry)
        r = _run(["sh", "-c", real], env, stdin_text=PAYLOAD)
        if r.returncode != 0:
            problems.append("%s: rc=%d (must be 0); stderr=%r" % (cmd, r.returncode, r.stderr))
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        if not lines:
            problems.append("%s: no stdout — a hook must be WORKS (reason/all-clear), "
                            "never SILENT" % cmd)
        if _is_python_entry(entry) and not any("needs Python >= 3.9" in ln for ln in lines):
            problems.append("%s: reason must name the dependency: %r" % (cmd, r.stdout))
    if os.path.exists(curl_flag):
        problems.append("a hook door must never download (the curl stub was invoked)")
    if len(seen_entries) < 15:
        problems.append("spot-check must cover at least 15 distinct doors, covered %d"
                        % len(seen_entries))
    return problems


def test_hook_reason_is_once_per_session():
    home = tempfile.mkdtemp()
    env, _ = _no_python_env(home)
    env["DOOR_SESSION"] = "doors-once-test"
    cmd = hooks_json_commands()[0].replace("${CLAUDE_PLUGIN_ROOT}", ROOT)
    first = _run(["sh", "-c", cmd], env, stdin_text=PAYLOAD)
    second = _run(["sh", "-c", cmd], env, stdin_text=PAYLOAD)
    problems = []
    if first.returncode != 0 or not first.stdout.strip():
        problems.append("first hook run must print the reason (rc=%d, out=%r)"
                        % (first.returncode, first.stdout))
    if second.returncode != 0 or second.stdout.strip():
        problems.append("the second run in the SAME session must stay silent "
                        "(rc=%d, out=%r)" % (second.returncode, second.stdout))
    return problems


def test_cli_door_reason_path():
    """Interactive door, no TTY, no interpreter: ONE reason on stderr, exit 1, stdout
    empty, and no download attempt without a TTY yes."""
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    home = tempfile.mkdtemp()
    env, curl_flag = _no_python_env(home)
    r = _run(["sh", DOOR, "%s/bin/free-agent-tool.py" % ROOT, "--help"], env)
    problems = []
    if r.returncode != 1:
        problems.append("cli door rc=%d (must be 1 without an interpreter)" % r.returncode)
    for needle in ("needs Python >= 3.9", "xcode-select --install"):
        if needle not in r.stderr:
            problems.append("cli door stderr must name the dependency and root-free "
                            "route; missing %r in %r" % (needle, r.stderr))
    if r.stdout.strip():
        problems.append("cli door must not print to stdout on the reason path: %r" % r.stdout)
    if os.path.exists(curl_flag):
        problems.append("the cli door must not download without a TTY yes")
    return problems


def test_cli_door_happy_path():
    """With an interpreter on PATH the door finds it and execs the entry, which owns its
    parser: `--help` prints the CLI's own usage (not the door's)."""
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    r = _run(["sh", DOOR, "%s/bin/free-agent-tool.py" % ROOT, "--help"], dict(os.environ))
    problems = []
    if r.returncode != 0:
        problems.append("--help rc=%d; stderr=%r" % (r.returncode, r.stderr[-400:]))
    if "free-agent-tool.py" not in (r.stdout + r.stderr):
        problems.append("the entry must own --help; got %r" % (r.stdout + r.stderr)[:300])
    return problems


def test_bash4_door_reasons_and_reexecs():
    """The bash-4 launchers (council-router.sh, local-watch.sh, lowkey): the door reads
    the entry's `requires: bash>=4` header. With only bash 3.2 available it prints ONE
    reason naming a modern-bash route; with a modern bash it re-execs under it, so the raw
    config-lib crash never reaches the user."""
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    home = tempfile.mkdtemp()
    env, _ = _no_python_env(home)
    # a 3.2-only candidate list: the door must REASON (never CRASH, never raw crash text)
    shim = os.path.join(home, "bash32")
    os.makedirs(shim, exist_ok=True)
    shutil.copy("/bin/bash", os.path.join(shim, "bash"))
    env["DOOR_BASH_CANDIDATES"] = shim
    problems = []
    for entry in ("bin/council-router.sh", "bin/local-watch.sh", "bin/lowkey"):
        r = _run(["sh", DOOR, "%s/%s" % (ROOT, entry), "--help"], env)
        if r.returncode != 1:
            problems.append("%s: rc=%d (must be 1 without bash 4+): %r / %r"
                            % (entry, r.returncode, r.stdout[:200], r.stderr[:200]))
        elif "needs bash >= 4" not in r.stderr:
            problems.append("%s: the reason must name the need: %r" % (entry, r.stderr[:200]))
        elif "/opt/homebrew/bin/bash" not in r.stderr and "brew install bash" not in r.stderr:
            problems.append("%s: the reason must name a root-free route: %r"
                            % (entry, r.stderr[:200]))
    # a modern bash candidate: the door re-execs under it — no bash-3.2 crash anywhere
    if not os.access(MODERN_BASH, os.X_OK):
        return problems + ["%s is missing (the modern-bash route this door names)" % MODERN_BASH]
    env["DOOR_BASH_CANDIDATES"] = MODERN_BASH
    r = _run(["sh", DOOR, "%s/bin/council-router.sh" % ROOT, "--role", "reviewer"], env)
    if "requires bash 4+" in (r.stdout + r.stderr):
        problems.append("with a modern bash the config-lib crash must not appear: %r"
                        % (r.stderr[:300],))
    return problems


def test_kit_guard_broken_install():
    """A wrapper whose ROOT has no lib/door prints ONE `needs door-kit:` reason (exit 1) —
    never the raw source crash."""
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    home = tempfile.mkdtemp()
    broken = os.path.join(home, "broken")
    os.makedirs(broken)
    shutil.copy(DOOR, os.path.join(broken, "fa-door"))
    r = _run(["sh", os.path.join(broken, "fa-door"),
              "%s/bin/free-agent-tool.py" % ROOT, "--help"], _no_python_env(home)[0])
    problems = []
    if r.returncode != 1 or "needs door-kit:" not in r.stderr:
        problems.append("broken install must print ONE `needs door-kit:` reason "
                        "(rc=%d, stderr=%r)" % (r.returncode, r.stderr[:200]))
    return problems


def test_installed_route_via_symlink():
    """Reached through a symlink under a readlink-less PATH the chase falls back to
    `ls -l` (joyia-keyswitch 0.5.2 measured the CRASH): the same Python reason, rc 1."""
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    home = tempfile.mkdtemp()
    env, _ = _no_python_env(home)
    link = os.path.join(home, "fa-door-link")
    os.symlink(DOOR, link)
    r = _run(["sh", link, "%s/bin/free-agent-tool.py" % ROOT, "--help"], env)
    problems = []
    if r.returncode != 1 or "needs Python >= 3.9" not in r.stderr:
        problems.append("via-symlink must print the Python reason (rc=%d, stderr=%r)"
                        % (r.returncode, r.stderr[:200]))
    return problems


def test_bare_relative_symlink_target():
    """A link in the door's own dir pointing at the wrapper by BARE name, invoked by
    absolute path: the chase must join the link's dir (the old case dropped it and the
    root came from the caller's CWD)."""
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    home = tempfile.mkdtemp()
    env, _ = _no_python_env(home)
    link = os.path.join(ROOT, "bin", ".t-fa-door-link")
    os.symlink("fa-door", link)
    r = _run(["sh", link, "%s/bin/free-agent-tool.py" % ROOT, "--help"], env)
    problems = []
    if r.returncode != 1 or "needs Python >= 3.9" not in r.stderr:
        problems.append("bare-rel-link must print the Python reason (rc=%d, stderr=%r)"
                        % (r.returncode, r.stderr[:200]))
    os.remove(link)
    return problems


def test_door_help_and_bad_flag():
    if not os.path.exists(DOOR):
        return ["bin/fa-door does not exist yet (unrouted tree)"]
    problems = []
    r = _run(["sh", DOOR, "--help"], dict(os.environ))
    if r.returncode != 0 or "fa-door" not in r.stdout:
        problems.append("--help must print the door's own usage (rc=%d)" % r.returncode)
    r = _run(["sh", DOOR, "--bogus"], dict(os.environ))
    if r.returncode != 2:
        problems.append("an unknown flag must exit 2 with usage (rc=%d)" % r.returncode)
    return problems


def test_unlisted_door_findings_routed():
    """Task 6's four unlisted-door findings must be either routed (hooks/skills docs) or
    marked internal — each carries a `requires:` header naming a door that exists."""
    names = ["bin/takeover_watch.py", "bin/fa-eligibility-probe.py",
             "bin/la-catalogue-generate.py", "bin/la-memguard-run.sh"]
    problems = []
    for name in names:
        path = os.path.join(ROOT, name)
        with open(path, encoding="utf-8") as f:
            head = "".join(f.readlines()[:5])
        if "requires:" not in head:
            problems.append("%s: no `requires:` header (routed or marked internal)" % name)
        if "(door: " not in head:
            problems.append("%s: the header must name its door: (door: ...)" % name)
    return problems


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, fn in tests:
        problems = fn()
        if problems:
            failed += 1
            print("FAIL %s" % name)
            for p in problems:
                print("     - %s" % p)
        else:
            print("ok   %s" % name)
    print("%d/%d door tests passed" % (len(tests) - failed, len(tests)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())