"""tournament_suite.py — Stage B of tournament-dispatch.py: a FROZEN, deterministically graded task
set plus perf probes, run against an already-served OpenAI-compatible endpoint.

Imported by tournament-dispatch.py (--suite); not a CLI of its own. Task file:
config/tournament-suite/tasks.json (its sha256 is the suite identity carried by every result —
change a task and every model must re-run). Graders: pytest | json_exact | exact | contains |
tool_chain. Thinking output (<think>…</think>, or a bare leading …</think>) is stripped first.
"""
import hashlib, json, os, random, re, shutil, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.request

import fa_tls  # the repo's ONE TLS choke point (tests/test_fa_tls_0540.py)

THINK_RE = re.compile(r"<think>.*?</think>", re.S)


def suite_sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def strip_think(text):
    text = THINK_RE.sub("", text or "")
    if "</think>" in text:  # template opened <think> in the prompt; only the close is in the output
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


def _pytest_cmd():
    """Command list that runs pytest, for the code graders. FA_PYTEST_PYTHON (an interpreter with
    pytest importable) overrides — set-but-invalid aborts loudly. Falls back to the PATH pytest
    binary, else [sys.executable, "-m", "pytest"]. Measured 2026-12-18: a bare python3 running the
    suite made every code task score 0.0 'wrong' — a harness fault reading as a model failure."""
    env = os.environ.get("FA_PYTEST_PYTHON")
    if env:
        if not (os.path.isfile(env) and os.access(env, os.X_OK)):
            sys.exit(f"tournament_suite: FA_PYTEST_PYTHON is set but not an executable file: {env!r}")
        return [env, "-m", "pytest"]
    w = shutil.which("pytest")
    key = (w, sys.executable)  # a changed PATH or interpreter is a new key, probed afresh
    if key not in _PYTEST_VERIFIED:  # probe once per key, not per graded task (each probe can take 60 s)
        _PYTEST_VERIFIED[key] = _probe_pytest(([[w]] if w else []) + [[sys.executable, "-m", "pytest"]])
    return list(_PYTEST_VERIFIED[key])


_PYTEST_VERIFIED: dict = {}


def _probe_pytest(cands):
    for c in cands:  # 2026-12-23: a PATH pytest can be dead in the caller's env — verify, don't trust the first
        try:
            if subprocess.run([*c, "--version"], capture_output=True, timeout=60).returncode == 0:
                return c
        except (OSError, subprocess.SubprocessError):
            pass
    return cands[-1]  # nothing verified: the old last resort, so the grader's own failure stays visible


def _code(text):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    return blocks[-1] if blocks else text


def _json(text):
    for cand in re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S) + [text]:
        start = cand.find("{")
        while start != -1:
            try:
                return json.JSONDecoder().raw_decode(cand[start:])[0]
            except ValueError:
                start = cand.find("{", start + 1)
    return None


def _subset(exp, got):
    """Expected dicts match as a subset (ungraded free-text siblings are ignored); else equality."""
    if isinstance(exp, dict):
        return isinstance(got, dict) and all(k in got and _subset(v, got[k]) for k, v in exp.items())
    if isinstance(exp, str) and isinstance(got, str):
        return _norm(exp) == _norm(got)  # same leniency as the exact/contains graders
    return exp == got


def _norm(s):
    return str(s).strip().strip(".").strip().lower()


def _canon(args):
    return json.dumps(args, sort_keys=True)


