"""Stage B graded suite (bin/tournament_suite.py) — graders, runner and perf probe against a fake server."""
import hashlib, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import tournament_suite as ts  # noqa: E402

CODE_TASK = {"id": "code-x", "category": "code", "grader": {"type": "pytest", "entry": "solution.py", "tests":
    "from solution import add\n"
    "def test_a(): assert add(1, 2) == 3\n"
    "def test_b(): assert add(-1, 1) == 0\n"
    "def test_c(): assert add(0, 0) == 0\n"
    "def test_d(): assert add(2, 2) == 4\n"}}
GOOD = "def add(a, b):\n    return a + b\n"


def test_grade_strips_think_tags():
    t = {"id": "r", "category": "reason", "grader": {"type": "exact", "expected": "42"}}
    assert ts.grade(t, "<think>maybe ANSWER: 41</think>\nSo.\nANSWER: 42") == (1.0, "ok")
    # a template that opens thinking in the prompt leaves only a closing tag in the output
    assert ts.grade(t, "ANSWER: 41 hmm\n</think>\nANSWER: 42") == (1.0, "ok")
    # an answer that PRECEDES a trailing think block survives (the close-tag split alone would drop it)
    assert ts.grade(t, "ANSWER: 42\n<think>double-checking</think>") == (1.0, "ok")
    # no credit for a value that appears only while thinking
    needle = {"id": "l", "category": "longctx", "grader": {"type": "contains", "expected": ["7731"]}}
    assert ts.grade(needle, "<think>the code might be 7731</think>I could not find it.") == (0.0, "wrong")
    # a draft object inside the thinking must not be graded instead of the answer
    j = {"id": "e", "category": "extract", "grader": {"type": "json_exact", "expected": {"a": 1}}}
    assert ts.grade(j, '<think>draft {"a": 2}</think>{"a": 1}') == (1.0, "ok")


def test_grade_accepts_fenced_and_bare():
    t = {"id": "e", "category": "extract", "grader": {"type": "json_exact", "expected": {"a": 1, "b": None}}}
    assert ts.grade(t, '```json\n{"a": 1, "b": null}\n```') == (1.0, "ok")
    assert ts.grade(t, 'Here it is: {"a": 1, "b": null}') == (1.0, "ok")
    assert ts.grade(t, '{"a": 2, "b": null}') == (0.5, "wrong")
    assert ts.grade(t, "no json here") == (0.0, "parse-error")
    # nested expected objects match as a SUBSET: ungraded free-text siblings (item.description) are ignored
    n = {"id": "n", "category": "extract", "grader": {"type": "json_exact",
         "expected": {"item": {"quantity": 55, "unit_price": 410.0}, "fee": 350.0}}}
    assert ts.grade(n, '{"item": {"description": "racks", "quantity": 55, "unit_price": 410}, "fee": 350}') == (1.0, "ok")
    assert ts.grade(n, '{"quantity": 55, "unit_price": 410.0, "fee": 350.0}') == (0.5, "wrong")  # flattened = wrong
    assert ts.grade(n, '{"item": {"quantity": 50, "unit_price": 410.0}, "fee": 350.0}') == (0.5, "wrong")
    assert ts.grade(CODE_TASK, f"```python\n{GOOD}```")[0] == 1.0
    assert ts.grade(CODE_TASK, GOOD)[0] == 1.0


def test_code_grader_counts_hidden_tests():
    assert ts.grade(CODE_TASK, GOOD) == (1.0, "ok")
    one_bug = "def add(a, b):\n    return a + b if a >= 0 else 99\n"
    assert ts.grade(CODE_TASK, one_bug) == (0.75, "wrong")
    assert ts.grade(CODE_TASK, "def add(a, b) return a+b") == (0.0, "parse-error")
    assert ts.grade(CODE_TASK, "def other(a, b):\n    return a + b\n") == (0.0, "wrong")  # a model failure


def test_exact_grader_needs_answer_line():
    t = {"id": "r", "category": "reason", "grader": {"type": "exact", "expected": "Blue"}}
    assert ts.grade(t, "ANSWER: blue.") == (1.0, "ok")
    assert ts.grade(t, "It is blue") == (0.0, "parse-error")
    assert ts.grade(t, "ANSWER: red") == (0.0, "wrong")


def test_tool_chain_grader():
    t = {"id": "t", "category": "tools", "grader": {"type": "tool_chain", "order": "sequential",
         "expected_calls": [{"name": "a", "args": {"x": 1}}, {"name": "b", "args": {"y": "z"}}],
         "final_answer_contains": ["17"]}}
    good = [{"name": "a", "args": {"x": 1}}, {"name": "b", "args": {"y": "z"}}]
    assert ts.grade(t, "it is 17", calls=good) == (1.0, "ok")
    assert ts.grade(t, "it is 17", calls=list(reversed(good))) == (0.5, "wrong")
    assert ts.grade(t, "it is 16", calls=good) == (0.5, "wrong")
    t["grader"]["order"] = "any"
    assert ts.grade(t, "17", calls=list(reversed(good))) == (1.0, "ok")


