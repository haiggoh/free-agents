# Plan — Phase D: menu-model renderer in `bin/fa_gui/theme/renderer.py` (Task C5 output)

**Status:** proposed (written by the executor per plan Task C5, 2026-12-05). Approve to execute.

**Why:** after C1–C4 the theme package owns tokens/CSS, widgets, and the native shell, but the
screen→DOM closures (`render_rows`, `_render_row`, `wire_rerender`, the per-route extras in
`bin/fa_gui/app.py`) still bind directly to `session_picker_model` screens/actions. A
`MenuScreen`/`MenuAction` Protocol in `theme/` lets the renderer be lifted and reused, and
makes the GUI's contract with the picker model explicit and testable.

## Measured surface (grep of `action.`/`c.`/`scr.` reads in app.py's render closures, 2026-12-05)

`MenuAction` needs: `key`, `name`, `label` (rich label with `.plain`/`.spans`), `labels`,
`choices`, `value`, `step`, `put`, `run`, `enabled`, `section`, `nav_target`, `choice_label`.
`RenderedControl` (adapter output) needs: `kind`, `action_id`, `group`, `target`, `label`.
`MenuScreen` needs: `title`, `policy`, `actions()`, `backend`, `owner`, plus the per-screen
extras the GUI reads today: `queue`, `entries`, `session_name`, `review`, `one_shot`,
`confirm`, `activate_selected`, `accordion`, `info_text`, `_get_provider_status`.

## Tasks
1. **`theme/renderer.py`**: define the `MenuScreen`/`MenuAction` Protocols with exactly the
   attributes above (typing.Protocol, no runtime isinstance against the model). Move
   `render_rows`, `_render_row`, `wire_rerender`, and the per-route extras (About/Theme/
   Download/runtime_versions blocks) out of `app.py` into `renderer.py`, parameterized on the
   Protocol. `theme/**` stays nicegui+stdlib only — the Protocols are typing-only, so no
   `session_picker_model` import lands in the package (the liftable AST test enforces).
2. **`adapter.py` stays the binding**: `render_plan(screen: m.Screen)` keeps taking the real
   model screen and returns `RenderedControl`s; it is the single place that touches
   `session_picker_model`. `renderer.py` consumes only the Protocols + `RenderedControl`.
3. **app.py** becomes a thin shell: page routes build the model screen via `adapter`, then
   call `renderer.render_rows`. The F5/F6 per-client state (`st["scr"]`, `_prompt_src` tokens)
   stays in app.py's page handlers (client lifecycle is app-level, not renderer).
4. **Tests**: liftable test extended (no model imports in theme/** except adapter.py);
   barrier unchanged; crawler must stay 88/88; new unit test: a fake MenuScreen/MenuAction
   (Protocol-conformant stub) renders through `renderer.render_rows` without the model.
5. **Milestone M3**: full suite + crawler + barrier green twice, QC dispatch (out-of-family),
   push, final whole-branch review.

## Constraints
- Work only in `~/ClaudeWorkspace/.wt/fa-nicegui`, branch `feat/nicegui-frontend`. Push at M3
  only — no merge/tag/release (plan boundary).
- Behavior-preserving: C1 proved byte-identical screenshots; Phase D must keep the crawler
  green and screenshots pixel-identical where applicable.
- GUI tests via `~/.local/share/free-agents/gui-venv/bin/python -m pytest`; temp HOME + stubs
  always; never touch `~/.api_keys` or `~/.claude/**`.
- Every change red→green with a mutation proof; CHANGELOG line per commit.
