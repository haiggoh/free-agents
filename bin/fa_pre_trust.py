#!/usr/bin/env python3
"""Pre-accept folder trust in Claude Code's config — the ONE sanctioned writer.

free-agents 0.59.0 (handover pre-trust). Task 1 probed the real CLI (2.1.325) and proved:
the trust check reads `projects[<key>].hasTrustDialogAccepted === true` from the global
config, where <key> is the REALPATH of the folder (symlink spellings are ignored); for a
linked worktree EITHER the worktree path or the main-checkout path satisfies it; a
subdirectory of a trusted repo inherits trust; with CLAUDE_CONFIG_DIR set the config is
`$CLAUDE_CONFIG_DIR/.claude.json`, else `~/.claude.json`.

This helper writes EXACTLY ONE field — `hasTrustDialogAccepted` — into the
`projects[...]` entries it resolves. It never touches any other key, never prints config
contents, and never prints anything but the summary/JSON fields below.

K5a: the implementation is the vendored spawn kit (lib/spawn/pretrust.py, vendored from
run-to-completion with door-kit — never edit that copy); this file is a thin wrapper that
loads it by path and keeps the CLI byte-compatible.

Usage:
  fa_pre_trust.py <dir> [--config PATH] [--dry-run] [--json]

Arguments:
  <dir>            target folder (pre-trusted when the keys it resolves are true)
  --config PATH    config file to use (default: $CLAUDE_CONFIG_DIR/.claude.json when
                   CLAUDE_CONFIG_DIR is set, else ~/.claude.json); a set-but-missing
                   --config aborts with exit 2 — explicit overrides fail loudly
  --dry-run        report what would be written, write nothing, no backup
  --json           print {"target","keys","already","wrote","verified","backup","reason"}
                   only — never config values
  --help           print this help and run nothing

Environment: CLAUDE_CONFIG_DIR (config location override, see above).

Exit codes: 0 = trusted (already or now, verified by re-read after 1 s);
            2 = usage error (unknown flag, missing explicit --config);
            3 = not possible (home folder — its trust is never persisted — or not a
                directory); 4 = write failed or did not hold.

Write procedure: the whole read-modify-write holds an exclusive flock on
`<config>.lock`, and the temp file is mkstemp-created in the same directory (unique per
writer even in the same second — the old stamp-based temp name collided under parallel
launches). Then: backup the config (mode 600, `<config>.bak.pre-trust-<UTC-stamp>`,
keeping the 5 newest of that prefix only) -> load JSON -> set the one field on each
resolved key preserving all existing fields -> write the temp file with the original mode
-> os.replace -> re-read after VERIFY_DELAY_S and confirm every key is true.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

_VENDORED = Path(__file__).resolve().parent.parent / "lib" / "spawn" / "pretrust.py"
_spec = importlib.util.spec_from_file_location("free_agents_vendored_spawn", _VENDORED)
assert _spec is not None and _spec.loader is not None
vendored = importlib.util.module_from_spec(_spec)
sys.modules["free_agents_vendored_spawn"] = vendored
_spec.loader.exec_module(vendored)

# Re-exported so existing callers/tests keep working (they use fa_pre_trust.pre_trust …).
pre_trust = vendored.pre_trust
resolve_keys = vendored.resolve_keys
PreTrustResult = vendored.PreTrustResult
_load_config = vendored._load_config
VERIFY_DELAY_S = vendored.VERIFY_DELAY_S
os = vendored.os


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="fa_pre_trust.py",
        description="Pre-accept folder trust for a handover target by writing the ONE "
        "sanctioned key (projects[<realpath>].hasTrustDialogAccepted = true) into "
        "Claude Code's config. Writes nothing else; --help runs nothing.",
        epilog="Environment: CLAUDE_CONFIG_DIR overrides the config location "
        "($CLAUDE_CONFIG_DIR/.claude.json; default ~/.claude.json). "
        "Exit codes: 0 trusted (already or now, verified), 2 usage error, "
        "3 not possible (home folder / not a directory), 4 write failed or did not hold.",
    )
    ap.add_argument("dir", help="target folder to pre-trust")
    ap.add_argument("--config", metavar="PATH",
                    help="config file to use instead of the default resolution")
    ap.add_argument("--dry-run", action="store_true",
                    help="report the resolved keys and write nothing")
    ap.add_argument("--json", action="store_true",
                    help="print only the result fields, never config contents")
    args = ap.parse_args(argv)

    res = vendored.pre_trust(args.dir, config_path=args.config, dry_run=args.dry_run)
    if args.json:
        print(json.dumps({"target": res.target, "keys": res.keys, "already": res.already,
                          "wrote": res.wrote, "verified": res.verified, "backup": res.backup,
                          "reason": res.reason}))
    else:
        verdict = {0: "trusted", 2: "usage error", 3: "not possible", 4: "failed"}[res.exit_code]
        line = f"pre-trust: {verdict} — {res.target} ({len(res.keys)} keys) — {res.reason}"
        print(line, file=sys.stdout if res.exit_code == 0 else sys.stderr)
    return res.exit_code


if __name__ == "__main__":
    sys.exit(main())
