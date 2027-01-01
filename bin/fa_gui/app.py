"""fa_gui/app.py — the NiceGUI pages (nicegui plan Task 9, user-tested feedback 2026-11-04).

Layout rules (user 2026-11-04, M3-flavored): ONE vertical list, one item per row, replicating
the Textual csl layout as closely as possible for parity. Menu rows are plain black text that
turns blue ONLY on hover, never underlined. Cycle rows are bare inline < and > icons (no box,
left arrow BEFORE the option); binary toggles get a switch (circle in oval), no arrows. Flat
small buttons, no soft shadows. Unknown routes render an empty page with a Back-to-Home row —
never a 404/dead end.

Element classes are the test contract: .nav-row[data-target], .action-row, .cycle-row with
.cycle-arrow/.cycle-value, .gui-search input, .group-header[data-group], .model-row[data-model],
.gui-launch, .empty-state. Home answers on / and /home.

NEVER set id on Quasar elements (input/button) — NiceGUI 3.19 drops them from the DOM
(measured 2026-11-04); use classes. ui.add_head_html in build() needs shared=True with @ui.page.
"""
from __future__ import annotations

import asyncio
import time
import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path

import session_picker_model as m
import picker_core as pc
import catalog_overlay as co
from fa_gui.adapter import TOOL_PAGES

# Cache-kind -> loader, mirroring the Textual picker's LOADERS map (session_picker.py:1371)
# plus its versions:/rcat: prefixes, so every screen that build_screen declares a prefetch
# kind for gets its data loaded on navigation — not just the two lanes.
PREFETCH_LOADERS = {"local": pc.load_local_models, "remote": pc.load_remote_agents,
                    "catalog": pc.load_catalog}


def _loader_for(kind: str):
    if kind.startswith("versions:"):
        return lambda: pc.load_versions(kind)
    if kind.startswith("rcat:"):
        return lambda: pc.load_remote_catalog(kind)
    return PREFETCH_LOADERS.get(kind)


def prompt_payload(target: str, scr) -> dict | None:
    """What a prompt:* dialog shows. Testable core of the dialog layer: for
    prompt:download-review it is the DownloadScreen's own review (aliases, total GB,
    fits) — the same object csl's confirm prompt renders."""
    if target == "prompt:download-review" and hasattr(scr, "review"):
        r = scr.review()
        return {"kind": "download-review", "aliases": list(r.aliases),
                "total_gb": r.total_gb, "fits": r.fits}
    if target.startswith("prompt:missing-cleanup:"):
        return {"kind": "missing-cleanup", "alias": target.split(":", 2)[2]}
    if target == "prompt:session":
        # csl's typed prompt: a text field, letters/digits/-/_ only (empty = ephemeral)
        return {"kind": "input",
                "prompt": "Set session name (letters, digits, - _; empty = ephemeral):"}
    if target == "prompt:oneshot":
        # csl's one-shot field: the lowkey screen turns the text into a --prompt launch
        return {"kind": "input", "prompt": "One-shot prompt:"}
    if target in ("prompt:rt-launchd-install", "prompt:rt-launchd-uninstall"):
        # csl's confirm (session_picker.py prompt:rt-launchd-*): same question + detail line
        verb = "Install" if target.endswith("-install") else "Remove"
        return {"kind": "confirm-launchd",
                "prompt": f"{verb} the weekly LaunchAgent update check?",
                "detail": "A per-user launchd job that checks for backend updates once a week.",
                "target": "tool:" + target.split(":", 1)[1]}
    if target == "prompt:rl-reset":
        # csl's confirm: the shared rate-limiter state file is deleted once per prompt
        return {"kind": "confirm-rl-reset",
                "prompt": "Delete the shared rate-limiter state file?"}
    if target == "prompt:cloud-probe":
        # csl's ConfirmPanel for the eligibility probe: one small request, asked first
        return {"kind": "confirm-probe",
                "prompt": "Run the auto-mode free-eligibility probe? (sends one small request)"}
    if target in ("prompt:paid-fallback", "prompt:meta-ai-guest"):
        # csl's consent ConfirmPanels (session_picker._confirm): the copy has ONE source per
        # policy — first line the question, last line the answer row, the middle the detail
        if target == "prompt:paid-fallback":
            import paid_lane_policy as _pl
            text, yes, what = _pl.consent_text(), "Yes, allow paid fallback", "paid fallback"
        else:
            import meta_ai_policy as _mag
            text, yes, what = _mag.warning_text(), "Yes, turn on the meta.ai guest lane", "meta.ai guest lane"
        lines = text.split("\n")
        return {"kind": "confirm-consent", "prompt": lines[0],
                "detail": "\n".join(lines[1:-1]).strip("\n"), "yes": yes,
                "no_msg": f"{what} stays OFF — nothing was saved"}
    if target.startswith("prompt:keys:key:"):
        # csl's typed key prompt (hidden field); the write goes through the same Store
        slug = target.split(":", 3)[3]
        return {"kind": "input", "slug": slug, "password": True,
                "prompt": f"API key/token for {slug} (hidden):"}
    if target.startswith("prompt:"):
        return {"kind": "confirm", "prompt": target}
    return None


def dispatch_argv(req) -> list:
    """The argv a dispatched LaunchRequest runs. command_for covers the launch lanes;
    tool: requests carry a ready-made argv (picker_core.tool_argv) — use it verbatim."""
    if req.lane == "tool":
        return req.argv[1:]
    return pc.command_for(req)


def dispatch_launch(req) -> None:
    """The delivery hook (Task 10): tests record the argv via FA_GUI_LAUNCH_STUB; in production
    the session opens in a real Terminal via fa_gui.terminal_host, with the plugin version in
    the env so the launched launcher can label itself."""
    argv = dispatch_argv(req)
    stub = os.environ.get("FA_GUI_LAUNCH_STUB")
    if stub:
        Path(stub).write_text(json.dumps({"argv": argv}))
        return
    from fa_gui import terminal_host
    from nicegui import ui
    env = dict(os.environ, LA_FREE_AGENTS_VERSION=m.plugin_version())
    res = terminal_host.open_in_terminal(argv, env, pc.REPO if hasattr(pc, "REPO") else pc.BIN.parent)
    ui.notify(f"launch {'ok' if res.accepted else 'FAILED'}: {res.detail}",
              type="positive" if res.accepted else "negative")


def _evict_script():
    """(script, None) for the clean-up rows, or (None, message) when FA_GUI_EVICT_SH (the test
    seam) is SET but names no file — an explicit override never falls back to the real sweep."""
    raw = os.environ.get("FA_GUI_EVICT_SH")
    if raw is None:
        if os.environ.get("FA_GUI_LAUNCH_STUB"):
            return None, None     # test mode: the sweep goes to the launch stub, nothing is counted
        return m.EVICT_SH, None
    p = Path(raw)
    if p.is_file():
        return p, None
    return None, f"FA_GUI_EVICT_SH={raw} does not exist: the clean-up rows are disabled"


def _run_evict(script, argv) -> tuple:
    """Run la-evict.sh (blocking; call off the UI thread) -> (rc, RESULT line) — csl's _evict_async."""
    import subprocess
    try:
        r = subprocess.run(["bash", str(script), *argv], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"la-evict.sh failed: {exc}"
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("RESULT:")]
    return r.returncode, (lines[-1] if lines else (r.stderr or "la-evict.sh printed no RESULT").strip())[:300]


# Process-global settings holder, hoisted so module-level handlers (prompt dialogs)
# can read it — build() aliases it into its own scope.
_settings_state: dict = {}

settings_state = _settings_state  # module-level alias (F5: module-level _run_action reads it)


def get_settings():
    if "settings" not in _settings_state:
        import session_menu_state as sms
        cfg = sms.config_dir()
        _settings_state["savers"] = pc.Savers(cfg)
        _settings_state["settings"] = pc.build_settings(None, _settings_state["savers"])
    return _settings_state["settings"]


_prompt_src: dict = {}   # F6 (2026-12-05): token -> (emitting screen, pending_tool) — carried
                         # across the prompt navigation in the path, NOT in process-global state


def _go_prompt(target: str, scr, pending: "str | None" = None) -> str:
    """URL for a prompt: dialog that carries the emitting screen (+pending tool) in the path."""
    from uuid import uuid4
    token = uuid4().hex
    _prompt_src[token] = (scr, pending)
    return f"/prompt:{target}/{token}"


def _runtime_backend() -> str:
    s = _settings_state.get("settings")
    return getattr(s, "runtime_backend", "rapid-mlx") if s else "rapid-mlx"


def confirm_prompt_argv(scr, target: str) -> "list[str] | None":
    """The CLI argv a confirmed prompt:* dialog produces — the real delivery path:
    model confirm() -> LaunchRequest -> picker_core.command_for. None when the dialog
    is declined or the target has no confirm action."""
    if target.startswith("prompt:") and hasattr(scr, "confirm"):
        req = scr.confirm(True)
        if isinstance(req, m.LaunchRequest):
            return pc.command_for(req)
    return None


def _confirm_prompt(scr, target: str, st: dict, dlg) -> None:
    """Yes-button handler: run the model's confirm(True) and dispatch the resulting
    LaunchRequest through the page's launch hook (the FA_GUI_LAUNCH_STUB in tests).
    prompt:rt-remove has no confirm() on the screen — it dispatches the pending
    tool:rt-op:remove:<version> recorded when the row was clicked (csl parity)."""
    if target == "prompt:rt-remove":
        pending = _settings_state.pop("pending_tool", None)
        if pending and st.get("launch_req"):
            argv = pc.tool_argv(pending, _runtime_backend(), st.get("scr") or _settings_state.get("last_scr"))
            if argv:
                st["launch_req"](m.LaunchRequest("tool", ["tool", *argv], {}, ""))
    elif target in ("prompt:rt-launchd-install", "prompt:rt-launchd-uninstall"):
        # csl's confirm: install/remove the weekly LaunchAgent update check
        _p = prompt_payload(target, scr)
        _argv = pc.tool_argv(_p["target"], _runtime_backend(), st.get("scr") or _settings_state.get("last_scr")) if _p else None
        if _argv and st.get("launch_req"):
            st["launch_req"](m.LaunchRequest("tool", ["tool", *_argv], {}, ""))
    elif target == "prompt:rl-reset":
        # csl's reset: delete the shared rate-limiter state file (same command the TUI runs)
        if st.get("launch_req"):
            _argv = ["python3", "-c",
                     "import rate_limiter as r,os;p=r.DEFAULT_STATE if not os.environ.get('LA_NVIDIA_THROTTLE_STATE') else r.Path(os.environ['LA_NVIDIA_THROTTLE_STATE']);p.unlink(missing_ok=True);print('state file reset')"]
            st["launch_req"](m.LaunchRequest("tool", ["tool", *_argv], {}, ""))
    elif target == "prompt:cloud-probe":
        # csl's probe: dispatch the SAME argv the model's _run_probe runs — the launch hook
        # records it in tests (FA_GUI_LAUNCH_STUB) and surfaces the verdict in production
        if st.get("launch_req"):
            import sys as _sys
            probe_py = Path(m.__file__).resolve().parent / "fa-eligibility-probe.py"
            st["launch_req"](m.LaunchRequest("tool", ["tool", _sys.executable, str(probe_py), "--json"], {}, ""))
    elif target in ("prompt:paid-fallback", "prompt:meta-ai-guest"):
        # csl's _confirmed: Yes saves the opt-in; meta.ai then installs its browser venv when it
        # is missing (the same setup script csl runs), through the launch hook
        from nicegui import ui as _ui
        if target == "prompt:paid-fallback":
            import paid_lane_policy as _pl
            err, what = _pl.set_enabled(True), "paid fallback"
        else:
            import meta_ai_policy as _mag
            err, what = _mag.set_enabled(os.environ, True), "meta.ai guest lane"
            if not err and _mag.venv_python(os.environ) is None:
                setup = Path(__file__).resolve().parents[2] / "install" / "setup-meta-ai-browser.sh"
                (st.get("launch_req") or dispatch_launch)(
                    m.LaunchRequest("tool", ["tool", "bash", str(setup)], {}, ""))
        _ui.notify(f"{what} NOT saved: {err}" if err else f"{what} ON",
                   type="negative" if err else "positive")
        dlg.close()
        _ui.navigate.to("/api_keys")      # the row re-reads the saved state
        return
    elif target.startswith("prompt:missing-cleanup:"):
        alias = target.split(":", 2)[2]
        if st.get("launch_req"):
            csl = os.environ.get("CSL_SELF") or str(pc.BIN / "csl")
            st["launch_req"](m.LaunchRequest("tool", ["tool", csl, "--unregister-models", alias], {}, ""))
        refresh = _settings_state.get("refresh_inventory")
        if refresh is not None:
            refresh("local", pc.load_local_models)
        from nicegui import ui as _ui
        _ui.navigate.to("/local")
    elif target.startswith("prompt:") and hasattr(scr, "confirm"):
        req = scr.confirm(True)
        if isinstance(req, m.LaunchRequest) and st.get("launch_req"):
            st["launch_req"](req)
    dlg.close()


