"""A live successor gets the CONTENT that reaches its walled source (12-26 incident).

Two defects stranded a coordinator successor for 4.5 h while peer receipts sat in its walled
source's transcript:
  A. a short revival (a peer message arriving at the walled source) delivered only the
     content-free "keep driving" note;
  B. successor_ctx_tokens counted the raw transcript FILE (3.2 MB -> 800k "tokens"), so every
     re-wall delta failed the fit test, was marked superseded, and the launch it fell through to
     was refused by the one-successor claim -- nothing was delivered at all.
Every assertion reads the inbox FILE the successor's hook reads. tmp roots only.
"""
import json
import os

from tests.test_superseded_notice import (
    SRC, SUCC, FAKE_TOKEN, _wall, _session_file, fl, jlaunch, run, notice)
from tests.test_superseded_notice import DT_SHORT, _iso
from tests import test_lineage_inbox as tli

PROBE_T = "RECEIPT-PROBE-7f3"     # a peer message already written to the source transcript
PROBE_P = "PROMPT-PROBE-9c1"      # the message arriving NOW (hook payload prompt only)
HANDLE = "Incoming messages reached the walled source"


def _user(text):
    """The LIVE shape of a cross-session message record (748a88f9 line 18588, 12-25): isMeta,
    origin.kind "peer", promptSource "system" -- exactly what is_harness_injection drops."""
    return {"type": "user", "sessionId": SRC, "timestamp": _iso(DT_SHORT), "isMeta": True,
            "promptSource": "system",
            "origin": {"kind": "peer", "from": "uds:/tmp/x", "name": "peer", "body": text},
            "message": {"role": "user", "content": text}}


def _revival(tmp_path, records, prompt):
    root = tmp_path / "takeovers"
    tr = tmp_path / "src.jsonl"
    tr.write_text("".join(json.dumps(r) + "\n" for r in records))
    fl.append(root, SRC, {"kind": "wall", "sid": SRC, "key_hint": "AAAA", "tk": "tk-1",
                          "line": 1, "uuid": "w-uuid-1", "ts": _iso(DT_SHORT)})
    jlaunch(root, SRC, "tk-1", SUCC)
    _session_file(tmp_path, os.getpid())                     # the successor is alive
    stdin = json.dumps({"session_id": SRC, "hook_event_name": "UserPromptSubmit",
                        "prompt": prompt, "transcript_path": str(tr)})
    notice(run(tmp_path, stdin, ANTHROPIC_AUTH_TOKEN=FAKE_TOKEN))
    files = sorted((root / "inbox" / SUCC).glob("*.md"))
    assert len(files) == 1, files
    return files[0].read_text()


def _xmsg(probe):
    return (f'Another Claude session sent a message:\n<cross-session-message from="uds:/tmp/x" '
            f'from-name="peer">{probe}</cross-session-message>')


def test_short_revival_forwards_transcript_records_and_the_arriving_prompt(tmp_path):
    body = _revival(tmp_path, [_wall(_iso(DT_SHORT)), _user(_xmsg(PROBE_T))], _xmsg(PROBE_P))
    assert "KEEP DRIVING" in body                            # the role line stays
    assert HANDLE in body
    assert PROBE_T in body and PROBE_P in body


def test_arriving_prompt_already_in_transcript_is_not_duplicated(tmp_path):
    msg = _xmsg(PROBE_P)
    body = _revival(tmp_path, [_wall(_iso(DT_SHORT)), _user(msg)], msg)
    assert body.count(PROBE_P) == 1


def test_short_revival_with_nothing_new_has_no_handle_line(tmp_path):
    body = _revival(tmp_path, [_wall(_iso(DT_SHORT))], "")
    assert "KEEP DRIVING" in body and HANDLE not in body


def test_rewall_delta_carries_live_shape_peer_messages(tmp_path):
    """Defect C: build_delta rendered only non-injection user records, and every live peer
    message is a harness-flagged record, so a re-wall delta could never carry a receipt."""
    tr = tmp_path / "src.jsonl"
    tr.write_text("".join(json.dumps(r) + "\n" for r in
                          [_wall(_iso(DT_SHORT)), _user(_xmsg(PROBE_T))]))
    md, _tok = fl.build_delta({"source": {"session_id": SRC, "transcript_path": str(tr),
                                          "line_count": 1}})
    assert PROBE_T in md and "peer" in md


# --- Defect B: the fit test measures what the model holds, not the file -----------------

def _bulky_successor(home, sid, visible_chars=20_000, bulk_bytes=3_000_000):
    d = home / ".claude" / "projects" / "-tmp-x"
    d.mkdir(parents=True, exist_ok=True)
    recs = [{"type": "user", "message": {"role": "user", "content": "OLD" * 50_000}},
            {"type": "system", "subtype": "compact_boundary"}]
    blob = "b" * 10_000
    n = bulk_bytes // len(blob)
    for _ in range(n):
        recs.append({"type": "api-request-blob", "message": {"role": "user", "content": blob}})
    recs.append({"type": "attachment", "attachment": {"content": blob}})
    recs.append({"type": "user", "message": {"role": "user", "content": "v" * visible_chars}})
    (d / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))


