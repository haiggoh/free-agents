#!/usr/bin/env python3
"""tournament_rank.py — ONE ranking over every result row that carries the frozen suite's sha (local
tournament rows, remote-endpoint rows, dispatch rows), then a check against the curated ladder.

Usage: tournament_rank.py RESULTS.json [RESULTS.json ...] [--ladder config/dispatch-preferences.json]
                          [--map LADDER_ID=ALIAS ...] [--sha SHA] [--json]
Rows are the list tournament-dispatch.py / suite-run.py write ({alias, status, suite:{suite_sha, by_category}}).
Entries are compared on the categories EVERY ranked entry has (a stateless dispatch has no tool category, so
tools drops out for all — nobody is penalised for a transport limit). Score = mean of those categories.
--sha defaults to the sha of the first row; rows from another suite version are excluded with the reason.
--ladder adds: Spearman rho between ladder order and measured order over the entries in both, per-entry rank
moves (|delta| >= 2 is "big"), and challengers (measured entries not on the ladder that beat its measured top).
Advisory only: it never edits the ladder. Env: none.
"""
import argparse, json, os, sys

BIG = 2


def rank(rows, sha=None, ladder=None, alias_map=None):
    sha = sha or next((r["suite"]["suite_sha"] for r in rows if r.get("suite")), None)
    ok, excluded = [], []
    for r in rows:
        s = r.get("suite")
        if not s:
            excluded.append({"alias": r["alias"], "reason": r.get("status", "no suite result")})
        elif s["suite_sha"] != sha:
            excluded.append({"alias": r["alias"], "reason": f"suite_sha {s['suite_sha']} != frozen {sha}"})
        elif not s["by_category"]:
            excluded.append({"alias": r["alias"], "reason": "no scored category"})
        else:
            ok.append(r)
    cats = sorted(set.intersection(*[set(r["suite"]["by_category"]) for r in ok])) if ok else []
    ranked = sorted(({"alias": r["alias"], "score": round(sum(r["suite"]["by_category"][c] for c in cats) / len(cats), 4),
                      "by_category": {c: r["suite"]["by_category"][c] for c in cats}} for r in ok),
                    key=lambda x: -x["score"]) if cats else []
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    out = {"sha": sha, "categories": cats, "ranked": ranked, "excluded": excluded}
    if ladder:
        out["ladder"] = _compare(ranked, ladder, alias_map or {})
    return out


def _compare(ranked, ladder, alias_map):
    pos = {r["alias"]: r["rank"] for r in ranked}
    on = [(i, lid, alias_map.get(lid, lid)) for i, lid in enumerate(ladder) if alias_map.get(lid, lid) in pos]
    measured = sorted(on, key=lambda t: pos[t[2]])
    m_rank = {t[1]: k for k, t in enumerate(measured)}            # 0-based rank among ladder entries
    moves = [{"id": lid, "ladder_pos": k, "measured_pos": m_rank[lid], "delta": m_rank[lid] - k}  # + = measured WORSE than the ladder puts it
             for k, (_, lid, _a) in enumerate(on)]
    n = len(on)
    rho = None if n < 2 else round(1 - 6 * sum(m["delta"] ** 2 for m in moves) / (n * (n * n - 1)), 3)
    top = measured[0][2] if measured else None
    listed = {t[2] for t in on} | {alias_map.get(l, l) for l in ladder}
    return {"n": n, "rho": rho, "moves": sorted(moves, key=lambda m: -abs(m["delta"])),
            "big_moves": [m for m in sorted(moves, key=lambda m: -abs(m["delta"])) if abs(m["delta"]) >= BIG],
            "challengers": [r["alias"] for r in ranked if top and r["alias"] not in listed and r["rank"] < pos[top]]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+", help="results.json files (tournament-dispatch.py / suite-run.py)")
    ap.add_argument("--ladder", help="dispatch-preferences.json: compare the ranking with its `order`")
    ap.add_argument("--map", action="append", default=[], metavar="LADDER_ID=ALIAS",
                    help="ladder entry whose results are filed under a different alias (repeatable)")
    ap.add_argument("--sha", help="frozen suite sha to require (default: the first row's)")
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    a = ap.parse_args(argv)
    rows = []
    for p in a.results:
        try:
            rows += json.load(open(p))
        except (OSError, ValueError) as e:
            sys.exit(f"tournament_rank: cannot read {p}: {e}")
    ladder = [e["id"] for e in json.load(open(a.ladder))["order"]] if a.ladder else None
    amap = dict(x.split("=", 1) for x in a.map)
    res = rank(rows, sha=a.sha, ladder=ladder, alias_map=amap)
    if a.json:
        print(json.dumps(res, indent=2)); return
    print(f"suite {res['sha']}  ranked on: {', '.join(res['categories'])}")
    for r in res["ranked"]:
        print(f"{r['rank']:>3}  {r['score']:.3f}  {r['alias']}  " + " ".join(f"{c}={v:.2f}" for c, v in r["by_category"].items()))
    for e in res["excluded"]:
        print(f"  excluded {e['alias']}: {e['reason']}")
    if "ladder" in res:
        L = res["ladder"]
        print(f"\nladder vs measured ({L['n']} entries in both): Spearman rho = {L['rho']}")
        for m in L["big_moves"]:
            print(f"  MOVE {m['id']}: ladder #{m['ladder_pos'] + 1} -> measured #{m['measured_pos'] + 1} (delta {m['delta']:+d})")
        if L["challengers"]:
            print(f"  challengers (not on the ladder, beat its measured top): {', '.join(L['challengers'])}")


if __name__ == "__main__":
    main()