def _grade_pytest(g, text):
    src = _code(text)
    try:
        compile(src, "solution.py", "exec")
    except SyntaxError:  # unparseable output — scored apart from a module that runs but is wrong
        return 0.0, "parse-error"
    with tempfile.TemporaryDirectory(prefix="tsuite-") as d:
        with open(os.path.join(d, g.get("entry", "solution.py")), "w") as f:
            f.write(src)
        with open(os.path.join(d, "test_hidden.py"), "w") as f:
            f.write(g["tests"])
        try:
            r = subprocess.run([*_pytest_cmd(), "-q", "--tb=no", "-p", "no:cacheprovider",
                                "test_hidden.py"], cwd=d, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return 0.0, "timeout"
    out = r.stdout + r.stderr
    passed = int((re.search(r"(\d+) passed", out) or [0, 0])[1])
    failed = int((re.search(r"(\d+) failed", out) or [0, 0])[1])
    if passed + failed == 0:  # no test ran: unparseable output vs a module that lacks the API
        return 0.0, "wrong"
    score = passed / (passed + failed)
    return score, "ok" if failed == 0 else "wrong"


def grade(task, text, calls=None):
    """-> (score 0..1, status ok|wrong|parse-error|timeout)."""
    g, text = task["grader"], strip_think(text)
    kind = g["type"]
    if kind == "pytest":
        return _grade_pytest(g, text)
    if kind == "json_exact":
        got, exp = _json(text), g["expected"]
        if not isinstance(got, dict):
            return 0.0, "parse-error"
        score = sum(1 for k in exp if k in got and _subset(exp[k], got[k])) / max(len(exp), 1)
        return score, "ok" if score == 1.0 else "wrong"
    if kind == "exact":
        m = re.findall(r"ANSWER:\s*(.+)", text)
        if not m:
            return 0.0, "parse-error"
        return (1.0, "ok") if _norm(m[-1]) == _norm(g["expected"]) else (0.0, "wrong")
    if kind == "contains":
        ok = all(_norm(e) in text.lower() for e in g["expected"])
        return (1.0, "ok") if ok else (0.0, "wrong")
    if kind == "tool_chain":
        want = [(c["name"], _canon(c["args"])) for c in g["expected_calls"]]
        got = [(c["name"], _canon(c["args"])) for c in (calls or [])]
        if g.get("order") == "sequential":
            it = iter(got)
            calls_ok = all(w in it for w in want)  # in-order subsequence
        else:
            calls_ok = all(w in got for w in want)
        if g.get("max_calls") is not None and len(got) > g["max_calls"]:
            calls_ok = False   # the frozen suites claim a call budget; over-calling fails
        final_ok = all(_norm(s) in text.lower() for s in g.get("final_answer_contains", []))
        if g.get("final_answer_exact") is not None:
            # stricter than contains: the last FINAL line must BE the answer ("TK-12" contains "TK-1")
            finals = re.findall(r"FINAL:\s*(.+)", text, flags=re.I)
            final_ok = final_ok and bool(finals) and _norm(finals[-1]) == _norm(g["final_answer_exact"])
        score = 0.5 * calls_ok + 0.5 * final_ok
        return score, "ok" if score == 1.0 else "wrong"
    raise ValueError(f"unknown grader type {kind!r} in task {task.get('id')}")


_WORDS = ("archive ledger harbor signal meadow copper lantern orbit pigment quarry ribbon summit "
          "tundra velvet willow yonder zephyr basalt cinder delta ember fjord granite hollow").split()


def build_longctx_prompt(spec):
    """Deterministic filler of ~ctx_tokens tokens (4 chars/token estimate) with the needles placed
    at fixed fractions of the text, then the question."""
    rnd = random.Random(spec.get("seed", 1234))
    target = spec["ctx_tokens"] * 4 - 200
    sents = []
    while sum(len(s) + 1 for s in sents) < target:
        sents.append(" ".join(rnd.choice(_WORDS) for _ in range(rnd.randint(8, 16))).capitalize() + ".")
    needles = spec["needles"]
    for i, n in enumerate(needles):
        sents.insert(int(len(sents) * (i + 1) / (len(needles) + 1)), n)
    return ("Read the document below, then answer the question.\n\n" + " ".join(sents)
            + f"\n\nQuestion: {spec['question']}")


def _post(port, payload, timeout_s, api_base=None, api_key=None):
    """POST a chat completion. Local default http://127.0.0.1:<port>/v1; api_base (everything before
    /chat/completions) + api_key aim the SAME suite at any remote OpenAI-compatible endpoint."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = f"{(api_base or f'http://127.0.0.1:{port}/v1').rstrip('/')}/chat/completions"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    # https api_base connections carry fa_tls.client_context() — the repo's ONE TLS choke point
    # (pinned by tests/test_fa_tls_0540.py); loopback http takes no context.
    kw = {"context": fa_tls.client_context()} if url.startswith("https") else {}
    with urllib.request.urlopen(req, timeout=timeout_s, **kw) as r:
        return json.loads(r.read())


def _lookup(task, name, args, cursor=None):
    """The mock environment's answer to one tool call. cursor (a per-task dict the tool loop
    owns) makes IDENTICAL repeated calls walk the matching entries in order — v2 tools-03's
    design is poll-same-args until DONE, which first-match semantics made unsatisfiable
    (found 2026-12-21). Extra repeats clamp to the last entry; no cursor keeps the
    historical first-match behavior."""
    matches = [tr["result"] for tr in task.get("tool_results", [])
               if tr["name"] == name and _canon(tr["args"]) == _canon(args)]
    if not matches:
        return {"error": "unknown arguments"}
    if cursor is None:
        return matches[0]
    key = (name, _canon(args))
    i = cursor.get(key, 0)
    cursor[key] = i + 1
    return matches[min(i, len(matches) - 1)]


class NeedsTools(Exception):
    """A tool task offered to a transport that cannot run a tool loop (stateless dispatch)."""


def _run_task(port, model_id, task, timeout_s, max_tokens, ask=None, api_base=None, api_key=None):
    prompt = build_longctx_prompt(task["generate"]) if task.get("generate") else task["prompt"]
    if ask is not None:  # stateless transport: one prompt in, text out — no tool loop, no usage numbers
        if task.get("tools"):
            raise NeedsTools()
        return ask(prompt, max_tokens, timeout_s), [], 0, None
    msgs, calls, out_tokens, finish = [{"role": "user", "content": prompt}], [], 0, None
    cursor = {}  # per-task: identical repeated calls walk duplicate tool_results entries in order
    for _ in range(10 if task.get("tools") else 1):
        payload = {"model": model_id, "messages": msgs, "temperature": 0, "max_tokens": max_tokens}
        if task.get("tools"):
            payload["tools"] = task["tools"]
        resp = _post(port, payload, timeout_s, api_base, api_key)
        out_tokens += (resp.get("usage") or {}).get("completion_tokens") or 0
        msg = resp["choices"][0]["message"]
        finish = resp["choices"][0].get("finish_reason")
        tcs = msg.get("tool_calls") or []
        if not tcs:
            return msg.get("content") or "", calls, out_tokens, finish
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tcs})
        for tc in tcs:
            fn = tc["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {"_unparseable": fn.get("arguments")}
            calls.append({"name": fn["name"], "args": args})
            msgs.append({"role": "tool", "tool_call_id": tc.get("id", ""),
                         "content": json.dumps(_lookup(task, fn["name"], args, cursor))})
    return "", calls, out_tokens, finish  # never stopped calling tools


def run_suite(port, model_id, tasks_path, timeout_s=300, max_tokens=4096, ask=None, api_base=None, api_key=None, only=None):
    """The one suite, any transport: a local port (default), a remote OpenAI-compatible api_base + api_key,
    or ask(prompt, max_tokens, timeout_s) -> text (e.g. dispatch_ask: the real dispatch path, stateless —
    tool tasks are then `skipped-needs-tools` and left out of by_category, never scored 0)."""
    with open(tasks_path) as f:
        tasks = json.load(f)
    if only is not None:  # a targeted re-run: same suite file and sha, a subset of its tasks
        unknown = set(only) - {t["id"] for t in tasks}
        if unknown:
            sys.exit(f"tournament_suite: unknown task id(s) {sorted(unknown)} in {tasks_path}")
        tasks = [t for t in tasks if t["id"] in only]
    rows = []
    for t in tasks:
        t0, raw, calls, toks, finish = time.monotonic(), "", [], 0, None
        try:
            raw, calls, toks, finish = _run_task(port, model_id, t, timeout_s, max_tokens, ask, api_base, api_key)
            score, status = grade(t, raw, calls=calls)
            if finish == "length" and status != "ok":  # cut off at max_tokens: a budget finding, not a wrong answer
                status = "truncated"
        except NeedsTools:
            score, status = None, "skipped-needs-tools"
        except (TimeoutError, OSError) as e:  # socket timeout surfaces as TimeoutError or URLError
            reason = getattr(e, "reason", e)
            status = "timeout" if isinstance(reason, TimeoutError) or "timed out" in str(e) else "runtime-error"
            score, raw = 0.0, f"{type(e).__name__}: {e}"
        except (KeyError, IndexError, ValueError) as e:
            score, status, raw = 0.0, "runtime-error", f"{type(e).__name__}: {e}"
        rows.append({"id": t["id"], "category": t["category"], "score": score, "status": status,
                     "latency_s": round(time.monotonic() - t0, 2), "out_tokens": toks, "finish_reason": finish,
                     "calls": calls, "raw": raw})  # raw output is evidence: kept whole
    cats = {}
    for r in rows:
        if r["score"] is not None:
            cats.setdefault(r["category"], []).append(r["score"])
    return {"suite_sha": suite_sha(tasks_path), "tasks": rows,
            "by_category": {c: round(sum(v) / len(v), 4) for c, v in cats.items()}}


def _rss_gb(pid):
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip() or 0) / 1e6
    except (ValueError, subprocess.SubprocessError):
        return 0.0


def _wired_gb():
    """System-wide wired memory (vm_stat) — where MLX/Metal keeps weights and KV cache."""
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        page = int((re.search(r"page size of (\d+)", out) or [0, 16384])[1])
        return int(re.search(r"Pages wired down:\s+(\d+)", out).group(1)) * page / 1e9
    except (AttributeError, ValueError, subprocess.SubprocessError):
        return 0.0


def perf_probe(port, model_id, server_pid, sizes=(4096, 16384, 32768), out_tokens=256, timeout_s=600):
    """TTFT + decode rate per prompt size; stops at the first size that fails. peak_mem_gb is the
    server pid's RSS peak — UNDER-reports on MLX (measured 2026-12-13: a flat 8.0 GB for a 20 GB model
    at 4K-32K); peak_wired_sys_gb is system-wide wired memory, where MLX weights + KV cache live."""
    rows = []
    for n in sizes:
        peak, wired, stop = [0.0], [0.0], threading.Event()

        def sample():
            while not stop.is_set():
                peak[0] = max(peak[0], _rss_gb(server_pid))
                wired[0] = max(wired[0], _wired_gb())
                stop.wait(0.5)
        th = threading.Thread(target=sample, daemon=True); th.start()
        prompt = build_longctx_prompt({"ctx_tokens": n, "needles": [], "question": "Summarise it in one line."})
        payload = {"model": model_id, "messages": [{"role": "user", "content": prompt}], "temperature": 0,
                   "max_tokens": out_tokens, "stream": True}
        row = {"ctx": n, "ttft_s": None, "decode_tok_s": None, "peak_mem_gb": None, "status": "ok"}
        try:
            url = f"http://127.0.0.1:{port}/v1/chat/completions"
            req = urllib.request.Request(url,
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            # loopback today; the same conditional contract as _post(): an https URL would
            # carry fa_tls.client_context() (pinned by tests/test_fa_tls_0540.py)
            kw = {"context": fa_tls.client_context()} if url.startswith("https") else {}
            t0, first, chunks = time.monotonic(), None, 0
            with urllib.request.urlopen(req, timeout=timeout_s, **kw) as r:
                for line in r:
                    line = line.strip()
                    if not line.startswith(b"data:") or line == b"data: [DONE]":
                        continue
                    d = (json.loads(line[5:])["choices"] or [{}])[0].get("delta", {})
                    if d.get("content") or d.get("reasoning_content") or d.get("reasoning"):
                        first = first or time.monotonic()
                        chunks += 1
            end = time.monotonic()
            row["ttft_s"] = round(first - t0, 3) if first else None
            if first and chunks > 1 and end > first:
                row["decode_tok_s"] = round((chunks - 1) / (end - first), 2)
        except (OSError, ValueError, KeyError) as e:
            row["status"] = f"error: {type(e).__name__}: {e}"[:300]
        stop.set(); th.join()
        row["peak_mem_gb"] = round(max(peak[0], _rss_gb(server_pid)), 2)
        row["peak_wired_sys_gb"] = round(max(wired[0], _wired_gb()), 2)  # whole machine, not only this server
        rows.append(row)
        if row["status"] != "ok":
            break
    return rows


def _median(v):
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else round((v[n // 2 - 1] + v[n // 2]) / 2, 3)


def perf_probe_repeated(port, model_id, server_pid, runs=3, **kw):
    """perf_probe `runs` times; one row per ctx with the MEDIAN and [min, max] of ttft/decode over the
    ok runs (identical runs differed ~25% in speed on 2026-12-13, so one sample is not a property),
    max of the memory peaks, every sample kept, and the 1-min load average at each run's start
    (what else was running). A size that failed in ANY run reports that error."""
    per_run, loads = [], []
    for _ in range(runs):
        loads.append(os.getloadavg()[0])
        per_run.append(perf_probe(port, model_id, server_pid, **kw))
    out = []
    for ctx in dict.fromkeys(r["ctx"] for rows in per_run for r in rows):
        got = [r for rows in per_run for r in rows if r["ctx"] == ctx]
        ok = [r for r in got if r["status"] == "ok"]
        row = {"ctx": ctx, "runs": len(got), "status": next((r["status"] for r in got if r["status"] != "ok"), "ok"),
               "peak_mem_gb": max(r["peak_mem_gb"] or 0 for r in got),
               "peak_wired_sys_gb": max(r["peak_wired_sys_gb"] or 0 for r in got),
               "load_avg_1m": loads, "samples": ok}
        for key, rng in (("ttft_s", "ttft_range"), ("decode_tok_s", "decode_range")):
            vals = [r[key] for r in ok if r[key] is not None]
            row[key] = _median(vals) if vals else None
            row[rng] = [min(vals), max(vals)] if vals else None
        out.append(row)
    return out


def _load_dispatch_tool():
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "free-agent-tool.py")
    spec = importlib.util.spec_from_file_location("free_agent_tool", path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))
    spec.loader.exec_module(mod)
    return mod


def dispatch_ask(entry_id, prefs_path=None):
    """ask() for run_suite that sends each prompt through the REAL dispatch path (dispatch_entry) of one
    entry of config/dispatch-preferences.json — what an offload actually experiences, provider quirks and
    reasoning_effort included. Exits naming the entry if it is not in the ladder."""
    prefs_path = prefs_path or os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "config",
                                            "dispatch-preferences.json")
    entries = {e["id"]: e for e in json.load(open(prefs_path))["order"]}
    if entry_id not in entries:
        sys.exit(f"tournament_suite: no ladder entry {entry_id!r} in {prefs_path} (have: {', '.join(entries)})")
    entry, mod = dict(entries[entry_id]), _load_dispatch_tool()
    return lambda prompt, max_tokens, timeout_s: mod.dispatch_entry(
        dict(entry, max_tokens=max_tokens), prompt, dict(os.environ), timeout_s=timeout_s)
