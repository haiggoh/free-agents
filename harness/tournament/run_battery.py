#!/usr/bin/env python3
"""run_battery.py — Stage B tournament battery exam against any OpenAI-compatible lane.

Run model M through the frozen task set (config/tournament-suite/tasks.json), which grades
itself via tournament_suite.run_suite. Every NVIDIA-bound request first takes a slot from the
shared machine-wide rate limiter, so this run counts against the account's 40/min window like
any other lane. Receipts: <out>/results.json (+ a timestamped suffixed copy if it already
exists — a re-run never clobbers prior evidence).

Usage: run_battery.py --model ID --api-base URL --api-key-file PATH [--alias NAME]
                              [--timeout SEC] [--max-tokens N] [--only id,id] [--out DIR]

Lane defaults are NVIDIA direct (key ~/.api/api_keys/nvidia). The fa-broker paid/free routes
are just another api_base + key file (the broker key at
~/.local/state/free-agents/broker/broker.key).
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # repo root from harness/tournament/
sys.path.insert(0, str(ROOT / "bin"))

import tournament_suite as ts  # noqa: E402

TASKS = ROOT / "config" / "tournament-suite" / "tasks.json"
BASE = "https://integrate.api.nvidia.com/v1"
DEFAULT_TIMEOUT_S = 2400
DEFAULT_MAX_TOKENS = 16384


def suite_sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:8]


def _post_wrapper(api_base):
    """Wrap ts._post so NVIDIA-bound requests take a limiter slot first."""
    orig = ts._post

    def counted(port, payload, timeout_s, api_base_=api_base, api_key=None):
        if api_base_ and "nvidia" in api_base_:
            _acquire()
        return orig(port, payload, timeout_s, api_base_, api_key)

    return counted


def _acquire():
    r = subprocess.run([str(ROOT / "bin" / "rate_limiter.py"),
                        "acquire", "--max-wait", "600"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"run_battery: rate_limiter acquire failed rc={r.returncode}: {(r.stderr or r.stdout)[-300:]}")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description="Run the Stage B tournament battery on one OpenAI-compatible lane")
    ap.add_argument("--model", required=True,
                    help="model id sent to the endpoint (e.g. claude-sonnet on the fa-broker)")
    ap.add_argument("--api-base", default=BASE,
                    help=f"OpenAI-compatible base URL (default: {BASE})")
    ap.add_argument("--api-key-file",
                    default=os.path.expanduser("~/.api_keys/nvidia"),
                    help="file holding the bearer key (default: ~/.api_keys/nvidia)")
    ap.add_argument("--alias", help="run label in output (default: model id basename)")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S,
                    help=f"per-task timeout seconds (default {DEFAULT_TIMEOUT_S})")
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                    help=f"max output tokens per task (default {DEFAULT_MAX_TOKENS})")
    ap.add_argument("--only", help="comma-separated task ids to re-run (default: all 20)")
    ap.add_argument("--out", help="receipt dir (default: alongside this script)")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if not TASKS.is_file():
        sys.exit(f"run_battery: frozen tasks file not found: {TASKS}")
    try:
        with open(a.api_key_file) as f:
            key = f.read().strip()
    except OSError as e:
        sys.exit(f"run_battery: cannot read api-key file {a.api_key_file}: {e}")

    ts._post = _post_wrapper(a.api_base)

    only = [t.strip() for t in a.only.split(",") if t.strip()] if a.only else None
    alias = a.alias or Path(a.model).name
    out = Path(a.out) or Path(__file__).resolve().parent
    out.mkdir(parents=True, exist_ok=True)

    out_path = out / "results.json"
    if out_path.exists():
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        archive = out / f"results-{stamp}.json"
        out_path.rename(archive)  # previous receipt kept; new one takes results.json

    res = ts.run_suite(0, a.model, str(TASKS), timeout_s=a.timeout,
                       max_tokens=a.max_tokens, api_base=a.api_base, api_key=key, only=only)
    out_path.write_text(json.dumps(res, indent=2))

    cats = {}
    for r in res["tasks"]:
        if r["score"] is not None:
            cats.setdefault(r["category"], []).append(r["score"])
    parts = " ".join(f"{c}={sum(v) / len(v):.2f}" for c, v in sorted(cats.items()))
    print(f"{alias}: {parts}  sha {suite_sha(TASKS)}  tasks={len(res['tasks'])}")
    for r in res["tasks"]:
        lat = f"{r['latency_s']:.1f}s" if isinstance(r["latency_s"], (int, float)) else "?"
        print(f"  {r['id']:11s} score={r['score']} status={r['status']:20s} {lat:>9s} out_tok={r['out_tokens']}")
    print(f"receipt: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
