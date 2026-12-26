# Muse and Google-login lanes — design

Date: 2026-12-21 · Status: draft, awaiting the user's approval · Owner session: bcf878b3

## Intent

The user wants more free (and one cheap paid) inference routes in free-agents, especially for
stateless QC dispatches. Two things came out of a research session on 2026-12-20/21:

- **Meta Muse.** The user's free Muse account (Meta AI app, Instagram, meta.ai) has no API.
  Logged-out meta.ai does answer, and Meta's open model Muse Glimmer runs locally. Meta's
  official API is pay-as-you-go.
- **Google login.** Signing in with a Google account (no API key) still gets a free tier, through
  Google's Antigravity CLI `agy`. Gemini CLI was disabled in Homebrew on 2026-12-18. The login
  tier has its own WEEKLY meter and newer models (Gemini 4 Hydrogen, Gemini Helium) than the
  free API key (Gemini 3.8 Flash, 20 requests/day).

This also delivers the user's original side-task: support for authentication without an API key.

## What gets built (four lanes, user decisions of 2026-12-21)

| # | Lane | Kind | Cost | Default |
|---|---|---|---|---|
| 1 | Google `agy` login lane | new dispatch kind `cli` | free (weekly meter) | available once signed in |
| 2 | Muse Ember on Meta Model API | existing kind `remote`, new provider `meta` | **paid** | off (paid switch) |
| 3 | Muse Glimmer 1.5, local | existing local catalog | free | catalog entry, not in the ladder |
| 4 | meta.ai guest (no login) | new dispatch kind `browser` | free | **off; opt-in, marked experimental** |

Build order (proposed): 1 and 2, then 3, then 4. 4 is last because it carries the most risk.

## Goals

- Both Google routes usable side by side: the existing `gemini` API-key provider and the new agy
  login lane. Each has its own quota.
- The API Keys setup menu (`install/setup-api-keys.py` PROVIDERS, rendered by
  `bin/session_picker_model.py` APIKeysScreen) gets an **"Antigravity (Google sign-in)"** row
  IN ADDITION to the "Google Gemini" API-key row. It signs in instead of saving a key, and shows
  Ready, Not signed in or Not eligible from `agy usage`.
- Muse Ember is reachable for dispatch, and for sessions if the registry supports it cheaply. It is
  marked paid everywhere the other paid providers are.
- Muse Glimmer 1.5 is downloadable and launchable as a local model.
- meta.ai is reachable for stateless QC only, and only after the user opts in.

## Non-goals

- No agy-powered Claude Code sessions. agy is Google's agent, not an API endpoint.
- No meta.ai sessions: that page has no tool calling and no system prompt.
- No Muse Glimmer in the dispatch ladder until it wins a tournament slot (the user rates it below
  GLM 5.3 Flash, Step 5 and Qwen 4).
- No batching of QC items into one agy call yet. It could save weekly quota; that comes later.

## Anti-goals (a failure even if it works)

- **Copying agy's OAuth token** into a proxy or our own HTTP client. The lane must call Google's
  own client (`agy -p`, its documented print mode).
- **A meta.ai request that can carry the user's Meta, Instagram or Facebook identity.** It must
  never run in the user's own browser profile, and never disturb a remembered login there.
- **Hiding the meta.ai traffic** (proxies, VPN, fingerprint spoofing) to evade Meta's
  anti-automation controls. Ruled out on 2026-12-21: it is evasion, and it would not protect users.
  The same goes for **imitating a human to get past bot detection**: randomized typing cadence,
  fake mouse movement, hiding `navigator.webdriver`, stealth plugins, solving captchas. The lane
  is an honest, slow script; when Meta pushes back, it stops.
- **A paid lane that runs without an explicit choice.** Muse Ember is reached only when a dispatch
  names it, or when the user has turned on the paid-fallback opt-in (§2). Never by default.

## Constraints and measured facts

### agy (measured 2026-12-21)
- Install: `brew install --cask antigravity-cli` (binary `agy`, v1.6.1 here). Sign in: `agy login`;
  sign out: `agy logout`.