def test_successor_ctx_counts_message_text_after_the_last_compaction(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    _bulky_successor(tmp_path, SUCC)
    ctx = fl.successor_ctx_tokens(SUCC)
    assert 5_000 <= ctx < 50_000, ctx      # ~20k visible chars -> ~5k tokens; never the 800k file


def test_refused_launch_after_a_fit_failure_still_delivers_the_delta(tmp_path, monkeypatch):
    """The 19:39Z / 22:54Z shape: the fit fails, the one-successor claim is already held, so
    the fall-through launch is refused. The delta must still reach the live driver, and the
    journal must not say `superseded` without a launch."""
    pkg, root = tli.make_package(tmp_path, window_tokens=1)      # nothing fits
    sid = pkg.manifest["source"]["session_id"]
    lineage = pkg.manifest.get("lineage_root") or sid
    tli.jwall(root, lineage, sid)
    tli.jlaunch(root, lineage, "tk-older", SUCC)
    tli.session_file(tmp_path, SUCC, os.getpid())                 # live driver
    (root / ".launched").mkdir(parents=True, exist_ok=True)
    (root / ".launched" / sid).write_text("tk-older\n")           # claim held, no resume since
    tli.auto_env(tmp_path, monkeypatch, tmp_path / "sink.jsonl", ledger=tmp_path / "no-ledger")
    tli.ft.main(["auto", pkg.takeover_id])
    files = list((root / "inbox" / SUCC).glob("*.md"))
    assert files, "refused launch stranded the delta: nothing delivered"
    text = files[0].read_text()
    assert "Delta from source" in text and "You are the driver of this lineage" in text
    kinds = [e["kind"] for e in fl.read(root, lineage)]
    assert "superseded" not in kinds, kinds          # nobody was launched: nothing superseded


def test_truncate_delta_keeps_whole_records_and_the_head():
    head = "## Delta from source abcd1234 (records after line 1)\n\nYou are the driver of this lineage: x."
    pad = "z" * 400                                  # 39 x ~830 chars >> the 8000-char floor
    recs = [f"(peer p, line {i})\npara-one-{i} {pad}\n\npara-two-{i} {pad}" for i in range(1, 40)]
    md = head + "\n\n" + "\n\n".join(recs) + "\n"
    out = fl.truncate_delta(md, 2000)
    assert out.startswith("## Delta from source") and "You are the driver" in out
    assert "para-two-39" in out and "older records omitted" in out
    for i in range(1, 40):                           # a kept record is never cut in half
        assert (f"para-one-{i}" in out) == (f"para-two-{i}" in out), i
    assert fl.truncate_delta("", 2000) == ""


def test_truncation_still_works_when_a_peer_name_has_parentheses(tmp_path):
    """A live peer name like "Finish 55's plan (Tasks 6–9)" put a ')' inside the record marker,
    so truncate_delta found no record boundaries and delivered the whole delta untruncated."""
    tr = tmp_path / "src.jsonl"
    recs = [_wall(_iso(DT_SHORT))]
    for i in range(30):
        r = _user(_xmsg(f"MSG-{i} " + "y" * 3000))
        r["origin"]["name"] = "Finish 55's plan (Tasks 6–9)"
        recs.append(r)
    tr.write_text("".join(json.dumps(r) + "\n" for r in recs))
    md, _t = fl.build_delta({"source": {"session_id": SRC, "transcript_path": str(tr),
                                        "line_count": 1}})
    out = fl.truncate_delta(md, 2000)
    assert "older records omitted" in out
    assert "MSG-29" in out and "MSG-0 " not in out          # newest kept, oldest dropped
    assert len(out) < len(md) // 3


def _assistant(text):
    return {"type": "assistant", "sessionId": SRC, "timestamp": _iso(DT_SHORT),
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def test_a_short_tail_entry_never_swallows_the_arriving_prompt(tmp_path):
    """Review 2026-12-28 P2-9: the dedupe `t.strip() in prompt` let any short entry ("ok") that occurs
    inside the arriving prompt drop it. Only the SAME message may dedupe."""
    for short in ("ok", "PROMPT", "-"):
        sub = tmp_path / short.replace("-", "dash")
        sub.mkdir()
        body = _revival(sub, [_wall(_iso(DT_SHORT)), _assistant(short)],
                        f"ok, {PROBE_P} — please handle this")
        assert PROBE_P in body, (short, body)


def test_a_peer_body_equal_to_the_arriving_message_still_dedupes(tmp_path):
    """Control (the case the reverse check existed for): the transcript keeps the peer BODY, the hook
    payload carries the full <cross-session-message> wrapper of the same message."""
    body = _revival(tmp_path, [_wall(_iso(DT_SHORT)), _user(_xmsg(PROBE_P))], _xmsg(PROBE_P))
    assert body.count(PROBE_P) == 1


def test_a_live_peer_record_with_a_bare_origin_body_still_dedupes(tmp_path):
    """The live peer record keeps the BARE body in origin.body (delta_entries reads that first), while
    the hook payload is the full <cross-session-message> wrapper: same message, so it appears once."""
    rec = _user(_xmsg(PROBE_P))
    rec["origin"]["body"] = PROBE_P
    body = _revival(tmp_path, [_wall(_iso(DT_SHORT)), rec], _xmsg(PROBE_P))
    assert body.count(PROBE_P) == 1, body