def test_tool_chain_enforces_max_calls():
    # the frozen suites' max_calls is a claimed contract — the grader ignored it until the
    # 0.99.0 pre-ship review flagged it (over-calling scored 1.0)
    t = {"id": "t", "category": "tools", "grader": {"type": "tool_chain", "order": "any",
         "expected_calls": [{"name": "a", "args": {}}, {"name": "b", "args": {}}, {"name": "c", "args": {}}],
         "max_calls": 3, "final_answer_contains": ["17"]}}
    ok3 = [{"name": "a", "args": {}}, {"name": "b", "args": {}}, {"name": "c", "args": {}}]
    over = ok3 + [{"name": "a", "args": {}}]
    assert ts.grade(t, "17", calls=ok3) == (1.0, "ok")
    assert ts.grade(t, "17", calls=over) == (0.5, "wrong")   # 4 calls > max_calls 3
    del t["grader"]["max_calls"]
    assert ts.grade(t, "17", calls=over) == (1.0, "ok")      # no cap claimed -> no cap enforced


def test_tool_chain_enforces_final_answer_exact():
    # final_answer_exact is stricter than contains: "TK-12" contains "TK-1" but is not it
    t = {"id": "t", "category": "tools", "grader": {"type": "tool_chain", "order": "sequential",
         "expected_calls": [{"name": "a", "args": {}}], "max_calls": 1,
         "final_answer_contains": ["TK-1"], "final_answer_exact": "TK-1"}}
    assert ts.grade(t, "FINAL: TK-1", calls=[{"name": "a", "args": {}}]) == (1.0, "ok")
    assert ts.grade(t, "FINAL: TK-12", calls=[{"name": "a", "args": {}}]) == (0.5, "wrong")
    assert ts.grade(t, "no final line", calls=[{"name": "a", "args": {}}]) == (0.5, "wrong")


def test_suite_sha_is_file_sha256(tmp_path):
    p = tmp_path / "tasks.json"
    p.write_text(json.dumps([]))
    assert ts.suite_sha(str(p)) == hashlib.sha256(p.read_bytes()).hexdigest()


def test_longctx_prompt_is_deterministic_and_sized():
    spec = {"ctx_tokens": 4096, "needles": ["The vault code is 7731."], "question": "What is the vault code?"}
    a, b = ts.build_longctx_prompt(spec), ts.build_longctx_prompt(spec)
    assert a == b and "7731" in a and "What is the vault code?" in a
    assert 3500 * 4 <= len(a) <= 4600 * 4


# --- fake OpenAI-compatible server ---------------------------------------------------------------
class Fake:
    hang_on = None          # task prompt substring that makes the server hang
    fail_from_chars = None  # perf: error when the prompt is at least this long
    reply = "ANSWER: 42"
    seen = []               # every non-stream request body
    auth = []               # the Authorization header of every non-stream request
    script = None           # list of canned /chat/completions message dicts, served in order
    chunks, pace = ["a", "b", "c", "d"], 0.0  # streamed deltas and the pause between them


def _handler():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = body["messages"][-1]["content"]
            if Fake.hang_on and Fake.hang_on in text:
                time.sleep(5)
                return
            if Fake.fail_from_chars and len(text) >= Fake.fail_from_chars:
                self.send_response(500); self.end_headers(); self.wfile.write(b"{}"); return
            if body.get("stream"):
                self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
                for i, w in enumerate(Fake.chunks):
                    if i and Fake.pace:
                        self.wfile.flush(); time.sleep(Fake.pace)
                    self.wfile.write(f'data: {json.dumps({"choices": [{"delta": {"content": w}}]})}\n\n'.encode())
                self.wfile.write(b"data: [DONE]\n\n")
                return
            Fake.seen.append(body); Fake.auth.append(self.headers.get("Authorization"))
            msg = Fake.script.pop(0) if Fake.script else {"content": Fake.reply}
            msg = dict(msg); finish = msg.pop("finish_reason", "stop")
            out = {"choices": [{"message": msg, "finish_reason": finish}],
                   "usage": {"completion_tokens": 3}}
            raw = json.dumps(out).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    return H


@pytest.fixture
def server():
    Fake.hang_on = Fake.fail_from_chars = Fake.script = None
    Fake.chunks, Fake.pace, Fake.reply, Fake.seen, Fake.auth = ["a", "b", "c", "d"], 0.0, "ANSWER: 42", [], []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _handler())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_timeout_recorded_and_next_task_runs(server, tmp_path):
    tasks = [{"id": "r1", "category": "reason", "prompt": "HANG please", "grader": {"type": "exact", "expected": "42"}},
             {"id": "r2", "category": "reason", "prompt": "fine", "grader": {"type": "exact", "expected": "42"}}]
    p = tmp_path / "tasks.json"; p.write_text(json.dumps(tasks))
    Fake.hang_on = "HANG"
    res = ts.run_suite(server, "m", str(p), timeout_s=1)
    by = {t["id"]: t for t in res["tasks"]}
    assert by["r1"]["status"] == "timeout" and by["r1"]["score"] == 0.0
    assert by["r2"]["status"] == "ok" and by["r2"]["score"] == 1.0
    assert res["suite_sha"] == ts.suite_sha(str(p))
    assert res["by_category"] == {"reason": 0.5}


def test_perf_probe_stops_at_first_failing_size(server):
    Fake.fail_from_chars = 16384 * 3  # 4K prompt fine, 16K prompt errors
    rows = ts.perf_probe(server, "m", os.getpid(), sizes=(4096, 16384, 32768))
    assert [r["ctx"] for r in rows] == [4096, 16384]
    assert rows[0]["status"] == "ok" and rows[0]["ttft_s"] is not None and rows[0]["peak_mem_gb"] > 0
    assert rows[0]["peak_wired_sys_gb"] > 0  # MLX weights live in wired memory, which RSS does not show
    assert rows[1]["status"].startswith("error")