- Quota: `agy usage` prints `Gemini Models<TAB>Weekly Limit Remaining<TAB>98%<TAB><reset ISO>`, exit 0.
  An unverified account prints `Error: Eligibility check failed: Your current account is not
  eligible for Antigravity...` with exit 1. That text includes a Google sign-in URL with a token:
  **never log or echo it.**
- Models: `agy models` lists `gemini-helium-{low,medium,high,xhigh}` and
  `gemini-4-hydrogen-{low,medium,high,xhigh}`. The changelog says Hydrogen is the executor tier;
  Gemini 4 Carbon is the planner and is not offered on the free login.
- Dispatch command that worked: `agy --sandbox --print-timeout 120s --output-format json
  --print='<prompt>'`, run from an EMPTY temp dir. The prompt must be attached with `=`, otherwise
  `--print` takes the next flag as its prompt. Add `--model <id>`: the JSON envelope does not name
  the model that served a default request.
- JSON envelope: `conversation_id`, `status` (`SUCCESS`), `duration_seconds`, `num_turns`,
  `usage{input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens}`, plus the
  answer text. Read the answer's field name from a real envelope; don't assume `result`.
- Cost: a two-line prompt used 19,789 input tokens (mostly agy's own agent prompt) and moved the
  weekly meter from 100% to 98%, so budget about 50 dispatches a week. Whether the meter counts
  tokens or requests is unknown (one sample).

### Meta Model API (Meta's docs, read 2026-12-20)
- OpenAI Chat Completions at `https://api.meta.ai/v1/chat/completions`. Anthropic-compatible
  Messages at `https://api.meta.ai/v1/messages` (the base for Anthropic SDKs is `https://api.meta.ai`).
- Auth: `Authorization: Bearer <key>`. Keys start with `LLM_` and are created in the Model API
  dashboard (dev.meta.ai). Rate limits are per team.
- Model `muse-ember-1.1`: $0.07 input, $0.35 output, $0.002 cached input per million tokens;
  1M-token context.
- Some teams require a `safety_identifier`, otherwise HTTP 400 "This request requires an end-user
  identifier". Send a stable, privacy-preserving value only if that 400 appears.

### Muse Glimmer 1.5
- 30B dense, Apache 2.0, 1M context, text + image + video input, distilled from Muse Wonder. It
  uses the **Muse Spark Open chat format**, which is new; the local backend must render that
  template correctly (a risk).
- Weights: `meta-models/Muse-Glimmer-1.5-30B` (BF16), `-GGUF`, `-INT4`, `-NVFP4`;
  `mlx-community/Muse-Glimmer-1.5-30B-oQ4e`; `ggml-org/Muse-Glimmer-1.5-30B-GGUF`. Our catalog
  has only `mlx-community/Muse-Glimmer-30B-4bit` (1.0). Disk free: about 156 GB (2026-12-20).

### meta.ai guest (probed 2026-12-21)
- Logged out, the input is a single-line `<input placeholder="Ask Meta AI anything...">`, so
  newlines are lost. An "Add attachment" button exists. A cookie banner appears on first visit;
  pick "Decline optional cookies".
- One planted-bug review prompt answered in about 20 s, with a "Show thinking" toggle; the model
  is not named.
- A fresh browser context gets only an `rd_challenge` cookie (likely a bot-check marker).
- Meta's terms forbid automated access without permission. Logged out is not anonymous: same IP,
  same machine.

### free-agents surfaces (read 2026-12-21)
- Dispatch lanes live in `config/dispatch-preferences.json` `order[]`, each `{id, kind, ...}`.
  `bin/free-agent-tool.py dispatch_entry()` runs `kind: remote` as a subprocess
  (`bin/remote-agent-dispatch.py`, answer written to `<outdir>/output.txt`); anything else is
  treated as local. New kinds must be explicit branches, never the fall-through.
- `paid_fallback` in the same file is NOT a paid lane. It governs when a paid Claude subagent may
  step in after the free ladder is exhausted. The ladder has no paid-lane concept today.
- Registry: `config/remote-registry.yaml` (providers + roster aliases; `tier:` is one of
  `renewing_free`, `paid`, `paid_only`, `trial`, `local`, `unknown`), regenerated with
  `bin/remote-registry-generate.py --write`. Keys: `bin/remote-keys.sh` reads
  `~/.api_keys/<provider>`.
- Key menu rows assume a key file (`provider_has_key(slug)`). `Provider(paid=True)` plus the
  menu's "Paid providers (need credits): ON/OFF" switch already exist.
- Adding a provider trips roster-wide pins that targeted tests don't show: `provider-limits.json`
  facts, `NEW_ROUTES`, provider-count pins, the provider-level `SELECT` roster row,
  `test_model_names` maker-first display. See the memory
  `provider-lane-add-checklist-and-inherited-reds`.

## Approaches considered

**Browser for the meta.ai lane.** The user picked A on 2026-12-21.
- **A. A separate Chrome instance (chosen).** Playwright for Python launches the installed Google
  Chrome (`channel="chrome"`) with a fresh, throwaway context for each run. It can never see the
  user's profile or logins and needs no approval prompt. Cost: one Python package, installed only
  when the lane is enabled. A fresh profile draws more bot checks.
- B. An isolated context inside the user's running Chrome (CDP `Target.createBrowserContext`,
  tested 2026-12-21). No new package, but Chrome asks "Allow remote debugging?" after every
  restart, the lane fails when Chrome is closed, and it shares a process with the user's browsing.
