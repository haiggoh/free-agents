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
_ROSTER = Path(__file__).resolve().parent.parent / "config" / "dispatch-preferences.json"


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


def apply_paid_gate(order: list[dict], pinned: list[str] | None, enabled: bool) -> list[dict]:
    """Drop paid entries unless pinned or enabled; kept paid entries go after every free entry,
    sorted by price_per_mtok.in (an entry without a price sorts last). Free order is unchanged."""
    pins = set(pinned or [])
    free = [e for e in order if not is_paid(e)]
    paid = [e for e in order if is_paid(e) and (enabled or e.get("id") in pins)]
    paid.sort(key=lambda e: float((e.get("price_per_mtok") or {}).get("in", float("inf"))))
    return free + paid


def _paid_entries(env=None) -> list[dict]:
    env = os.environ if env is None else env
    path = Path(env.get("FA_DISPATCH_PREFS") or _ROSTER)
    try:
        order = json.loads(path.read_text(encoding="utf-8")).get("order", [])
    except (OSError, ValueError):
        return []
    return sorted((e for e in order if is_paid(e)),
                  key=lambda e: float((e.get("price_per_mtok") or {}).get("in", float("inf"))))


def _money(x) -> str:
    return f"${x:.2f}" if isinstance(x, (int, float)) else "$?"


def consent_text(env=None) -> str:
    """The exact consent copy (Plan A Task 7), one bullet per paid roster entry."""
    bullets = []
    for e in _paid_entries(env):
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
            + "\n".join(bullets or ["  • (no paid models are configured)"]) + "\n\n"
            "These requests bill YOUR own account with that provider (Meta Model API, pay-as-you-go).\n"
            "Free lanes are always tried first. Turn this off any time with the same row.\n\n"
            "Allow paid fallback?   [ No ]  [ Yes, allow paid fallback ]")


def set_enabled(on: bool, env=None) -> str | None:
    """Persist the opt-in; returns an error message or None."""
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