def test_perf_probe_decode_rate_counts_intervals_not_chunks(server):
    Fake.chunks, Fake.pace = ["a", "b"], 0.2  # 1 interval of 0.2 s = 5 tok/s; counting chunks would say 10
    row = ts.perf_probe(server, "m", os.getpid(), sizes=(4096,))[0]
    assert 3.0 < row["decode_tok_s"] <= 5.5, row


def test_tool_loop_threads_results_and_grades_the_chain(server, tmp_path):
    task = {"id": "t", "category": "tools", "prompt": "who is alice?",
            "tools": [{"type": "function", "function": {"name": "get_user", "parameters": {"type": "object"}}}],
            "tool_results": [{"name": "get_user", "args": {"id": 7}, "result": {"city": "Oslo"}}],
            "grader": {"type": "tool_chain", "order": "sequential", "final_answer_contains": ["oslo"],
                       "expected_calls": [{"name": "get_user", "args": {"id": 7}}]}}
    p = tmp_path / "tasks.json"; p.write_text(json.dumps([task]))
    Fake.script = [{"content": None, "tool_calls": [{"id": "c1", "function": {"name": "get_user", "arguments": '{"id": 7}'}}]},
                   {"content": "She lives in Oslo."}]
    row = ts.run_suite(server, "m", str(p))["tasks"][0]
    assert (row["score"], row["status"]) == (1.0, "ok") and row["calls"] == [{"name": "get_user", "args": {"id": 7}}]
    # the tool result reached the model on turn 2 — a broken _lookup would send an error instead
    tool_msgs = [m for m in Fake.seen[-1]["messages"] if m["role"] == "tool"]
    assert json.loads(tool_msgs[0]["content"]) == {"city": "Oslo"}


def test_tool_loop_serves_duplicate_calls_in_order(server, tmp_path):
    """v2 tools-03 (found 2026-12-21 while preparing its blind solve): the task's design is a
    repeated IDENTICAL poll (STARTED, then DONE+token), but _lookup's first-match semantics
    served STARTED forever — the DONE entry was unreachable data, so the key (submit TK-445)
    was unsatisfiable and no model could score above 0.5. Identical repeated calls must walk
    the matching entries in order; extra repeats clamp to the last (idempotent)."""
    task = {"id": "t", "category": "tools", "prompt": "run job j1 to completion",
            "tools": [{"type": "function", "function": {"name": "job", "parameters": {"type": "object"}}}],
            "tool_results": [
                {"name": "job", "args": {"id": "j1"}, "result": {"status": "STARTED"}},
                {"name": "job", "args": {"id": "j1"}, "result": {"status": "DONE", "token": "TK-1"}}],
            "grader": {"type": "tool_chain", "order": "sequential",
                       "expected_calls": [{"name": "job", "args": {"id": "j1"}},
                                          {"name": "job", "args": {"id": "j1"}}],
                       "final_answer_contains": ["TK-1"]}}
    p = tmp_path / "tasks.json"; p.write_text(json.dumps([task]))
    Fake.script = [{"content": None, "tool_calls": [{"id": "c1", "function": {"name": "job", "arguments": '{"id": "j1"}'}}]},
                   {"content": None, "tool_calls": [{"id": "c2", "function": {"name": "job", "arguments": '{"id": "j1"}'}}]},
                   {"content": "Done with token TK-1."}]
    row = ts.run_suite(server, "m", str(p))["tasks"][0]
    assert (row["score"], row["status"]) == (1.0, "ok"), row
    # Each request carries the accumulated history: turn 2 saw STARTED; turn 3's tool
    # messages are [STARTED, DONE+token] — the second identical poll got the SECOND entry.
    # Under first-match semantics both polls saw STARTED and DONE was unreachable data.
    per_turn = [[json.loads(m["content"]) for m in turn["messages"] if m["role"] == "tool"]
                for turn in Fake.seen[-2:]]
    assert per_turn[0] == [{"status": "STARTED"}], per_turn
    assert per_turn[1] == [{"status": "STARTED"}, {"status": "DONE", "token": "TK-1"}], per_turn


def test_lookup_without_cursor_keeps_first_match():
    # No duplicate (name,args) entry exists in any v1 task, and _lookup's only caller passes a
    # cursor since 2026-12-21 — but the 2-arg call keeps the historical first-match behavior
    # for any external caller, so v1 rows and replays are untouched by the cursor change.
    task = {"tool_results": [
        {"name": "job", "args": {"id": "j1"}, "result": {"status": "STARTED"}},
        {"name": "job", "args": {"id": "j1"}, "result": {"status": "DONE"}}]}
    assert ts._lookup(task, "job", {"id": "j1"}) == {"status": "STARTED"}
    assert ts._lookup(task, "job", {"id": "j1"}) == {"status": "STARTED"}


