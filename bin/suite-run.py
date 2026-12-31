#!/usr/bin/env python3
"""suite-run.py — run the FROZEN tournament suite against a remote API model or through the real dispatch
path, and write rows in the tournament's own results.json shape (feed them to tournament_rank.py).

Usage:
  suite-run.py --via dispatch --entry ID [--entry ID ...] [--out DIR]
      each ladder entry of config/dispatch-preferences.json, prompts sent through dispatch_entry (stateless:
      tool tasks are skipped, not scored 0). Needs ~/.api_keys/<provider> for remote entries.
  suite-run.py --via endpoint --api-base URL --model NAME --alias LABEL [--key-file PATH] [--out DIR]
      any OpenAI-compatible endpoint (URL = everything before /chat/completions), tool tasks included.
Options: --timeout S per request (default 600); --max-tokens N (default 4096; 16384 for a reasoning model).
Output: DIR/results.json (default ~/.claude/logs/suite-run-<UTC>/); one verdict line per model on stdout.
Env: none. The key file is read, never printed; a missing --key-file or unknown entry aborts naming it.
"""
import argparse, json, os, sys, time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import tournament_suite as ts  # noqa: E402

TASKS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "config", "tournament-suite", "tasks.json")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--via", choices=("dispatch", "endpoint"), required=True)
    ap.add_argument("--entry", action="append", default=[], help="ladder entry id (--via dispatch)")
    ap.add_argument("--api-base"); ap.add_argument("--model"); ap.add_argument("--alias")
    ap.add_argument("--key-file")
    ap.add_argument("--timeout", type=int, default=600); ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    jobs = []
    if a.via == "dispatch":
        if not a.entry:
            sys.exit("suite-run: --via dispatch needs at least one --entry")
        jobs = [(e, dict(model_id=e, ask=ts.dispatch_ask(e))) for e in a.entry]   # unknown entry exits here, before any call
    else:
        if not (a.api_base and a.model and a.alias):
            sys.exit("suite-run: --via endpoint needs --api-base, --model and --alias")
        key = None
        if a.key_file:
            try:
                key = open(os.path.expanduser(a.key_file)).read().strip()
            except OSError as e:
                sys.exit(f"suite-run: cannot read --key-file {a.key_file}: {e}")
        jobs = [(a.alias, dict(model_id=a.model, api_base=a.api_base, api_key=key))]
    out = a.out or os.path.expanduser(f"~/.claude/logs/suite-run-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}")
    os.makedirs(out, exist_ok=True)
    rows = []
    for alias, kw in jobs:
        t0 = time.monotonic()
        res = ts.run_suite(None, tasks_path=TASKS, timeout_s=a.timeout, max_tokens=a.max_tokens, **kw)
        rows.append({"alias": alias, "via": a.via, "status": "tested", "wall_s": round(time.monotonic() - t0, 1), "suite": res})
        print(f"{alias}: " + " ".join(f"{c}={v:.2f}" for c, v in res["by_category"].items()) + f"  sha {res['suite_sha'][:8]}", flush=True)
        json.dump(rows, open(f"{out}/results.json", "w"), indent=2)
    print(f"Results: {out}/results.json")


if __name__ == "__main__":
    main()
