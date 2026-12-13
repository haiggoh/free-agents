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
                for w in ["a", "b", "c", "d"]:
                    self.wfile.write(f'data: {json.dumps({"choices": [{"delta": {"content": w}}]})}\n\n'.encode())
                self.wfile.write(b"data: [DONE]\n\n")
                return
            out = {"choices": [{"message": {"content": Fake.reply}, "finish_reason": "stop"}],
                   "usage": {"completion_tokens": 3}}
            raw = json.dumps(out).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    return H


@pytest.fixture
def server():
    Fake.hang_on = Fake.fail_from_chars = None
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
