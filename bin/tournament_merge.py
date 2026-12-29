#!/usr/bin/env python3
"""tournament_merge.py — splice a targeted re-run (bigger token budget) into the original tournament row.

Usage: tournament_merge.py --base ROW.json --rerun ROW.json --out ROW.json   (each file: one result row or a one-row list)
Only tasks the original recorded as `truncated` (a budget cut-off, not a wrong answer) or `runtime-error`
(a non-result such as a Rapid 504 at its server-side limit) may be replaced; the
re-run must carry the same suite_sha. Each replaced task keeps its original score/status/out_tokens under
`rerun.original` plus the budget used; by_category is recomputed. Anything else exits non-zero naming it.
Env: none. Inputs are never modified.
"""
import argparse, copy, json, sys

# A cut-off (`truncated`) or a NON-result (`runtime-error`: e.g. a Rapid HTTP 504 at its server-side time
# limit) carries no model answer, so a re-run may replace it. `ok`/`wrong` are answers and never are.
REPLACEABLE = ("truncated", "runtime-error")


def merge(base, rerun):
    for name, row in (("base", base), ("rerun", rerun)):
        if not isinstance(row.get("suite"), dict):
            raise ValueError(f"{name} row has no suite (alias={row.get('alias')!r} "
                             f"status={row.get('status')!r}): nothing to splice")
    b_suite, r_suite = base["suite"], rerun["suite"]
    if b_suite["suite_sha"] != r_suite["suite_sha"]:
        raise ValueError(f"suite_sha differs: base {b_suite['suite_sha']} vs rerun {r_suite['suite_sha']}")
    out = copy.deepcopy(base)
    by_id = {t["id"]: t for t in out["suite"]["tasks"]}
    for new in r_suite["tasks"]:
        old = by_id.get(new["id"])
        if old is None:
            raise ValueError(f"rerun task {new['id']} is not in the base result")
        if old["status"] not in REPLACEABLE:
            raise ValueError(f"{new['id']} was {old['status']!r}, not truncated or runtime-error: "
                             f"only a budget cut-off or a non-result may be replaced")
        orig = {"score": old["score"], "status": old["status"], "out_tokens": old["out_tokens"]}
        old.clear()
        old.update(copy.deepcopy(new))
        old["rerun"] = {**rerun.get("rerun_budget", {}), "original": orig}
    cats = {}
    for t in out["suite"]["tasks"]:
        if t["score"] is not None:
            cats.setdefault(t["category"], []).append(t["score"])
    out["suite"]["by_category"] = {c: round(sum(v) / len(v), 4) for c, v in cats.items()}
    return out


def _load(p):
    try:
        d = json.load(open(p))
    except (OSError, ValueError) as e:
        sys.exit(f"tournament_merge: cannot read {p}: {e}")
    return d[0] if isinstance(d, list) else d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True); ap.add_argument("--rerun", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        merged = merge(_load(a.base), _load(a.rerun))
    except ValueError as e:
        sys.exit(f"tournament_merge: {e}")
    json.dump([merged], open(a.out, "w"), indent=2)
    print(f"merged {merged['alias']}: " + " ".join(f"{c}={v:.2f}" for c, v in merged["suite"]["by_category"].items()))


if __name__ == "__main__":
    main()
