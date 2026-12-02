# Paid-Provider Filter and Labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Providers measured as paid are hidden by default on every model list and in key setup, and wherever they are shown they carry a clear "paid" label, so nobody keeps retrying a lane that can only fail.

**Architecture:** One source of truth: the provider `tier: paid` in `config/remote-registry.yaml` (already a valid enum value; huggingface uses it). The bash roster (`remote-session.sh`) asks the registry module for the paid set once, emits the effective tier `paid` for every row of a paid provider (so the csl picker inherits it via `--inventory`), and filters/labels it beside `paid_only`. The picker adds one Remote filter row and a label; key setup reuses the wizard's existing `optional` mechanism plus a `paid` flag.

**Tech Stack:** bash 3.2-compatible shell, Python 3.10+ (unittest/pytest), YAML→JSON registry generator.

**Spec:** user decisions in this session (2026-12-02), recorded on waypoint `free-provider-resilience-2026-12`:
"filters should filter out paid models; when they're not filtered they have to be clearly labeled as such"; "only remove them if the verdict is real"; "mark paid, keep code".

## Global Constraints

- Paid set (re-probed 2026-12-02 with known-free models): `cerebras` (402 payment_required), `llm7` (402 balance), `siliconflow` (402 account balance, 2 models), `huggingface` (402 credits), `vercel` (403 credit card required). NOT paid: `zai` (glm-4.5-flash / glm-4.7-flash answer 200), `kilo` (401 = expired key, not pricing).
- Keep all provider code and key files; only tier, visibility and labels change.
- Label text, verbatim, everywhere: `💳 paid — fails without credits`.
- Default: paid HIDDEN. Toggles reuse existing switches where they exist (`SHOW_PAID_ONLY_MODELS` / `--show-paid-only` in bash).
- `remote-session.sh` stays bash 3.2-compatible (no `declare -A`).
- Version 0.69.0, bumped only with `rtc-ship.sh --bump-versions`.

## Review Focus