def test_lookup_cursor_walks_and_clamps():
    # A model that keeps polling after DONE (the 80B's measured failure mode) must get the
    # last entry again, never an IndexError from walking past the list.
    task = {"tool_results": [
        {"name": "job", "args": {"id": "j1"}, "result": {"status": "STARTED"}},
        {"name": "job", "args": {"id": "j1"}, "result": {"status": "DONE", "token": "TK-1"}}]}
    cursor = {}
    assert ts._lookup(task, "job", {"id": "j1"}, cursor) == {"status": "STARTED"}
    assert ts._lookup(task, "job", {"id": "j1"}, cursor) == {"status": "DONE", "token": "TK-1"}
    assert ts._lookup(task, "job", {"id": "j1"}, cursor) == {"status": "DONE", "token": "TK-1"}


def test_run_suite_rows_keep_full_raw_output(server, tmp_path):
    t = {"id": "r", "category": "reason", "prompt": "p", "grader": {"type": "exact", "expected": "42"}}
    p = tmp_path / "tasks.json"; p.write_text(json.dumps([t]))
    Fake.reply = "x" * 9000 + "\nANSWER: 42"
    row = ts.run_suite(server, "m", str(p))["tasks"][0]
    assert {"latency_s", "out_tokens", "raw", "calls"} <= set(row) and len(row["raw"]) == len(Fake.reply)


def test_json_exact_ignores_case_and_padding_of_strings():
    t = {"id": "e", "category": "extract", "grader": {"type": "json_exact", "expected": {"sev": "SEV-2", "n": 3}}}
    assert ts.grade(t, '{"sev": " sev-2 ", "n": 3}') == (1.0, "ok")
    assert ts.grade(t, '{"sev": "SEV-3", "n": 3}') == (0.5, "wrong")


# --- the FROZEN task file itself (a change here is a new suite identity: update FROZEN_SHA on purpose) ------
TASKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "tournament-suite", "tasks.json")
REFS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "tournament-reference")
FROZEN_SHA = "c816c7cba98559424c5b4d7bf9782236f20e58c1c93acd2fe0c560bc61b768d2"


def test_frozen_task_file_shape_and_sha():
    tasks = json.load(open(TASKS))
    assert ts.suite_sha(TASKS) == FROZEN_SHA
    assert len({t["id"] for t in tasks}) == 20
    cats = {}
    for t in tasks:
        cats[t["category"]] = cats.get(t["category"], 0) + 1
    assert cats == {c: 4 for c in ("code", "tools", "extract", "longctx", "reason")}


# Answer keys written down INDEPENDENTLY of tasks.json (hand/simulation-verified 2026-12-13/15), so a corrupted
# key in the file cannot also corrupt the "known-good" reply that is meant to catch it.
GOLDEN = {
    "extract-01": {
        "date": "2024-02-14",
        "time": "15:30",
        "room": "Room 405",
        "duration_minutes": 45
    },
    "extract-02": {
        "vendor": {
            "name": "Apex Rack Systems",
            "id": "VEN-104"
        },
        "shipping_fee": 350.0,
        "tax_rate": 0.0,
        "tracking_number": None,
        "item": {
            "quantity": 55,
            "unit_price": 410.0
        }
    },
    "extract-03": {
        "incident_id": "INC-5519",
        "service": "checkout-service",
        "region": "us-east-1",
        "final_severity": "SEV-2",
        "rollback_version": "v4.11.8",
        "status": "RESOLVED",
        "post_mortem_url": None,
    },
    "extract-04": {
        "source_ip": "198.51.100.44",
        "source_port": 54322,
        "destination_ip": "10.0.12.8",
        "destination_port": 443,
        "origin_country_code": "PL",
        "final_action": "dropped",
        "active_rule_id": "SEC-OVERRIDE-33",
        "bytes_transferred": 4892,
        "cve_id": None,
    },
    "longctx-01": [
        "7731"
    ],
    "longctx-02": [
        "Okafor"
    ],
    "longctx-03": [
        "03:40"
    ],
    "longctx-04": [
        "Varga"
    ],
    "reason-01": "Blue",
    "reason-02": "36",
    "reason-03": "101",
    "reason-04": "19"
}


def _good_and_bad(t):
    """A known-correct and a known-wrong model reply built from the GOLDEN keys, never the file's own."""
    assert t["grader"]["expected"] == GOLDEN[t["id"]], f"{t['id']}: answer key in tasks.json differs from GOLDEN"
    g = dict(t["grader"], expected=GOLDEN[t["id"]])
    if g["type"] == "exact":
        return f"ANSWER: {g['expected']}", "ANSWER: zzz-wrong"
    if g["type"] == "contains":
        return " ".join(g["expected"]), "no idea"
    if g["type"] == "json_exact":
        return json.dumps(g["expected"]), json.dumps({k: "zzz-wrong" for k in g["expected"]})
    raise AssertionError(g["type"])


def test_every_frozen_grader_is_two_sided():
    for t in json.load(open(TASKS)):
        if t["grader"]["type"] == "pytest":
            ref = open(os.path.join(REFS, t["id"] + ".py")).read()
            assert ts.grade(t, f"```python\n{ref}```") == (1.0, "ok"), t["id"]
            assert ts.grade(t, "def nothing():\n    pass\n")[0] == 0.0, t["id"]
        elif t["grader"]["type"] == "tool_chain":
            g = t["grader"]
            calls = [{"name": c["name"], "args": c["args"]} for c in g["expected_calls"]]
            assert ts.grade(t, " ".join(g["final_answer_contains"]), calls=calls) == (1.0, "ok"), t["id"]
            assert ts.grade(t, "no idea", calls=[])[0] == 0.0, t["id"]
        else:
            good, bad = _good_and_bad(t)
            assert ts.grade(t, good) == (1.0, "ok"), t["id"]
            assert ts.grade(t, bad)[0] == 0.0, t["id"]


