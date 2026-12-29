#!/usr/bin/env python3
"""Local broker routes, loaded on first use.

A local route (upstream "local:<alias>") is served by the stdlib front itself, never by LiteLLM: on the first
request LocalPool runs `local-llm-hotswap.sh <alias>`, which lands the model on a free port in
LA_PORT_START..LA_PORT_MAX (or reuses a healthy server, and never kills one), then the front forwards the
Anthropic Messages request to that port. The broker only ever CONNECTS to local servers; it never stops one.

Env: FA_BROKER_HOTSWAP (hotswap script, default bin/local-llm-hotswap.sh), FA_BROKER_LOCAL_LOAD_S (first-load
bound, default 900 s). Run with --help for this text.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import fa_tls  # noqa: E402  (policy: every urlopen site passes the shared client context)
from fa_broker_routes import Route, route_name  # noqa: E402

META_DIR = Path.home() / ".claude" / "logs" / "local-agents-configs"  # where hotswap writes server_<port>.meta
PROXY_BAND = (4141, 4190)
SESSION_BAND = (8000, 8010)  # live local sessions are served here too: never a target for broker traffic


def _reserved(port) -> bool:
    """True for a port no broker traffic may go to: not an int, or inside a live band (proxies or local sessions)."""
    return not isinstance(port, int) or any(lo <= port <= hi for lo, hi in (PROXY_BAND, SESSION_BAND))
_LOAD_DEFAULT_S = 900.0


class LocalLoadError(RuntimeError):
    pass


def load_bound_s() -> float:
    """FA_BROKER_LOCAL_LOAD_S, default 900; set but not a positive number raises ValueError naming it."""
    raw = os.environ.get("FA_BROKER_LOCAL_LOAD_S")
    if raw is None:
        return _LOAD_DEFAULT_S
    try:
        value = float(raw)
        if value <= 0:
            raise ValueError
    except ValueError:
        raise ValueError(f"FA_BROKER_LOCAL_LOAD_S must be a positive number of seconds (default 900), got {raw!r}")
    return value


def hotswap_path() -> str:
    """FA_BROKER_HOTSWAP, default bin/local-llm-hotswap.sh; set but not an executable file raises ValueError."""
    raw = os.environ.get("FA_BROKER_HOTSWAP")
    path = Path(raw) if raw is not None else BIN / "local-llm-hotswap.sh"
    if not (path.is_file() and os.access(path, os.X_OK)):
        which = "FA_BROKER_HOTSWAP" if raw is not None else "the hotswap script"
        raise ValueError(f"{which} {path} is not an executable file")
    return str(path)


def _context_from_config():
    path = BIN / "estimate-model-footprint.py"
    try:
        spec = importlib.util.spec_from_file_location("_fa_footprint", path)
        if spec is None or spec.loader is None:
            raise ImportError("no loader")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.context_from_config
    except Exception as exc:  # any failure here must exit 2 with a name, never a traceback
        raise ValueError(f"{path.name} could not be loaded ({exc.__class__.__name__})") from exc


_RESOLVE = r'''
. "$1/config/config-lib.sh" || exit 3
la_load_config >/dev/null 2>&1 || exit 3
shift
for a in "$@"; do
  la_on_disk "$a" && printf '%s\t%s\n' "$a" "$LA_MODELS_DIR/${LA_SUBDIR[$a]}"
done
exit 0
'''


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # a 3xx comes back as the answer: the prompt is never re-sent elsewhere
        return None


def _no_proxy_open(req, timeout: float):
    """urlopen for 127.0.0.1 that ignores http_proxy & co. and follows no redirect: a local (private) request
    never rides an env proxy and never leaves the machine."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                                         urllib.request.HTTPSHandler(context=fa_tls.client_context()))
    return opener.open(req, timeout=timeout)


LADDER = BIN.parent / "config" / "dispatch-preferences.json"


