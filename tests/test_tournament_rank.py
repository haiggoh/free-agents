"""tournament_rank.py — one ranking over local tournament rows and remote/dispatch rows, checked against the ladder."""
import json, os, subprocess, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import tournament_rank as tr  # noqa: E402

SHA = "s1"


def row(alias, **cats):
    return {"alias": alias, "status": "tested", "suite": {"suite_sha": SHA, "by_category": cats}}


def test_ranks_on_the_categories_every_entry_has_so_a_toolless_transport_is_not_penalised():
    local = row("loc", code=1.0, tools=0.0, reason=0.5)     # ran the tool tasks and failed them
    remote = row("rem", code=0.5, reason=0.5)               # dispatch shape: no tool category at all
    res = tr.rank([local, remote], sha=SHA)
    assert res["categories"] == ["code", "reason"]
    assert [r["alias"] for r in res["ranked"]] == ["loc", "rem"] and res["ranked"][0]["score"] == 0.75


def test_rows_from_another_suite_version_or_without_a_suite_are_excluded_with_a_reason():
    bad = row("old"); bad["suite"]["suite_sha"] = "other"
    res = tr.rank([row("ok", code=1.0), bad, {"alias": "dead", "status": "FAILED_to_start"}], sha=SHA)
    assert [r["alias"] for r in res["ranked"]] == ["ok"]
    assert {e["alias"]: e["reason"] for e in res["excluded"]} == {
        "old": "suite_sha other != frozen s1", "dead": "FAILED_to_start"}


def test_ladder_comparison_flags_big_rank_moves_and_unlisted_challengers():
    rows = [row("a", code=0.2), row("b", code=0.4), row("c", code=0.6), row("d", code=0.8), row("x", code=0.9)]
    res = tr.rank(rows, sha=SHA, ladder=["a", "b", "c", "d"])  # the ladder puts a first; measurement puts it last
    cmp = res["ladder"]
    assert cmp["rho"] == -1.0
    assert {m["id"]: m["delta"] for m in cmp["moves"]} == {"a": 3, "d": -3, "b": 1, "c": -1}
    assert [m["id"] for m in cmp["big_moves"]] == ["a", "d"]       # |delta| >= 2
    assert cmp["challengers"] == ["x"]                              # beats the ladder's measured-top entry


def test_ladder_ids_resolve_through_an_alias_map():
    rows = [row("kat-coder-rapid", code=0.9), row("g", code=0.1)]
    res = tr.rank(rows, sha=SHA, ladder=["g", "local-kat-coder"], alias_map={"local-kat-coder": "kat-coder-rapid"})
    assert {m["id"]: m["delta"] for m in res["ladder"]["moves"]} == {"g": 1, "local-kat-coder": -1}
    assert res["ladder"]["rho"] == -1.0
    unmapped = tr.rank(rows, sha=SHA, ladder=["g", "local-kat-coder"])      # without the map the entry is unmeasured
    assert unmapped["ladder"]["n"] == 1


def test_cli_help_and_missing_file_fail_loudly(tmp_path):
    h = subprocess.run([sys.executable, tr.__file__, "--help"], capture_output=True, text=True)
    assert h.returncode == 0 and "--ladder" in h.stdout
    m = subprocess.run([sys.executable, tr.__file__, str(tmp_path / "nope.json")], capture_output=True, text=True)
    assert m.returncode != 0 and "nope.json" in m.stderr