- C. Playwright's bundled Chromium. Dropped: a ~150 MB download, and even more bot checks.

**Google login lane.** Wrapping `agy -p` is the only approach that keeps the anti-goal: no token
extraction. A proxy that speaks Google's Code Assist API with agy's token was rejected.

**Muse Ember.** A normal `remote` provider entry, mostly configuration. An Anthropic-format
session route is optional, and needed only if the registry's `_anthropic_base` path takes it
without new code.

## Decided design

### 1. agy login lane
- **Key menu:** a new `Provider` row, "Antigravity (Google sign-in)", marked as a sign-in row
  instead of a key row. Generalise the row once (auth kind `login`, with a status command and a
  sign-in command) so a later CLI login reuses it; agy is the only user now.
  - Actions: "Sign in" runs `agy login` in a real terminal window. "Install" appears when `agy`
    is missing, and shows the brew command.
  - Status, cached for the session: Ready (`agy usage` exit 0, with the weekly % shown), Not signed
    in, Not eligible (with "verify the account in the browser"), or Not installed.
- **Dispatch:** a new lane kind `cli`, entry id `google-agy-hydrogen`, provider `agy`, model
  `gemini-4-hydrogen-high` (my call: the changelog's executor tier, likely the strongest on the
  free login; the builder may A/B against `gemini-helium-high` at ~2% quota each).
  - It runs the measured command from an empty temp dir, parses the JSON envelope, writes
    `output.txt`, and maps failures to `DispatchFailed`: not installed, not signed in, not
    eligible, quota exhausted, timeout, `status != SUCCESS`.
  - `family: google`, the same as `gemini-3.8-flash`. The two lanes stay separate entries with
    separate quotas.
- **Ladder placement (my call, correct me):** directly after `gemini-3.8-flash`. When the key's
  daily quota is gone, the login's weekly quota takes over before GLM and Step 5.
- **Quota guard (my call):** read `agy usage` before a dispatch, at most once every 10 minutes
  (cached). Skip the lane, without failing the ladder, when less than 10% of the weekly meter is
  left, so interactive Antigravity use keeps a reserve.