def ladder_locals(path: Path = LADDER) -> list[tuple[str, str]]:
    """(alias, model name) per local rung of the dispatch ladder — smoke-tested, not excluded, one per model (an
    -operator/-thinking pair is one model: csl's _model_identity). Unreadable ladder -> [] (no local route)."""
    try:
        prefs = json.loads(Path(path).read_text(encoding="utf-8"))
        order, exclusions = prefs.get("order") or [], prefs.get("exclusions") or []
    except (OSError, ValueError, AttributeError):
        return []
    from session_picker_model import _model_identity  # noqa: E402  (reuse csl's rule, never a copy)

    banned = {e.get("id") for e in exclusions if isinstance(e, dict)}
    seen, out = set(), []
    for e in order:
        if not isinstance(e, dict) or e.get("kind") != "local" or e.get("smoke_tested") is not True or e.get("id") in banned:
            continue
        alias = e.get("alias")
        if not isinstance(alias, str) or not alias or _model_identity(alias) in seen:
            continue
        seen.add(_model_identity(alias))
        name = re.sub(r"\s*\([^)]*\)\s*$", "", str(e.get("display") or "")) or alias
        out.append((alias, name))
    return out


def _shared_server(alias: str) -> Optional[tuple[int, str]]:
    """(port, model_id) when the user's live local server already serves `alias` (bin/local-fallback-config.py
    shared_server_for, user 2026-12-28: reuse it, never load a second copy). Requests only. Never raises."""
    try:
        spec = importlib.util.spec_from_file_location("_fa_local_fallback", BIN / "local-fallback-config.py")
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.shared_server_for(alias)
    except Exception:  # a broken helper must not stop the hotswap path
        return None


