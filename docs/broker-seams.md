# Broker run-time seams (Task 0.3 — plan `~/.claude/plans/2026-12-15-increment-2-desktop-broker-PLAN.md`)

Every bullet cites `file:line` (the Desktop bundle is one line, so it is cited by byte
offset in the same `path:NN` shape) read from the REAL code on 2026-12-15, worktree
`~/ClaudeWorkspace/.wt/fa-broker` @ 7d67ec1c == origin/main.
Self-check: `python3 scripts/check_seams_doc.py docs/broker-seams.md` exits 0; a
line-stripped copy exits 1 (mutation run recorded in the ledger at
`~/ClaudeWorkspace/free-agents/.superpowers/sdd/2026-12-15-increment-2-desktop-broker-PLAN/progress.md:9`).

## 1. How `bin/remote-session.sh` builds the LiteLLM config and picks a port

- `model_list:` is emitted at `bin/remote-session.sh:1481`; exact spoof ids first, then the `"claude-*"` catch-all for subagent ids — loop head `bin/remote-session.sh:1497`, `model_name:` line `bin/remote-session.sh:1500`, fallbacks at `bin/remote-session.sh:1527-1529`.
- `litellm_settings:` (drop_params, use_chat_completions_url_for_anthropic_messages, disable_anthropic_gemini_context_caching_transform) is written at `bin/remote-session.sh:1532-1546`.
- Proxy hooks: `bin/remote-session.sh:1552-1554` symlinks `bin/la_proxy_hooks.py` NEXT TO the generated config (LiteLLM loads callbacks relative to the config) and registers `callbacks: [la_proxy_hooks.proxy_hooks]`; opt-out with `LA_REMOTE_PROXY_HOOKS=0` at `bin/remote-session.sh:1552`, warning text `bin/remote-session.sh:1556-1557`.
- Port choice: `_scan_free_port` scans `LA_REMOTE_PROXY_PORT_MIN..MAX` (default 4141-4190, documented `bin/remote-session.sh:41`) under the alloc lock (`bin/remote-session.sh:701`, scan loop `bin/remote-session.sh:782-784`); over-band scratch ports `LA_REMOTE_PROXY_PORT_MAX+1..+20` at `bin/remote-session.sh:688-691` — the broker takes its port from that scratch logic (bind port 0, record it), NEVER from 4141-4190.
- LiteLLM runtime: pipx `litellm[proxy]` 1.113.4 (Python 3.14.8) resolved from its shebang at `bin/remote-session.sh:1631-1636`; `LA_LITELLM_CMD` override at `bin/remote-session.sh:1618-1623` BYPASSES the OS-trust wrapper.

## 2. Where a free route's context window lives

- Lookup function: `model_context_window(provider, model_id)` at `bin/session_picker.py:359` — docstring states "or None when unknown" at `bin/session_picker.py:360`, memoized verdict at `bin/session_picker.py:370`.
- Resolver: `hf_context(model_id)` at `bin/estimate-model-footprint.py:679`, called at `bin/session_picker.py:367`; ANY exception returns None (`bin/session_picker.py:368-369`).
- GUI row path: `bin/session_picker_model.py:538-540` routes row labels through `Settings.model_context_window`; injected at `bin/session_picker.py:1241`.
- Data files: `config/model-catalogue-context-list.yaml` (schema_version 2 + autocompaction policy; read at `bin/la-catalogue-generate.py:26` and `install/local-model-manifest.py:26`), additions in `config/model-catalogue-context-additions.yaml`, per-provider minima `config/provider-limits.json:3-4` (`session_min_context` 262145).
- Absent behaviour = None (`bin/session_picker.py:360`), so Task 1.5 admission must REFUSE (fail closed) whenever a free route's window does not resolve — never admit.

## 3. `joyia-keyswitch-helper desktop` contract

- Binary lives at `~/.local/bin/joyia-keyswitch-helper` and has NO callers inside this repo (grep of `bin/` found none, 2026-12-15); contract evidence at `~/ClaudeWorkspace/free-agents/.superpowers/sdd/2026-12-15-increment-2-desktop-broker-PLAN/progress.md:9`.
- Measured 2026-12-15 (Receipt 0.3, ledger `~/ClaudeWorkspace/free-agents/.superpowers/sdd/2026-12-15-increment-2-desktop-broker-PLAN/progress.md:9`): subcommand `desktop` exits 0 with 22 bytes on stdout (the source session measured 25 bytes earlier the same night); the VALUE is never printed, logged or stored — only exit code + byte count.

## 4. Valid `inferenceCredentialKind` for a static key (Desktop bundle evidence)

- Field `inferenceCredentialKind` occurs 40+ times in `/Applications/Claude.app/Contents/Resources/app.asar` (first offset `/Applications/Claude.app/Contents/Resources/app.asar:7101628`); the bundle reads it as `e.inferenceCredentialKind ?? <fallback>` (code window around `/Applications/Claude.app/Contents/Resources/app.asar:13498915`).
- Static-key enum value: `kind==="static"` (first hit `/Applications/Claude.app/Contents/Resources/app.asar:7223205`, repeated `/Applications/Claude.app/Contents/Resources/app.asar:9212317`); the default kind when the field is unset is `interactive` (bundle window `/Applications/Claude.app/Contents/Resources/app.asar:13498915`) — the U7 placeholder was ignored because of exactly that default path.
- Key field `inferenceGatewayApiKey` (first offset `/Applications/Claude.app/Contents/Resources/app.asar:10583506`), optional auth scheme `inferenceGatewayAuthScheme` (string present; bearer literal first at `/Applications/Claude.app/Contents/Resources/app.asar:926010`), key shape regex `[!-~]{1,4096}` present in the bundle (verified by exact string search 2026-12-15).

## 5. LiteLLM `count_tokens` for non-Anthropic upstreams

- Route registration: `"/v1/messages/count_tokens"` at `~/.local/pipx/venvs/litellm/lib/python3.14/site-packages/litellm/proxy/anthropic_endpoints/endpoints.py:354` with handler `count_tokens` at `.../litellm/proxy/anthropic_endpoints/endpoints.py:358`; allow-list entry `.../litellm/proxy/_types.py:506`; body options helper `.../litellm/proxy/anthropic_endpoints/endpoints.py:326`.
- Proven for Anthropic-shaped routes only; a NON-Anthropic upstream against a scratch proxy + fake upstream is unverified here and is the Task 2.1 e2e receipt (ledger `~/ClaudeWorkspace/free-agents/.superpowers/sdd/2026-12-15-increment-2-desktop-broker-PLAN/progress.md:9`); Task 1.5 answers free-route `count_tokens` locally regardless, never upstream.

## Related receipts

- Baseline (Receipt 0.2): origin/main 7d67ec1c, worktree suite `5 failed / 3525 passed / 325 skipped`, `BASELINE-EXIT:1`; named failures in `~/ClaudeWorkspace/free-agents/.superpowers/sdd/2026-12-15-increment-2-desktop-broker-PLAN/progress.md:8`; raw log `/tmp/fa-broker-baseline.log`.
- Live Desktop config untouched: checksum `/tmp/fa-broker-cfg.sha` still matches the backup, `appliedId` still Default (same ledger line, `~/ClaudeWorkspace/free-agents/.superpowers/sdd/2026-12-15-increment-2-desktop-broker-PLAN/progress.md:9`).