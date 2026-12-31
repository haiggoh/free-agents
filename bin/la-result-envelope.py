#!/usr/bin/env python3
"""Post-process captured remote-session.sh stdout into a result envelope (obs 0226).

A headless `claude -p --output-format json` run prints a launcher banner first and the JSON
result as one later line; when the provider closes the stream mid-response the envelope still
says is_error=false / subtype=success and only the RESULT text carries the [free-agents] marker.
This script finds the envelope line, marks that shape structurally, and writes ONLY the
envelope to --result-file so `jq` over the file just works.

Arguments:
  --input CAPTURED    full captured stdout of the run (banner lines + result JSON line)
  --result-file F     write the envelope JSON here, atomically (temp file + rename)
  --child-exit N      the wrapped command's own exit code (default 0)

Exit code: 1 when the envelope is an error — including the provider stream-closed marker —
else the child exit code.
"""
import argparse
import json
import os
import sys
import tempfile

MARKER = "[free-agents] The provider closed this response"


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="captured stdout of the run")
    ap.add_argument("--result-file", required=True, help="write ONLY the envelope JSON here")
    ap.add_argument("--child-exit", type=int, default=0, help="the wrapped command's exit code")
    args = ap.parse_args()

    env = None
    with open(args.input, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict) and ("result" in obj or "subtype" in obj or "is_error" in obj):
                env = obj   # the LAST envelope-looking line is the result
    if env is None:
        print("la-result-envelope: no result envelope line found in --input", file=sys.stderr)
        return args.child_exit

    if not env.get("is_error") and MARKER in str(env.get("result") or ""):
        env["is_error"] = True
        env["subtype"] = "provider_stream_closed"
        print("la-result-envelope: provider closed the stream mid-response — marked "
              "is_error=true, subtype=provider_stream_closed (obs 0226)", file=sys.stderr)

    out_dir = os.path.dirname(os.path.abspath(args.result_file))
    fd, tmp = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(env) + "\n")
    os.replace(tmp, args.result_file)
    return 1 if env.get("is_error") else args.child_exit


if __name__ == "__main__":
    sys.exit(main())
