#!/usr/bin/env python3
"""lowkey — universal local MLX model dispatcher

Dispatch a prompt to any registered local MLX model in your free-agents
stack (vllm-mlx / local-llm-hotswap.sh) from ANY context: terminal, script,
editor or agent session, Claude Code session, or CI pipeline. No cloud model
or API key required for the dispatched work.

Usage:
    lowkey [--model ALIAS] --prompt "TEXT" [--files F1 F2 ...] [--max-tokens N]
    lowkey --convo [--model ALIAS] [--max-tokens N]

Defaults to qwen-3.8-operator (MTP-backed). Registered aliases are driven by your
config/config.local.sh model registry.

Examples:
    lowkey --prompt "What does this module do?" --files src/main.py
    lowkey --model qwen-3.8-thinking --prompt "Review this plan and find risks"
    lowkey --model qwen-3.6-thinking --prompt "Summarize key changes" --files diff.txt
    lowkey --model devstral-2-123b --prompt "Refactor this function" --files utils.py --max-tokens 2048

    # Continuous Conversation Mode:
    lowkey --convo --prompt "Let's discuss Python"
    (Type 'exit' or 'quit' to end the session)
"""
from __future__ import annotations

import os
import sys
import argparse
import json
import subprocess
import tempfile
import threading
import time
import re
import urllib.request
import urllib.error

# realpath, NOT abspath: this script is meant to be reached through a symlink on
# PATH (e.g. ~/.local/bin/local-agent). abspath leaves the symlink unresolved, so
# BIN_DIR would be the symlink's directory and the sibling helper scripts below
# would not be found. Every other script in this bin/ resolves its own location
# the same way, for the same reason.
BIN_DIR = os.path.dirname(os.path.realpath(__file__))
LIBRARIAN_SCRIPT = os.path.join(BIN_DIR, "librarian-dispatch.py")


def _hotswap_script() -> str:
    """0.54.0: LA_LOWKEY_HOTSWAP_SCRIPT overrides the hotswap path (tests stub it). A SET but
    missing file aborts naming the var — never a silent fallthrough to the default."""
    env = os.environ.get("LA_LOWKEY_HOTSWAP_SCRIPT")
    if env:
        if not os.path.isfile(env):
            raise RuntimeError(f"LA_LOWKEY_HOTSWAP_SCRIPT is set but not a file: {env}")
        return env
    return os.path.join(BIN_DIR, "local-llm-hotswap.sh")


HOTSWAP_SCRIPT = _hotswap_script()

# Version source of truth: ../VERSION (single canonical location)
_VERSION_PATH = os.path.join(os.path.dirname(BIN_DIR), "VERSION")
try:
    with open(_VERSION_PATH, encoding="utf-8") as _vf:
        __version__ = _vf.read().strip()
except OSError:
    __version__ = "0.10.3-dev"  # fallback if VERSION file missing

PROGRESS_MODE = "compact"
# 0.50.0 (lowkey-any-model-api): when --provider is given, requests route through a free
# REMOTE API provider instead of the local server.
API_PROVIDER = None
API_MODEL = ""
PROGRESS_LABEL = "lowkey"
# OpenAI-style `reasoning_effort` sent with every chat-completions request, or None to
# omit the field and let the server/template decide. Rapid-MLX validates it against this
# closed set (api/models.py _VALID_REASONING_EFFORTS) and answers HTTP 400 to anything
# else — `max` included — so the CLI refuses those values before dispatching.
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
REASONING_EFFORT = None
SESSION_DIR = os.path.expanduser(
    os.environ.get(
        "LOCAL_AGENT_SESSION_DIR",
        "~/.local/share/local-agent/sessions",
    )
)