def test_reason_03_is_decided_by_the_fault_clause():
    # at cycle 7 a counter that ignores the stuck-at fault reads 111; only fault-aware reasoning gives 101
    t = next(t for t in json.load(open(TASKS)) if t["id"] == "reason-03")
    assert "cycle 7" in t["prompt"]
    assert ts.grade(t, "ANSWER: 111") == (0.0, "wrong") and ts.grade(t, "ANSWER: 101") == (1.0, "ok")


def test_perf_repeated_reports_median_range_and_keeps_every_sample(monkeypatch):
    runs = iter([[{"ctx": 4096, "ttft_s": 2.0, "decode_tok_s": 10.0, "peak_mem_gb": 8.0, "peak_wired_sys_gb": 30.0, "status": "ok"},
                  {"ctx": 16384, "ttft_s": 9.0, "decode_tok_s": 6.0, "peak_mem_gb": 8.0, "peak_wired_sys_gb": 31.0, "status": "ok"}],
                 [{"ctx": 4096, "ttft_s": 3.0, "decode_tok_s": 14.0, "peak_mem_gb": 8.0, "peak_wired_sys_gb": 32.0, "status": "ok"},
                  {"ctx": 16384, "ttft_s": 8.0, "decode_tok_s": 7.0, "peak_mem_gb": 8.0, "peak_wired_sys_gb": 31.0, "status": "ok"}],
                 [{"ctx": 4096, "ttft_s": 2.5, "decode_tok_s": 12.0, "peak_mem_gb": 8.0, "peak_wired_sys_gb": 30.5, "status": "ok"},
                  {"ctx": 16384, "ttft_s": 10.0, "decode_tok_s": 5.0, "peak_mem_gb": 8.0, "peak_wired_sys_gb": 31.5, "status": "error: boom"}]])
    monkeypatch.setattr(ts, "perf_probe", lambda *a, **k: next(runs))
    monkeypatch.setattr(ts.os, "getloadavg", lambda: (1.5, 1.0, 1.0))
    rows = ts.perf_probe_repeated(1, "m", 2, runs=3)
    r4, r16 = rows
    assert (r4["decode_tok_s"], r4["decode_range"], r4["ttft_s"], r4["ttft_range"]) == (12.0, [10.0, 14.0], 2.5, [2.0, 3.0])
    assert r4["peak_wired_sys_gb"] == 32.0 and r4["runs"] == 3 and r4["status"] == "ok"
    assert [s["decode_tok_s"] for s in r4["samples"]] == [10.0, 14.0, 12.0] and r4["load_avg_1m"] == [1.5, 1.5, 1.5]
    # one failing run at a size makes that size 'error' (a flaky size must not read as healthy), medians use the ok runs
    assert r16["status"] == "error: boom" and r16["decode_tok_s"] == 6.5 and r16["runs"] == 3


def test_token_cut_off_is_recorded_as_truncated_not_as_a_wrong_answer(server, tmp_path):
    # a thinking model cut off at max_tokens mid-reasoning is a budget finding, not a reasoning failure
    t = {"id": "r", "category": "reason", "prompt": "p", "grader": {"type": "exact", "expected": "42"}}
    p = tmp_path / "tasks.json"; p.write_text(json.dumps([t]))
    Fake.script = [{"content": "<think>still thinking about it", "finish_reason": "length"}]
    row = ts.run_suite(server, "m", str(p))["tasks"][0]
    assert (row["score"], row["status"]) == (0.0, "truncated")
    Fake.script = [{"content": "ANSWER: 42", "finish_reason": "length"}]  # cut right after a correct answer: still credited
    assert ts.run_suite(server, "m", str(p))["tasks"][0]["status"] == "ok"


# --- one suite, any transport: remote OpenAI-compatible endpoints and the real dispatch path ----------------
def _one_task_file(tmp_path, tools=False):
    t = {"id": "r1", "category": "reason", "prompt": "p", "grader": {"type": "exact", "expected": "42"}}
    u = {"id": "t1", "category": "tools", "prompt": "q", "tools": [{"type": "function", "function": {"name": "f"}}],
         "grader": {"type": "tool_chain", "expected_calls": [], "final_answer_contains": ["x"]}}
    p = tmp_path / "tasks.json"; p.write_text(json.dumps([t, u] if tools else [t]))
    return str(p)


def test_run_suite_can_target_a_remote_openai_compatible_base_with_a_key(server, tmp_path):
    res = ts.run_suite(None, "remote-model", _one_task_file(tmp_path), api_base=f"http://127.0.0.1:{server}/v1",
                       api_key="sk-test")
    assert res["tasks"][0]["status"] == "ok" and Fake.auth == ["Bearer sk-test"]
    assert Fake.seen[0]["model"] == "remote-model"


def test_dispatch_transport_runs_stateless_tasks_and_skips_tool_tasks_out_of_the_ranking(tmp_path):
    asked = []
    def ask(prompt, max_tokens, timeout_s):
        asked.append(prompt); return "ANSWER: 42"
    res = ts.run_suite(None, "entry-x", _one_task_file(tmp_path, tools=True), ask=ask)
    by = {r["id"]: r for r in res["tasks"]}
    assert by["r1"]["status"] == "ok" and by["t1"]["status"] == "skipped-needs-tools" and asked == ["p"]
    assert res["by_category"] == {"reason": 1.0}  # a skipped task is absent, never a zero
    assert res["suite_sha"] == ts.suite_sha(_one_task_file(tmp_path, tools=True))