def _run_action(action, st: dict) -> None:
    # module level since 2026-12-04 (F5) so the key-dispatch logic is unit-testable
    if action is None or action.run is None:
        return
    if not action.enabled:
        from nicegui import ui as _ui
        _ui.notify("Not available right now", type="info")   # csl ignores a greyed row's key
        return
    if action.key == "e" and isinstance(st.get("scr") or settings_state.get("last_scr"), m.CloudConfigScreen):
        # csl CONFIRMS the eligibility probe before it runs (the model's own docstring),
        # and the probe blocks up to 330 s making a real request — the GUI never calls
        # _run_probe inline: it asks first, then dispatches the argv through the launch
        # hook (the FA_GUI_LAUNCH_STUB in tests). B2 dead-row finding, 2026-12-04.
        from nicegui import ui as _ui
        _ui.navigate.to(_go_prompt("cloud-probe", st.get("scr") or settings_state.get("last_scr")))
        return
    res = action.run()
    # DownloadScreen's queue lives in per-client state (st["download_queue"]; the screen
    # is rebuilt per render), so the model's run() mutated only the scratch copy: the
    # Clear-queue row was dead with an empty queue and silently broken with rows (B2
    # finding 3). Sync the clear back + re-render; an already-empty queue notifies.
    if action.key == "x" and isinstance(st.get("scr") or settings_state.get("last_scr"), m.DownloadScreen):
        q = st.setdefault("download_queue", [])
        if q:
            q.clear()
            if st.get("rerender"):
                st["rerender"]()
        else:
            from nicegui import ui as _ui
            _ui.notify("Queue is already empty", type="info")
        return
    # "Go launch" returns a LaunchRequest — run it exactly like a model-row click
    if isinstance(res, m.LaunchRequest) and st.get("launch_req"):
        st["launch_req"](res)
    elif isinstance(res, m.Nav) and res.target.startswith("tool:rt-op:remove:"):
        # csl confirms a REMOVE through prompt:rt-remove before running it — same here
        from nicegui import ui as _ui
        _ui.navigate.to(_go_prompt("rt-remove", st.get("scr") or settings_state.get("last_scr"),
                                   pending=res.target))
    elif isinstance(res, m.Nav) and res.target == "tool:rl-reset":
        # csl's run_tool: rl-reset confirms through prompt:rl-reset first
        from nicegui import ui as _ui
        _ui.navigate.to(_go_prompt("rl-reset", st.get("scr") or settings_state.get("last_scr")))
    elif isinstance(res, m.Nav) and res.target == "tool:tournament-results":
        # csl shows the newest receipt line as a notice; same shared line here
        from nicegui import ui as _ui
        _ui.notify(m.tournament_results_line(), type="info", multi_line=True)
    elif isinstance(res, m.Nav) and res.target == "tool:tournament-docs":
        docs = Path(__file__).resolve().parents[2] / "docs" / "tournament-battery.md"
        if docs.is_file():
            m.open_url(str(docs))   # LA_URL_OPENER-aware, like csl
        else:
            from nicegui import ui as _ui
            _ui.notify(f"docs not found: {docs}", type="warning")
    elif isinstance(res, m.Nav) and res.target in TOOL_PAGES:
        # 2026-12-01: these two tool panels HAVE GUI pages — navigate, don't dispatch
        from nicegui import ui as _ui
        _ui.navigate.to("/" + TOOL_PAGES[res.target])
    elif isinstance(res, m.Nav) and res.target.startswith("tool:"):
        # tool: rows RUN a command in csl (never navigate) — dispatch the argv
        argv = pc.tool_argv(res.target, get_settings().runtime_backend,
                            st.get("scr") or settings_state.get("last_scr"))
        if argv and st.get("launch_req"):
            st["launch_req"](m.LaunchRequest("tool", ["tool", *argv], {}, ""))
    elif isinstance(res, m.Nav):
        # an action that navigates (e.g. Download's Review → prompt:download-review):
        # route it; the catch-all renders prompt:* as a dialog
        from nicegui import ui as _ui
        if res.target.startswith("prompt:"):
            _ui.navigate.to(_go_prompt(res.target[len("prompt:"):], st.get("scr") or settings_state.get("last_scr")))
        else:
            _ui.navigate.to(f"/{res.target}")
    elif res is None and st.get("rerender"):
        # csl re-renders the row after every activating keypress: a run-only mutator
        # (rate limiter's 'Dispatch boost: on') must flip its OWN visible label too —
        # the click toggled the store but the static label never followed (B2, 2026-12-04)
        st["rerender"]()
        if isinstance(st.get("scr") or settings_state.get("last_scr"), m.LowkeyScreen) and action.key in ("p", "g"):
            # a launch with nothing selected (lowkey 'Start convo' / 'Go launch last'):
            # nothing re-renders, so SAY it — the row must never be silently dead (B2)
            from nicegui import ui as _ui
            _ui.notify("Nothing to launch — select a model first", type="warning")


