#!/usr/bin/env python3
"""paid_lane_policy.py — paid dispatch lanes run only when NAMED or after the paid-fallback opt-in.

Plan A (Muse and Google-login lanes) Task 6. A roster entry with "paid": true bills the user's own
provider account, so the dispatcher keeps it out of every attempt plan unless the caller pinned it
("lanes") or the user turned on "Allow paid models as fallback" (csl API Keys menu, or this CLI).
Kept paid entries always run after every free entry, cheapest input price first.

Usage:
  paid_lane_policy.py show              print the opt-in state (ON/OFF)
  paid_lane_policy.py set 0             turn the paid-fallback opt-in OFF
  paid_lane_policy.py set 1 --yes       turn it ON (without --yes: prints the consent text, exit 2)
  paid_lane_policy.py --help

Env: FREE_AGENTS_CONFIG_DIR (or LA_SESSION_MENU_CONFIG_DIR) — the session-menu settings dir;
     FA_DISPATCH_PREFS — the dispatch roster the consent text lists paid entries from.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_menu_state as sms  # noqa: E402

PAID_FALLBACK_KEY = "paid_fallback_models"
USAGE = "usage: paid_lane_policy.py [--help] | show | set {0,1} [--yes]"
# the dispatcher's own resolution order (free-agent-tool.py load_preferences): FA_DISPATCH_PREFS,
# else the local overlay, else the shipped file — the consent must list what will actually run
_ROSTER = Path(__file__).resolve().parent.parent / "config" / "dispatch-preferences.json"
_ROSTER_LOCAL = _ROSTER.with_name("dispatch-preferences.local.json")


def _config_dir(env=None) -> Path:
    env = os.environ if env is None else env
    d = env.get(sms.CONFIG_DIR_ENV) or env.get(sms.CONFIG_DIR_ENV_ALIAS)
    return Path(d) if d else sms.config_dir()


def paid_fallback_enabled(env=None) -> bool:
    """The opt-in, read fresh. Unreadable or invalid settings read as OFF — never as consent."""
    try:
        state = sms.load(_config_dir(env))
        if state.warnings:
            return False
        return state.local_registry.get(PAID_FALLBACK_KEY) is True
    except Exception:
        return False


def is_paid(entry: dict) -> bool:
    return entry.get("paid") is True


def _price_in(entry: dict) -> float:
    """price_per_mtok.in as a sort key; missing or non-numeric sorts last (never raises: a bad
    price on one paid entry must not take the free lanes down with candidates())."""
    p = (entry.get("price_per_mtok") or {}).get("in")
    return float(p) if isinstance(p, (int, float)) and not isinstance(p, bool) else float("inf")


def apply_paid_gate(order: list[dict], pinned: list[str] | None, enabled: bool) -> list[dict]:
    """Drop paid entries unless pinned or enabled; kept paid entries go after every free entry,
    sorted by price_per_mtok.in (an entry without a price sorts last). Free order is unchanged."""
    pins = set(pinned or [])
    free = [e for e in order if not is_paid(e)]
    paid = [e for e in order if is_paid(e) and (enabled or e.get("id") in pins)]
    paid.sort(key=_price_in)
    return free + paid


def _paid_entries(env=None) -> list[dict] | None:
    """The paid entries of the roster the dispatcher would load, cheapest first; None when that
    roster cannot be read (the dispatcher itself would abort on it)."""
    env = os.environ if env is None else env
    override = env.get("FA_DISPATCH_PREFS")
    path = Path(override) if override else (_ROSTER_LOCAL if _ROSTER_LOCAL.is_file() else _ROSTER)
    try:
        order = json.loads(path.read_text(encoding="utf-8")).get("order", [])
        return sorted((e for e in order if isinstance(e, dict) and is_paid(e)), key=_price_in)
    except (OSError, ValueError, AttributeError):
        return None


def _money(x) -> str:
    return f"${x:.2f}" if isinstance(x, (int, float)) else "$?"


def consent_text(env=None) -> str:
    """The exact consent copy (Plan A Task 7), one bullet per paid roster entry."""
    entries = _paid_entries(env)
    bullets = [] if entries else [
        "  • (the dispatch roster could not be read — paid fallback cannot be turned on)"
        if entries is None else "  • (no paid models are configured)"]
    for e in entries or []:
        name = (e.get("display") or e["id"]).replace(" (paid)", "")
        p = e.get("price_per_mtok") or {}
        typical = ""
        if isinstance(p.get("in"), (int, float)) and isinstance(p.get("out"), (int, float)):
            # a typical QC dispatch: ~20k tokens in, ~2k out (Plan A facts table)
            typical = f" (about ${(20000 * p['in'] + 2000 * p['out']) / 1e6:.3f} for a typical QC dispatch)"
        bullets.append(f"  • {name} — {_money(p.get('in'))} in / {_money(p.get('out'))} out "
                       f"per million tokens{typical}")
    return ("Allow paid models as fallback?\n\n"
            "When every free lane is blocked, free-agents may send the dispatch to:\n"
            + "\n".join(bullets) + "\n\n"
            "These requests bill YOUR own account with that provider (Meta Model API, pay-as-you-go).\n"
            "Free lanes are always tried first. Turn this off any time with the same row.\n\n"
            "Allow paid fallback?   [ No ]  [ Yes, allow paid fallback ]")


def set_enabled(on: bool, env=None) -> str | None:
    """Persist the opt-in; returns an error message or None. ON is refused while the roster the
    consent lists cannot be read (consent to an unreadable list is no consent); OFF always works."""
    if on and _paid_entries(env) is None:
        return "the dispatch roster could not be read — paid fallback stays OFF"
    return sms.save_local_registry(_config_dir(env), {PAID_FALLBACK_KEY: bool(on)})


def main(argv) -> int:
    if argv in (["-h"], ["--help"]):
        print((__doc__ or USAGE).strip())
        return 0
    if argv == ["show"]:
        print(f"paid fallback: {'ON' if paid_fallback_enabled() else 'OFF'}")
        return 0
    if len(argv) in (2, 3) and argv[0] == "set" and argv[1] in ("0", "1") \
            and (len(argv) == 2 or argv[2] == "--yes"):
        on, yes = argv[1] == "1", len(argv) == 3
        if on and not yes:
            print(consent_text())
            print("\nnot changed: re-run with --yes to allow paid fallback", file=sys.stderr)
            return 2
        err = set_enabled(on)
        if err:
            print(f"paid_lane_policy.py: {err}", file=sys.stderr)
            return 1
        print(f"paid fallback: {'ON' if on else 'OFF'}")
        return 0
    print(f"paid_lane_policy.py: unknown arguments: {' '.join(argv)}\n{USAGE}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