### 2. Muse Ember (paid)
- Registry provider `meta`: base `https://api.meta.ai/v1`, `key_env` set to the variable
  `remote-agent-dispatch.py` expects, key file `~/.api_keys/meta`, `tier: paid`.
  - Roster alias `meta-muse-ember`, model `muse-ember-1.1`, display maker-first ("Meta Muse Ember
    1.1"), plus the provider-level `SELECT` row.
  - A key-menu `Provider(..., paid=True)` row, so it shows only with the Paid switch ON.
- **Paid gate (user decisions 2026-12-21).** Ember runs in exactly two cases, and needs a saved
  key in both:
  1. **A dispatch names it** (`"lanes": ["meta-muse-ember"]`). A pin that mixes Ember with free
     lanes still tries the free lanes first.
  2. **The user opted in to paid fallback**, and every free lane has failed or was skipped for
     this dispatch (quota, 429, unavailable, timeout).
- **The opt-in: "Allow paid models as fallback when free lanes are blocked".**
  - A csl-native setting, OFF by default, with `set`/`show` and a menu row.
  - It is distinct from the API Keys menu's "Paid providers (need credits)" switch, which only
    shows or hides providers in lists. Placement (my call): its own row directly below that
    switch, so paid keys and paid use are set up in one place.
  - **Turning it ON is a consent step.** Before saving, the screen states in plain words:
    - which paid models it allows (every dispatch entry marked `paid: true`; today only Muse Ember
      1.1);
    - that requests bill the user's own account with that provider (Meta Model API,
      pay-as-you-go);
    - a rough price ($0.07 / $0.35 per million tokens in/out, about $0.002 for a typical QC
      dispatch);
    - that it applies only after every free lane is blocked, and is turned off with the same row.
  - The user confirms with a selectable Yes/No (Escape = No), never a typed answer.
- **Order:** free lanes → opted-in paid lanes (by price, cheapest first) → the existing, separately
  gated paid Claude subagent fallback (`paid_fallback`), which this setting does not change.
- **Visibility:** the result envelope and receipts label a paid answer `paid: true`, with its
  model, so a paid answer is never mistaken for a free one.
- **Tests:**
  - With the opt-in OFF, an unpinned dispatch whose free lanes all fail must never reach Ember.
  - With it ON, Ember is reached only after the last free lane, and the envelope says paid.
  - Mutation-check both directions.
- `safety_identifier` handling: only if the 400 appears (see constraints).

### 3. Muse Glimmer 1.5 (local)
- Add the 1.5 artifact to the local acquisition catalog on the **oMLX** backend. The repo's dev
  notes say the `muse_glimmer` family loads ONLY on oMLX (Rapid 0.16.1 lacks it;
  `bin/la-detect-backend.py` picks per folder), and oMLX names a model after its resolved
  model-dir subfolder (a real folder of per-file links, never a whole-dir symlink). Start with
  the MLX 4-bit `mlx-community/Muse-Glimmer-1.5-30B-oQ4e`. The builder verifies that oMLX renders
  1.5's new Muse Spark Open chat template; if it doesn't, fall back to a GGUF on llama.cpp.
- Launchable as a local session model. **Not** added to the dispatch ladder; it is marked
  unvetted, so it needs `FA_DISPATCH_ALLOW_UNVETTED=1` until a tournament says otherwise.
- The ~17 GB download happens only when the user chooses it in the picker; the build never
  downloads it silently.

### 4. meta.ai guest lane (experimental, opt-in)
- **Opt-in:** a key-menu row "meta.ai guest — EXPERIMENTAL (no login)", OFF by default.
  - Turning it ON shows the warning first, in plain words: automated access is against Meta's
    terms; logged out is not anonymous (same IP and machine); keep it to occasional QC.
  - Enabling installs Playwright (Python package only; it uses the installed Chrome).
- **Dispatch:** a new lane kind `browser`, entry id `meta-ai-guest`, `family: meta`,
  `experimental: true`, LAST in the ladder. Runs only when opted in.
- **Isolation (anti-goal 2):** every run launches a NEW Chrome instance with an empty context
  (no `user_data_dir`) and closes it afterwards. It never attaches to the user's running Chrome.
