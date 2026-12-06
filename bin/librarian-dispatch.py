#!/usr/bin/env python3
"""Stream a chat-completion from a local vllm-mlx model with OBSERVABLE progress.

Why this exists / gotchas it fixes:
  * The local SimpleEngine is a serialized single-slot engine. A big NON-streaming request
    that the client disconnects from (e.g. a foreground curl hitting a 120s tool timeout)
    WEDGES the slot — every later request 503s "text_generation_busy" with prompt=0:
    completion=0 (the "zombie server"). Streaming + consuming the SSE continuously avoids it.
  * We want to SEE progress to tell "still generating" from "stuck". User preference:
    streaming/observable dispatch over silent blocking calls.

Design: curl (-sN) owns the HTTP stream (robust — no Python socket-resume bug). A watchdog
THREAD prints a heartbeat every HEARTBEAT s regardless of whether tokens are flowing, so a
long prefill shows "alive" ticks and a real stall (no new data for STALL s) is flagged —
without ever interrupting the read.

Usage (two interfaces):
  librarian-dispatch.py --port PORT --payload BODY.json [--outdir DIR]   # primary: full JSON body
  librarian-dispatch.py --port PORT --prompt "TEXT" [--model M] [--max-tokens N] [--outdir DIR]  # convenience

Remote free APIs (same streaming + watchdog, no local server):
  librarian-dispatch.py --provider nvidia --model nvidia/nemotron-3-ultra-550b-a55b --prompt "TEXT"
  The key comes from the provider's env var or ${LA_API_KEYS_DIR:-~/.api_keys}/<provider>, and is
  passed to curl through a 0600 header file, never argv. Rate-limited providers (NVIDIA) take a slot
  from the machine-wide bucket in rate_limiter.py first -- the SAME bucket every LiteLLM proxy uses --
  so parallel dispatches queue instead of spending the live sessions' 40 RPM. A 429 pauses everyone,
  and this dispatch then waits the pause out and retries (LA_REMOTE_429_RETRIES, default 3).

BODY.json is a standard chat-completions request body (this script forces stream=true), e.g.:
  {"model":"<alias-or-spoof>","max_tokens":800,
   "messages":[{"role":"user","content":"<role + task + inputs + output spec>"}]}
With --prompt (no --payload), the body is synthesized (model defaults to the claude-opus-4-8 spoof
all local servers answer to). --outdir defaults to a fresh temp dir (its path is printed on start).

Assistant text streams to DIR/output.txt as it arrives; reasoning/thinking (delta.reasoning_content,
emitted live when a reasoning parser is active) streams SEPARATELY to DIR/reasoning.txt and shows as
`think~N` in the heartbeat — so a long think is observable in real time. On completion writes DIR/done
(json: tokens/chars/reasoning_tokens/reasoning_chars/usage/elapsed). Exit 0 on completion, 2 on
HTTP/engine error, 3 transport.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

HEARTBEAT = 6    # seconds between progress heartbeats
STALL = 30       # seconds with no new data before we consider a stall
CPU_BUSY = 15.0  # server %CPU above which "no tokens yet" means prefilling, not hung


def _pid_on_port(port):
    """PID of the process LISTENING on `port` (the vllm server), or None."""
    try:
        out = subprocess.run(
            ["lsof", "-nP", "-iTCP:%s" % port, "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=3).stdout.split()
        return int(out[0]) if out else None
    except Exception:
        return None


def _cpu_pct(pid):
    """Current %CPU of `pid` (macOS `ps`), or None if it can't be read."""
    if not pid:
        return None
    try:
        out = subprocess.run(["ps", "-o", "%cpu=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=3).stdout.strip()
        # macOS `ps` honors the locale decimal separator (e.g. "0,1" under a German locale),
        # which plain float() can't parse — normalize the comma before converting.
        return float(out.replace(",", ".")) if out else None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(
        epilog="Provide EITHER --payload BODY.json (primary) OR the convenience flags "
               "--prompt/--model, which synthesize the body. --outdir defaults to a fresh temp dir.")
    ap.add_argument("--port", help="local server port (required unless --provider is given)")
    ap.add_argument("--provider", help="remote provider id instead of a local port (e.g. nvidia, gemini); "
                                       "see remote_provider_core.PROVIDERS")
    ap.add_argument("--payload", help="JSON chat-completions body file (primary interface)")
    ap.add_argument("--outdir", help="output dir (default: a fresh temp dir, path printed on start)")
    ap.add_argument("--prompt", help="convenience: user prompt; synthesizes the body when --payload is omitted")
    ap.add_argument("--model", default="claude-opus-4-8",
                    help="convenience: model id for --prompt (default: the claude-opus-4-8 spoof all local servers answer to)")
    ap.add_argument("--max-tokens", type=int, default=1024,
                    help="convenience: max_tokens for --prompt (default 1024)")
    ap.add_argument("--priced-against", default=None,
                    help="cloud model whose rate values this dispatch in the savings ledger")
    ap.add_argument("--no-ledger", action="store_true",
                    help="don't append a savings-ledger event for this dispatch")
    a = ap.parse_args()

    if not a.payload and not a.prompt:
        ap.error("provide either --payload BODY.json or --prompt TEXT")
    if bool(a.port) == bool(a.provider):
        ap.error("give exactly one of --port (local) or --provider (remote)")
    a.outdir = a.outdir or tempfile.mkdtemp(prefix="librarian-")
    os.makedirs(a.outdir, exist_ok=True)

    if a.payload:
        body = json.load(open(a.payload))
    else:
        body = {"model": a.model, "max_tokens": a.max_tokens,
                "messages": [{"role": "user", "content": a.prompt}]}
    body["stream"] = True
    body.setdefault("stream_options", {"include_usage": True})
    req_path = os.path.join(a.outdir, "_req.json")
    json.dump(body, open(req_path, "w"))
    print("[dispatch] outdir=%s" % a.outdir, flush=True)
    url, header_args, limiter, cleanup = _route(a)
    if url is None:
        return 2
    if a.port:
        # R3.6: this reviewer REUSES an existing server, so it holds the port `once` for the
        # run and releases at exit WITHOUT --stop — it did not start the server, so an
        # unowned server is the idle sweep's job, never this route's.
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import atexit as _atexit
        import server_holders as _sh
        _hold = _sh.add(int(a.port), "once", os.getpid())
        _atexit.register(_sh.release, int(a.port), _hold)

    out_path = os.path.join(a.outdir, "output.txt")
    out = open(out_path, "w")
    reasoning_path = os.path.join(a.outdir, "reasoning.txt")
    rout = open(reasoning_path, "w")

    st = {"t0": time.time(), "last_data": time.time(), "ntok": 0, "chars": 0,
          "rtok": 0, "rchars": 0, "done": False, "tail": "", "srv_pid": None}

    def watchdog():
        while not st["done"]:
            time.sleep(HEARTBEAT)
            if st["done"]:
                break
            now = time.time()
            since = now - st["last_data"]
            flag = ""
            if since >= STALL:
                # No new tokens for a while — but a cold prefill of a large prompt is
                # legitimately slow (tok~0 while the engine is busy). Distinguish hung from
                # working by the SERVER's CPU: >0 = prefilling, ~0 = genuinely stuck.
                if st["srv_pid"] is None and a.port:
                    st["srv_pid"] = _pid_on_port(a.port)
                cpu = _cpu_pct(st["srv_pid"]) if a.port else None
                if cpu is None and a.provider:
                    flag = "  ⏳ no data %ds from %s (remote; queueing/thinking upstream)" % (
                        int(since), a.provider)
                elif cpu is None:
                    flag = "  ⚠ no data %ds (possible stall; CPU unknown)" % int(since)
                elif cpu >= CPU_BUSY:
                    flag = "  ⏳ no tokens %ds but server CPU %.0f%% (prefilling, not hung)" % (int(since), cpu)
                else:
                    flag = "  ⚠ no data %ds AND server CPU %.0f%% (likely HUNG)" % (int(since), cpu)
            print("[t=%ds tok~%d think~%d last+%ds]%s …%s" % (
                int(now - st["t0"]), st["ntok"], st["rtok"], int(since), flag, st["tail"]), flush=True)

    print("[dispatch] POST %s model=%s payload=%dB stream=on" % (
        url, body.get("model", "?"), os.path.getsize(req_path)), flush=True)

    proc = subprocess.Popen(
        ["curl", "-sN", "-X", "POST", url, "-H", "Content-Type: application/json",
         *header_args, "--data-binary", "@" + req_path],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    wd = threading.Thread(target=watchdog, daemon=True)
    wd.start()

    got_data = False
    raw_nonsse = []
    try:
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            if not line.startswith("data:"):
                raw_nonsse.append(line)      # capture error bodies (e.g. 503 JSON)
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                break
            try:
                obj = json.loads(chunk)
            except Exception:
                continue
            choices = obj.get("choices") or [{}]
            dobj = choices[0].get("delta") or {}
            # Reasoning/thinking streams LIVE as its own delta field (reasoning_content),
            # separate from content — vllm-mlx emits it token-by-token when a reasoning parser
            # is active. Surface it so a long think is observable in real time (tail reasoning.txt
            # / watch think~N), and so a reasoning-only turn isn't misread as "NO DATA".
            rdelta = dobj.get("reasoning_content") or dobj.get("reasoning") or ""
            if rdelta:
                got_data = True
                rout.write(rdelta)
                rout.flush()
                st["rtok"] += 1
                st["rchars"] += len(rdelta)
                st["last_data"] = time.time()
                st["tail"] = (st["tail"] + rdelta)[-70:].replace("\n", " ")
            delta = dobj.get("content") or ""
            if delta:
                got_data = True
                out.write(delta)
                out.flush()
                st["ntok"] += 1
                st["chars"] += len(delta)
                st["last_data"] = time.time()
                st["tail"] = (st["tail"] + delta)[-70:].replace("\n", " ")
            if obj.get("usage"):
                st["usage"] = obj["usage"]
    finally:
        st["done"] = True
        out.close()
        rout.close()
        proc.wait()
        cleanup()

    elapsed = int(time.time() - st["t0"])
    usage = st.get("usage")
    if not got_data:
        body_txt = " ".join(raw_nonsse)[:400] or ("curl stderr: " +
                    proc.stderr.read().decode("utf-8", "replace")[:200])
        print("[dispatch] NO DATA (t=%ds). Engine/HTTP response: %s" % (elapsed, body_txt),
              flush=True)
        if limiter is not None and _looks_like_429(body_txt):
            try:
                info = limiter.note_429()
                print("[limiter] %s 429: paused every caller %.0fs" % (a.provider, info["pause"]),
                      file=sys.stderr, flush=True)
            except Exception:
                pass
            # Wait the cooldown out and try again instead of failing the dispatch: re-exec this
            # same command, whose limiter.acquire() blocks until the machine-wide pause ends.
            # Bounded by LA_REMOTE_429_RETRIES (default 3) so a provider that keeps 429ing ends.
            tries = int(os.environ.get("_LA_LIB_429_TRY", "0"))
            if tries < int(os.environ.get("LA_REMOTE_429_RETRIES", "3")):
                os.environ["_LA_LIB_429_TRY"] = str(tries + 1)
                print("[limiter] retry %d after the cooldown" % (tries + 1), file=sys.stderr, flush=True)
                os.execv(sys.executable, [sys.executable, os.path.realpath(__file__)] + sys.argv[1:])
        return 2
    print("[dispatch] DONE t=%ds tok~%d think~%d chars=%d usage=%s" % (
        elapsed, st["ntok"], st["rtok"], st["chars"], usage), flush=True)
    json.dump({"tokens": st["ntok"], "chars": st["chars"],
               "reasoning_tokens": st["rtok"], "reasoning_chars": st["rchars"],
               "usage": usage, "elapsed": elapsed},
              open(os.path.join(a.outdir, "done"), "w"))
    _record_savings(a, body, usage, st)
    return 0


def _looks_like_429(text):
    low = (text or "").lower()
    return "429" in low or "too many requests" in low or "rate limit" in low


def _route(a):
    """(url, extra curl args, limiter-or-None, cleanup) for a local port or a remote provider."""
    if a.port:
        return "http://localhost:%s/v1/chat/completions" % a.port, [], None, (lambda: None)
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    from remote_provider_core import RATE_LIMITED, get
    prov = get(a.provider)
    if prov is None:
        print("[dispatch] unknown provider %r" % a.provider, file=sys.stderr)
        return None, [], None, (lambda: None)
    if not prov.config_present():
        print("[dispatch] provider %s has no key (env %s or ~/.api_keys/%s)"
              % (prov.id, prov.key_env, prov.id), file=sys.stderr)
        return None, [], None, (lambda: None)
    hdr = os.path.join(a.outdir, "_headers")
    fd = os.open(hdr, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        for k, v in prov.auth_headers().items():
            if v:
                fh.write("%s: %s\n" % (k, v))

    def cleanup():
        try:
            os.unlink(hdr)
        except OSError:
            pass

    limiter = None
    if prov.id in RATE_LIMITED and os.environ.get("LA_REMOTE_RATE_LIMIT", "1") != "0":
        from rate_limiter import get_limiter
        limiter = get_limiter()
        try:
            waited = limiter.acquire()
        except Exception as exc:
            cleanup()
            print("[limiter] no %s slot: %s" % (prov.id, exc), file=sys.stderr, flush=True)
            return None, [], None, (lambda: None)
        if waited > 0:
            print("[limiter] %s bucket queued this call %.1fs" % (prov.id, waited), flush=True)
    print("[dispatch] REMOTE provider=%s (%s, tier=%s)" % (prov.id, prov.display, prov.tier),
          flush=True)
    return prov.base() + prov.chat_path, ["-H", "@" + hdr], limiter, cleanup


def _record_savings(a, body, usage, st):
    """Append this dispatch to the local-offload savings ledger (best effort).

    Wrapped in a bare except and gated on --no-ledger: accounting must never be able to
    fail a dispatch that already succeeded. The work is done and the output is on disk by
    the time we get here, so a broken ledger should cost you a line of bookkeeping, not
    the result you were waiting for.

    Prefers the server-reported usage; falls back to the streamed token count when the
    server didn't send a usage block, and labels which it used so a reader can tell an
    authoritative count from an estimate.

    ⚠️ MEASURED: this backend reports `prompt_tokens: 0` even for a ~21,600-character
    prompt, so the input side is routinely missing. That is the side offload savings mostly
    live on (large corpus in, short answer out), so we do NOT quietly record a zero that
    reads as "saved nothing". The event is flagged `input_tokens_source: "unavailable"` and
    carries the prompt's raw CHARACTER count — a fact, not an estimate — so `report` can
    say the total is understated and a later pass can price it properly.
    """
    if a.no_ledger:
        return
    try:
        prompt_chars = sum(len(str(m.get("content") or ""))
                           for m in (body.get("messages") or [])
                           if isinstance(m, dict))
        in_source = "server"
        if isinstance(usage, dict) and usage.get("completion_tokens") is not None:
            n_in = int(usage.get("prompt_tokens") or 0)
            n_out = int(usage.get("completion_tokens") or 0)
            tool = "librarian-dispatch"
            # A zero prompt count alongside a non-trivial prompt is the backend's gap, not
            # a genuinely empty prompt — distinguish the two by looking at the payload.
            if n_in == 0 and prompt_chars > 0:
                in_source = "unavailable"
        else:
            # No usage block at all: the output count is ours from the stream, and there is
            # no input count to be had. Record 0 rather than inventing one, and label it.
            n_in, n_out = 0, int(st.get("ntok") or 0)
            tool = "librarian-dispatch(estimated)"
            if prompt_chars > 0:
                in_source = "unavailable"
        cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                            "savings-ledger.py"),
               "record", "--model", str(body.get("model") or "unknown"),
               "--in", str(n_in), "--out", str(n_out), "--tool", tool, "--quiet",
               "--input-tokens-source", in_source]
        if in_source == "unavailable":
            cmd += ["--input-chars", str(prompt_chars)]
        if a.priced_against:
            cmd += ["--priced-against", a.priced_against]
        if a.port:
            cmd += ["--port", str(a.port)]
        subprocess.run(cmd, timeout=15, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