def _run_hotswap_visible(cmd, env=None) -> subprocess.CompletedProcess:
    """Run the hotswap script, echoing its output to stderr AS IT ARRIVES while capturing it.

    Plain capture_output hid everything until exit — but stdin stays the terminal, so when the
    RAM preflight blocks a load it asks "[p/e/a]" and waits on a read nobody could see: a silent
    stall. Streaming raw chunks (not lines) also shows a prompt that has no trailing newline,
    and the user's answer still reaches the script through the inherited stdin."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    assert proc.stdout is not None          # stdout=PIPE: pyright types it Optional otherwise
    chunks = []
    fd = proc.stdout.fileno()
    while True:
        data = os.read(fd, 4096)
        if not data:
            break
        chunks.append(data)
        sys.stderr.buffer.write(data)
        sys.stderr.flush()
    proc.stdout.close()
    out = b"".join(chunks).decode("utf-8", "replace")
    return subprocess.CompletedProcess(cmd, proc.wait(), stdout=out, stderr="")


class PortResult(tuple):
    """hotswap_get_port result: (port, dispatch_model) with a holder_id attribute — the tuple's
    arity is unchanged, so existing unpacking (`port, model = ...`) keeps working."""
    holder_id = None

    def __new__(cls, port, model, holder_id=None):
        self = super().__new__(cls, (port, model))
        self.holder_id = holder_id
        return self


def _release_holder(port, holder_id):
    """Release a hotswap-registered holder at exit. --stop settles and stops the server only
    if no other live holder remains (server_holders.stop_if_unheld), detached so exit never
    waits out the settle window."""
    script = os.path.join(BIN_DIR, "server_holders.py")
    subprocess.Popen([sys.executable, script, "release", str(int(port)), holder_id, "--stop"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def hotswap_get_port(model_alias: str, holder_kind: str | None = None) -> "PortResult":
    """Run local-llm-hotswap.sh to ensure model server is active and get port + dispatch model ID.

    holder_kind ("once" one-shot, "session" convo) makes hotswap register a holder before
    SUCCESS_PORT (R3.2); the returned PortResult carries its HOLDER_ID for later release."""
    script = _hotswap_script()
    if not os.path.isfile(script):
        raise FileNotFoundError(f"Hotswap script not found: {script}")

    cmd = [script, model_alias]
    env = None
    if holder_kind:
        env = {**os.environ, "FA_HOLDER_KIND": holder_kind,
               "FA_HOLDER_OWNER_PID": str(os.getpid())}
    res = _run_hotswap_visible(cmd, env=env)

    if res.returncode != 0:
        # Its output (e.g. the RAM preflight's reasons) was already shown live above.
        print(f"[-] Hotswap failed for '{model_alias}' (exit {res.returncode}); see the output above.",
              file=sys.stderr)
        sys.exit(res.returncode)

    # The hotswap script's contract is a line reading `SUCCESS_PORT=<port>`; it is
    # the LAST such line that reflects the port actually landed on. Accept either
    # `=` or whitespace so a future format change does not break this silently.
    port_matches = re.findall(r"SUCCESS_PORT\s*[=:]?\s*(\d+)", res.stdout)
    if not port_matches:
        # No contract line means the port is unknown. Guessing is worse than failing:
        # the model may have landed on any free port in the scanned range, and
        # defaulting to 8000 dispatches to whatever unrelated model is sitting there
        # — a wrong answer that looks like a right one. Fail loudly instead.
        print(
            f"[-] Could not determine the port for '{model_alias}': no SUCCESS_PORT "
            "line in the hotswap output. Refusing to guess, because dispatching to "
            "the wrong port silently returns another model's answer.",
            file=sys.stderr,
        )
        if res.stdout.strip():
            print("--- hotswap output ---", file=sys.stderr)
            print(res.stdout.strip(), file=sys.stderr)
        sys.exit(1)

    port = int(port_matches[-1])
    holder_matches = re.findall(r"HOLDER_ID\s*[=:]?\s*(\S+)", res.stdout)
    holder_id = holder_matches[-1] if holder_matches else None

    # Parse DISPATCH_MODEL from hotswap output (new contract: tells caller which model
    # ID to use for dispatch — alias for vllm-mlx, spoof ID for Rapid, model_dir for mlx_lm)
    dispatch_matches = re.findall(r"DISPATCH_MODEL\s*[=:]?\s*(\S+)", res.stdout)
    if dispatch_matches:
        dispatch_model = dispatch_matches[-1]
        print(f"[i] Hotswap reports dispatch model: {dispatch_model}", file=sys.stderr)
        return PortResult(port, dispatch_model, holder_id)

    # Fallback for older hotswap versions without DISPATCH_MODEL: query /v1/models
    print("[!] Hotswap output lacks DISPATCH_MODEL; querying /v1/models as fallback", file=sys.stderr)
    served_model_id = get_served_model_id(port, model_alias)
    return PortResult(port, served_model_id, holder_id)


def get_served_model_id(port: int, model_alias: str) -> str:
    """Query /v1/models to get the actual model ID the server is serving (fallback)."""
    url = f"http://localhost:{port}/v1/models"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "lowkey-cli"})
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.load(response)
            models = data.get("data", [])
            if models:
                model_id = models[0].get("id", "")
                if model_id:
                    print(f"[i] Server on port {port} serves model (via /v1/models): {model_id}", file=sys.stderr)
                    return model_id
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
        print(f"[!] Could not query /v1/models on port {port}: {exc}", file=sys.stderr)

    # Final fallback: use the alias
    print(f"[!] Could not determine served model ID, falling back to alias: {model_alias}", file=sys.stderr)
    return model_alias


def read_files_context(file_paths: list, max_file_chars: int = 48000) -> str:
    """
    Read text files into prompt context.

    max_file_chars is a per-file safety limit. A value of 0 disables the
    limit. Oversized files are rejected rather than silently truncated so
    code review never proceeds on an undisclosed partial file.
    """
    if not file_paths:
        return ""

    attached_context = []
    for filepath in file_paths:
        expanded_path = os.path.abspath(os.path.expanduser(filepath))

        if not os.path.isfile(expanded_path):
            print(f"[!] File not found: {expanded_path}", file=sys.stderr)
            continue

        try:
            with open(
                expanded_path,
                "r",
                encoding="utf-8",
                errors="replace",
            ) as f:
                content = f.read()
        except OSError as exc:
            print(
                f"[!] Could not read file {expanded_path}: {exc}",
                file=sys.stderr,
            )
            continue

        if max_file_chars > 0 and len(content) > max_file_chars:
            print(
                f"[!] File exceeds --max-file-chars: {expanded_path} "
                f"({len(content):,} > {max_file_chars:,} chars). "
                "The file was not attached. Increase the limit or use "
                "--max-file-chars 0 deliberately.",
                file=sys.stderr,
            )
            continue

        attached_context.append(
            f"--- File: {expanded_path} ---\n"
            f"{content}\n"
            f"--- End File: {expanded_path} ---"
        )

    if attached_context:
        return "\n\n".join(attached_context) + "\n\n"
    return ""


class DelayedSpinner:
    """0.55.8 Task 5 (0541 plan Item D): ONE delayed 'working' indicator for BOTH dispatch
    paths. A background thread prints \r\033[2K<frame> <label> is working… <n>s to `stream`
    every 0.2 s — but ONLY after `delay` seconds with no output, so a fast reply shows
    nothing. stop()/__exit__ clear the line if anything was printed and join the thread.
    Non-interactive (stream not a TTY) prints nothing."""

    FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(self, label: str, delay: float = 0.5, interactive: bool | None = None,
                 stream=None):
        self.label = label
        self.delay = delay
        self.stream = stream if stream is not None else sys.stderr
        self.interactive = (self.stream.isatty() if interactive is None
                            else interactive)
        self._stop = threading.Event()
        self._thread = None
        self._printed = False

    def __enter__(self):
        if self._thread is not None:
            return self                     # already spinning (double enter: no second thread)
        if self.interactive:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        return self

    def _spin(self):
        t0 = time.monotonic()
        if self._stop.wait(self.delay):
            return                              # a fast reply: nothing is ever printed
        i = 0
        while not self._stop.is_set():
            n = int(time.monotonic() - t0)
            frame = self.FRAMES[i % len(self.FRAMES)]
            self.stream.write(f"\r\033[2K{frame} {self.label} is working… {n}s")
            self.stream.flush()
            self._printed = True
            i += 1
            self._stop.wait(0.2)

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
        if self._printed:
            self.stream.write("\r\033[2K")
            self.stream.flush()
        self._printed = False

    def __exit__(self, *exc):
        self.stop()
        return False


def run_librarian_with_progress(cmd: list) -> int:
    """Run librarian-dispatch using compact, verbose, or quiet presentation."""
    if PROGRESS_MODE == "verbose":
        return subprocess.run(cmd).returncode

    if PROGRESS_MODE == "quiet":
        return subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode

    # Compact mode suppresses raw transport diagnostics while preserving a
    # visible indication that local inference is active. Diagnostics remain
    # available by rerunning with --progress verbose.
    interactive = sys.stderr.isatty()
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    if not interactive:
        print(f"[*] {PROGRESS_LABEL} is working…", file=sys.stderr)

    started = time.monotonic()
    try:
        # 0.55.8 Task 5: the frame loop IS the shared DelayedSpinner now (same frames, same
        # text, 0.5 s delay) — one indicator class for the local AND the API path.
        with DelayedSpinner(PROGRESS_LABEL, interactive=interactive):
            return_code = process.wait()
    except KeyboardInterrupt:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

        print("\r\033[2K", end="", file=sys.stderr, flush=True)
        print(
            f"[!] {PROGRESS_LABEL} generation interrupted.",
            file=sys.stderr,
        )
        return 130

    elapsed_text = f"{time.monotonic() - started:.1f}s"
    if interactive:
        print("\r\033[2K", end="", file=sys.stderr, flush=True)

    if return_code == 0:
        print(
            f"[✓] {PROGRESS_LABEL} replied in {elapsed_text}",
            file=sys.stderr,
        )
    else:
        print(
            f"[-] {PROGRESS_LABEL} dispatch failed after {elapsed_text} "
            f"(exit {return_code}); rerun with --progress verbose for details.",
            file=sys.stderr,
        )

    return return_code


def dispatch_messages_api(
    provider_id: str,
    model_id: str,
    messages: list,
    max_tokens: int,
) -> str:
    """0.50.0 (lowkey-any-model-api): route the chat through a free remote API provider —
    the same path remote-agent-dispatch.py uses (remote_provider_core + remote_http)."""
    import remote_http
    import remote_provider_core

    if not messages:
        print("[-] Refusing to dispatch an empty message list.", file=sys.stderr)
        return ""
    provider = remote_provider_core.get(provider_id)
    if not provider:
        print(f"[-] unknown provider {provider_id!r}", file=sys.stderr)
        return ""
    if not provider.config_present():
        print(f"✖ provider {provider_id} needs a key in "
              f"${{LA_API_KEYS_DIR:-~/.api_keys}}/{provider_id}", file=sys.stderr)
        return ""
    body = {"model": model_id, "messages": messages, "max_tokens": max_tokens}
    if REASONING_EFFORT is not None:
        body["reasoning_effort"] = REASONING_EFFORT
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = os.path.join(tmpdir, "output.txt")
        with DelayedSpinner(f"{provider_id} {model_id}"), open(out_path, "w", encoding="utf-8") as out_fd:
            result = remote_http.stream_chat(provider, body, tmpdir, out_fd, timeout=600)
        # 0.54.0: stream_chat never raises — it reports failure in Result. Discarding the
        # result turned every 429/TLS/limiter failure into an empty reply with no reason.
        if not result.ok:
            print(f"[-] {provider_id} API call failed ({result.error_class or 'error'}): "
                  f"{result.error_reason}", file=sys.stderr)
            return ""
        try:
            with open(out_path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""


def dispatch_messages(
    port: int | None,
    model_alias: str,
    messages: list,
    max_tokens: int,
) -> str:
    """Dispatch a structured chat-completions message list."""
    if API_PROVIDER:
        # 0.50.0: an API model was chosen — ignore the local port, route remotely.
        return dispatch_messages_api(API_PROVIDER, API_MODEL or model_alias, messages, max_tokens)
    if not messages:
        print("[-] Refusing to dispatch an empty message list.", file=sys.stderr)
        return ""

    with tempfile.TemporaryDirectory() as tmpdir:
        payload_file = os.path.join(tmpdir, "request.json")
        payload = {
            "model": model_alias,
            "messages": messages,
            "max_tokens": max_tokens,
        }
        if REASONING_EFFORT is not None:
            payload["reasoning_effort"] = REASONING_EFFORT

        with open(payload_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

        cmd = [
            sys.executable,
            LIBRARIAN_SCRIPT,
            "--port",
            str(port),
            "--payload",
            payload_file,
            "--outdir",
            tmpdir,
        ]

        return_code = run_librarian_with_progress(cmd)

        if return_code != 0:
            return ""

        output_file = os.path.join(tmpdir, "output.txt")
        reasoning_file = os.path.join(tmpdir, "reasoning.txt")

        # Show model reasoning separately when the librarian emits it, but do
        # not put hidden reasoning into assistant conversation history.
        #
        # This goes to STDERR deliberately. stdout carries exactly one thing —
        # the model's answer — so `local-agent … > answer.txt` stays usable from
        # a script, a pipeline, or another CLI. A reasoning model would otherwise
        # prepend its whole think block to the file and corrupt the answer.
        if os.path.isfile(reasoning_file):
            try:
                with open(reasoning_file, "r", encoding="utf-8") as f:
                    reasoning = f.read().strip()
                if reasoning:
                    print(
                        "--- Local Model Thinking ---\n"
                        f"{reasoning}\n"
                        "----------------------------",
                        file=sys.stderr,
                    )
            except OSError as exc:
                print(
                    f"[!] Could not read reasoning output: {exc}",
                    file=sys.stderr,
                )

        if not os.path.isfile(output_file):
            print(
                "[-] No output received from local model server.",
                file=sys.stderr,
            )
            return ""

        try:
            with open(output_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError as exc:
            print(f"[-] Could not read model output: {exc}", file=sys.stderr)
            return ""


def run_single_prompt(
    port: int | None,
    model_alias: str,
    prompt_text: str,
    max_tokens: int,
) -> str:
    """Backward-compatible one-shot wrapper around structured messages."""
    return dispatch_messages(
        port,
        model_alias,
        [{"role": "user", "content": prompt_text}],
        max_tokens,
    )


def read_conversation_input() -> str:
    """
    Read one conversation turn.

    Normal input is submitted when Enter is pressed.
    Enter :paste to collect multiline input. End it with :end.

    Paste mode uses raw stdin (when on a TTY) to prevent terminal echo
    interleaving with any concurrent model output. A clear visual marker
    indicates paste mode. Falls back to line-buffered mode for non-TTY
    (e.g., tests, pipes).
    """
    first_line = input("You> ")

    if first_line.strip() != ":paste":
        return first_line

    # --- PASTE MODE ---
    # Check if stdin is a TTY (interactive terminal) for raw mode
    is_tty = sys.stdin.isatty()

    # Print a clear mode banner so the user knows we're in paste collection
    print("\n" + "─" * 60, file=sys.stderr)
    print("📋 PASTE MODE — type/paste content, end with :end on its own line", file=sys.stderr)
    print("─" * 60, file=sys.stderr)

    lines = []
    paste_ended = False

    if is_tty:
        # Use raw stdin reading to avoid terminal echo during paste
        import termios
        import tty

        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            # Set raw mode: no echo, no canonical processing
            tty.setraw(fd)

            while True:
                line = sys.stdin.readline()

                if line == "":
                    raise EOFError

                line = line.rstrip("\r\n")

                if line == ":end":
                    paste_ended = True
                    break

                # Handle a clipboard whose final line has no trailing newline,
                # causing the user-entered terminator to arrive as "last line:end".
                if line.endswith(":end"):
                    final_line = line[:-len(":end")]
                    if final_line:
                        lines.append(final_line)
                    paste_ended = True
                    break

                lines.append(line)

        finally:
            # Always restore terminal settings
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
    else:
        # Non-TTY fallback (tests, pipes): use line-buffered reading
        while True:
            line = sys.stdin.readline()

            if line == "":
                raise EOFError

            line = line.rstrip("\r\n")

            if line == ":end":
                paste_ended = True
                break

            # Handle a clipboard whose final line has no trailing newline
            if line.endswith(":end"):
                final_line = line[:-len(":end")]
                if final_line:
                    lines.append(final_line)
                paste_ended = True
                break

            lines.append(line)

    # Clear visual confirmation that paste mode ended
    if paste_ended:
        print("─" * 60, file=sys.stderr)
        print("✅ Paste collected ({} lines). Dispatching...".format(len(lines)), file=sys.stderr)
        print("─" * 60 + "\n", file=sys.stderr)
    else:
        print("─" * 60, file=sys.stderr)
        print("⚠️  Paste ended without :end terminator", file=sys.stderr)
        print("─" * 60 + "\n", file=sys.stderr)

    return "\n".join(lines)



def normalize_user_input(text: str) -> str:
    """
    Remove one or more accidentally pasted terminal prompts from the
    beginning of a user turn, such as "You> You> explain this".

    Occurrences elsewhere are preserved so code and quoted transcripts
    are not modified.
    """
    cleaned, count = re.subn(
        r"^(?:[ \t]*You>[ \t]*)+",
        "",
        text,
        count=1,
        flags=re.IGNORECASE,
    )

    if count:
        print(
            "[i] Removed an accidental leading 'You>' prompt marker.",
            file=sys.stderr,
        )

    return cleaned


def model_display_label(model_alias: str) -> str:
    """Derive a short terminal label such as 'qwen' or 'devstral'."""
    label = re.split(r"[-_]", model_alias.strip(), maxsplit=1)[0]
    return label or model_alias


def api_display_label(provider: str, model_id: str) -> str:
    """0.55.8 Task 4 (0541 plan Item C): the API assistant's label is the model's READABLE
    name — the same source the picker rows use (model_names.readable) — never the local-alias
    shortener, which truncated 'mistralai/mistral-large-4-1t-a52b' to 'mistralai'. No model
    id (roster-only provider) labels with the provider name."""
    if model_id:
        try:
            import model_names
            return model_names.readable(model_id)
        except Exception:
            return model_id
    return provider


def history_char_count(history: list) -> int:
    """Return a conservative character count for retained raw messages."""
    return sum(len(turn.get("content", "")) for turn in history)


def compact_history_if_needed(
    history: list,
    rolling_summary: str,
    max_chars: int,
    port: int | None,
    model_alias: str,
    max_tokens: int,
):
    """
    Summarize the oldest complete turns before removing them.

    The newest complete turn is always retained verbatim. Raw history is
    returned unchanged if summarization fails.
    """
    if max_chars <= 0:
        return history, rolling_summary, 0

    total_chars = history_char_count(history) + len(rolling_summary)
    if total_chars <= max_chars:
        return history, rolling_summary, 0

    turn_pairs = [
        history[index:index + 2]
        for index in range(0, len(history), 2)
    ]

    if len(turn_pairs) < 2:
        print(
            "[!] Context exceeds the configured history budget, but the "
            "newest turn will not be discarded. Consider a larger "
            "--max-history-chars value.",
            file=sys.stderr,
        )
        return history, rolling_summary, 0

    # Leave roughly 55% of the budget for recent verbatim turns. The rolling
    # summary and the user's next message use the remaining headroom.
    recent_budget = max(1, int(max_chars * 0.55))
    retained_reversed = []
    retained_chars = 0

    for pair in reversed(turn_pairs):
        pair_chars = sum(len(turn.get("content", "")) for turn in pair)

        # Always retain the newest complete turn, even if it is unusually
        # large. Attachment-size controls will be handled separately.
        if not retained_reversed:
            retained_reversed.append(pair)
            retained_chars += pair_chars
            continue

        if retained_chars + pair_chars > recent_budget:
            break

        retained_reversed.append(pair)
        retained_chars += pair_chars

    retained_pairs = list(reversed(retained_reversed))
    compact_pair_count = len(turn_pairs) - len(retained_pairs)

    if compact_pair_count <= 0:
        print(
            "[!] Context exceeds the configured history budget, but no "
            "older complete turns can be compacted safely.",
            file=sys.stderr,
        )
        return history, rolling_summary, 0

    compact_pairs = turn_pairs[:compact_pair_count]
    compact_messages = [
        turn
        for pair in compact_pairs
        for turn in pair
    ]
    retained_history = [
        turn
        for pair in retained_pairs
        for turn in pair
    ]

    transcript_parts = []
    for turn in compact_messages:
        role = turn.get("role", "unknown").upper()
        transcript_parts.append(f"[{role}]\n{turn.get('content', '')}")

    previous_summary = rolling_summary.strip() or "(none)"
    transcript = "\n\n".join(transcript_parts)

    summary_instruction = f"""Maintain a compact, factual session memory.

Merge the previous rolling summary with the older conversation turns below.
Preserve decisions, user preferences, unresolved work, constraints, exact
identifiers, paths, commands, error messages, numeric values, and important
code literals. Do not invent facts. Do not include hidden reasoning. Write a
concise summary intended to restore context for future assistant turns.

PREVIOUS ROLLING SUMMARY:
{previous_summary}

OLDER TURNS TO COMPACT:
{transcript}
"""

    print(
        f"[i] Context is approaching its limit; compacting "
        f"{len(compact_messages)} older messages…",
        file=sys.stderr,
    )

    summary = dispatch_messages(
        port,
        model_alias,
        [{"role": "user", "content": summary_instruction}],
        min(max_tokens, 1536),
    )

    if not summary:
        print(
            "[!] History compaction failed; no raw messages were removed.",
            file=sys.stderr,
        )
        return history, rolling_summary, 0

    print(
        f"[✓] Compacted {len(compact_messages)} older messages into "
        "rolling session context.",
        file=sys.stderr,
    )
    return retained_history, summary, len(compact_messages)


def print_context_status(
    history: list,
    rolling_summary: str,
    max_chars: int,
    compacted_messages: int,
) -> None:
    """Print the current in-memory context state without calling the model."""
    raw_chars = history_char_count(history)
    summary_chars = len(rolling_summary)
    budget_text = "unlimited" if max_chars <= 0 else f"{max_chars:,} chars"

    print("\n--- Conversation Context ---")
    print(f"Raw messages retained: {len(history)}")
    print(f"Raw history size: {raw_chars:,} chars")
    print(f"Rolling summary: {'present' if rolling_summary else 'not created'}")
    print(f"Rolling summary size: {summary_chars:,} chars")
    print(f"Messages compacted this session: {compacted_messages}")
    print(f"Soft history compaction threshold: {budget_text}")
    print("----------------------------\n")



def validate_session_name(session_name: str) -> str:
    """Validate a portable session name and reject paths/traversal."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", session_name):
        raise ValueError(
            "Session names must be 1-80 characters, begin with a letter "
            "or digit, and contain only letters, digits, dot, underscore, "
            "or hyphen."
        )
    return session_name


