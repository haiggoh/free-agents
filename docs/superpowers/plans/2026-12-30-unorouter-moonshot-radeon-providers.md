# Plan: three non-NVIDIA providers — UnoRouter, Moonshot (Kimi API), AMD Radeon Cloud

Date: 2026-12-30 · Branch: `feat/providers-unorouter-moonshot-radeon`
Playbook: none covers a provider add (`ls ~/.claude/plans/_PLAYBOOKS/ | grep -i -E 'provider|lane|registry'` → empty);
template = commit `3bc7b561` (Meta: paid remote provider + one model + dispatch lane + setup text + tests),
pins from memory `provider-lane-add-checklist-and-inherited-reds`.

## Goal
Reduce the dependence on NVIDIA (user 2026-12-30: "we need viable alternatives if nvidia is down completely").
Add three providers for DISPATCHES, all marked untested (user chose "ship marked untested": no keys exist yet).
OpenCode Zen is NOT added: its docs say free chat models "require OpenCode; use paid models or Go from other clients".

| id | display | tier | base_url | anthropic_base | key env / file | lanes |
|---|---|---|---|---|---|---|
| `unorouter` | UnoRouter | renewing_free (`:free` models, 1 req/min per user per model) | https://api.unorouter.com/v1 | https://api.unorouter.com | UNOROUTER_API_KEY / unorouter | SELECT row + `unorouter-gpt-oss-120b` (`gpt-oss-120b:free`) |
| `moonshot` | Moonshot (Kimi API) | paid ($1 minimum top-up) | https://api.moonshot.ai/v1 | https://api.moonshot.ai/anthropic | MOONSHOT_API_KEY / moonshot | SELECT row + `moonshot-kimi-k3-1-pro` ($2 in / $10 out per M) |
| `radeon` | AMD Radeon Cloud (Token Factory) | renewing_free (20 RPM/account, daily points cap, phone verification, China site) | https://developer.amd.com.cn/radeon/api/v1 | https://developer.amd.com.cn/radeon/api | RADEON_API_KEY / radeon | SELECT row + `radeon-deepseek-v4-1-flash` + `radeon-glm-5-3-flash` |

Sources (read 2026-12-30): unorouter.com/en/docs/platform/{quickstart,errors-and-rate-limits}, …/integrations/claude-code;
platform.kimi.ai/docs/{get-your-api-key,api/messages,pricing}; amd-aim.github.io/radeon-cloud-docs/{api/messages,api/rate-limits,models/deepseek-v4-1-flash,models/glm-5-3-flash,guides/token-factory}.

## Tasks (TDD: red test first, then the change; mutation check on each new guard)
1. **cloud:** failing tests — `tests/test_new_providers_unorouter_moonshot_radeon.py`: each provider in the registry with the
   table's base_url/key_env/tier; moonshot in the paid set; each lane in dispatch-preferences with `smoke_tested: false`;
   setup-api-keys lists all three with moonshot `paid=True`. Reason cloud: NVIDIA (the main free-session provider) is rate-limited
   right now (GLM 5.3 Flash cooling 620 s at 00:31 UTC) — checkable now, false once the cooldown clears.
2. **cloud:** `config/remote-registry.yaml` providers + roster rows → `bin/remote-registry-generate.py --write`
   (json, `bin/remote-provider-registry.sh`, `config/remote-agents.sh`). `IMPLEMENTED` in `bin/remote_provider_registry.py`,
   `bin/remote-keys.sh` spec + ALL_PROVIDERS, `LA_PAID_PROVIDERS` (moonshot).
3. **cloud:** `config/dispatch-preferences.json` lanes LAST, `smoke_tested: false`; `config/provider-limits.json` facts per alias
   (textual insert); `install/setup-api-keys.py` Provider rows (signup URL + instructions; moonshot paid, radeon "phone verification").
4. **cloud:** roster-wide pins: `tests/remote/test_remote_fallback.py` counts, `tests/test_remote_session.py` NEW_ROUTES,
   `tests/test_registry_paid_tier.py`, `tests/test_setup_api_keys.py`, `tests/test_model_names.py` display rules.
5. **free:dispatch** milestone QC: an out-of-family dispatch reviews the diff against this table and the source docs.
6. Targeted tests, then ask the coordinator for a full `pytest -n auto` gate slot; push the branch; request a ship slot.

Zero `free:session` steps: the registry edit is one coupled change across ~15 files in one worktree; the free share is the QC dispatch.

## Do-not list
- No live inference (no keys). No change to session_fallbacks or the default dispatch order.
- Never re-dump provider-limits.json; never hand-edit generated files; stage by path.
