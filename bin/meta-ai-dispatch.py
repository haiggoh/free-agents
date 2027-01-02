#!/usr/bin/env python3
"""meta-ai-dispatch.py — one dispatch to logged-out meta.ai (Plan B Task 4).

The browser lane: a throwaway Chrome instance, one stateless QC prompt, never the
user's identity. Run by the dispatcher on venv_python() (see meta_ai_policy.py).

Usage:
  meta-ai-dispatch.py --prompt-file F --outdir D [--timeout S]

Exit codes: 0 answer written · 3 unavailable (not opted in, no venv, no Chrome,
            guard refused, machine lock timed out) · 4 rate gate
            (spacing / daily guard / blocked for today) · 5 failed (Unexpected
            -> also blocks the lane for today).
The stderr verdict line starts with "✖ META-AI".

Env: FA_META_AI_CONFIG_DIR / FA_SESSION_MENU_CONFIG_DIR (the csl settings dir);
     FA_META_AI_VENV (the browser venv); FA_STATE_DIR (default
     ~/.local/state/free-agents); FA_META_AI_FAKE (test-only: a module exposing
     `make_launch` or `page`, used instead of real Chrome); FA_META_AI_HEADED.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import meta_ai_lane as lane  # noqa: E402
import meta_ai_policy as policy  # noqa: E402

CHROME = Path("/Applications/Google Chrome.app")


def _verdict(msg: str) -> None:
    print(f"✖ META-AI {msg}", file=sys.stderr)


def _chrome_installed() -> bool:
    return CHROME.is_dir()


def _fake_launch(env):
    """Test-only: build a launch callable from FA_META_AI_FAKE."""
    path = env.get("FA_META_AI_FAKE")
    if not path or not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("meta_ai_fake_dispatch", path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        return None
    if hasattr(mod, "make_launch"):
        try:
            return mod.make_launch()
        except Exception:
            return None
    if hasattr(mod, "page"):
        try:
            return _make_launch(mod.page)
        except Exception:
            return None
    return None


def _make_launch(page):
    """Build a launch callable wrapping a fake page (test-only seam)."""
    class _Browser:
        def close(self):
            page.calls.append(("browser.close",))

    class _Context:
        def close(self):
            page.calls.append(("context.close",))

        def new_page(self):
            return page

    def launch():
        return lane.Session(_Browser(), _Context(), page)

    return launch


def main(argv=None) -> int:
    import argparse

    p = argparse.ArgumentParser(
        description="Run one dispatch to logged-out meta.ai in a throwaway Chrome.")
    p.add_argument("--prompt-file", required=True, help="file holding the prompt text")
    p.add_argument("--outdir", required=True, help="directory for output.txt")
    p.add_argument("--timeout", type=float, default=240.0,
                   help="seconds before the dispatch fails (default 240)")
    args = p.parse_args(argv)
    env = os.environ

    if not policy.enabled(env):
        _verdict("meta.ai guest lane is off (csl → API Keys)")
        return 3
    if policy.venv_python(env) is None:
        _verdict("meta.ai browser venv missing (meta_ai_policy.py install)")
        return 3
    if not _chrome_installed():
        _verdict("Google Chrome not installed")
        return 3

    state_dir = lane._default_state_dir(env)
    now = time.time()
    reason = lane.rate_gate(state_dir, now)
    if reason:
        _verdict(reason)
        return 4

    timeout = max(args.timeout, 1.0)
    try:
        with lane.machine_lock(state_dir, timeout):
            launch = _fake_launch(env)
            session = lane.open_page(launch) if launch else lane.open_page()
            try:
                prompt = Path(args.prompt_file).read_text(encoding="utf-8")
                lane.send(session, prompt)
                answer = lane.read_answer(session.page, timeout_s=int(timeout))
            finally:
                session.close()
    except lane.GuardRefused as exc:
        _verdict(str(exc))
        return 3
    except lane.Unexpected as exc:
        lane.block_today(state_dir, str(exc))
        _verdict(str(exc))
        return 5
    except TimeoutError:
        _verdict("meta.ai machine lock timed out")
        return 3

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "output.txt"), "w", encoding="utf-8") as f:
        f.write(answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
