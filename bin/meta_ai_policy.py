#!/usr/bin/env python3
"""meta_ai_policy.py — the meta.ai guest lane opt-in (Plan B Task 1).

The opt-in is a csl local_registry key (schema 10, no schema bump): OFF by default,
unreadable/invalid settings read as OFF, and turning it on shows a warning first and
refuses without --yes. Nothing is stored before the answer.

The browser venv lives under FA_META_AI_VENV (default ~/.local/share/free-agents/meta-ai-venv)
and is created by install/setup-meta-ai-browser.sh (Playwright for Python only; the installed
Chrome is used, never downloaded).

Usage:
  meta_ai_policy.py show              print ON/OFF
  meta_ai_policy.py set 0             turn the opt-in OFF
  meta_ai_policy.py set 1 --yes       turn it ON (without --yes: prints the warning, exit 2)
  meta_ai_policy.py install           create the browser venv via the setup script
  meta_ai_policy.py --help

Env: FREE_AGENTS_CONFIG_DIR (or LA_SESSION_MENU_CONFIG_DIR) — the session-menu settings dir;
     FA_META_AI_VENV — the browser venv (default ~/.local/share/free-agents/meta-ai-venv;
     a set-but-missing parent aborts naming the variable)
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_menu_state as sms  # noqa: E402

OPT_IN_KEY = "meta_ai_guest"
ABOUT = __doc__ or ""
USAGE = ("usage: meta_ai_policy.py [--help] | show | set {0,1} [--yes] | install\n"
         "Env: FREE_AGENTS_CONFIG_DIR, FA_META_AI_VENV")

DEFAULT_VENV = Path.home() / ".local" / "share" / "free-agents" / "meta-ai-venv"


def _config_dir(env=None) -> Path:
    env = os.environ if env is None else env
    d = env.get(sms.CONFIG_DIR_ENV) or env.get(sms.CONFIG_DIR_ENV_ALIAS)
    return Path(d) if d else sms.config_dir()


def enabled(env=None) -> bool:
    """The opt-in state. Unreadable or invalid settings read as OFF — never as consent."""
    try:
        return sms.load(_config_dir(env)).local_registry.get(OPT_IN_KEY) is True
    except Exception:
        return False


def venv_dir(env=None) -> Path:
    """FA_META_AI_VENV when set (its parent must exist), else the default location."""
    env = os.environ if env is None else env
    raw = env.get("FA_META_AI_VENV")
    if raw:
        p = Path(raw)
        if not p.parent.is_dir():
            raise ValueError(f"FA_META_AI_VENV={raw!r}: parent directory does not exist: {p.parent}")
        return p
    return DEFAULT_VENV


def venv_python(env=None) -> Path | None:
    """The venv's interpreter, or None when the venv is not installed yet."""
    try:
        py = venv_dir(env) / "bin" / "python"
    except ValueError:
        return None
    return py if py.is_file() else None


def warning_text() -> str:
    """The consent copy — one source of truth for the CLI and the csl ConfirmPanel."""
    return ("Turn on the meta.ai guest lane? (EXPERIMENTAL)\n\n"
            "When every other free lane is blocked, free-agents may send one QC prompt at a time "
            "to meta.ai, logged out, in a separate throwaway Chrome window. It never uses your "
            "Chrome profile or your Meta, Instagram or Facebook login.\n\n"
            "Be aware: automated use of meta.ai is against Meta's terms. Logged out is not "
            "anonymous: the requests come from your IP address and this Mac. Keep it to "
            "occasional QC.\n"
            "Limits: one request at a time, at least 30 s apart, at most 100 a day; it stops "
            "for the day at any captcha, challenge or rate limit.\n\n"
            "Turn it on?   [ No ]  [ Yes, turn on the meta.ai guest lane ]")


def set_enabled(env, on: bool) -> str | None:
    """Persist the opt-in; returns an error message or None. ON validates the venv location first."""
    if on:
        try:
            venv_dir(env)
        except ValueError as exc:
            return str(exc)
    return sms.save_local_registry(_config_dir(env), {OPT_IN_KEY: bool(on)})


def main(argv) -> int:
    if argv in (["-h"], ["--help"]):
        print(ABOUT.strip())
        print()
        print(USAGE)
        return 0
    if argv == ["show"]:
        print(f"meta.ai guest lane: {'ON' if enabled() else 'OFF'}")
        return 0
    if len(argv) == 2 and argv[0] == "set" and argv[1] in ("0", "1"):
        on = argv[1] == "1"
        if on:
            print(warning_text())
            print("\nnot changed: re-run with --yes to turn the meta.ai guest lane on",
                  file=sys.stderr)
            return 2
        err = set_enabled(os.environ, False)
        if err:
            print(f"meta_ai_policy.py: {err}", file=sys.stderr)
            return 1
        print(f"meta.ai guest lane: {'ON' if enabled() else 'OFF'}")
        return 0
    if len(argv) == 3 and argv[0] == "set" and argv[1] == "1" and argv[2] == "--yes":
        err = set_enabled(os.environ, True)
        if err:
            print(f"meta_ai_policy.py: {err}", file=sys.stderr)
            return 1
        print(f"meta.ai guest lane: {'ON' if enabled() else 'OFF'}")
        return 0
    if argv == ["install"]:
        script = Path(__file__).resolve().parent.parent / "install" / "setup-meta-ai-browser.sh"
        return subprocess.run(["bash", str(script)]).returncode
    print(f"meta_ai_policy.py: unknown arguments: {' '.join(argv)}\n{USAGE}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
