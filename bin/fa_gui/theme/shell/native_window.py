"""fa_gui/native_window.py — native-window vibrancy material follows the app's dark mode.

2026-11-20 spec: docs/superpowers/specs/2026-11-19-vibrancy-material-design.md

pywebview's Cocoa backend creates the blur as an NSVisualEffectView added BELOW the webview
(BlendingModeBehindWindow) and never sets a material, so it follows the SYSTEM appearance —
which is why the app's light/dark mode looked identical at 0% opacity (user was in system
dark mode). This module provides:

- material_name_for(dark_mode) — the pure, unit-testable mapping to material constant NAMES
  (constants are resolved against AppKit only inside apply_vibrancy_patch, so importing this
  module never requires pyobjc — browser mode and the plain pytest runs stay clean).
- apply_vibrancy_patch() — wraps pywebview's cocoa BrowserView.__init__ so that after the
  original init it finds the NSVisualEffectView in the webview's subviews and sets its
  material from the appearance store. A 1 s poller re-applies it when the stored dark_mode
  CHANGES (live). FAIL-OPEN: any error logs once and leaves the default vibrancy untouched.
  Idempotent. Call from main.py at MODULE level (NiceGUI's native mode re-imports main as
  __mp_main__ in the spawn child, where main() never runs).
"""

# Spike-pending candidates, chosen by eye in Task 5 (screenshots at 0% opacity):
# light: "light" | "mediumLight"   dark: "dark" | "ultraDark" | "hudWindow"
MATERIAL_BY_NAME = {
    "light": "NSVisualEffectMaterialLight",
    "mediumLight": "NSVisualEffectMaterialMediumLight",
    "dark": "NSVisualEffectMaterialDark",
    "ultraDark": "NSVisualEffectMaterialUltraDark",
    "hudWindow": "NSVisualEffectMaterialHUDWindow",
}


def material_name_for(dark_mode: bool) -> str:
    """The vibrancy material NAME for the app's dark_mode (binary). 2026-11-20 user
    iteration: at 0% opacity MediumLight vs UltraDark read too close — light mode takes
    the brightest material (Light); dark stays at the darkest (UltraDark)."""
    return "ultraDark" if dark_mode else "light"


def is_system_dark(appearance_name: "str | None") -> bool:
    """NSAppearance name containing 'Dark' (e.g. NSAppearanceNameDarkAqua) means system dark."""
    return bool(appearance_name) and "Dark" in appearance_name


def resolve_dark_mode(doc: dict, system_dark: bool) -> bool:
    """Effective dark mode. An EXPLICIT user flip of the app's dark switch always wins
    (dark_mode_user_set, set by the theme menu on first toggle — user 2026-12-01: flipping the
    switch must move the blur material, not just the tiles). Otherwise follow_system_appearance
    defers to the OS; else the stored dark_mode."""
    if doc.get("dark_mode_user_set"):
        return bool(doc.get("dark_mode"))
    if doc.get("follow_system_appearance"):
        return system_dark
    return bool(doc.get("dark_mode"))


import os
import time

_state = {"dark": None}   # the resolved (follow-aware) dark mode, shared with the web UI
_on_change = None


def resolved_dark():
    """The follow-aware dark mode the native window currently applies (None before first poll)."""
    return _state["dark"]


def set_on_change(cb) -> None:
    """cb(dark: bool) fires on the MAIN thread whenever the resolved dark mode changes."""
    global _on_change
    _on_change = cb


def _set_resolved(dark: bool) -> None:
    if _state["dark"] != dark:
        _state["dark"] = dark
        try:
            # sidecar so the web-server process (NiceGUI spawns it; it owns no window and its
            # init patch never fires) renders the SAME mode from launch — no startup mismatch
            from fa_gui import appearance as ap
            p = ap.store_path()
            tmp = p.with_name(p.name + ".resolved-dark.tmp")
            tmp.write_text("1" if dark else "0")
            os.replace(tmp, p.with_name(p.name + ".resolved-dark"))
        except Exception:
            pass
        if _on_change is not None:
            try:
                _on_change(dark)
            except Exception:
                pass


def resolved_dark_from_disk() -> "bool | None":
    """The last poller-resolved dark mode from the sidecar (for the windowless server process)."""
    try:
        from fa_gui import appearance as ap
        p = ap.store_path().with_name(ap.store_path().name + ".resolved-dark")
        v = p.read_text().strip()
        return {"1": True, "0": False}.get(v)
    except Exception:
        return None


def watch_key(doc: dict, mtime) -> tuple:
    """PURE: what the poller compares. ANY store save (mtime) re-triggers a re-apply, plus the
    dark-relevant fields — 0bd476f4 regression note: comparing only dark_mode missed
    follow_system_appearance saves and any other store change, so the material stuck at the
    startup value until restart."""
    return (mtime, bool(doc.get("dark_mode")), bool(doc.get("follow_system_appearance")))