def named_session_path(session_name: str) -> str:
    """Return the JSON path for a validated named session."""
    validated = validate_session_name(session_name)
    return os.path.join(SESSION_DIR, f"{validated}.json")


def save_named_session(
    session_name: str,
    model_alias: str,
    history: list,
    rolling_summary: str,
    compacted_messages: int,
) -> str:
    """Atomically save conversation state with owner-only permissions."""
    session_path = named_session_path(session_name)
    session_dir = os.path.dirname(session_path)
    os.makedirs(session_dir, mode=0o700, exist_ok=True)
    os.chmod(session_dir, 0o700)

    payload = {
        "schema_version": 1,
        "session_name": session_name,
        "model_alias": model_alias,
        "conversation_history": history,
        "rolling_summary": rolling_summary,
        "compacted_message_count": compacted_messages,
        "updated_at_unix": int(time.time()),
    }

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{session_name}.",
        suffix=".tmp",
        dir=session_dir,
        text=True,
    )

    try:
        os.chmod(temporary_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, session_path)
        os.chmod(session_path, 0o600)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)

    return session_path


def load_named_session(
    session_name: str,
    requested_model: str,
    allow_model_mismatch: bool,
):
    """Load and validate a named session, or return empty state if new."""
    session_path = named_session_path(session_name)

    if not os.path.isfile(session_path):
        return [], "", 0, session_path, False

    try:
        with open(session_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not load session file {session_path}: {exc}") from exc

    if payload.get("schema_version") != 1:
        raise ValueError(
            f"Unsupported session schema in {session_path}: "
            f"{payload.get('schema_version')!r}"
        )

    saved_model = payload.get("model_alias")
    if saved_model != requested_model and not allow_model_mismatch:
        raise ValueError(
            f"Session '{session_name}' was saved with model "
            f"'{saved_model}', not '{requested_model}'. Use the saved model "
            "or pass --allow-session-model-mismatch deliberately."
        )

    history = payload.get("conversation_history")
    if not isinstance(history, list):
        raise ValueError("Session conversation_history must be a list.")

    validated_history = []
    for index, turn in enumerate(history):
        if not isinstance(turn, dict):
            raise ValueError(f"Session message {index} must be an object.")
        role = turn.get("role")
        content = turn.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            raise ValueError(
                f"Session message {index} has an invalid role or content."
            )
        validated_history.append({"role": role, "content": content})

    rolling_summary = payload.get("rolling_summary", "")
    compacted_messages = payload.get("compacted_message_count", 0)

    if not isinstance(rolling_summary, str):
        raise ValueError("Session rolling_summary must be a string.")
    if not isinstance(compacted_messages, int) or compacted_messages < 0:
        raise ValueError("Session compacted_message_count must be non-negative.")

    return (
        validated_history,
        rolling_summary,
        compacted_messages,
        session_path,
        True,
    )


def autosave_named_session(
    session_name,
    model_alias: str,
    history: list,
    rolling_summary: str,
    compacted_messages: int,
    announce: bool = False,
):
    """Save named state; ephemeral sessions remain entirely in memory."""
    if not session_name:
        return None

    try:
        session_path = save_named_session(
            session_name,
            model_alias,
            history,
            rolling_summary,
            compacted_messages,
        )
    except (OSError, ValueError) as exc:
        print(f"[!] Could not save session: {exc}", file=sys.stderr)
        return None

    if announce:
        print(f"[✓] Session saved: {session_path}", file=sys.stderr)
    return session_path


def main():
    global PROGRESS_MODE, PROGRESS_LABEL, REASONING_EFFORT

    parser = argparse.ArgumentParser(
        description="lowkey — dispatch a prompt to a local MLX model"
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    parser.add_argument(
        "--model",
        default="qwen-3.8-operator",
        help="Local model alias (e.g. qwen-3.8-operator, qwen-3.8-thinking, gemma-4-26b)",
    )
    parser.add_argument(
        "--provider",
        default="",
        help="Free remote API provider id (e.g. nvidia, gemini — see remote-agent-dispatch.py "
             "--help); with it, requests route through that provider instead of a local model",
    )
    parser.add_argument(
        "--api-model",
        default="",
        help="Upstream model id for --provider (e.g. mistralai/mistral-large-4 on nvidia); "
             "defaults to the provider's first known-good model",
    )
    parser.add_argument(
        "--profile",
        default="",
        help="Local runtime profile ID (e.g., qwen38-rapid-operator); if given, overrides --model "
             "and selects exact backend/thinking configuration",
    )
    parser.add_argument("--prompt", required=False, help="Task prompt for the local model")
    parser.add_argument("--files", nargs="*", help="Optional file paths to include as context")
    parser.add_argument("--max-tokens", type=int, default=4096, help="Max tokens to generate")
    parser.add_argument(
        "--effort",
        choices=REASONING_EFFORTS,
        default=None,
        help=(
            "Reasoning effort sent as reasoning_effort on every request "
            "(conversation and one-shot); omitted when not given"
        ),
    )
    parser.add_argument(
        "--max-history-chars",
        type=int,
        default=48000,
        help=(
            "Soft threshold for compacting older conversation history; "
            "the newest turn may exceed it; use 0 for unlimited"
        ),
    )
    parser.add_argument(
        "--max-file-chars",
        type=int,
        default=48000,
        help=(
            "Maximum characters per attached text file; oversized files "
            "are rejected; use 0 for unlimited"
        ),
    )
    parser.add_argument(
        "--session",
        help="Create or resume a named conversation session",
    )
    parser.add_argument(
        "--allow-session-model-mismatch",
        action="store_true",
        help="Deliberately resume a session using a different model alias",
    )
    parser.add_argument(
        "--progress",
        choices=("compact", "verbose", "quiet"),
        default="compact",
        help="Inference progress display (default: compact)",
    )
    parser.add_argument("--convo", action="store_true", help="Enable continuous conversation mode")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and show what would launch, without starting a session",
    )

    args = parser.parse_args()
    if args.api_model and not args.provider:
        parser.error("--api-model requires --provider")
    global API_PROVIDER, API_MODEL
    API_PROVIDER = args.provider or None
    API_MODEL = args.api_model
    if API_PROVIDER and not API_MODEL:
        import remote_provider_core
        _p = remote_provider_core.get(API_PROVIDER)
        API_MODEL = (_p.default_models[0] if _p and getattr(_p, "default_models", None) else "")
    # 0.54.0: with --provider the session is keyed and labelled on the API model, never on the
    # local default alias (that is why an API launch used to show/ resume as "qwen").
    if API_PROVIDER:
        session_model = f"{API_PROVIDER}:{API_MODEL}"
        assistant_label = api_display_label(API_PROVIDER, API_MODEL)
    else:
        session_model = args.model
        assistant_label = model_display_label(args.model)
    PROGRESS_MODE = args.progress
    PROGRESS_LABEL = assistant_label
    REASONING_EFFORT = args.effort

    # Default to conversation mode if no arguments provided (no --prompt, no --convo, no other action flags)
    # This allows `lowkey` with no args to launch directly into convo mode
    no_args_provided = (
        not args.prompt
        and not args.convo
        and not args.files
        and not args.session
    )
    if no_args_provided:
        args.convo = True

    # Validate arguments
    if not args.convo and not args.prompt:
        parser.error("--prompt is required unless --convo is specified.")

    if args.session and not args.convo:
        parser.error("--session requires --convo.")

    if args.allow_session_model_mismatch and not args.session:
        parser.error("--allow-session-model-mismatch requires --session.")

    # If --profile is given, it overrides --model
    if args.profile:
        # Use the profile to find the model alias
        # 0.54.0: no `import os` here — a function-level import makes `os` a LOCAL of main(),
        # so `:file` (os.path.abspath below) raised UnboundLocalError whenever --profile was
        # absent. os is already imported at module level.
        sys_path = sys.path; sys_path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        from load_profile_models import load_profiles
        profiles = load_profiles()
        found = False
        for p in profiles:
            if p['profile_id'] == args.profile:
                args.model = p['alias']
                break
        else:
            parser.error(f"Profile not found: {args.profile}")

    if args.session:
        try:
            validate_session_name(args.session)
        except ValueError as exc:
            parser.error(str(exc))

    # DRY-RUN: show resolved configuration and exit without launching
    if args.dry_run:
        print("=== DRY RUN — lowkey-cli.py configuration ===")
        if API_PROVIDER:
            print(f"  Provider       : {API_PROVIDER}")
            print(f"  API model      : {API_MODEL}")
        else:
            print(f"  Model alias    : {args.model}")
        print(f"  Display label  : {assistant_label}")
        print(f"  Mode           : {'conversation' if args.convo else 'single-shot'}")
        if args.prompt:
            print(f"  Prompt         : {args.prompt[:80]}{'...' if len(args.prompt) > 80 else ''}")
        if args.files:
            print(f"  Files          : {', '.join(args.files)}")
        print(f"  Max tokens     : {args.max_tokens}")
        print(f"  Effort         : {args.effort or 'server default (reasoning_effort omitted)'}")
        print(f"  Max history    : {args.max_history_chars} chars ({'unlimited' if args.max_history_chars == 0 else 'limited'})")
        print(f"  Max file       : {args.max_file_chars} chars ({'unlimited' if args.max_file_chars == 0 else 'limited'})")
        print(f"  Session        : {args.session if args.session else 'none (ephemeral)'}")
        print(f"  Model mismatch : {'ALLOWED' if args.allow_session_model_mismatch else 'BLOCKED'}")
        print(f"  Progress       : {args.progress}")
        if not API_PROVIDER:
            print(f"  Hotswap script : {HOTSWAP_SCRIPT}")
        print(f"  Librarian      : {LIBRARIAN_SCRIPT}")
        print(f"  Session dir    : {SESSION_DIR}")
        print()
        if API_PROVIDER:
            print("  Would dispatch via the API provider — NO local server, no hotswap.")
        else:
            print("  Would hotswap model, start server, and dispatch.")
        print("  DRY RUN — nothing started, no network call made.")
        sys.exit(0)

    # 0.54.0: an API selection never starts a local server — the hotswap (and its 16 GB load)
    # ran unconditionally before, so `--provider nvidia --api-model …` still launched a local
    # Qwen. All dispatch paths (single-shot, convo, compaction) divert to the API inside
    # dispatch_messages; port stays None and is never used in API mode.
    if API_PROVIDER:
        port = None
        served_model_id = API_MODEL
        print(f"[✓] API model {API_PROVIDER}:{API_MODEL} (no local server started)",
              file=sys.stderr)
    else:
        print(f"[*] Hotswapping local model '{args.model}'...", file=sys.stderr)
        # R3.6: declare the server's lifetime at obtain time — `session` for a convo window,
        # `once` for a one-shot — and release it on exit (a SIGKILL leaves a dead holder that
        # the next reclaim drops and stops).
        pr = hotswap_get_port(args.model, holder_kind="session" if args.convo else "once")
        port, served_model_id = pr
        if pr.holder_id:
            import atexit
            atexit.register(_release_holder, port, pr.holder_id)
        print(f"[✓] Local model ready on port {port} (serves: {served_model_id})", file=sys.stderr)

    # --- CONVOLUTION MODE ---
    if args.convo:
        print("\n" + "="*60)
        print(f"CONVERSATION MODE ACTIVE — {assistant_label}")
        print("="*60)
        print("Type your prompt and press Enter.")
        print("Type ':paste' for multiline input; finish with ':end' on its own line.")
        print("Type ':file PATH' to attach a text file during this conversation.")
        print("Type ':context' for context usage or ':summary' to inspect compacted history.")
        print("Type ':session' for save status or ':save' to save explicitly.")
        print("Type 'exit', 'quit', or 'q' to end the session.")
        print("="*60 + "\n")

        # History for context: List of (role, content)
        # We store the full text including file contexts if they were added in the first prompt
        conversation_history = []
        rolling_summary = ""
        compacted_message_count = 0
        active_session_path = None

        if args.session:
            try:
                (
                    conversation_history,
                    rolling_summary,
                    compacted_message_count,
                    active_session_path,
                    resumed_existing_session,
                ) = load_named_session(
                    args.session,
                    session_model,
                    args.allow_session_model_mismatch,
                )
            except ValueError as exc:
                print(f"[-] {exc}", file=sys.stderr)
                sys.exit(2)

            if resumed_existing_session:
                print(
                    f"[✓] Resumed session '{args.session}' with "
                    f"{len(conversation_history)} raw messages and "
                    f"{compacted_message_count} compacted messages.",
                    file=sys.stderr,
                )
            else:
                print(
                    f"[i] Starting new named session '{args.session}'.",
                    file=sys.stderr,
                )

        # If an initial prompt was provided, process it first
        if args.prompt:
            # Handle file attachments for the first prompt only (as per original script behavior)
            file_context = read_files_context(args.files, args.max_file_chars)
            initial_prompt = file_context + args.prompt
            
            print(f"User: {args.prompt}")
            if file_context:
                print(f"  (Files attached: {', '.join(args.files)})")
            
            initial_messages = []
            if rolling_summary:
                initial_messages.append(
                    {
                        "role": "system",
                        "content": (
                            "Rolling summary of earlier context in this "
                            "conversation process. Use it as memory, but "
                            "follow the user's current request:\n"
                            + rolling_summary
                        ),
                    }
                )
            initial_messages.extend(conversation_history)
            initial_messages.append({"role": "user", "content": initial_prompt})

            response = dispatch_messages(
                port,
                served_model_id,
                initial_messages,
                args.max_tokens,
            )

            if response:
                print(f"{assistant_label}: {response}\n")
                conversation_history.append(
                    {"role": "user", "content": initial_prompt}
                )
                conversation_history.append(
                    {"role": "assistant", "content": response}
                )
                active_session_path = autosave_named_session(
                    args.session,
                    session_model,
                    conversation_history,
                    rolling_summary,
                    compacted_message_count,
                ) or active_session_path
            else:
                print(
                    f"{assistant_label}: "
                    "[No response received; the turn was not added to history.]\n"
                )

        # Start the loop
        while True:
            try:
                user_input = normalize_user_input(
                    read_conversation_input()
                )
            except (EOFError, KeyboardInterrupt):
                active_session_path = autosave_named_session(
                    args.session,
                    session_model,
                    conversation_history,
                    rolling_summary,
                    compacted_message_count,
                ) or active_session_path
                print("\nGoodbye.")
                break

            if not user_input.strip():
                continue

            command = user_input.strip().lower()

            if command == ":file" or command.startswith(":file "):
                file_path = user_input.strip()[len(":file"):].strip()

                if (
                    len(file_path) >= 2
                    and file_path[0] == file_path[-1]
                    and file_path[0] in ("'", '"')
                ):
                    file_path = file_path[1:-1]

                if not file_path:
                    print("\n[!] Usage: :file PATH\n")
                    continue

                file_context = read_files_context(
                    [file_path],
                    args.max_file_chars,
                )
                if not file_context:
                    continue

                expanded_path = os.path.abspath(os.path.expanduser(file_path))
                print(f"[i] Attached file: {expanded_path}", file=sys.stderr)
                user_input = (
                    file_context
                    + "The user attached this file during the conversation. "
                    + "Read it as context and briefly acknowledge the attachment."
                )

            if command == ":session":
                if args.session:
                    print("\n--- Named Session ---")
                    print(f"Name: {args.session}")
                    print(f"Model: {session_model}")
                    print(f"Path: {active_session_path or named_session_path(args.session)}")
                    print("Autosave: enabled")
                    print("---------------------\n")
                else:
                    print(
                        "\n[i] This is an ephemeral session. Start with "
                        "--session NAME to enable save/resume.\n"
                    )
                continue

            if command == ":save":
                if not args.session:
                    print(
                        "\n[!] This session has no name. Restart with "
                        "--session NAME to enable saving.\n"
                    )
                    continue

                active_session_path = autosave_named_session(
                    args.session,
                    session_model,
                    conversation_history,
                    rolling_summary,
                    compacted_message_count,
                    announce=True,
                ) or active_session_path
                continue

            if command == ":context":
                print_context_status(
                    conversation_history,
                    rolling_summary,
                    args.max_history_chars,
                    compacted_message_count,
                )
                continue

            if command == ":summary":
                if rolling_summary:
                    print(f"\n--- Rolling Summary ---\n{rolling_summary}\n-----------------------\n")
                else:
                    print("\n[i] No rolling summary has been created yet.\n")
                continue

            if command in ['exit', 'quit', 'q']:
                active_session_path = autosave_named_session(
                    args.session,
                    session_model,
                    conversation_history,
                    rolling_summary,
                    compacted_message_count,
                ) or active_session_path
                print("Goodbye.")
                break

            (
                compacted_history,
                candidate_summary,
                newly_compacted,
            ) = compact_history_if_needed(
                conversation_history,
                rolling_summary,
                args.max_history_chars,
                port,
                served_model_id,
                args.max_tokens,
            )

            if newly_compacted:
                conversation_history = compacted_history
                rolling_summary = candidate_summary
                compacted_message_count += newly_compacted
                active_session_path = autosave_named_session(
                    args.session,
                    session_model,
                    conversation_history,
                    rolling_summary,
                    compacted_message_count,
                ) or active_session_path

            current_messages = []
            if rolling_summary:
                current_messages.append(
                    {
                        "role": "system",
                        "content": (
                            "Rolling summary of earlier context in this conversation process. "
                            "Use it as memory, but follow the user's current request:\n"
                            + rolling_summary
                        ),
                    }
                )

            current_messages.extend(
                {"role": turn["role"], "content": turn["content"]}
                for turn in conversation_history
            )
            current_messages.append({"role": "user", "content": user_input})

            response = dispatch_messages(
                port,
                served_model_id,
                current_messages,
                args.max_tokens,
            )

            if not response:
                print(
                    f"{assistant_label}: "
                    "[No response received; the turn was not added to history.]\n"
                )
                continue

            print(f"{assistant_label}: {response}\n")

            # Update history only after a successful response.
            conversation_history.append(
                {"role": "user", "content": user_input}
            )
            conversation_history.append(
                {"role": "assistant", "content": response}
            )
            active_session_path = autosave_named_session(
                args.session,
                session_model,
                conversation_history,
                rolling_summary,
                compacted_message_count,
            ) or active_session_path

    # --- SINGLE-SHOT MODE (Original Behavior) ---
    else:
        prompt_text = args.prompt
        if args.files:
            file_context = read_files_context(args.files, args.max_file_chars)
            prompt_text = file_context + prompt_text

        if args.progress == "verbose":
            print(
                f"[*] Dispatching prompt to local server (port {port})...",
                file=sys.stderr,
            )
        
        output_text = run_single_prompt(port, served_model_id, prompt_text, args.max_tokens)
        
        if output_text:
            print(output_text)
        else:
            print("[-] No output received from local model server.", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()