def _on_disk_dirs(aliases: list[str]) -> dict[str, Path]:
    """{alias: model dir} for the aliases whose weights are really on disk, via the registry's own la_on_disk."""
    if not aliases:
        return {}
    try:
        proc = subprocess.run(["bash", "-c", _RESOLVE, "_", str(BIN.parent), *aliases],
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:  # no bash, or config-lib hung: callers exit 2
        raise ValueError(f"local model registry could not be read ({exc.__class__.__name__})") from exc
    if proc.returncode != 0:
        raise ValueError(f"local model registry could not be read (config-lib exit {proc.returncode}; it needs bash 4+)")
    out = {}
    for line in proc.stdout.splitlines():
        alias, _, path = line.partition("\t")
        if alias and path:
            out[alias] = Path(path)
    return out


def local_routes(models: list[tuple[str, str]]) -> list[Route]:
    """One free route per on-disk (alias, model name), labelled "<model> · local"; window from the model's
    config.json (unknown -> None, then hidden)."""
    names = dict(models)
    aliases = [a for a, _ in models]
    dirs = _on_disk_dirs(list(aliases))
    if not dirs:
        return []
    ctx_of = _context_from_config()
    routes = []
    for alias in aliases:
        d = dirs.get(alias)
        if d is None:
            continue
        try:
            window = ctx_of(json.loads((d / "config.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            window = None
        routes.append(Route(name=route_name(alias), label=f"{names[alias]} · local", kind="free",
                            upstream=f"local:{alias}", window=window))
    return routes


def _meta(meta_dir: Path, port: int) -> dict:
    try:
        text = (meta_dir / f"server_{port}.meta").read_text(encoding="utf-8")
    except OSError:
        return {}
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def _pid_alive(pid: str) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True


def _answers(port: int) -> bool:
    try:
        with _no_proxy_open(f"http://127.0.0.1:{port}/v1/models", timeout=2) as r:
            return r.status == 200
    except (OSError, urllib.error.URLError):
        return False


def _why(proc) -> str:
    """The reason a hotswap run gave no port: its first ❌/🛑 line plus the RAM preflight's "needs ~…" figures when
    present; else its last line. (Its last line is often an override hint, which is not a reason.)"""
    lines = [ln.strip() for ln in f"{proc.stdout}\n{proc.stderr}".splitlines() if ln.strip()]
    reason = next((ln for ln in lines if ln.startswith(("❌", "🛑"))), None)
    if reason is None:
        return (lines[-1] if lines else "no output")[:200]
    figures = next((ln for ln in lines if ln.startswith("needs ~")), None)
    return f"{reason} ({figures})"[:300] if figures else reason[:200]


class LocalPool:
    """One load at a time for this broker (two hotswaps would race for the first free port). A cached port is reused
    only while hotswap's own identity rule holds: its meta file names the same alias, its pid is alive, and it answers
    /v1/models. While alias A loads, a request for A waits for that load; a request for B that needs a load fails fast
    with a named error, and a request for an already-loaded B is served without waiting."""

    def __init__(self, hotswap: str, load_s: float, meta_dir: Path = META_DIR):
        self.hotswap = hotswap
        self.load_s = load_s
        self.meta_dir = Path(meta_dir)
        self._cond = threading.Condition()
        self._loading: Optional[str] = None
        self._failed: dict = {}  # alias -> the error its last load raised, for the requests that waited on it
        self._cache: dict[str, tuple[int, str]] = {}

    def _still_serves(self, alias: str, port: int) -> bool:
        meta = _meta(self.meta_dir, port)
        return meta.get("alias") == alias and _pid_alive(meta.get("pid", "")) and _answers(port)

    def port_for(self, alias: str) -> tuple[int, str]:
        shared = _shared_server(alias)  # the user's own server already serves it: send there, load nothing
        if shared is not None:
            port = shared[0]
            if _reserved(port):
                raise LocalLoadError(f"{alias}: the shared server's port {port!r} is not usable (live session bands); refused")
            return shared
        hit = self._cache.get(alias)
        if hit and self._still_serves(alias, hit[0]):  # outside the condition: a cache hit never waits on a load
            return hit
        with self._cond:
            waited = False
            while self._loading == alias:
                self._cond.wait()
                waited = True
            if waited and alias in self._cache:  # the load we waited for just finished
                return self._cache[alias]
            if waited and alias in self._failed:  # it failed: share its error, never re-run it per waiter (P1-8)
                raise self._failed[alias]
            if self._loading is not None:
                raise LocalLoadError(f"another local model ({self._loading}) is loading; retry {alias} once it is up")
            self._cache.pop(alias, None)
            self._loading = alias
        try:
            result = self._load(alias)
            with self._cond:
                self._cache[alias] = result
            return result
        except BaseException as exc:  # every failed load overwrites it, so a waiter never sees a stale one
            with self._cond:
                self._failed[alias] = exc
            raise
        finally:
            with self._cond:
                self._loading = None
                self._cond.notify_all()

    def _load(self, alias: str) -> tuple[int, str]:
        try:
            proc = subprocess.run([self.hotswap, alias], capture_output=True, text=True, timeout=self.load_s)
        except subprocess.TimeoutExpired:
            raise LocalLoadError(f"{alias}: still loading after {self.load_s:g}s (FA_BROKER_LOCAL_LOAD_S)")
        except OSError as exc:
            raise LocalLoadError(f"{alias}: hotswap could not run ({exc.__class__.__name__})")
        port_m = re.search(r"^SUCCESS_PORT=(\d+)$", proc.stdout, re.M)
        if not port_m:
            raise LocalLoadError(f"{alias}: hotswap gave no port (exit {proc.returncode}: {_why(proc)})")
        port = int(port_m.group(1))
        if _reserved(port):
            raise LocalLoadError(f"{alias}: hotswap returned port {port}, inside a live session band; refused")
        model_m = re.search(r"^DISPATCH_MODEL=(\S+)$", proc.stdout, re.M)
        return (port, model_m.group(1) if model_m else alias)


_KEEP_HEADERS = ("anthropic-version", "anthropic-beta", "content-type", "accept")


def forward(port: int, model: str, path: str, headers: dict, body: bytes, timeout: float):
    """POST the request to the local server with `model` rewritten. Only protocol headers ride along: the client's
    credential (the broker key) never reaches a local server. Returns the urllib response (an HTTPError IS one)."""
    try:
        obj = json.loads(body)
    except ValueError:
        obj = None
    if isinstance(obj, dict):
        obj["model"] = model
        body = json.dumps(obj).encode()
    fwd = {k: v for k, v in headers.items() if k.lower() in _KEEP_HEADERS}
    fwd.update({"x-api-key": "local-no-key", "accept-encoding": "identity", "content-length": str(len(body))})
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, headers=fwd, method="POST")
    try:
        return _no_proxy_open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return exc


def main(argv: Optional[list[str]] = None) -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
