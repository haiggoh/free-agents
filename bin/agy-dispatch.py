#!/usr/bin/env python3
"""agy-dispatch.py — one dispatch through Google's agy CLI (the login lane; Plan A Task 2).

Runs `<agy> --sandbox --model <id> --print-timeout <t>s --output-format json --print=<prompt>`
from a fresh empty temp dir (Step 1 decision: stdin stream-json was rejected by agy — it
requires an "event" field — so prompts go on the command line, refused above 100,000 bytes),
parses the JSON envelope and writes the answer to <outdir>/output.txt. Never reads agy's
credential files; availability comes from `agy usage` (agy_client).

Exit codes: 0 answer written · 2 usage error · 3 agy unavailable (not installed, invalid
AGY_BIN, not signed in, not eligible, check unreachable) · 5 dispatch failed (timeout,
non-SUCCESS, empty, prompt too large). Failures print a one-line redacted verdict starting
"✖ AGY" on stderr.

Usage: agy-dispatch.py --model ID --prompt-file PATH --outdir DIR [--timeout S]
Env: AGY_BIN (agy binary override), PATH.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agy_client as ac  # noqa: E402

PROMPT_LIMIT = 100_000
UNAVAILABLE_REASONS = {
    "not_installed": "not installed (brew install --cask antigravity-cli)",
    "not_signed_in": "not signed in (csl → API Keys → Antigravity)",
    "not_eligible": "account not eligible (verify your Google account in the browser)",
    "unreachable": "unreachable (the usage check failed)",
}


def _verdict(msg: str) -> None:
    print(f"✖ AGY {ac.redact(msg)}", file=sys.stderr)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Run one dispatch through the agy CLI (Google login lane).")
    p.add_argument("--model", required=True, help="agy model id, e.g. gemini-4-hydrogen-high")
    p.add_argument("--prompt-file", required=True, help="file holding the prompt text")
    p.add_argument("--outdir", required=True, help="directory for output.txt")
    p.add_argument("--timeout", type=float, default=300.0,
                   help="seconds before the dispatch fails (default 300)")
    args = p.parse_args(argv)
    env = os.environ

    try:
        bin_path = ac.agy_bin(env)
    except ValueError as exc:
        _verdict(str(exc))
        return 3
    if bin_path is None:
        _verdict(UNAVAILABLE_REASONS["not_installed"])
        return 3
    status = ac.usage(env)
    if status.state != "ready":
        _verdict(UNAVAILABLE_REASONS.get(status.state, status.detail or "unavailable"))
        return 3

    try:
        with open(args.prompt_file, "rb") as f:
            prompt_bytes = f.read()
    except OSError as exc:
        _verdict(f"cannot read prompt file: {exc}")
        return 5
    if len(prompt_bytes) > PROMPT_LIMIT:
        _verdict(f"prompt too large for the command line "
                 f"({len(prompt_bytes)} bytes > {PROMPT_LIMIT})")
        return 5
    prompt = prompt_bytes.decode("utf-8", errors="replace")

    cmd = [bin_path, "--sandbox", "--model", args.model,
           "--print-timeout", f"{int(max(args.timeout, 1))}s",
           "--output-format", "json", f"--print={prompt}"]
    try:
        with tempfile.TemporaryDirectory(prefix="agy-dispatch-") as td:
            proc = subprocess.run(cmd, cwd=td, env=dict(env), capture_output=True,
                                  text=True, timeout=args.timeout + 1.0)
    except subprocess.TimeoutExpired:
        _verdict(f"dispatch timed out after {args.timeout:.0f}s")
        return 5
    except OSError as exc:
        _verdict(ac.redact(str(exc)))
        return 5

    try:
        answer = ac.parse_envelope(proc.stdout)
    except ac.AgyError as exc:
        _verdict(str(exc))
        return 5

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "output.txt"), "w", encoding="utf-8") as f:
        f.write(answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