1. A paid provider with NO pinned roster row: its catalog rows must still read `paid` (the picker's catalog sites fall back to `"unknown"` today) — test in Task 3.
2. A `paid_only` roster row on a FREE provider (mistral flagship) keeps hiding/labelling exactly as before — test in Task 2.
3. The registry lookup failing (bad `LA_REMOTE_REGISTRY_JSON`) must fail loudly, never silently show paid rows as free — test in Task 1.
4. Wizard `missing` selection must not offer paid providers, but naming one explicitly still works — test in Task 4.
5. Unknown/empty provider tier is never treated as paid — covered by Task 1's set test.

---

### Task 1: Registry tiers + `--tier` query  `cloud: not worth offloading (5-line YAML + one CLI flag; review cost exceeds the work)`

**Files:**
- Modify: `config/remote-registry.yaml` (providers cerebras, llm7, siliconflow, vercel → `tier: paid`; append the 2026-12-02 probe result to each `notes`); regenerate `config/remote-registry.json` with `bin/remote-registry-generate.py`
- Modify: `bin/remote_provider_registry.py` CLI (`__main__` block)
- Modify: `config/remote-agents.sh` — two roster rows `zai-glm-4.5-flash|zai|glm-4.5-flash|GLM 4.5 Flash (free)|renewing_free|…` and `zai-glm-4.7-flash|zai|glm-4.7-flash|GLM 4.7 Flash (free)|renewing_free|…`, notes citing the 2026-12-02 200 responses (30K request OK on 4.5-flash); context below the 262K session floor, so the existing large-context filter keeps them off the session list
- Test: `tests/test_registry_paid_tier.py`

**Interfaces:**
- Produces: `remote_provider_registry.py --tier paid` prints matching provider ids, one per line, sorted; exit 0. Unknown tier value → exit 2 naming it. `--help` lists the flag.

- [ ] Step 1: failing tests: `{p for p,v in PROVIDERS.items() if v.tier=="paid"} == {"cerebras","huggingface","llm7","siliconflow","vercel"}`; `zai` and `kilo` tiers are not `paid`; subprocess `--tier paid` stdout lines equal that sorted set; `--tier bogus` exits 2; `LA_REMOTE_REGISTRY_JSON=/nonexistent --tier paid` exits non-zero.
- [ ] Step 2: run, expect FAIL. Step 3: YAML edits + generator + CLI flag. Step 4: run, expect PASS; `tests/test_remote_registry_generated.py` still passes.
- [ ] Step 5: commit (stage by path).

### Task 2: bash roster — effective tier, filter, label  `cloud: not worth offloading (touches 4 call sites in a 2500-line script; needs the trace above)`

**Files:**
- Modify: `bin/remote-session.sh` — new `_load_paid_providers` (once, newline-wrapped string like `_LC_HIDDEN`, from `python3 "$SCRIPT_DIR/remote_provider_registry.py" --tier paid`; non-zero exit aborts with a message), `_effective_tier <tier> <prov>` (→ `paid` when prov is paid, else tier); `print_inventory` emits the effective tier; `_visible <tier>` hides `paid` like `paid_only`; the three `_visible` call sites pass the effective tier; `_tier_label` returns the label for `paid`/`paid_only`; menu row text `Paid models:` (was `Paid-only models:`).
- Test: `tests/test_remote_paid_visibility.sh` (sandbox pattern of `tests/test_csl_inventory_facts.sh`; fixture roster with one row each: free provider, paid provider, `paid_only` on a free provider)

- [ ] Step 1: failing test: `--inventory` column 4 is `paid` for the paid-provider row, unchanged for the others; `--list` omits both paid rows by default; `--list --show-paid-only` shows them with `💳 paid — fails without credits`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS; existing `tests/test_csl_inventory_facts.sh` PASS.
- [ ] Step 5: commit.

### Task 3: csl picker — Remote filter row + label + catalog tier  `cloud: not worth offloading (same module as Task 2's consumer; small)`

**Files:**
- Modify: `bin/session_picker_model.py` — `tier_label` returns the label for `paid`/`paid_only`; `_agent_remote_filters` hides those unless `(s.remote_filters or {}).get("paid_shown")`; `RemoteFiltersScreen.actions` gains `setting("p", "💳  Paid models: HIDDEN|SHOWN", …, _put_remote_filter("paid_shown", …))`; new `_catalog_tier(prov, pinned) -> str` (= `"paid"` when the registry provider tier is paid, else `pinned.tier if pinned else "unknown"`) replacing the three `pinned0.tier if pinned0 else "unknown"` sites.
- Test: `tests/test_paid_filter_picker.py`

- [ ] Step 1: failing tests: a `RemoteAgent(tier="paid")` is dropped by `visible_agents` with default Settings and kept with `remote_filters={"paid_shown": True}`; same for `paid_only`; toggling row `p` persists `paid_shown` (pattern: `tests/test_remote_filters_toggle.py`); `tier_label("paid","x")` == the label; `_catalog_tier("llm7", None) == "paid"` and `_catalog_tier("zai", None) == "unknown"`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.
- [ ] Step 5: commit.

### Task 4: key setup — wizard + API Keys Setup screen  `cloud: not worth offloading`

**Files:**
- Modify: `install/setup-api-keys.py` — `Provider.paid: bool = False`; the five paid providers get `paid=True, optional=True`, moved after the free optional ones; `show()` prints a `Paid accounts (💳 need credits; select individually):` heading before the first paid row and the label in each paid row's note column.
- Modify: `bin/session_picker_model.py` API Keys Setup screen — `_rebuild_groups` skips `paid` providers unless `self._show_paid_providers`; when shown, the group label ends with the label; one extra group row `Show paid providers (💳 need credits)` / `Hide paid providers` toggles it.
- Test: extend `tests/test_setup_api_keys.py`, `tests/test_api_keys_design.py`

- [ ] Step 1: failing tests: `select("missing", store)` with an empty store contains no paid provider; `select("llm7", store)` returns it; `show()` output has the heading once and the label on each paid row; the screen's groups omit paid slugs by default and include them, labelled, after the toggle.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.
- [ ] Step 5: commit.

### Task 5: data + docs  `free:dispatch (draft the CHANGELOG entry and the measurement addendum from the probe output; checkable against it)`

**Files:**
- Modify: `config/provider-limits.json` groq → `rpm 30, rpd 1000, tpm 8000, tpd 200000`, source `Groq docs: x-ratelimit-limit-requests is RPD (2026-12-02)`; mistral source notes cached tokens are not charged against TPM.
- Create: `docs/measurements/2026-12-02-session-sized-probe.md` (method, the 30K results, the known-free re-probe table, zai/kilo corrections).
- Modify: `CHANGELOG.md` 0.69.0 entry (via `--bump-versions`).
- [ ] `python3 bin/provider_limits.py validate` exit 0; commit.

### Task 6: milestone QC + gate + ship  `free:dispatch (out-of-family diff review per Playbook-milestone-qc-offload-test-proof)`; ship steps `cloud: ship loop runs in this session by user decision`

- [ ] Mutation check: revert each new hide condition (bash `_visible`, picker `_agent_remote_filters`, wizard `select`, screen `_rebuild_groups`) one at a time → its test goes RED; restore.
- [ ] Offload QC dispatch of the branch diff: "does each test prove delivery (rendered list / inventory output), not declaration?"
- [ ] Full suite `pytest -n auto` + shell tests; then `rtc-ship.sh --bump-versions <wt> 0.69.0`, `rtc-ship.sh <wt> 0.69.0 "paid providers hidden by default and labelled"`.
- [ ] Dogfood on the installed copy: `remote-session.sh --list` hides llm7/siliconflow/cerebras/vercel/huggingface rows; `--show-paid-only` shows them labelled; csl Remote filter row `p` exists.

Plan-level offload note: four code tasks stay on cloud because each is smaller than its own briefing and review; the docs draft and the QC review are dispatched.