def _apply_material_to_all_windows(AppKit, material) -> int:
    """Set the material on every NSVisualEffectView under every window; returns the count of
    views whose material actually CHANGED (compare-before-set: no churn on every poll)."""
    changed = 0
    for w in AppKit.NSApp.windows():
        cv = w.contentView()
        if not cv:
            continue
        def walk(view):
            n = 0
            for sub in view.subviews():
                if isinstance(sub, AppKit.NSVisualEffectView):
                    if sub.material() != material:
                        sub.setMaterial_(material)
                        n += 1
                n += walk(sub)
            return n
        changed += walk(cv)
    return changed


def apply_vibrancy_patch() -> None:
    """Wrap pywebview's Cocoa BrowserView init to set the vibrancy material from the
    appearance store. No-op (and never raises) when pywebview is absent or the internals
    moved — default vibrancy stays. Idempotent. Also starts a 1 s poller that re-applies
    the material when the store changes (user 2026-11-20: theme settings must apply
    without a restart) — AppKit work is dispatched to the main thread."""
    try:
        import webview  # noqa: WPS433  (local import: browser mode must not need pywebview)
        from webview.platforms import cocoa
        import AppKit  # noqa: WPS433

        if getattr(cocoa.BrowserView.__init__, "_fa_vibrancy_patch", False):
            return  # already wrapped
        original_init = cocoa.BrowserView.__init__

        def _patched_init(self, window, *args, **kwargs):
            original_init(self, window, *args, **kwargs)
            try:
                from fa_gui import appearance as ap
                doc = ap.load(ap.store_path())
                try:
                    app = AppKit.NSApplication.sharedApplication()
                    sys_dark = is_system_dark(app.effectiveAppearance().name())
                except Exception:
                    sys_dark = False
                dark = resolve_dark_mode(doc, sys_dark)
                _set_resolved(dark)
                const_name = MATERIAL_BY_NAME[material_name_for(dark)]
                material = getattr(AppKit, const_name)
                n = 0
                for sub in self.webview.subviews():
                    if isinstance(sub, AppKit.NSVisualEffectView):
                        sub.setMaterial_(material)
                        n += 1
                print(f"native_window: init patch set {const_name} on {n} effect views (dark={dark}, sys_dark={sys_dark})", flush=True)
            except Exception as e:  # fail-open: default vibrancy, log once
                print(f"native_window: vibrancy patch not applied ({e!r})", flush=True)

        _patched_init._fa_vibrancy_patch = True
        cocoa.BrowserView.__init__ = _patched_init

        # live updates: a python thread watches the store and dispatches the AppKit work
        # to the main thread (never touch AppKit from a worker thread)
        import threading

        class _VibrancyPoller(AppKit.NSObject):
            """Re-applies the material when the appearance store changes (main thread)."""

            def poll_(self, sender):
                try:
                    from fa_gui import appearance as ap
                    doc = ap.load(ap.store_path())
                    windows = AppKit.NSApp.windows()
                    if windows:
                        # window-owning process: read the OS appearance (main thread) and apply
                        try:
                            app = AppKit.NSApplication.sharedApplication()
                            sys_dark = is_system_dark(app.effectiveAppearance().name())
                        except Exception:
                            sys_dark = False
                        dark = resolve_dark_mode(doc, sys_dark)
                        _set_resolved(dark)
                        material = getattr(AppKit, MATERIAL_BY_NAME[material_name_for(dark)])
                        changed = _apply_material_to_all_windows(AppKit, material)
                        if changed:
                            print(f"native_window: material -> {material_name_for(dark)} (changed={changed})", flush=True)
                    else:
                        # windowless server child: NEVER touch effectiveAppearance off a real
                        # window (AppKit crash risk = the "connection gave out" after minutes);
                        # take the OS mode from the sidecar the window process wrote
                        sys_dark = resolved_dark_from_disk()
                        dark = resolve_dark_mode(doc, bool(sys_dark))
                        if _state["dark"] != dark:
                            _set_resolved(dark)
                            print(f"native_window: resolved dark -> {dark} (from sidecar)", flush=True)
                except Exception:
                    pass

        poller = _VibrancyPoller.new()

        def _watch():
            last_key = None
            tick = 0
            while True:
                time.sleep(1.0)
                tick += 1
                try:
                    from fa_gui import appearance as ap
                    p = ap.store_path()
                    mtime = p.stat().st_mtime if p.exists() else None
                    doc = ap.load(p) if p.exists() else {}
                    key = watch_key(doc, mtime)
                except Exception:
                    continue
                # re-apply on ANY store change (0bd476f4 behavior), and on a 5 s cadence so a
                # SYSTEM appearance flip (follow_system on) is caught too — poll_ re-resolves
                # system dark on the main thread
                if key != last_key or tick % 5 == 0:
                    if last_key is not None or tick % 5 == 0:   # skip only the very first sight
                        try:
                            # non-blocking main-thread dispatch (pyobjc name — the
                            # performSelectorOnMainThread_withObject_afterDelay_ variant
                            # does not exist in this pyobjc and killed the thread before)
                            poller.pyobjc_performSelectorOnMainThread_withObject_("poll:", None)
                        except Exception as e:
                            print(f"native_window: poller dispatch failed ({e!r})", flush=True)
                    last_key = key

        threading.Thread(target=_watch, daemon=True).start()
    except Exception as e:
        print(f"native_window: vibrancy patch skipped ({e!r})", flush=True)