def build() -> None:
    from nicegui import ui
    import session_menu_state as sms
    from fa_gui.adapter import render_plan
    from fa_gui.jobs import STALE, Loader

    from fa_gui.theme import install
    from fa_gui.theme.widgets import (
        outline_button, action_link, menu_row, switch, cycle_row, text_input, harmonica, HarmonicaRow, nav_link
    )

    install()   # C1: tokens + light/dark CSS live in bin/fa_gui/theme/ (liftable)
    ui.add_head_html("""<script>
      // Phase 3: Enter/Space/arrows on a focused .cycle-row must not also scroll the page
      // or double-fire — swallow them at capture time when the target is inside a cycle row.
      document.addEventListener('keydown', function(e){
        var t = e.target;
        var r = t && t.closest ? t.closest('.cycle-row') : null;
        if (r && (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowLeft' || e.key === 'ArrowRight'))
          e.preventDefault();
      }, true);
    </script>""", shared=True)

    loader = Loader()

    # 2026-12-01: pre-warm the lane inventories in the background — the inventory subprocess
    # takes ~14 s under load and made /local /remote sit white on first open
    import threading as _threading
    def _prewarm():
        try:
            loader.cache["local"] = pc.load_local_models()
            loader.cache["remote"] = pc.load_remote_agents()
            loader.cache["catalog"] = pc.load_catalog()
        except Exception:
            pass
    _threading.Thread(target=_prewarm, daemon=True).start()

    def _refresh_inventory(kind: str, fn) -> None:
        """Repopulate an inventory cache synchronously after a write (a cache-miss reload
        can return Stale and render the lane empty). Registered for module-level handlers."""
        loader.cache[kind] = fn()
    _settings_state["refresh_inventory"] = _refresh_inventory
    # Process-global, shared INTENTIONALLY: the settings object + its savers (field-level
    # locked merge is the cross-frontend write path) and the loader's inventory cache.
    settings_state = _settings_state  # alias the module-level holder
    # Continuation plan Phase 2: everything else is PER CLIENT (keyed by the websocket
    # client id), so one browser tab never advances another's state. toggle_list /
    # launch_req / rerender are REASSIGNED on every page build; `collapsed` is setdefault
    # — fold state persists per tab across navigations (deliberate: csl keeps accordion
    # state for the session too).
    client_states: dict = {}

    def cstate(client) -> dict:
        return client_states.setdefault(client.id, {})

    def get_settings():
        if "settings" not in settings_state:
            cfg = sms.config_dir()
            settings_state["savers"] = pc.Savers(cfg)
            settings_state["settings"] = pc.build_settings(None, settings_state["savers"])
        return settings_state["settings"]

    def _cycle_value(action):
        # label text must match what csl shows on toggle (user 2026-11-04): choice_label first,
        # bools → ON/OFF BEFORE the int-keyed tables (False == 0 matched Auto-mode labels),
        # then the model's own label tables (Auto-mode 0/1/2 → Off/Classifier/…, etc.)
        try:
            v = action.value() if action.value else None
        except Exception:
            v = None
        if action.choice_label and v is not None:
            v = action.choice_label(v)
        elif isinstance(v, bool):
            v = "ON" if v else "OFF"
        elif v is not None:
            lname = (action.name or action.label or "").lower()
            if "classifier" in lname and v in getattr(m, "CLASSIFIER_SOURCE_LABELS", {}):
                v = m.CLASSIFIER_SOURCE_LABELS[v]
            elif "auto" in lname and v in getattr(m, "AUTO_MODE_LABELS", {}):
                v = m.AUTO_MODE_LABELS[v]
        if v is None or v == "":
            # untyped stepper (no value fn, e.g. memguard percent rows): show the value part
            # of the row label (label was built with the current value at screen construction)
            lbl = action.label if action is not None else ""
            plain = lbl.plain if hasattr(lbl, "plain") else str(lbl)
            if isinstance(v, str) and v == "" or v is None:
                if ": " in plain:
                    return plain.rsplit(": ", 1)[1].strip()
                # unset optional value (temperature "" / None): the SAME label csl shows
                return m.NOT_SET_LABEL
        return v

    def _csl_split(action):
        """(head, value) exactly as csl's renderer splits a cycle row (session_picker.py
        _split_value): an explicit Action.head wins; a typed row's choice_label(value())
        wins; else the label's last ': '. The screen is freshly built at render, so the
        label's own text IS csl's text — the parity forms (ENABLED, 'ON (agent: loaded)',
        'ON — plans need free:/cloud: route tags', '≥85%', 'SHOWN'). Plain strings only:
        rich (swatch) rows keep the _label_value_html path."""
        lbl = action.label if action is not None else None
        plain = lbl.plain if hasattr(lbl, "plain") else (str(lbl) if lbl else "")
        explicit = getattr(action, "head", None)
        if explicit:
            return plain[:len(explicit)].strip().rstrip(":").strip(), plain[len(explicit):].strip()
        if getattr(action, "choice_label", None) is not None and getattr(action, "value", None) is not None:
            try:
                v = action.choice_label(action.value())
            except Exception:
                v = None
            if v is not None:
                name = getattr(action, "name", "")
                head = name if name else (plain.rsplit(": ", 1)[0] if ": " in plain else plain)
                return str(head).strip(), str(v)
        if ": " in plain:
            head, val = plain.rsplit(": ", 1)
            return head.strip(), val.strip()
        return plain.strip(), ""

    def _binary_form(action) -> str:
        """The row's own display form for its CURRENT on/off value (labels table), e.g.
        ENABLED/SHOWN — used for in-place switch updates where no fresh screen exists.
        Falls back to ON/OFF."""
        try:
            v = action.value() if action.value else None
            if v is not None and action.choices and action.labels and v in list(action.choices):
                i = list(action.choices).index(v)
                if i < len(action.labels):
                    return str(action.labels[i])
        except Exception:
            pass
        return _binary_label(action)

    def _binary_on(action) -> bool:
        # None counts as ON: rows like thinking store None for their ON/default state
        # (csl label "ON (default)"); only an explicit False/0 is OFF
        try:
            v = action.value() if action.value else None
        except Exception:
            v = None
        return v not in (False, 0)

    def _binary_label(action) -> str:
        return "ON" if _binary_on(action) else "OFF"

    def _modern() -> bool:
        """Phase 5: presentation=modern in the GUI appearance store renders tiles instead of
        menu rows. Read per render (cheap, tmp-file backed); any store error -> compatibility."""
        try:
            from fa_gui import appearance as ap
            return ap.load(ap.store_path())["presentation"] == "modern"
        except Exception:
            return False

    def _effective_dark(doc) -> bool:
        """The dark mode the UI (dark-shell CSS) and the native blur MATERIAL must agree on.
        2026-12-01 regression fix: the UI used doc.dark_mode while the material resolved
        follow_system_appearance -> system, so flipping the app switch changed tiles but not
        the blur at 0% opacity. Native mode: the vibrancy poller's follow-aware resolution
        (same process) wins; browser mode has no system appearance -> the stored value."""
        if doc.get("dark_mode_user_set"):
            # an explicit flip wins IMMEDIATELY (no poll/sidecar lag — the tint must follow the
            # switch at once, not when leaving the theme menu)
            return bool(doc.get("dark_mode"))
        if os.environ.get("LA_GUI_NATIVE") == "1":
            try:
                from fa_gui import native_window as nw
                rd = nw.resolved_dark()
                if rd is None:
                    rd = nw.resolved_dark_from_disk()   # windowless server process reads the sidecar
                if rd is not None:
                    return bool(rd)
            except Exception:
                pass
        return bool(doc.get("dark_mode"))

    def _tile_emoji_style() -> str:
        """The modern-tile emoji treatment: subdued (default again, user 2026-12-01) | noto | full.
        Read per render like _modern(); any store error -> the default."""
        try:
            from fa_gui import appearance as ap
            return ap.load(ap.store_path()).get("tile_emoji_style", "subdued")
        except Exception:
            return "subdued"

    def _tile_label(parent, text, quit_icons: bool = False):
        """Metro tile content: emoji and label wrapped in ONE centered .tile-inner group —
        emoji above the text; a 2-line label grows the group and the emoji rides higher
        automatically (user 2026-11-09). quit_icons swaps ⏻/⏼ on hover."""
        import html as _html
        parts = str(text).split(" ", 1)
        head, rest = parts[0], (parts[1] if len(parts) > 1 else "")
        with parent:
            _style = _tile_emoji_style()
            cls = "" if _style == "full" else f" tile-emoji-{_style}"
            emo = head
            if _style == "noto":
                emo = emo.replace("️", "")   # VS16: the FE0F sequences are not in the mono font
            if quit_icons:
                ui.html('<span class="tile-emoji icon-on">⏻</span>'
                        '<span class="tile-emoji icon-off">⏼</span>').classes('tile-emoji-wrap')
                ui.html(_html.escape(rest or str(text))).classes('tile-label')
            elif head and any(ord(ch) >= 0x2000 for ch in head):
                # data-e carries the ORIGINAL glyph (VS16 included) for the dark-mode
                # white-silhouette overlay, which stacks a solid copy via ::after
                ui.html(f'<span class="tile-emoji{cls}" data-e="{_html.escape(head)}">'
                        f'{_html.escape(emo)}</span>').classes('tile-emoji-wrap')
                ui.html(_html.escape(rest)).classes('tile-label')
            else:
                ui.label(str(text)).classes("tile-label")

    def _binary_target(action, on: bool):
        # the choice whose on-ness matches the request — e.g. thinking (None, False): ON -> None
        for c in (action.choices or ()):
            if (c not in (False, 0)) == bool(on):
                return c
        return True if on else False

    def _refresh_last_scr(scr2) -> None:
        # 2026-12-03 (bug bash A5): rerenders build a FRESH screen, but the process-global
        # last_scr still pointed at the first one — prompt:* dialogs then read a stale screen
        # (the download review showed "0 queued"). Replace it only when it already holds a
        # screen of the same type; home never sets last_scr and must not be taken over.
        prev = settings_state.get("last_scr")
        if prev is not None and type(prev) is type(scr2):
            settings_state["last_scr"] = scr2

    def wire_rerender(body, nav, st: dict) -> None:
        """Rebuild a page's rows from a FRESH screen (untyped steppers embed the value in
        their label, which is stale after a step — the csl re-renders the same way)."""
        def _rerender():
            scr2 = pc.build_screen(nav, get_settings(), loader.cache, savers=settings_state.get('savers')).screen
            body.clear()
            with body:
                render_rows(scr2, st)
            _refresh_last_scr(scr2)
        st["rerender"] = _rerender
        st["nav"] = nav

    # Tile size policy lives in fa_gui/tiles.py (unit-tested); imported here for rendering.
    from fa_gui.tiles import tile_cls as _tile_cls_raw

    def _tile_cls(scr, c, action):
        return _tile_cls_raw(type(scr).__name__, c, action)

    def render_download_entries(body, scr, st: dict) -> None:
        """The DownloadScreen's catalog list: one row per entry, click toggles the queue
        (csl's Enter/Space), a leading ✓ marks queued rows. Rendered here because the
        entries are NOT part of the screen's actions() — the TUI draws them as its own
        table. A click re-renders so the ✓ markers and the review row's count update."""
        from nicegui import ui as _ui
        with body:
            ui.label("Catalog (click to queue)").classes("group-header")
            nav = outline_button("✏️ Edit overlay catalog", on_click=lambda: ui.navigate.to("/catalog"))
            nav.props["data-nav"] = "catalog"
            for alias, e in sorted(scr.entries.items()):
                queued = alias in scr.queue
                row = _ui.label(f"{'✓ ' if queued else '   '}{alias}  ·  {e.size_gb:.1f} GB  [{e.state}]")
                row.classes("menu-item model-row")
                row.props["data-entry"] = alias

                def _toggle(a=alias):
                    # the queue lives in per-client state: the screen is rebuilt on every
                    # render, so a queue stored on it would vanish between clicks
                    q = st.setdefault("download_queue", [])
                    if a in q:
                        q.remove(a)
                    else:
                        q.append(a)
                    scr.queue = list(q)
                    if st.get("rerender"):
                        st["rerender"]()
                row.on("click", _toggle)
                if queued:
                    row.classes(add="queued")

    def _wire_evict(scr, st: dict) -> None:
        """csl parity for Home's clean-up rows (close-gaps Task 3, GAPS #2). The screen is rebuilt
        on every render, so the state lives per client in st["evict"]; the orphan count and the
        sweep run OFF the UI thread (csl: _orphan_poll_async / _evict_async), then repaint."""
        from nicegui import background_tasks
        ev = st.setdefault("evict", {"count": None, "at": 0.0, "busy": False, "ran_once": False,
                                     "next_tier": 1, "counting": False, "warned": False})
        scr.orphan_count, scr.evict_busy = ev["count"], ev["busy"]
        scr.evict_ran_once, scr.evict_next_tier = ev["ran_once"], ev["next_tier"]
        script, err = _evict_script()
        client = ui.context.client

        def _repaint(msg=None, kind="info"):
            with client:
                if msg:
                    ui.notify(msg, type=kind, multi_line=True)
                if st.get("rerender"):
                    st["rerender"]()

        async def _count():
            n = await asyncio.to_thread(m.count_orphans, script=script)
            ev.update(counting=False, at=time.time())
            if n is not None and n != ev["count"]:
                ev["count"] = n
                _repaint()

        async def _sweep(mode, argv):
            rc, msg = await asyncio.to_thread(_run_evict, script, argv)
            n = await asyncio.to_thread(m.count_orphans, script=script)
            scr.note_evict_done(mode, rc)
            ev.update(busy=False, ran_once=scr.evict_ran_once, next_tier=scr.evict_next_tier)
            if n is not None:
                ev.update(count=n, at=time.time())
            _repaint(msg, "positive" if rc == 0 else "warning")

        def _on_evict(mode, argv):
            if script is None and err is None:
                # FA_GUI_LAUNCH_STUB mode (every crawl/test server): record the argv, never sweep
                dispatch_launch(m.LaunchRequest("tool", ["tool", "bash", str(m.EVICT_SH), *argv], {}, ""))
                return
            if script is None:
                ui.notify(err, type="negative")
                return
            if ev["busy"]:
                return                # one sweep at a time (M2 QC: a double click)
            ev["busy"] = True
            background_tasks.create(_sweep(mode, argv))

        scr.on_evict = _on_evict
        if script is None and err is None:
            return
        if err:
            if not ev["warned"]:
                ev["warned"] = True
                ui.notify(err, type="negative", multi_line=True)
            return
        # csl re-counts every ORPHAN_POLL_S (15 s); the GUI re-counts on a render at most that
        # often — LA_ORPHAN_POLL=0 opts out, as in csl (test servers: never the real dry run)
        stale = ev["count"] is None or time.time() - ev["at"] > 15
        if stale and not ev["counting"] and os.environ.get("LA_ORPHAN_POLL", "1") != "0":
            ev["counting"] = True
            background_tasks.create(_count())

    def render_rows(scr, st: dict) -> None:
        # csl parity (m.rendered_actions): lane screens fold model/settings rows under two
        # collapsible headers — "🔩 Model settings" / "🛠️ Advanced", triangle before the name,
        # both folded by default. The GUI keeps the rows in the DOM and folds with display:none.
        st["scr"] = scr   # F5 (2026-12-04): per-client screen for _run_action's key dispatch —
                           # the process-global last_scr is whichever client built a page LAST
        if isinstance(scr, m.HomeScreen):
            _wire_evict(scr, st)
        boxes: dict = {}
        collapsed = st.setdefault("collapsed", {"model": True, "settings": True})
        plan = render_plan(scr)
        st["action_ids"] = {c.action_id for c in plan}   # dependent-row detection in _cycle
        # Phase 5 Metro grid (user 2026-11-08): in modern mode, nav/action rows go into a
        # responsive tile GRID (columns+rows, lanes 2x2 / rest 1x1, emoji above wrapping label);
        # cycle/switch rows stay as compact list rows below the grid. Compatibility mode is
        # untouched (no grid at all).
        modern = _modern()
        if modern:
            # Two passes (user 2026-11-09): tiles into the grid first; every other row
            # (cycles, switches, group headers, choose-model) as text rows AFTER the tiles.
            # Grid auto-placement reflows neighbours around 2x2/2x1 spans by itself.
            grid = ui.element("div").classes("tile-grid")
            tiles, rows = [], []
            for c in plan:
                action = next((a for a in scr.actions()
                               if (a.id or f"{type(scr).__name__}.{a.key}") == c.action_id), None)
                cls = _tile_cls(scr, c, action) if c.kind in ("nav", "button") else None
                if cls is not None:
                    tiles.append((c, action, cls))
                else:
                    rows.append((c, action))
            # user 2026-11-09: API keys goes before filter settings (filter row is a button
            # without a nav target on the remote picker — match it by label too)
            tiles.sort(key=lambda t: 1 if (t[0].target == "remote_filters"
                                           or "Filter settings" in str(t[0].label or "")) else 0)  # stable
            for c, action, cls in tiles:
                with grid:
                    _render_row(c, action, st, tile_cls=cls)
            # text rows after the tiles; group headers keep the harmonica fold (user 2026-11-09:
            # collapsing of model options / advanced options must still work in modern mode)
            boxes = {}
            for c, action in rows:
                if c.kind == "group":
                    gid = c.group
                    is_collapsed = collapsed.get(gid, True)
                    emoji = "🔩" if gid == "model" else "🛠️"
                    hdr = ui.label(f"{emoji} {'▸' if is_collapsed else '▾'} {c.label}").classes(
                        "menu-item group-header row-action")
                    hdr.props["data-group"] = gid
                    box = ui.column().classes("w-full gap-1")
                    box.props["style"] = "display:none" if is_collapsed else ""

                    def _toggle_group(g=gid, h=hdr, b=box, e=emoji, lbl=c.label):
                        collapsed[g] = not collapsed.get(g, True)
                        h.set_text(f"{e} {'▸' if collapsed[g] else '▾'} {lbl}")
                        b.props["style"] = "display:none" if collapsed[g] else ""
                    hdr.on("click", _toggle_group)
                    boxes[gid] = box
                    continue
                target = boxes.get(c.group) if c.group else None
                with (target if target is not None else nullcontext()):
                    _render_row(c, action, st, tile_cls=None)
            return
        grid = None
        for c in plan:
            action = next((a for a in scr.actions()
                           if (a.id or f"{type(scr).__name__}.{a.key}") == c.action_id), None)
            if c.kind == "group":
                gid = c.group
                is_collapsed = collapsed.get(gid, True)
                emoji = "🔩" if gid == "model" else "🛠️"
                hdr = ui.label(f"{emoji} {'▸' if is_collapsed else '▾'} {c.label}").classes("menu-item group-header row-action")
                hdr.props["data-group"] = gid
                box = ui.column().classes("w-full gap-1")
                box.props["style"] = "display:none" if is_collapsed else ""

                def _toggle_group(g=gid, h=hdr, b=box, e=emoji, lbl=c.label):
                    collapsed[g] = not collapsed.get(g, True)
                    h.set_text(f"{e} {'▸' if collapsed[g] else '▾'} {lbl}")
                    b.props["style"] = "display:none" if collapsed[g] else ""
                hdr.on("click", _toggle_group)
                boxes[gid] = box
                continue
            # rows carry their group in c.group — nav/lanes/top rows have "" and stay
            # top-level, so Back/Switch can never end up hidden inside a folded group.
            target = boxes.get(c.group) if c.group else None
            with (target if target is not None else nullcontext()):
                _render_row(c, action, st)

    def _rich_html(t) -> str:
        """rich Text -> HTML with inline span styles (theme swatches: 'on #FFD700' -> background).
        The GUI used to str() these labels, flattening the swatches away (0.35.0-class bug)."""
        import html as _html
        pieces = []
        pos = 0
        for sp in sorted(t.spans, key=lambda s: s.start):
            if sp.start > pos:
                pieces.append(_html.escape(t.plain[pos:sp.start]))
            seg = _html.escape(t.plain[sp.start:sp.end])
            css = []
            toks = str(sp.style).split()
            i = 0
            while i < len(toks):
                tok = toks[i]
                if tok == "on" and i + 1 < len(toks):          # rich writes "on #FFD700" as two tokens
                    css.append(f"background:{toks[i + 1]}")
                    i += 2
                    continue
                if tok == "bold":
                    css.append("font-weight:bold")
                elif tok.startswith("#"):
                    css.append(f"color:{tok}")
                i += 1
            pieces.append(f'<span style="{";".join(css)}">{seg}</span>' if css else seg)
            pos = max(pos, sp.end)
        pieces.append(_html.escape(t.plain[pos:]))
        return "".join(pieces)

    def _label_value_html(action):
        """The value part of a rich cycle-row label (after the last ': '), as HTML —
        keeps the swatch spans. Returns None for plain labels. (Duck-typed: the GUI venv
        has no rich — the model imports it only under TYPE_CHECKING.)"""
        if action is not None and action.choices and action.labels:
            if all(isinstance(c, str) and c.startswith("#") for c in action.choices):
                cur = action.value() if callable(getattr(action, "value", None)) else None
                if isinstance(cur, str) and cur.startswith("#"):
                    # theme accent rows: swatch chip + name + hex, overriding whatever the
                    # label says (a rich 'Yellow' span has no chip; a custom hex has no name)
                    i = action.choices.index(cur) if cur in action.choices else None
                    name = action.labels[i] if i is not None else cur
                    return (f'<span class="cycle-swatch" style="background:{cur}"></span>'
                            f'{name} <span style="opacity:.6">{cur}</span>')
        if action is None:
            return None
        lbl = action.label
        if lbl is None or not hasattr(lbl, "spans") or not hasattr(lbl, "plain"):
            return None
        plain = lbl.plain
        if ": " not in plain:
            return _rich_html(lbl)
        plain = lbl.plain
        if ": " not in plain:
            return _rich_html(lbl)
        i = plain.rindex(": ")
        j = i + 1
        while j < len(plain) and plain[j] == " ":
            j += 1
        return _rich_html(lbl[j:])

    def _render_row(c, action, st: dict, tile_cls: str | None = "") -> None:
            # a row is a tile ONLY in modern mode AND when the policy gave it a class (None = text row)
            use_tile = _modern() and tile_cls is not None and c.kind in ("nav", "button")
            if c.kind in ("select", "toggle") and action is not None and action.step is not None \
                    and not getattr(c, "enabled", True):
                # csl parity: a DISABLED row is a status line, not a control (rate limiter's
                # 'Bucket capacity: unavailable (smooth_bucket only)') — its text stays on the
                # page, but no arrows and no handlers: the cycle was rendered fully clickable
                # yet inert (B2 dead-row finding, 2026-12-04). Plain .menu-item only — never a
                # CLICK_SEL class, or the crawler would flag it dead again.
                lbl = action.label
                plain = getattr(lbl, "plain", lbl)
                ui.label(str(plain) if plain else c.label).classes("menu-item")
                return
            if c.kind in ("select", "toggle") and action is not None and action.step is not None:
                choices = list(action.choices) if action.choices is not None else []
                binary = len(choices) == 2 and set(choices) <= {False, True, 0, 1, None}
                if binary:
                    # native checkbox styled as the M3 pill switch; Quasar keeps state in the
                    # wrapper's aria-checked (the hidden native input never checks), and the CSS
                    # keys off .switch[aria-checked="true"] for the track fade + knob slide
                    head, val_txt = _csl_split(action) if action is not None else ("", "")
                    name = head or ((action.name or action.label.split(":")[0]) if action else c.label)
                    with ui.row().classes("cycle-row items-center gap-2 w-full"):
                        name_lbl = ui.label(f"{name}:").classes("cycle-name row-action")
                        ui_label_val = ui.label(val_txt or _binary_label(action)).classes("cycle-value cycle-value-bin row-action")
                        sw = switch(_binary_on(action), lambda on, a=action, v=ui_label_val: _toggle_binary(a, on, v))
                        sw.props["aria-label"] = name
                        def _row_toggle(a=action, s=sw, v=ui_label_val):
                            # click on the item == the switch: sync the wrapper's aria-checked
                            # (the widget's contract), apply the value. _toggle_binary puts the
                            # EXACT choice, so a double fire is a no-op.
                            new_on = not _binary_on(a)
                            s.props['aria-checked'] = str(new_on).lower()
                            _toggle_binary(a, new_on, v)
                        name_lbl.on("click", _row_toggle)
                        ui_label_val.on("click", _row_toggle)
                else:
                    # csl order: <name>: < value >  — arrow between end of item and the state
                    head, val_txt = _csl_split(action) if action is not None else ("", "")
                    name = head or ((action.name or action.label.split(":")[0]) if action else c.label)
                    # Use the cycle_row widget for standard cycle rows
                    val_html = _label_value_html(action) if action is not None else None
                    if val_html is not None:
                        # Rich value (theme swatch): HTML, rebuilt on every cycle - keep custom rendering
                        with ui.row().classes("cycle-row items-center gap-1 w-full") as crow:
                            crow.props["data-action"] = c.action_id
                            name_lbl = ui.label(f"{name}:").classes("cycle-name row-action")
                            left = ui.label("<").classes("cycle-arrow cycle-left")
                            val = ui.element("div").classes("cycle-value row-action")
                            with val:
                                ui.html(val_html)
                            right = ui.label(">").classes("cycle-arrow cycle-right")
                            left.on("click", lambda a=action, v=val: _cycle(a, v, -1, st))
                            right.on("click", lambda a=action, v=val: _cycle(a, v, +1, st))
                            name_lbl.on("click", lambda a=action, v=val: _cycle(a, v, +1, st))
                            val.on("click", lambda a=action, v=val: _cycle(a, v, +1, st))
                        crow.props('tabindex="0"')
                        crow.on("keydown", lambda e, a=action, v=val: _cycle_key(e, a, v, st))
                    else:
                        # Standard cycle row - use the widget
                        value_text = val_txt if val_txt else str(_cycle_value(action))
                        crow = cycle_row(name, value_text, lambda d, a=action, s=st: _cycle(a, crow.value_label, d, s))
                        crow.props["data-action"] = c.action_id
                        # The widget handles its own click/keyboard handlers
            elif c.kind == "nav":
                # Continuation plan Phase 1: the route comes from RenderedControl.target
                # (Action.nav_target metadata) — run() is NEVER called at render time
                # (the auto-sync mutation of 2026-11-05 must not recur via a nav row).
                # Tool panels that have a real GUI screen get mapped to it (lowkey, download)
                target = TOOL_PAGES.get(c.target, c.target)
                # ui.link for real SPA navigation; .menu-item CSS overrides the link look.
                # Phase 5: modern presentation renders the same link as a large emoji tile.
                if c.target == "quit":
                    # user 2026-11-08: Quit is an ACTION, not a page — close the window and
                    # gently shut down the server this window launched (no placeholder page)
                    def _quit_app():
                        from nicegui import app as _app
                        try:
                            # flag first so a test can prove the close was requested even
                            # when window.close() is a no-op on a non-script-opened tab
                            ui.run_javascript("window.__fa_quit = true; window.close()")
                        except Exception:
                            pass
                        _app.shutdown()
                    if use_tile:
                        row = ui.row().classes("tile tile-quit menu-item action-row nav-row")
                        _tile_label(row, c.label, quit_icons=True)
                    else:
                        row = ui.label(c.label).classes("menu-item action-row nav-row")
                    row.props["data-target"] = "quit"
                    row.on("click", _quit_app)
                elif use_tile:
                    row = nav_link("", f"/{target}").classes(
                        "tile menu-item action-row nav-row" + (f" {tile_cls}" if tile_cls else ""))
                    _tile_label(row, c.label)
                    row.props["data-target"] = target
                else:
                    row = nav_link(c.label, f"/{target}").classes("menu-item action-row nav-row")
                    row.props["data-target"] = target
            else:
                lbl = action.label if action is not None else None
                if use_tile:
                    # Phase 5: action rows render as Metro tiles in modern mode; rich labels
                    # (e.g. Go launch with styled model name) go in as the tile label
                    row = ui.row().classes("tile menu-item action-row" + (f" {tile_cls}" if tile_cls else ""))
                    if lbl is not None and hasattr(lbl, "spans"):
                        with row:
                            ui.html(_rich_html(lbl)).classes("tile-label")
                    else:
                        _tile_label(row, c.label)
                elif lbl is not None and hasattr(lbl, "spans") and hasattr(lbl, "plain"):
                    # rich label (theme swatch rows): keep the span colors as HTML
                    row = ui.html(_rich_html(lbl)).classes("menu-item action-row")
                else:
                    row = ui.label(c.label).classes("menu-item action-row")
                if not getattr(c, "enabled", True):
                    # csl greys a disabled row and ignores its key; the GUI marks it and
                    # _run_action refuses it (close-gaps Task 3: a greyed clean-up row ran the sweep)
                    row.classes(add="disabled-row")
                    row.props["aria-disabled"] = "true"
                if action is not None and action.key == "c" and st.get("toggle_list"):
                    row.on("click", lambda: st["toggle_list"]())   # "Choose model" toggles the list
                else:
                    row.on("click", lambda a=action: _run_action(a, st))

    def _cycle_key(e, action, val, st: dict) -> None:
        """Phase 3: keyboard on a FOCUSED cycle row — Left steps -1, Right/Enter/Space
        activate +1 (same as a click; the model's own docstring: Enter/click/Right = +1,
        Left = -1). Attached to the row element only, so keys typed into the search input
        or any other field never reach it."""
        key = (e.args or {}).get("key")
        if key == "ArrowLeft":
            _cycle(action, val, -1, st)
        elif key in ("ArrowRight", "Enter", " "):
            _cycle(action, val, +1, st)

    def _cycle(action, val, d: int, st: dict) -> None:
        if action.step:
            action.step(d)
        # rows whose label EMBEDS the value (cloud-config route/timeout tiers: labels, no
        # choices) have no getter to update in place — the fresh screen rebuilds the label
        if action.labels and not action.choices and st.get("rerender"):
            st["rerender"]()
            return
        nav = st.get("nav")
        fresh_scr = None
        if st.get("rerender") and nav is not None:
            # Rebuild ONLY when the fresh screen's RENDERED control set differs — dependent
            # rows (Classifier exists only while auto_mode == classifier) require the rebuild,
            # while a pure value cycle updates the label in place (keeps focus, no flicker).
            # Compare render_plan-to-render_plan: the plan synthesizes group rows and drops
            # hidden/pending ones, so raw actions() would ALWAYS differ (rerender every key).
            fresh_scr = pc.build_screen(nav, get_settings(), loader.cache, savers=settings_state.get('savers')).screen
            fresh_ids = {c.action_id for c in render_plan(fresh_scr)}
            if fresh_ids != st.get("action_ids"):
                st["rerender"]()
                return
        # in-place label update (also covers untyped steppers whose label embeds the value
        # only when no rerender is wired; with rerender wired, a changed id set rebuilds)
        html = _label_value_html(action) if action is not None else None
        if html is not None and not hasattr(val, "set_text"):
            val.clear()                       # rich value: rebuild the swatch HTML
            with val:
                ui.html(html)
        else:
            # csl parity: the FRESH screen's own label carries the new value in csl's form
            # (ENABLED / "ON (agent: loaded)" / "≥85%"); computed value as the fallback
            fa = next((a for a in fresh_scr.actions()
                       if a.key == action.key and a.step is not None), None) if fresh_scr is not None else None
            _, fresh_val = _csl_split(fa) if fa is not None else ("", "")
            val.set_text(fresh_val if fresh_val else str(_cycle_value(action)))

    def _toggle_binary(action, on, val=None) -> None:
        # set the EXACT choice via put when the row is typed — stepping a (None, False) list
        # can land on None and label it wrong; the checkbox's own aria-checked drives the tween
        if action.put is not None:
            action.put(_binary_target(action, on))
        elif action.step:
            for _ in range(len(action.choices or ()) + 1):
                if _binary_on(action) == bool(on):
                    break
                action.step(1)
        if val is not None:
            val.set_text(_binary_form(action))   # the row's own form (ENABLED/SHOWN/…), in sync

    def render_shell(title: str, subtitle: str, lane: bool = False):
        # Phase 6/8: the single tint layer, live from the appearance store on every page;
        # dark mode tints dark and marks the shell so the dark tokens apply
        from fa_gui import appearance as _ap
        _doc = _ap.load(_ap.store_path())
        _dark = _effective_dark(_doc)
        if os.environ.get("LA_GUI_NATIVE") == "1":
            # keep the shell class in sync with the native poller's resolved dark (system flips
            # land here within ~1 s; no restart, no reload)
            _last = {"dark": _dark}
            def _sync_dark():
                d = _effective_dark(_ap.load(_ap.store_path()))
                if d != _last["dark"]:
                    _last["dark"] = d
                    from nicegui import ui as _ui
                    _ui.run_javascript(
                        f"var r=document.querySelector('.shell-root');"
                        f"if(r) r.classList.toggle('dark-shell', {'true' if d else 'false'});")
            ui.timer(1.0, _sync_dark)
        if _doc["background_translucent"]:
            # user 2026-11-08: opacity default is capability-dependent — 80% with active
            # native blur, 95% without (50 was unreadable); an explicit saved value wins
            _blur_active = (_doc["background_blur_requested"]
                            and os.environ.get("LA_GUI_NATIVE") == "1")
            _pct = _ap.resolve_opacity(_doc, blur_active=_blur_active)
            # blur darkens the backdrop — compensate so more translucent never looks darker
            _alpha = _ap.tint_alpha(_pct, blur_active=_blur_active)
            # 2026-12-01: the tint color is driven by the dark-shell class via CSS (same style
            # recalc as the mode switch — no separate JS background write, so no lag); only the
            # opacity lives inline as --ta
            ui.element("div").props('id="tint-layer"').style(f"--ta: {_alpha:.3f}")
        outer = ("w-full max-w-3xl mx-auto p-4 gap-1 shell-root" + (" lane-shell" if lane else "")
                 + (" dark-shell" if _dark else ""))   # tighter overall spacing (user 2026-11-05)
        with ui.column().classes(outer):
            # user 2026-11-08: title 28px / subtitle 17px (ratio ~1.6 golden), subtitle matches
            # the menu action-item size, and one empty title-height row of space after them
            # title 26px + tight tracking so it fits ONE line incl. its two emoji even in a
            # narrow window (user 2026-11-09: at 28px it was one character too long)
            ui.label(title).props('id="title"').classes("text-[26px] font-bold tracking-[-0.02em]")
            if subtitle:
                ui.label(subtitle).classes("text-[17px] opacity-70").props('id="subtitle"')
            ui.element("div").classes("title-spacer").style("height: 26px")   # empty spacer row, title-height
            return ui.column().classes("w-full gap-1" + (" lane-body" if lane else ""))

    def _apply_appearance_live(store, key: str, st: dict, pending: "dict | None" = None) -> None:
        """Apply an appearance change IN PLACE, no page reload (user 2026-11-20: the
        reload flashed white). Toggles the dark-shell class and re-tints #tint-layer via
        JS; presentation swaps rows/tiles via the existing rerender hook. `pending` is the
        not-yet-saved patch — the JS runs BEFORE the fsync'ing save so the tint does not
        lag the toggle (user 2026-12-01)."""
        from fa_gui import appearance as _ap2
        doc2 = _ap2.load(store)
        if pending:
            doc2.update(pending)
        dark = _effective_dark(doc2)
        blur_active = bool(doc2.get("background_blur_requested")) and os.environ.get("LA_GUI_NATIVE") == "1"
        pct = _ap2.resolve_opacity(doc2, blur_active=blur_active)
        alpha = _ap2.tint_alpha(pct, blur_active=blur_active)
        style = str(doc2.get("tile_emoji_style", _ap2.DEFAULTS["tile_emoji_style"]))
        style_cls = "" if style == "full" else f" tile-emoji-{style}"
        js = (f"var r=document.querySelector('.shell-root');"
              f"if(r) r.classList.toggle('dark-shell', {'true' if dark else 'false'});"
              f"var t=document.getElementById('tint-layer');"
              f"if(t) t.style.setProperty('--ta', {alpha:.3f});"  # tint color comes from the class rule
              # any REAL tile on this page (e.g. the theme menu's Back-to-home tile) is a
              # live preview of the tile-emoji treatment (2026-11-22, dummy preview removed)
              f"document.querySelectorAll('.tile-grid .tile-emoji').forEach("
              f"function(p){{ p.className='tile-emoji{style_cls}'; }});")
        ui.run_javascript(js)
        if key == "presentation" and st.get("rerender"):
            # tiles-vs-rows swaps the current page's layout (on the theme menu the real
            # Back-to-home tile changes shape) — the theme page's rerender below rebuilds
            # rows AND the appearance section, so nothing vanishes (2026-11-21 regression)
            st["rerender"]()

    def render_appearance(body, st: dict) -> None:
        """Phase 4 UI: a GUI-only appearance section on the theme screen, bound to the
        fa_gui.appearance store (never to core Actions — it stays out of render_plan).
        Rows reuse the .cycle-row / .switch classes so styling and keyboard behavior match."""
        from fa_gui import appearance as ap
        store = ap.store_path()
        _doc_now = ap.load(store)
        _is_tiles = _doc_now.get("presentation") == "modern"
        doc = ap.load(store)
        with body:
            # a sub-section HEADLINE, not an action row: no menu-item class (no hover), spaced
            ui.label("🖼 GUI appearance").classes("group-header mt-5 mb-2").props('data-group="gui_appearance"')

            def _appearance_cycle(key: str, label: str, choices, clamp: bool = False):
                step = 5 if clamp else 1

                def _disp(k, v):
                    # user 2026-11-22: the presentation value reads "Tiles menu", not "modern"
                    return {"compatibility": "Compatibility", "modern": "Tiles menu"}.get(v, v) if k == "presentation" else v

                with ui.row().classes("cycle-row items-center gap-1 w-full appearance-row") as crow:
                    crow.props["data-key"] = key
                    name_lbl = ui.label(f"{label}:").classes("cycle-name row-action")
                    left = ui.label("<").classes("cycle-arrow cycle-left")
                    _init = (ap.resolve_opacity(doc, blur_active=(bool(doc["background_blur_requested"])
                                  and os.environ.get("LA_GUI_NATIVE") == "1"))
                             if key == "background_opacity_pct" else doc[key])
                    val = ui.label(str(_disp(key, _init))).classes("cycle-value row-action")
                    right = ui.label(">").classes("cycle-arrow cycle-right")
                    # csl parity: clicking the value (or the name) acts like the right arrow
                    val.on("click", lambda e=None, k=key, v=val, ch=choices, cl=clamp: _step(5 if cl else 1, k, v, ch, cl))
                    name_lbl.on("click", lambda e=None, k=key, v=val, ch=choices, cl=clamp: _step(5 if cl else 1, k, v, ch, cl))

                    def _step(d, k=key, v=val, ch=choices, cl=clamp):
                        cur_doc = ap.load(store)
                        if k == "background_opacity_pct":
                            # absent = capability-auto: start from the RESOLVED value so the
                            # first arrow press saves that value +/- the step (user 2026-11-08)
                            cur = ap.resolve_opacity(
                                cur_doc,
                                blur_active=(bool(cur_doc["background_blur_requested"])
                                             and os.environ.get("LA_GUI_NATIVE") == "1"))
                        else:
                            cur = cur_doc.get(k)
                        if cl:
                            nxt = min(ch[-1], max(ch[0], cur + d))
                        else:
                            i = ch.index(cur) if cur in ch else 0
                            nxt = ch[(i + d) % len(ch)]
                        ap.save(store, {k: nxt})
                        v.set_text(str(_disp(k, nxt)))
                        _apply_appearance_live(store, k, st)

                    left.on("click", lambda e=None: _step(-step))
                    right.on("click", lambda e=None: _step(+step))
                    crow.props('tabindex="0"')

                    def _key(e, s=step):
                        k = (e.args or {}).get("key")
                        if k == "ArrowLeft":
                            _step(-s)
                        elif k in ("ArrowRight", "Enter", " "):
                            _step(+s)

                    crow.on("keydown", _key)

            def _appearance_switch(key: str, label: str, launch_only: bool = False):
                with ui.row().classes("cycle-row items-center gap-2 w-full appearance-row") as crow:
                    crow.props["data-key"] = key
                    name_lbl = ui.label(f"{label}:").classes("cycle-name row-action")
                    val = ui.label("ON" if doc[key] else "OFF").classes("cycle-value cycle-value-bin row-action")
                    if launch_only:
                        # window args are read once at startup — honest label, no fake live toggle
                        ui.label("(next launch)").classes("launch-hint text-xs opacity-50")

                    def _set(on: bool, k=key, v=val):
                        # launch_only keys (translucent, blur, follow-system) change the
                        # WINDOW, which is read once at startup — saving is live, the effect
                        # is honest: "(next launch)". Never re-tint or re-material the window
                        # from a click (user 2026-11-22: follow-system flipped the bg live).
                        patch = {k: bool(on)}
                        if k == "dark_mode":
                            # an explicit flip wins over follow-system from now on (2026-12-01)
                            patch["dark_mode_user_set"] = True
                        if k == "background_translucent" and on:
                            # user 2026-11-08: blur request defaults ON with translucency,
                            # unless the user already made an explicit choice
                            try:
                                raw = json.loads(store.read_text()) if store.is_file() else {}
                            except ValueError:
                                raw = {}
                            if "background_blur_requested" not in raw:
                                patch["background_blur_requested"] = True
                        # UI first, fsync'ing save second — the toggle must not lag the write
                        if not launch_only:
                            _apply_appearance_live(store, k, st, pending=patch)
                        v.set_text("ON" if on else "OFF")
                        ap.save(store, patch)

                    sw = switch(bool(doc[key]), lambda on, k=key, v=val: _set(on, k, v))

                    def _row_toggle(k=key, v=val, s=sw):
                        # csl parity: clicking the name or the value acts like the switch
                        new_on = not ap.load(store).get(k, False)
                        s.props['aria-checked'] = str(new_on).lower()   # wrapper IS the state
                        _set(new_on, k, v)

                    name_lbl.on("click", _row_toggle)
                    val.on("click", _row_toggle)

            _appearance_cycle("presentation", "Presentation", list(ap.PRESENTATIONS))
            _appearance_switch("background_translucent", "Translucent background", launch_only=True)
            _appearance_cycle("background_opacity_pct", "Opacity %", list(range(0, 101, 5)), clamp=True)  # 0% = raw material (user 2026-11-19)
            _appearance_switch("background_blur_requested", "Request native blur", launch_only=True)
            _appearance_switch("dark_mode", "🌙 Dark mode")   # Phase 8 store key; CSS tokens already exist (dark-shell); also drives the vibrancy material (native)
            _appearance_switch("follow_system_appearance", "🌗 Follow system appearance", launch_only=True)
            if _is_tiles:      # tile-emoji treatment only exists in the tiles menu (user 2026-11-22)
                _appearance_cycle("tile_emoji_style", "Tile emoji", list(ap.TILE_EMOJI_STYLES))

    @ui.page("/")
    @ui.page("/home")
    async def home(client):
        loader.leave_page(client=client.id)     # Phase 2: this client's old page is gone
        st = cstate(client)
        s = get_settings()
        scr = pc.build_screen(m.Nav("home", m.HOME_OWNED), s, loader.cache, savers=settings_state.get('savers')).screen
        body = render_shell(scr.title, getattr(scr, 'policy', '') if isinstance(getattr(scr, 'policy', ''), str) else "")
        # 2026-12-01: render the shell (background/tint included) BEFORE awaiting the websocket —
        # no white flash on navigation; the await stays as the first-launch interactivity guard
        await client.connected()
        with body:
            render_rows(scr, st)
            if os.environ.get("FA_GUI_TEST_PLANT_DEAD_ROW") == "1":
                # B1 planted positive: a row that renders but has NO click handler —
                # the dead-row detector must flag exactly this one (the 2026-12-02
                # api-keys bug class: visible row, inert wiring)
                ui.label("Planted dead row").classes("menu-item action-row row-action")
        wire_rerender(body, m.Nav("home", m.HOME_OWNED), st)
        ui.label(f"free-agents v{m.plugin_version()}").classes("text-xs italic opacity-50 version-footer")

    def make_lane(target: str, kind: str, loader_fn) -> None:
        @ui.page(f"/{target}")
        async def page(client):
            loader.leave_page(client=client.id)     # Phase 2: this client's old page is gone
            st = cstate(client)
            scr = pc.build_screen(m.Nav(target, m.HOME_OWNED), get_settings(), loader.cache, savers=settings_state.get('savers')).screen
            settings_state["last_scr"] = scr   # prompt:* dialogs opened from a lane need a screen
            body = render_shell(scr.title, getattr(scr, 'policy', '') if isinstance(getattr(scr, 'policy', ''), str) else "", lane=True)
            # 2026-12-01: shell first (no white flash), websocket await after — see home
            await client.connected()
            st["toggle_list"] = lambda: None     # placeholder; reassigned below before any click can fire
            with body:
                render_rows(scr, st)
            wire_rerender(body, m.Nav(target, m.HOME_OWNED), st)
            with body:
                search = text_input("", placeholder="type to filter models", cls="gui-search w-full")
                list_box = ui.column().classes("w-full gap-1 lane-list")
                # 2026-12-01: lane lists are VISIBLE by default — csl's lane screens show the
                # roster directly ("Choose model" only toggles in the lowkey chooser)
                list_box.props["style"] = ""
                info = ui.label("").classes("text-xs opacity-70 border-t pt-2 mt-2 w-full").props('id="infobox"')
                # 2026-12-01: provider groups start EXPANDED (csl lane screens show the roster);
                # "closed" tracks user collapses
                state = {"closed": set()}

                # the delivery hook: model-row clicks and the "Go launch" action both land here
                st["launch_req"] = dispatch_launch

                def do_launch(mid, mdl=None):
                    # csl launches the model directly on row click — no Launch button (user 2026-11-04)
                    dispatch_launch(m.LaunchRequest(target, [target, "--model", mid], {}, mid))

                def paint(models, query):
                    if target == "remote":
                        # remote_filters parity (2026-11-22): the lane paints what csl's
                        # RemoteScreen would show — the settings filters apply at paint time
                        models = m.visible_agents(get_settings(), models)
                    list_box.clear()
                    with list_box:
                        groups: dict[str, list] = {}
                        for mdl in models:
                            groups.setdefault(getattr(mdl, "provider", "local"), []).append(mdl)
                        any_shown = False
                        for prov, rows in groups.items():
                            shown_rows = [r for r in rows if not query or query.lower() in
                                          (getattr(r, "display", "") or getattr(r, "alias", "") or "").lower()]
                            if not shown_rows and query:
                                continue
                            any_shown = True
                            open_ = prov not in state["closed"]
                            hdr = ui.label(("▾ " if open_ else "▸ ") + f"{prov} ({len(shown_rows)})").classes("menu-item group-header")
                            hdr.props["data-group"] = prov
                            hdr.on("click", lambda p=prov: toggle_group(p))
                            if open_:
                                for mdl in shown_rows:
                                    name = getattr(mdl, "display", None) or getattr(mdl, "alias", "")
                                    mid = getattr(mdl, "model_id", "") or getattr(mdl, "alias", "")
                                    row = ui.label(f"    {name}  ·  {mid}").classes("menu-item model-row")
                                    row.props["data-model"] = mid
                                    row.on("click", lambda m=mid, d=mdl: do_launch(m, d))
                                    row.on("mouseenter", lambda d=mdl: info.set_text(_lane_info(d)))
                        if target == "local":
                            for alias in list(pc.MISSING_MODELS):
                                if query and query.lower() not in alias.lower():
                                    continue
                                mrow = ui.label(f"    {alias}  —  weights missing from disk").classes("menu-item model-row missing-row")
                                mrow.props["data-missing"] = alias
                                mrow.on("click", lambda a=alias: ui.navigate.to(_go_prompt(f"missing-cleanup:{a}", scr)))
                        if not any_shown:
                            msg = ("No local models on disk yet — download some first"
                                   if target == "local" else
                                   "No models — every provider needs an API key (open API keys)")
                            ui.label(msg).props('class="empty-state"')

                def _lane_info(mdl) -> str:
                    # csl parity (main 0.62.0 C8): the hover box IS the lane screen's own
                    # info_text (notes, thinking constraint, provider-limits facts, context) —
                    # one source for both frontends. The lane data can land after this page's
                    # screen was built, so an alias the screen does not know yet gets a fresh
                    # screen from the current cache; _info_text is only the last resort.
                    alias = getattr(mdl, "alias", "")

                    def knows(s) -> bool:
                        return bool(alias) and (alias in (getattr(s, "models", None) or {}) or any(
                            getattr(a, "alias", "") == alias for a in (getattr(s, "agents", None) or [])))
                    s_ = scr
                    if hasattr(s_, "info_text") and alias and not knows(s_):
                        s_ = pc.build_screen(m.Nav(target, m.HOME_OWNED), get_settings(), loader.cache,
                                             savers=settings_state.get('savers')).screen
                    if hasattr(s_, "info_text") and knows(s_):
                        return s_.info_text(alias)
                    return _info_text(mdl)

                def _info_text(mdl) -> str:
                    # the floating infobox content, like csl's model info box
                    parts = [getattr(mdl, "display", "") or getattr(mdl, "alias", "")]
                    prov = getattr(mdl, "provider", "")
                    if prov:
                        parts.append(f"provider: {prov}")
                    tier = getattr(mdl, "tier", "")
                    if tier:
                        parts.append(f"tier: {tier}")
                    notes = getattr(mdl, "notes", "") or ""
                    if notes:
                        parts.append(str(notes))
                    return " · ".join(parts)

                def toggle_group(prov):
                    state["closed"].symmetric_difference_update({prov})
                    paint(loader.cache.get(kind) or [], search.value or "")

                def toggle_list():
                    visible = list_box.props.get("style", "") != "display:none"
                    list_box.props["style"] = "display:none" if visible else ""

                st["toggle_list"] = toggle_list

                search.on_value_change(lambda e: paint(loader.cache.get(kind) or [], e.value))

                async def fill():
                    result = await loader.load(kind, loader_fn, client=client.id)
                    if result is STALE:
                        return
                    paint(result, search.value or "")

                ui.timer(0.05, fill, once=True)
                paint(loader.cache.get(kind) or [], "")

    make_lane("local", "local", pc.load_local_models)
    make_lane("remote", "remote", pc.load_remote_agents)

    @ui.page("/catalog")
    async def catalog_page(client):
        # Task 4: the local model-list REGISTRATION screen — view/edit the per-user
        # overlay store (co.NAME) through catalog_overlay's validated read/write,
        # and refresh the download screen's catalog cache after a write.
        from nicegui import ui as _ui
        loader.leave_page(client=client.id)
        st = cstate(client)
        if st.get("launch_req") is None:
            st["launch_req"] = lambda req: None
        store = co.overlay_path(Path(os.environ.get("LA_SESSION_MENU_CONFIG_DIR") or ".")) or co.store_path()
        # 2026-12-01: shell renders before the websocket await — no white flash
        await client.connected()
        body = render_shell("Local model catalog (overlay store)", "")
        with body:
            ui.label(str(store)).classes("text-xs opacity-70")
            rows_box = ui.column().classes("w-full gap-1")

            def paint_rows():
                rows_box.clear()
                with rows_box:
                    try:
                        rows = co.read_rows(store)
                    except co.OverlayWriteError as e:
                        ui.label(f"invalid store: {e}").classes("text-red-500")
                        rows = []
                    for r in rows:
                        with ui.row().classes("menu-item w-full"):
                            ui.label(f"{r['alias']}  ·  {r['name']}  ·  {r['size_gb']} GB  [{r['serve']}]")
                            async def _on_rm(a=r["alias"]):
                                await remove_row(a)
                            rm = outline_button("✕", on_click=_on_rm)
                            rm.props["data-remove"] = r["alias"]
            async def _refresh_catalog_cache():
                # repopulate OFF the UI thread after the pop: a cache-miss load on the next
                # /download can return Stale (leave_page race in jobs.Loader) and render the
                # catalog empty. The pop happens before paint_rows, so the row shows at once
                # and the (blocking) inventory subprocess no longer delays the click response.
                loader.cache["catalog"] = await asyncio.to_thread(pc.load_catalog)
            async def add_row(alias, name, repo, size, groups, serve):
                repo = repo.strip()
                try:
                    co.add_row(store, {"alias": alias.strip(), "name": name.strip(),
                                       "repo": repo, "rev": "main",
                                       # download-models.sh rejects rows without a subdir;
                                       # default to the repo basename (its own convention)
                                       "subdir": (repo.rsplit("/", 1)[-1] or alias.strip()),
                                       "size_gb": size.strip(),
                                       "groups": groups.strip(), "serve": serve.strip()})
                except co.OverlayWriteError as e:
                    _ui.notify(f"invalid row: {e}", type="negative")
                    return
                loader.cache.pop("catalog", None)
                paint_rows()
                await _refresh_catalog_cache()
            async def remove_row(alias):
                co.remove_row(store, alias)
                loader.cache.pop("catalog", None)
                paint_rows()
                await _refresh_catalog_cache()
            with ui.row().classes("w-full gap-2"):
                a = text_input("alias").props('data-add="alias"')
                n = text_input("display name").props('data-add="name"')
                rp = text_input("hf repo").props('data-add="repo"')
                sz = text_input("size GB").props('data-add="size"')
                gr = text_input("groups (comma)").props('data-add="groups"')
                sv = text_input("serve (rapid|vllm-mlx|…)").props('data-add="serve"')
                async def _on_add():
                    await add_row(a.value, n.value, rp.value, sz.value, gr.value, sv.value)
                outline_button("Add", on_click=_on_add)
            paint_rows()

    if os.environ.get("FA_GUI_TEST_WIDGETS") == "1":
        # C2 test-only page: mounts every theme widget with a VISIBLE effect per widget
        # (counter labels / aria-checked / expanded body) so delivery tests assert real
        # effects, not handler logs. Never renders in production (env unset).
        @ui.page("/test_widgets")
        def test_widgets_page():
            from fa_gui.theme.widgets import (outline_button, action_link, menu_row, switch,
                                              cycle_row, text_input, harmonica, HarmonicaRow)
            counters = {"btn": 0, "menu": 0, "cycle": 2}
            with ui.column().classes('w-full gap-4'):
                btn_lbl = ui.label('btn clicks: 0').props('data-test="btn-count"')
                def _btn(c=counters, lbl=btn_lbl):
                    c['btn'] += 1
                    lbl.set_text(f'btn clicks: {c["btn"]}')
                outline_button('Save', _btn)
                action_link('Sign up', 'https://example.com/signup')
                menu_lbl = ui.label('menu clicks: 0').props('data-test="menu-count"')
                def _menu(c=counters, lbl=menu_lbl):
                    c['menu'] += 1
                    lbl.set_text(f'menu clicks: {c["menu"]}')
                menu_row('Hide provider', _menu, data={'hide-provider': 'test'})
                switch(False, lambda on: None).props('data-test="switch"')
                cyc_lbl = ui.label('cycle: 2').props('data-test="cycle-count"')
                def _cyc(d, c=counters, lbl=cyc_lbl):
                    c['cycle'] = (c['cycle'] + d) % 5
                    lbl.set_text(f'cycle: {c["cycle"]}')
                cycle_row('Tier', '2', _cyc).props('data-test="cycle"')
                text_input('API Key', password=True).props('data-test="input"')
                harmonica([HarmonicaRow('key1', 'Provider One', '✓ Saved', lambda: ui.label('Body content')),
                           HarmonicaRow('key2', 'Provider Two', '· Missing', lambda: ui.label('Body two'))]
                          ).props('data-test="harmonica"')

    @ui.page("/{full_path:path}")
    async def screen_or_catchall(client, full_path: str):
        # registered LAST so it never shadows the real routes. Known screen targets render
        # through the shared core (same rows the Textual picker shows); unknown paths get
        # the catch-all with Back-to-Home — never a dead end.
        await client.connected()
        target = full_path
        _ptoken = None
        if "/" in target:   # F6: /prompt:<x>/<token> — split off the prompt-source token
            _head, _tail = target.split("/", 1)
            if _tail in _prompt_src:
                _ptoken = _tail
                target = _head
        scr = None
        if target.startswith("warn:"):
            # csl's warn: rows append the text to state_warnings (a notice); the GUI
            # renders the notice page with the message and a way back (2026-11-22)
            _msg = target[len("warn:"):]
            _b = render_shell("Warning", "")
            with _b:
                ui.label(_msg).classes("menu-item text-red-500").props('data-warn="msg"')
                nav_link("🏠 Back to Home", "/home").classes("menu-item nav-row").props('data-target="home"')
            return
        if target not in ("quit", "back"):          # not pages — handled by the launcher
            try:
                scr = pc.build_screen(m.Nav(target, m.HOME_OWNED), get_settings(), loader.cache, savers=settings_state.get('savers')).screen
                if isinstance(scr, m.LowkeyScreen):
                    # csl keeps the name on the screen model; the prompt:session dialog is a
                    # FRESH client on the prompt route, so the name lives process-globally
                    # and is injected at build (it then rides the launch argv: --session NAME)
                    scr.session_name = settings_state.get("lowkey_session_name", "")
            except Exception:
                scr = None
        # the launch/confirm dispatch hook, set on EVERY page (prompt:* dialogs confirm
        # on their own route — FA_GUI_LAUNCH_STUB in tests)
        st = cstate(client)
        if st.get("launch_req") is None:
            st["launch_req"] = dispatch_launch
        if target.startswith("prompt:"):
            # F6: the emitting screen + pending tool ride in the path token (per-client safe);
            # fall back to this client's st["scr"], then the global, only for tokenless prompts
            if _ptoken is not None:
                _pscr, _ppending = _prompt_src.pop(_ptoken, (None, None))
                if _ppending is not None:
                    _settings_state["pending_tool"] = _ppending
                if _pscr is not None:
                    scr = _pscr
            scr = st.get("scr") or settings_state.get("last_scr") or scr
        if target.startswith("prompt:") and scr is not None:
            from nicegui import ui as _ui
            _st = cstate(client)   # the Yes handler dispatches through this client's launch hook
            payload = prompt_payload(target, scr)
            with _ui.dialog() as dlg, _ui.card().classes("w-full max-w-md"):
                _ui.label(target).classes("text-lg font-bold")
                if payload and payload.get("kind") == "missing-cleanup":
                    _ui.label(f"Remove '{payload['alias']}' from the local registry?")
                    _ui.label("weights missing from disk — the #missing cleanup offer")
                elif payload and payload.get("kind") == "download-review":
                    _ui.label(f"{len(payload['aliases'])} queued, {payload['total_gb']:.1f} GB"
                              + ("" if payload["fits"] else " — DOES NOT FIT in free space"))
                    _ui.label(", ".join(payload["aliases"]))
                if payload and payload.get("kind") == "confirm-rl-reset":
                    _ui.label(payload["prompt"])
                    _ui.label("Every free-API lane forgets its recorded request history and cooldowns.")
                elif payload and payload.get("kind") == "confirm-probe":
                    _ui.label(payload["prompt"])
                    _ui.label("The probe run itself surfaces the verdict.")
                elif payload and payload.get("kind") == "confirm-consent":
                    _ui.label(payload["prompt"])
                    _ui.label(payload["detail"]).classes("whitespace-pre-line text-sm")

                    def _consent_no(msg=payload["no_msg"]):
                        _ui.notify(msg)       # csl's No: nothing saved, and the screen says so
                        dlg.close()
                    with _ui.row():
                        outline_button("No", _consent_no)       # csl: Enter answers No — it spends
                        outline_button(payload["yes"], lambda: _confirm_prompt(scr, target, _st, dlg))
                    dlg.open()
                    return
                elif payload and payload.get("kind") == "confirm-launchd":
                    _ui.label(payload["prompt"])
                    _ui.label(payload["detail"])

                    def _launchd_no():
                        # csl's No: nothing runs, and the screen says so
                        _ui.notify("launchd unchanged — nothing was run")
                        dlg.close()
                    with _ui.row():
                        outline_button("Yes", lambda: _confirm_prompt(scr, target, _st, dlg))
                        outline_button("No", _launchd_no)
                    dlg.open()
                    return
                elif payload and payload.get("kind") == "input":
                    # typed prompt (prompt:session / prompt:oneshot / prompt:keys:key):
                    # Yes validates exactly like csl and applies the value
                    _ui.label(payload["prompt"])
                    field = text_input("text", password=bool(payload.get("password")))
                    warn = _ui.label("").classes("text-red-500")

                    def _save_api_key(slug: str, value: str) -> str:
                        # csl's path: install/setup-api-keys.py's Store (LA_API_KEYS_DIR)
                        import importlib.util
                        from pathlib import Path as _P
                        spec = importlib.util.spec_from_file_location(
                            "setup_api_keys",
                            _P(__file__).resolve().parents[2] / "install/setup-api-keys.py")
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        prov = next((p for p in mod.PROVIDERS if p.slug == slug), None)
                        if prov is None:
                            return f"Unknown provider: {slug}"
                        keys_dir = _P(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
                        with mod.Store(keys_dir) as store:
                            missing = [n for n in prov.files if store.state(n) == "missing"]
                            if not missing:
                                return f"{prov.name}: key already saved"
                            try:
                                mod.validate_value(missing[0], value)
                                store.save_new(missing[0], value)
                            except mod.StoreError as exc:
                                return f"{missing[0]}: {exc}"
                        return f"Saved {missing[0]} for {prov.name}"

                    def _submit_input():
                        import re
                        val = (field.value or "").strip()
                        if target == "prompt:session":
                            if val and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", val):
                                warn.set_text("session name rejected: use letters, digits, - or _")
                                return
                            settings_state["lowkey_session_name"] = val
                            _ui.navigate.to("/lowkey")
                        elif target.startswith("prompt:keys:key:"):
                            slug = target.split(":", 3)[3]
                            if not val:
                                warn.set_text("skipped — no key saved")
                                return
                            msg = _save_api_key(slug, val)
                            warn.set_text(msg)
                            if msg.startswith("Saved"):
                                _ui.navigate.to("/api_keys")
                                dlg.close()
                            return
                        else:   # prompt:oneshot: the screen turns the text into a --prompt launch
                            res = scr.one_shot(val) if hasattr(scr, "one_shot") else None
                            if res is None:
                                warn.set_text("one-shot needs a prompt (and a selected model)")
                                return
                            if _st.get("launch_req"):
                                _st["launch_req"](res)
                        dlg.close()

                    field.on("keydown", lambda e: e.action == "Enter" and _submit_input())
                    with _ui.row():
                        outline_button("Yes", _submit_input)
                        outline_button("No", dlg.close)
                    dlg.open()
                    return
                else:
                    _ui.label("Confirm?")
                with _ui.row():
                    outline_button("Yes", lambda: _confirm_prompt(scr, target, _st, dlg))
                    outline_button("No", dlg.close)
            dlg.open()
            return
        if scr is None:
            with ui.column().classes("w-full max-w-3xl mx-auto p-6 gap-3"):
                ui.label(f"/{full_path}").classes("text-2xl font-bold")
                ui.label("This screen is not built yet.").classes("text-sm opacity-70")
                nav_link("🏠 Back to Home", "/home").classes("menu-item")
            return
        loader.leave_page(client=client.id)     # Phase 2: this client's old page is gone
        st = cstate(client)
        if scr is not None:
            # process-global: ui.navigate.to re-runs the page with a FRESH websocket client,
            # so per-client state (st) is empty on the prompt: route — prompt:* dialogs
            # read their payload from here
            settings_state["last_scr"] = scr
        if full_path == "lowkey":
            st["toggle_list"] = lambda: None   # placeholder; the chooser toggle is set below
        body = render_shell(scr.title, getattr(scr, 'policy', '') if isinstance(getattr(scr, 'policy', ''), str) else "")
        with body:
            render_rows(scr, st)
        if isinstance(scr, m.AboutScreen):
            # 2026-12-01: About's content is the multi-line policy readout, not action rows —
            # without this the catch-all rendered an empty page (title + Back only)
            def _render_about(scr2):
                _pol = getattr(scr2, "policy", "")
                _pol = _pol.plain if hasattr(_pol, "plain") else str(_pol)
                ui.label(_pol).classes("text-sm whitespace-pre-wrap w-full")
                ui.label(getattr(scr2, "version_line", "")).classes("text-xs italic opacity-50")
            with body:
                _render_about(scr)
        if full_path == "theme_config":
            render_appearance(body, st)         # Phase 4: GUI-only appearance section
        if isinstance(scr, m.DownloadScreen):
            scr.queue = list(st.get("download_queue", []))   # re-attach the per-client queue
            for _a in scr.actions():
                if _a.key == "c":
                    _a.enabled = bool(scr.queue)   # review row is disabled until the queue is non-empty
            render_download_entries(body, scr, st)   # queue rows (csl's entry list)
        if full_path == "lowkey":
            # csl parity (QC R1): the lowkey model chooser — local models + API agents,
            # grouped; clicking a row SELECTS (no launch, like csl) and the selection is
            # persisted process-globally so the session-name dialog round-trip keeps it
            _sel = settings_state.get("lowkey_selection")
            if _sel is not None:
                try:
                    scr.accordion.select(_sel)
                    scr.activate_selected()
                except Exception:
                    pass
            chooser = ui.column().classes("w-full gap-1 lane-list")
            chooser.props["style"] = "display:none"

            def _select(item_id: str) -> None:
                settings_state["lowkey_selection"] = item_id
                try:
                    scr.accordion.select(item_id)
                    scr.activate_selected()
                except Exception:
                    pass
                _paint_chooser()

            def _paint_chooser():
                chooser.clear()
                with chooser:
                    _sel_now = settings_state.get("lowkey_selection")
                    _any = False
                    for mdl in (loader.cache.get("local") or []):
                        _any = True
                        alias = getattr(mdl, "alias", "")
                        # csl marks the selection in ROW TEXT (a ● prefix), not a css class
                        # only — the class was invisible to the dom-effect check (B2, 2026-12-04)
                        r = ui.label(f"{'● ' if _sel_now == alias else '    '}{alias}").classes(
                            "menu-item model-row" + (" selected" if _sel_now == alias else ""))
                        r.props["data-model"] = alias
                        r.on("click", lambda a=alias: _select(a))
                    by_prov: dict = {}
                    for ag in (loader.cache.get("remote") or []):
                        by_prov.setdefault(getattr(ag, "provider", "?"), []).append(ag)
                    for prov, agents in by_prov.items():
                        for ag in agents:
                            _any = True
                            iid = f"{prov}:{ag.model_id or ag.alias}"
                            r = ui.label(f"{'● ' if _sel_now == iid else '    '}{ag.display or ag.alias}").classes(
                                "menu-item model-row" + (" selected" if _sel_now == iid else ""))
                            r.props["data-model"] = iid
                            r.on("click", lambda a=iid: _select(a))
                    if not _any:
                        # an empty inventory must still SHOW the toggle's effect: the chooser
                        # reveals an explicit empty notice instead of nothing (B2, 2026-12-04)
                        ui.label("No models found — nothing to choose").classes("menu-item empty-state")

            def _toggle_chooser():
                visible = chooser.props.get("style", "") != "display:none"
                chooser.props["style"] = "display:none" if visible else ""
                if visible is False:
                    _paint_chooser()

            st["toggle_list"] = _toggle_chooser
            for _kind, _fn in (("local", pc.load_local_models), ("remote", pc.load_remote_agents)):
                try:
                    await loader.load(_kind, _fn, client=client.id)
                except Exception:
                    pass
            _paint_chooser()
        if full_path == "api_keys":
            # 2026-12-01 csl parity: a harmonica (accordion) — one collapsible row per provider,
            # triangle header with live Saved/Missing status, detail expands with signup link
            # and the contextual Add key
            _api_status_refs = {}   # slug -> harmonica status-label holder (refreshed on save)
            rows = []
            for slug, name, _sc, url, files in scr.PROVIDERS:
                try:
                    status = scr._get_provider_status(slug, files)
                except Exception:
                    status = "Unknown"

                # Build the body content for this provider
                def _make_build_body(s=slug, nm=name, u=url, fl=files):
                    def _build_body():
                        # signup link
                        if u:
                            action_link(f"Open {nm} signup page", u)
                        # Add key dialog
                        def _open_add():
                            from nicegui import ui as _ui
                            with _ui.dialog() as dlg, _ui.card().classes("w-full max-w-md"):
                                _ui.label(f"API key/token for {nm} (hidden):").classes("text-lg font-bold")
                                field = text_input("key", password=True)
                                warn = _ui.label("").classes("text-red-500")

                                def _save():
                                    val = (field.value or "").strip()
                                    if not val:
                                        warn.set_text("skipped — no key saved")
                                        return
                                    import importlib.util
                                    from pathlib import Path as _P
                                    spec = importlib.util.spec_from_file_location(
                                        "setup_api_keys",
                                        _P(__file__).resolve().parents[2] / "install/setup-api-keys.py")
                                    mod = importlib.util.module_from_spec(spec)
                                    spec.loader.exec_module(mod)
                                    prov = next((p for p in mod.PROVIDERS if p.slug == s), None)
                                    if prov is None:
                                        warn.set_text(f"Unknown provider: {s}")
                                        return
                                    keys_dir = _P(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")).expanduser()
                                    try:
                                        with mod.Store(keys_dir) as store:
                                            missing = [n for n in prov.files if store.state(n) == "missing"]
                                            if not missing:
                                                warn.set_text(f"{prov.name}: key already saved")
                                                return
                                            mod.validate_value(missing[0], val)
                                            store.save_new(missing[0], val)
                                    except mod.StoreError as exc:
                                        warn.set_text(f"{prov.name}: {exc}")
                                        return
                                    _ui.notify(f"Saved {missing[0]} for {prov.name}", type="positive")
                                    # Refresh the header status live via the widget's status_ref
                                    ref = _api_status_refs.get(s)
                                    if ref is not None and ref.get("v") is not None:
                                        ref["v"].set_text("✓")
                                    dlg.close()

                                with _ui.row():
                                    outline_button("Save", _save)
                                    outline_button("Cancel", dlg.close)
                            dlg.open()

                        outline_button(f"Add {nm} key", _open_add)

                        # Hide/show provider row
                        hidden_lbl = {"v": None}

                        def _hide_row(s=s, hidden_lbl=hidden_lbl):   # s = factory-bound slug (loop var is late)
                            s_set = get_settings()
                            hidden = list(getattr(s_set, "hidden_providers", None) or [])
                            if s in hidden:
                                hidden.remove(s)
                            else:
                                hidden.append(s)
                            s_set.hidden_providers = hidden
                            if getattr(s_set, "on_hidden_providers_saved", None):
                                s_set.on_hidden_providers_saved(hidden)
                            hidden_lbl["v"].set_text(_hide_label(s))

                        def _hide_label(s=s):
                            s_set = get_settings()
                            hidden = s in set(getattr(s_set, "hidden_providers", None) or [])
                            return (f"{'Show' if hidden else 'Hide'} {s} in the choose-model list "
                                    f"({'currently hidden' if hidden else 'currently shown'})")

                        hidden_lbl["v"] = menu_row(_hide_label(s), _hide_row, data={"hide-provider": s})
                    return _build_body

                ref = {}
                rows.append(HarmonicaRow(slug, f"{name}: {status}", "✓" if "Saved" in status else "·",
                                         _make_build_body(s=slug, nm=name, u=url, fl=files),  # factory -> body fn
                                         status_ref=ref))
                _api_status_refs[slug] = ref

            with ui.column().classes("w-full gap-1 apikeys-list"):
                harmonica(rows)
        if full_path.startswith("runtime_versions:"):
            # csl parity: the version list csl's VersionsScreen shows as an OptionList —
            # clicking a row runs the op for that version (remove confirms first)
            _op = full_path.split(":", 1)[1]

            def _render_version_list(b, scr2, _op=_op):
                # extracted 2026-12-03 (bug bash A5) so the prefetch rerender can redraw the
                # list — the inline block used to vanish from rerendered pages
                _kind = getattr(scr2, "inventory_kind", None)
                _entries = (loader.cache.get(_kind) or []) if _kind else []
                with b:
                    vlist = ui.column().classes("w-full gap-1")
                    with vlist:
                        for e in _entries:
                            _v = getattr(e, "version", "") or str(e)
                            _status = getattr(e, "status", "")
                            _lbl = f"    {_v}" + (f"  ·  {_status}" if _status else "")
                            if getattr(e, "pinned", False):
                                _lbl += "  📌"
                            r = ui.label(_lbl).classes("menu-item model-row")
                            r.props["data-version"] = _v

                            def _run_op(v=_v, s2=scr2):
                                if _op == "remove":
                                    # csl confirms a REMOVE through prompt:rt-remove first
                                    ui.navigate.to(_go_prompt("rt-remove", st.get("scr") or settings_state.get("last_scr"),
                                                             pending=f"tool:rt-op:remove:{v}"))
                                else:
                                    _argv = pc.tool_argv(f"tool:rt-op:{_op}:{v}", s2.backend, s2)
                                    if _argv and st.get("launch_req"):
                                        st["launch_req"](m.LaunchRequest("tool", ["tool", *_argv], {}, ""))
                            r.on("click", _run_op)

            _render_version_list(body, scr)
        wire_rerender(body, m.Nav(full_path, m.HOME_OWNED), st)
        if full_path.startswith("runtime_versions:"):
            # wrap AFTER wire_rerender (2026-12-03 A5): the background-prefetch rerender must
            # rebuild the version list too — the plain rerender drew only the action rows
            def _rerender_versions():
                scr2 = pc.build_screen(m.Nav(full_path, m.HOME_OWNED), get_settings(), loader.cache, savers=settings_state.get('savers')).screen
                body.clear()
                with body:
                    render_rows(scr2, st)
                _render_version_list(body, scr2)
                _refresh_last_scr(scr2)
            st["rerender"] = _rerender_versions
        if isinstance(scr, m.AboutScreen):
            # wrap AFTER wire_rerender: a background prefetch must rebuild rows AND the About
            # readout (its counts come from the freshly loaded cache)
            def _rerender_about():
                scr2 = pc.build_screen(m.Nav(full_path, m.HOME_OWNED), get_settings(), loader.cache, savers=settings_state.get('savers')).screen
                body.clear()
                with body:
                    render_rows(scr2, st)
                if isinstance(scr2, m.AboutScreen):
                    with body:
                        _render_about(scr2)
                _refresh_last_scr(scr2)
            st["rerender"] = _rerender_about
        if scr is not None and target not in ("quit", "back"):
            # 2026-12-01: the screen's declared prefetch kinds load in the BACKGROUND and rerender
            # when they land — awaiting them above blocked the whole page render ("stuck on
            # loading" ~14 s while the local inventory subprocess ran; the lanes load this way)
            async def _prefetch():
                build2 = pc.build_screen(m.Nav(full_path, m.HOME_OWNED), get_settings(), loader.cache, savers=settings_state.get('savers'))
                changed = False
                for kind in build2.prefetch:
                    fn = _loader_for(kind)
                    if fn is not None:
                        r = await loader.load(kind, fn, client=client.id)
                        if r is not STALE:
                            changed = True
                        if kind == "local" and get_settings().local_registry.get("auto_sync"):
                            r2 = await loader.load("local", pc.load_local_models, client=client.id)
                            if r2 is not STALE:
                                changed = True
                if changed and st.get("rerender"):
                    st["rerender"]()
            ui.timer(0.05, _prefetch, once=True)
        if full_path == "theme_config":
            # wrap AFTER wire_rerender (it sets st["rerender"]): a presentation switch must
            # rebuild rows AND the appearance section, so the live apply never wipes the
            # settings (2026-11-21 regression) and the menu's real tile preview changes
            # shape (2026-11-22)
            def _rerender_theme():
                scr2 = pc.build_screen(m.Nav(full_path, m.HOME_OWNED), get_settings(),
                                       loader.cache, savers=settings_state.get('savers')).screen
                body.clear()
                with body:
                    render_rows(scr2, st)
                render_appearance(body, st)
                _refresh_last_scr(scr2)
            st["rerender"] = _rerender_theme
        if isinstance(scr, m.DownloadScreen):
            # wrap AFTER wire_rerender (it sets st["rerender"]): the plain rebuild only
            # restores action rows — re-attach the queue and re-render the entry rows too
            _base_rerender = st.get("rerender")
            def _dl_rerender(_b=body, _t=full_path, _s=st):
                # full rebuild from a FRESH screen (the base rerender would use the stale
                # one whose review row was built disabled with an empty queue)
                scr2 = pc.build_screen(m.Nav(_t, m.HOME_OWNED), get_settings(), loader.cache,
                                       savers=settings_state.get('savers')).screen
                scr2.queue = list(_s.get("download_queue", []))
                for _a in scr2.actions():
                    if _a.key == "c":
                        _a.enabled = bool(scr2.queue)
                _b.clear()
                with _b:
                    render_rows(scr2, _s)
                    render_download_entries(_b, scr2, _s)
                _refresh_last_scr(scr2)
            if _base_rerender is not None:
                st["rerender"] = _dl_rerender