- **Guard, fail closed, before EVERY send:**
  1. The context holds no account-session cookie for meta.ai, facebook.com or instagram.com
     (`c_user`, `xs`, `sessionid`, `ds_user_id`, plus meta.ai's own login cookie once learned).
  2. The page shows "Log in".
  - Otherwise refuse with a non-zero exit and say why.
  - The guard lives in the one send function every route calls, and is mutation-tested red
    against a planted logged-in cookie set.
- **Prompt delivery:** prefer attaching the prompt as a `.txt` file (keeps newlines). Fall back to
  a flattened single line in the input only when attaching fails, and record which happened.
- **Answer extraction:** wait until the assistant text is stable, take the newest assistant
  message, and exclude the "Show thinking" content. Time out with `DispatchFailed`.
- **Rate rule (user, 2026-12-21):** nothing stricter than a normal person chatting, and nothing
  beyond one. Meta's own quota is the real ceiling, and hitting it is a stop rule (below).
  - **One instance at a time, machine-wide**, enforced with a lock: never two meta.ai runs in
    parallel, from any session.
  - **No superhuman pace:** at least 30 s from one send to the next (user-confirmed 2026-12-21; roughly the fastest
    a person reads an answer and sends the next prompt).
  - **Runaway guard, not a quota (user-confirmed 2026-12-21):** 100 sends/day, counted in the free-agents state
    dir. It exists only to stop a looping bug; a normal day never reaches it.
- **Page readiness:** wait for the page to be really ready before typing: input present, enabled
  and focused, and the cookie banner handled. Waiting only for the load event loses input during
  hydration.
- **Stop rules:** a captcha, challenge page, login wall, HTTP 429 or an unexpected page means
  `DispatchFailed`, and the lane is marked unavailable for the rest of the day. No retrying around
  a block.

## Settled after the builder check (2026-12-21)

A free-model builder check (Gemini 3.8 Flash) asked 8 questions. Answers, each marked by source:

1. **Ladder: static, availability-checked** (from the project). Both new lanes sit in
   `order[]` in git. The dispatcher skips an unavailable lane the way it already skips a remote
   lane with no key file or a local lane with no weights: agy not installed, not signed in, or
   under the quota floor; meta.ai not opted in, or stopped for the day. No editing of
   `dispatch-preferences.json` on login or opt-in.
2. **New kinds are subprocesses** (my call, matching `remote`): `bin/agy-dispatch.py` and
   `bin/meta-ai-dispatch.py`, each taking the prompt and writing `<outdir>/output.txt`.
   `dispatch_entry()` gains explicit `cli` and `browser` branches. This also keeps a Playwright or
   agy crash out of the dispatcher's process.
3. **Prompt delivery to agy** (left to verify): `--print='…'` is limited by the OS argument size.
   `agy --help` lists `--input-format stream-json`, which reads NDJSON from stdin and requires
   `--output-format stream-json`. Use stdin if it works; otherwise refuse prompts above a safe
   size with `DispatchFailed` naming the limit, never a crash.
4. **The meta.ai opt-in is a csl-native setting** (repo rule: every guard or switch has a `set`/`show`
   form and a menu row). It is stored where the picker already keeps its settings, never as a
   sentinel file in `~/.api_keys/`. The key-menu toggle reads and writes it.
5. **Counters and caches live in `~/.local/state/free-agents/`** (`FA_STATE_DIR` override; from
   the project). Reuse the existing `fcntl`-locked helpers (`bin/quota_ledger.py`,
   `bin/rate_limiter.py`) for the daily count, the 30 s spacing, the machine-wide meta.ai lock and
   the agy usage cache. No new store.
6. **Playwright goes into its own venv** under the free-agents data dir (my call), installed on
   opt-in with that venv's pip. Never into a system or Homebrew Python (PEP 668). The browser
   subprocess runs on that venv's interpreter.
7. **"Sign in" suspends the picker** (my call): Textual's `App.suspend()` runs `agy login` in the
   same terminal (agy opens the browser itself), then the picker resumes and refreshes the
   status. No dependency on another plugin's Terminal-window helper.
8. **The paid gate for Ember** (user decisions): when a dispatch names it, or after every free lane
   is blocked if the user opted in to paid fallback. See §2.

## Left to the builder

- Exact field names in agy's JSON envelope and in `remote-agent-dispatch.py`'s key-env contract.
- Whether `--sandbox` plus an empty cwd is enough to keep agy from touching files. Verify, and
  pin with a test that agy runs from a temp dir.
- Which local backend renders the Muse Spark Open template; the catalog row format per backend.
- meta.ai DOM selectors, headless vs headed Chrome (test whether headless is blocked), and how the
  attachment upload works.
- meta.ai's own logged-in cookie name: learn it from one real signed-in sample, then add it to
  the guard list. Until then, the "Log in" check plus the Facebook and Instagram cookies stand.
- Test strategy per the repo's conventions; full suite with `pytest -n auto` (pipx pytest).