def test_dispatch_ask_goes_through_the_real_dispatch_entry_of_the_named_ladder_entry(monkeypatch):
    got = {}
    class Mod:
        @staticmethod
        def dispatch_entry(entry, prompt, env, **kw):
            got.update(entry=entry["id"], prompt=prompt, kw=kw); return "ANSWER: 7"
    monkeypatch.setattr(ts, "_load_dispatch_tool", lambda: Mod)
    ask = ts.dispatch_ask("nvidia-glm-5.3-flash")  # NOT the first ladder entry: first-entry fallback must fail
    assert ask("hello", 4096, 77) == "ANSWER: 7"
    assert got["entry"] == "nvidia-glm-5.3-flash" and got["prompt"] == "hello" and got["kw"]["timeout_s"] == 77
    with pytest.raises(SystemExit, match="no-such-entry"):
        ts.dispatch_ask("no-such-entry")


def _suite_run():
    import importlib.util
    spec = importlib.util.spec_from_file_location("suite_run", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "suite-run.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def test_suite_run_endpoint_writes_rows_the_ranker_reads(server, tmp_path, monkeypatch):
    sr = _suite_run()
    task_file = _one_task_file(tmp_path)
    monkeypatch.setattr(sr, "TASKS", task_file)
    key = tmp_path / "key"; key.write_text("sk-file\n")
    sr.main(["--via", "endpoint", "--api-base", f"http://127.0.0.1:{server}/v1", "--model", "m", "--alias", "remote-x",
             "--key-file", str(key), "--out", str(tmp_path / "out")])
    rows = json.load(open(tmp_path / "out" / "results.json"))
    assert rows[0]["alias"] == "remote-x" and rows[0]["suite"]["suite_sha"] == ts.suite_sha(task_file)
    assert rows[0]["suite"]["by_category"] == {"reason": 1.0} and Fake.auth == ["Bearer sk-file"]
    import tournament_rank as tr
    assert tr.rank(rows)["ranked"][0]["alias"] == "remote-x"


def test_suite_run_fails_loudly_on_unknown_entry_and_missing_key_file(tmp_path):
    sr = _suite_run()
    with pytest.raises(SystemExit, match="nope-entry"):
        sr.main(["--via", "dispatch", "--entry", "nope-entry", "--out", str(tmp_path)])
    with pytest.raises(SystemExit, match="no-such-key"):
        sr.main(["--via", "endpoint", "--api-base", "http://x/v1", "--model", "m", "--alias", "a",
                 "--key-file", str(tmp_path / "no-such-key")])


def test_run_suite_only_runs_the_named_task_ids(server, tmp_path):
    tasks = [{"id": f"r{i}", "category": "reason", "prompt": f"p{i}", "grader": {"type": "exact", "expected": "42"}} for i in (1, 2, 3)]
    p = tmp_path / "tasks.json"; p.write_text(json.dumps(tasks))
    res = ts.run_suite(server, "m", str(p), only={"r2"})
    assert [r["id"] for r in res["tasks"]] == ["r2"] and [b["messages"][-1]["content"] for b in Fake.seen] == ["p2"]
    assert res["suite_sha"] == ts.suite_sha(str(p))           # same suite identity, a subset of its tasks
    with pytest.raises(SystemExit, match="r9"):                # a typo must not silently run nothing
        ts.run_suite(server, "m", str(p), only={"r9"})


def test_code_grader_still_grades_when_the_running_python_lacks_pytest(monkeypatch, tmp_path):
    """Measured: _grade_pytest shells out to sys.executable -m pytest; under a bare python3 without
    pytest every code task silently scored 0.0 'wrong' — a harness fault reading as a model one.
    The grader must resolve a command that can actually run pytest."""
    t = {"id": "c-x", "category": "code", "grader": {"type": "pytest", "entry": "solution.py",
         "tests": "from solution import f\n\ndef test_ok():\n    assert f() == 1\n"}}
    monkeypatch.delenv("FA_PYTEST_PYTHON", raising=False)
    # A stub interpreter that CANNOT run pytest, built here — not a measured fact about some installed python3
    # (the Homebrew python3 on this machine gained pytest 9.1.1; the old premise stopped holding and the
    # mutant "drop the PATH fallback" then survived, found by an independent mutation rerun 2026-12-19).
    stub = tmp_path / "python-without-pytest"
    stub.write_text("#!/bin/sh\necho 'No module named pytest' >&2\nexit 1\n")
    stub.chmod(0o755)
    # ...and a PATH pytest that works, built here too: the machine's own PATH pytest may itself be broken
    # (see the next test), so this test must not lean on it.
    real_python = ts.sys.executable
    bindir = tmp_path / "bin"
    bindir.mkdir()
    good = bindir / "pytest"
    good.write_text(f'#!/bin/sh\nexec "{real_python}" -m pytest "$@"\n')
    good.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(ts.sys, "executable", str(stub))
    score, status = ts.grade(t, "```python\ndef f():\n    return 1\n```\n")
    assert score == 1.0 and status == "ok", (score, status)


def test_a_broken_path_pytest_is_skipped_for_one_that_runs(monkeypatch, tmp_path):
    """Measured 2026-12-23 in the ship gate: /opt/homebrew/bin/pytest sat first on PATH but died with
    'No module named _pytest' under the gate's environment, so every code task scored 0.0 'wrong' — a harness
    fault reading as a model failure (8 tournament tests red in two consecutive gates, green alone).
    The grader must verify a candidate before trusting it, not take the first pytest on PATH."""
    t = {"id": "c-y", "category": "code", "grader": {"type": "pytest", "entry": "solution.py",
         "tests": "from solution import f\n\ndef test_ok():\n    assert f() == 1\n"}}
    monkeypatch.delenv("FA_PYTEST_PYTHON", raising=False)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    broken = bindir / "pytest"
    broken.write_text("#!/bin/sh\necho \"ModuleNotFoundError: No module named '_pytest'\" >&2\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    score, status = ts.grade(t, "```python\ndef f():\n    return 1\n```\n")
    assert score == 1.0 and status == "ok", (score, status)


def test_fa_pytest_python_explicit_override_invalid_aborts_loudly(monkeypatch, tmp_path):
    monkeypatch.setenv("FA_PYTEST_PYTHON", str(tmp_path / "no-such-python"))
    with pytest.raises(SystemExit, match="FA_PYTEST_PYTHON"):
        ts._pytest_cmd()



def test_the_pytest_probe_runs_once_per_interpreter_not_once_per_graded_task(monkeypatch):
    """Waypoint tournament-suite-pytest-cmd: grade() called _pytest_cmd() per task, and each call ran
    `pytest --version` (up to 60 s if a PATH pytest hangs). The verified command is now cached on
    (PATH pytest, interpreter); a changed PATH is a new key, so it is probed afresh."""
    monkeypatch.delenv("FA_PYTEST_PYTHON", raising=False)
    probes = []
    real_run = ts.subprocess.run

    def counting_run(argv, *a, **kw):
        if "--version" in argv:
            probes.append(list(argv))
        return real_run(argv, *a, **kw)
    monkeypatch.setattr(ts.subprocess, "run", counting_run)
    first = ts._pytest_cmd()
    for _ in range(4):
        assert ts._pytest_cmd() == first
    assert len(probes) <= 2, f"probed {len(probes)} times for 5 calls with the same PATH"

# --- the FROZEN v2 suite (frozen 2026-12-19 by the takeover session; pinned here by the source session's review) ---
TASKS_V2 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "tournament-suite", "tasks-v2.json")
FROZEN_SHA_V2 = "29a045af907f5e599c6c12554209ad3a604afad56be8b319ded812a6bccc007b"   # 2026-12-20: b95a7b17 -> 19d43bdb (task fixes) -> 981f9147 (code tests) -> this (extract-04 vocabulary)
# Reason keys computed independently of the file (the first two by the reviewer by hand, the others by brute force in the
# tests below): deck ops -> 8; cart rules -> 7423 (the prompt NOW defines the tax base: the running total after steps 1-3);
# job selection (replaced reason-03, the v1-duplicate DAG whose gate rule was inert) -> 27; stack checksum -> 296.
V2_REASON_KEYS = {"reason-01": "8", "reason-02": "7423", "reason-03": "27", "reason-04": "296"}


def test_frozen_v2_task_file_shape_and_sha():
    tasks = json.load(open(TASKS_V2))
    assert ts.suite_sha(TASKS_V2) == FROZEN_SHA_V2
    assert len({t["id"] for t in tasks}) == 20
    cats = {}
    for t in tasks:
        cats[t["category"]] = cats.get(t["category"], 0) + 1
    assert cats == {c: 4 for c in ("code", "tools", "extract", "longctx", "reason")}
    assert ts.suite_sha(TASKS) == FROZEN_SHA          # v1 must stay exactly as frozen: v2 is a NEW file, never an edit


def test_v2_reason_keys_match_the_independently_recomputed_answers():
    by = {t["id"]: t for t in json.load(open(TASKS_V2))}
    for tid, key in V2_REASON_KEYS.items():
        t = by[tid]
        assert t["grader"]["expected"] == key, tid
        assert ts.grade(t, f"ANSWER: {key}") == (1.0, "ok") and ts.grade(t, "ANSWER: 0")[0] == 0.0, tid


# --- the 2026-12-20 v2 fixes: each guard below failed on the b95a7b17 file (see the commit message) -------------------------
def _v2():
    return {t["id"]: t for t in json.load(open(TASKS_V2))}


def _rendered(t):
    return t.get("prompt") or ts.build_longctx_prompt(t["generate"])


def test_every_exact_graded_task_asks_for_an_answer_line():
    # `exact` reads only an `ANSWER:` line. All four v2 longctx prompts never asked for one, so a correct reply scored
    # parse-error: the whole category could not have measured anything.
    for path in (TASKS_V2, TASKS):
        for t in json.load(open(path)):
            if t["grader"]["type"] == "exact":
                assert "ANSWER:" in _rendered(t), (os.path.basename(path), t["id"])


def test_v2_reason_02_defines_its_tax_base_and_the_key_follows_it():
    t = _v2()["reason-02"]
    assert "taxed base" not in t["prompt"] and "running total after steps 1-3" in t["prompt"]
    merch = 3 * 1999 + 2 * 950                                            # 7897
    after_auto10 = merch - (merch * 10 // 100 if merch >= 5000 else 0)    # 10 percent rounded DOWN
    running = after_auto10 + 249 - 500                                    # SHIPFREE: shipping 0, handling 249; LOYALTY5
    tax = (running * 825 + 5000) // 10000                                 # 8.25 percent, rounded half up
    assert str(running + tax) == t["grader"]["expected"] == "7423"


def _best_job_total(jobs, penalty=True, double=True, touching_ok=True, gap=2):
    import itertools
    best = 0
    for r in range(len(jobs) + 1):
        for sub in itertools.combinations(sorted(jobs, key=lambda j: j[1]), r):
            ok, total = True, 0
            for k, (s, e, w) in enumerate(sub):
                if k:
                    pe = sub[k - 1][1]
                    if (s < pe) if touching_ok else (s <= pe):
                        ok = False
                        break
                    if penalty and s - pe < gap:
                        total -= 3
                total += w
            if ok:
                best = max(best, total + (max((w for _s, _e, w in sub), default=0) if double else 0))
    return best


def test_v2_reason_03_key_is_brute_forced_from_its_own_prompt_and_every_rule_matters():
    import re
    t = _v2()["reason-03"]
    jobs = [(int(s), int(e), int(w)) for s, e, w in
            re.findall(r"^[A-G]: start (\d+), end (\d+), reward (\d+)$", t["prompt"], re.M)]
    assert len(jobs) == 7
    key = _best_job_total(jobs)
    assert str(key) == t["grader"]["expected"] == "27"
    # each rule is load-bearing: ignoring or loosening any one gives a DIFFERENT answer (the old gate rule was inert)
    variants = {_best_job_total(jobs, penalty=False), _best_job_total(jobs, double=False),
                _best_job_total(jobs, touching_ok=False), _best_job_total(jobs, gap=1)}
    assert key not in variants and len(variants) == 4


def test_v2_longctx_02_key_is_the_sum_of_this_weeks_needles_and_the_decoy_would_change_it():
    import re
    t = _v2()["longctx-02"]
    needles = t["generate"]["needles"]
    this_week = [int(re.search(r"reported (\d+) dropped", n).group(1)) for n in needles if "this week's report" in n]
    everything = [int(re.search(r"reported (\d+) dropped", n).group(1)) for n in needles]
    assert len(this_week) == 3 and str(sum(this_week)) == t["grader"]["expected"] == "4272"
    assert sum(everything) != sum(this_week)                               # the archived-report decoy is a real trap


def test_v2_is_not_a_near_duplicate_of_v1():
    import re
    def toks(x):
        return set(re.findall(r"[a-z0-9]+", x.lower()))
    def text(t):   # whole-prompt similarity is dominated by shared filler words, so compare what the task is ABOUT
        g = t.get("generate")
        return (" ".join(g["needles"]) + " " + g["question"]) if g else t["prompt"]
    v1 = json.load(open(TASKS))
    for a in json.load(open(TASKS_V2)):
        for b in (b for b in v1 if b["category"] == a["category"]):
            A, B = toks(text(a)), toks(text(b))
            assert len(A & B) / len(A | B) < 0.5, (a["id"], b["id"])      # was 0.66 (longctx-02) and 0.57 (reason-03)


def test_v2_graders_take_their_own_key_and_refuse_a_wrong_answer():
    for t in json.load(open(TASKS_V2)):
        g = t["grader"]
        if g["type"] == "exact":
            assert ts.grade(t, f"ANSWER: {g['expected']}") == (1.0, "ok") and ts.grade(t, "ANSWER: nope")[0] == 0.0, t["id"]
        elif g["type"] == "contains":
            assert ts.grade(t, " ".join(g["expected"]))[0] == 1.0 and ts.grade(t, "nothing relevant")[0] == 0.0, t["id"]
        elif g["type"] == "json_exact":
            assert ts.grade(t, json.dumps(g["expected"]))[0] == 1.0 and ts.grade(t, "{}")[0] < 1.0, t["id"]
        elif g["type"] == "tool_chain":
            # the prompts mandate a trailing "FINAL: <answer>" line, and final_answer_exact
            # (enforced since 0.99.0) reads that line — feed a compliant reply
            ok_text = "FINAL: " + " ".join(g.get("final_answer_contains", []))
            assert ts.grade(t, ok_text, g["expected_calls"])[0] == 1.0 and ts.grade(t, "", [])[0] == 0.0, t["id"]


def test_json_exact_keys_only_demand_strings_the_prompt_defines():
    # extract-04 expected release_gate "BLOCKED" and block_reason "SECURITY_LEVEL", labels its prompt never defined:
    # a correct model wrote a sentence and lost the field (an independent blind solve scored it 0.875).
    import re
    DERIVED = {("extract-01", "date")}   # produced from the stated format (YYYY-MM-DD), not copied from the text
    def strings(v, key):
        if isinstance(v, str):
            yield key, v
        elif isinstance(v, dict):
            for k, x in v.items():
                yield from strings(x, k)
    missing = []
    for t in json.load(open(TASKS_V2)):
        if t["grader"]["type"] != "json_exact":
            continue
        for key, val in strings(t["grader"]["expected"], None):
            if (t["id"], key) in DERIVED:
                continue
            if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(val) + r"(?![A-Za-z0-9_])", t["prompt"]):
                missing.append((t["id"], key, val))
    assert not missing, missing
