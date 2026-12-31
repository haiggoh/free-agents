# Remote API sessions

Launch a **full Claude Code session** on Gemini, Groq, NVIDIA, OpenRouter,
Cloudflare Workers AI, Cerebras, Mistral, Z.AI, SiliconFlow, LLM7, Kilo,
Vercel AI Gateway, SambaNova, or ModelScope. Usage goes to the selected provider, with
its own quota and billing, rather than the Anthropic gateway budget.

Add keys with `csl setup-remote` (or press `k` in `csl`). The guided
[key setup](setup.md) opens official provider pages on request and accepts hidden
paste input. Existing credentials are kept; no API tests run during setup.

```bash
csl                     # then press  s   → the remote roster
csl remote              # same picker, even without local models installed
csl remote gemini-flash  # retain the Gemini 3.6 Flash lane
csl remote gemini-3.8-flash # select Gemini 3.8 Flash independently
csl remote --include-trials # include Cerebras in the picker
csl remote mistral         # choose a model from the provider catalog
csl remote --models mistral # inspect IDs/pricing/tool metadata; no generation
csl remote zai             # enter the exact model ID from the provider's docs
bin/remote-session.sh                 # the roster directly
bin/remote-session.sh gemini-flash    # launch a named agent
bin/remote-session.sh --list          # roster + which credentials are present
bin/remote-session.sh --verify groq-oss120   # live credential + model-id check
bin/remote-session.sh --dry-run gemini-flash # print the plan, start nothing
bin/remote-session.sh --stop          # stop a proxy this script started
```

Any other arguments pass straight through to `claude`, so
`remote-session.sh gemini-flash -p '…' --allowedTools Read` works as expected.

Every provider with a saved key has a `SELECT` alias: `mistral`, `zai`, `siliconflow`, `llm7`,
`kilo`, `vercel`, `sambanova`, `modelscope`, `streamlake` and `huggingface`, next to the pinned
NVIDIA, Gemini, Groq, OpenRouter, Cloudflare and Cerebras rows. Choose a model interactively,
or pass `--remote-model MODEL_ID` explicitly. Every provider except ModelScope has catalog
listing (`--models <alias>`); ModelScope asks for an ID from its provider page. No model is
automatically selected from a mixed-price catalog. Model overrides are labeled with unverified
billing, even when the original alias was free. Z.AI uses its general API, not a Coding Plan
subscription; SiliconFlow uses the international `.com` service; Streamlake moved to
`vanchin.streamlake.ai` (the old `api.streamlake.ai` no longer resolves). Hugging Face is
`paid_only`: free accounts get no Inference Provider credits.

In the session picker, opening a provider group fetches that provider's live tool-capable
catalog in the background and lists it under the pinned aliases (pinned models first, no
duplicates). Picking a catalog row launches the provider's alias with `--remote-model`, and
Go launch remembers the exact model.

All eight new routes are **offline-tested integrations**, not live tool-use or
quota qualification. Their endpoint/model mapping and credential isolation are
tested with fake providers and a fake Claude process. No hosted generation was
used to qualify them. Catalog metadata is shown when supplied by the provider;
missing prices or tool metadata remain unknown.

GitHub Models is removed from both menus because its inference service was
[retired on July 30, 2026](https://docs.github.com/en/github-models).
This does not affect ordinary `gh auth` or GitHub Copilot, which is a separate
service. Existing token files are not removed or repurposed.

## Why a translating proxy is required

Claude Code speaks Anthropic `/v1/messages`. These routes use the providers'
OpenAI-compatible `/chat/completions` APIs or LiteLLM's native adapters.
llama.cpp and Ollama cannot bridge the gap: they are inference
servers, not forwarding proxies.

[LiteLLM](https://github.com/BerriAI/litellm) does expose a real `/v1/messages`
endpoint in front of an OpenAI-style backend, so `remote-session.sh` starts it on
a free port in the `4141-4151` band, maps the spoofed Claude model ids onto the
chosen remote model, and points the session at it — structurally identical to how
a local session points at Rapid-MLX on `8000-8010`.

Install (once): `pipx install 'litellm[proxy]' && pipx inject litellm truststore`.

## A separate list, on purpose

Remote agents live in `config/remote-registry.yaml` (providers and the roster, the one
hand-edited file) and its bash mirror `config/remote-agents.sh`, **not** in the local model
roster. `bin/remote-registry-generate.py --write` turns the YAML into
`config/remote-registry.json` (read by the Python tools with the standard library) and
`bin/remote-provider-registry.sh` (the bash 3.2 routing library); only that generator needs
pyyaml, so it is a maintainer dependency, not a user one. Never edit the two generated files:
`tests/test_remote_registry_generated.py` fails when they, or `remote-agents.sh`, drift from
the YAML. A remote agent runs on a third party's hardware, bills against a
quota rather than free local compute, and sends your prompts off the machine.
Those are different decisions from picking a local model, so they get their own
menu instead of being interleaved.

## Local-capable filter — hiding remote models you could run locally instead

Some remote entries are models judged to have a viable local MLX equivalent that fits this
machine's memory budget — running them remotely spends quota for no reason when the same
capability is available for free on-disk. Those are classified `local-capable` in
`config/local-capable-remote-models.psv` and **hidden by default**, in both the interactive
picker and non-interactive `--list` output.

- **`f`** toggles the filter shown/hidden, live — the roster and the visible/hidden counts in
  the menu header re-render on every keypress.
- **`R`** prints the full hidden-model report, grouped by provider, with each entry's
  classification and the reason it was hidden.
- Non-interactively, `remote-session.sh --local-capable-shown` sets the same state without
  entering the menu.

Classification fails open: an entry with no policy row, or a provider that lets you choose the
model at runtime, stays **visible** — uncertainty is never a reason to hide something. The
policy file is hand-curated evidence. `bin/estimate-model-footprint.py --hf --roster … --policy …`
suggests classifications from the parameter count: the Hugging Face `safetensors` total of the
matching repo (the figure behind the website's "fits your hardware" badge; cached 30 days in
`~/.cache/free-agents/hf-params.json`), else the count in the model id. `--apply` writes only
high-confidence verdicts and backs the file up first. Live catalog rows in the picker are
classified the same way, from the cache only, so the list never waits on the network.

### Unworking-model filter

Models that are listed in the catalog but do not actually complete a request (404, or a timeout on
every configuration) are recorded in `config/broken-nvidia-models.json`, each with the reason it was
marked. They are **hidden by default** in the interactive picker and in `--list`:

- **`u`** (🚧 unworking models) toggles them shown/hidden, in the session picker's Remote
  screen and in `csl remote`. There is no `B` alias: the picker treats a letter and its capital
  as the same key, and `b` is Back.
- `remote-session.sh --show-broken` shows them non-interactively.

To retire or restore a model, edit the JSON: the script reads the file directly, so there is no
second list to keep in sync. Like the local-capable filter it fails open, so a missing or
unparseable file hides nothing.

### Old-model filter and size sort

Catalog models whose Hugging Face `createdAt` is older than `LA_REMOTE_MAX_MODEL_AGE_MONTHS`
(default **18**) are **hidden by default**. Toggle them with **`o`** (🕰️ old models) in the
picker's Remote filters, or start with them shown via `remote-session.sh --show-old`. A model
with no cached date stays visible, and pinned registry rows are never age-checked.

Within each provider, rows sort largest parameter count first (from the id, else the cached
Hugging Face count); unknown sizes go last in catalog order. NVIDIA's pinned rows keep their
hand-curated order. Sorting changes display order only, never which model a row launches.

### Finding a model by name

Press **`W`** (🔎 Find model) on the Remote screen and type part of a model's name. Every
provider that offers a match opens at once and shows only the matching rows. This is the one
case where several groups are open together. Filters still apply. Press `W` and submit an
empty line to clear the search.

### Timeouts

`API_TIMEOUT_MS` defaults to **300000 (5 min)** for remote sessions (it was 600000 before 0.21.9),
and the proxy readiness wait is 300 s. Override with `LA_REMOTE_API_TIMEOUT_MS`. Local sessions
keep their own, longer default (`LA_API_TIMEOUT_MS`).

## Model ids rot — always verify

Pinned ids go stale silently and the failure looks like a broken lane:

* Gemini retired `gemini-2.5-flash` for new keys while this repo still pinned it.
* Three of four first-draft Groq/NVIDIA ids did not exist at all.
* `moonshotai/kimi-k3` and `z-ai/glm-5.3-flash` **are listed** in NVIDIA's
  catalogue but return empty bodies — catalogue presence is not qualification.

The expanded roster was checked against provider catalogs on 2026-09-14 without
spending generation tokens. Newly added entries are marked **catalog only** in
the roster notes; successful tool calls or full sessions are not implied.
`--verify` rechecks catalog membership on demand and makes no generation request.
A public catalog may not authenticate the supplied key. Catalog membership does
not establish remaining free quota, tool behavior, or generation permission.

Gemini 3.6 and 3.8 have independent selections using the same Gemini key; neither
automatically falls back to the other. The `-thinking` variants retain provider
default thinking; the other variants disable it. Groq adds Qwen 3.6/3.8 alongside
GPT-OSS. NVIDIA adds Nemotron 3 Ultra alongside the existing Super and GPT-OSS lanes.

`openrouter-free` now uses `openrouter/free`, rather than `openrouter/auto`, which
could select paid models. Two explicit `:free` tool-capable catalog choices are
also listed. Cloudflare uses its account-specific OpenAI-compatible endpoint
and has GPT-OSS 20B and Qwen 3.8 options. Cerebras uses current GPT-OSS 120B and
Qwen 3.8 IDs; the old `cerebras-legacy` alias redirects with a notice to
`cerebras-oss120`. Cerebras retains the existing `--include-trials` opt-in until
the account is requalified. NVIDIA/Cloudflare quota and billing remain marked
unknown. Tier labels do not enforce an account spending cap.

`--verify` uses `curl` rather than Python for the catalogue call because curl uses
the system trust store, which survives the corporate TLS-inspecting proxy. For the
Python side (LiteLLM itself) the repo's existing `install/hf-ipv4` truststore shim
is put on `PYTHONPATH`.

## Briefing a non-native model

The remote models are not native Claude Code models. Unbriefed, they shell out to
`cat`/`sed` instead of using `Read`/`Edit`, and they will happily hand-edit a
plugin's private state file. `config/remote-agent-system-prompt.txt` is the remote
counterpart to `config/local-agent-system-prompt.txt` and states explicitly:
prefer the native tools, treat skills and plugins as harness invocations rather
than shell commands, read a plugin's own docs before driving it, and never edit
`~/.claude/waypoints.json` by hand — use `waypoints.py`.

Placeholders (`__LA_REMOTE_*__`) are filled at launch; if any survives, the
launch **aborts** rather than shipping literal placeholder text to the model.

## Credentials

One file per provider under `~/.api_keys/<provider>` (override with
`LA_API_KEYS_DIR`). `bin/remote-keys.sh` resolves them:

```bash
bin/remote-keys.sh --list             # provider → env var → configured/missing
bin/remote-keys.sh --check gemini     # exit 0 if usable
bin/remote-keys.sh --names cloudflare # the env var names this provider needs
```

It refuses symlinked or non-user-owned credential files, never accepts a secret on
argv, and loads **only the selected provider's** variable into the proxy
environment. The directory is treated as a private store, never sourced as a shell
file.

Cloudflare requires both `cloudflare` (API token) and `cloudflare-account-id`
(32-character account ID). The token must authorize Workers AI on that account.
The additional `cloudflare-workers-ai` file is not loaded implicitly; the existing
`cloudflare` token was sufficient for the catalog check. GitHub Models has no roster
entry while its dedicated `github-models` credential is absent. ElevenLabs is an
audio API, not a Claude Code conversation engine.

Offline regression tests: `python3 tests/test_remote_session.py -v`. These cover
all roster routes, proxy configs, catalog response/error shapes, credential
handling, trial opt-in, and direct `csl remote` access without local model config.

## Your own CUDA box (Extensa)

`extensa` is a **self-hosted** provider: a [dialectmaterial/extensa](https://github.com/dialectmaterial/extensa)
server (pinned upstream `v0.7.0`, Apache-2.0) that you run yourself on a Linux or WSL2 machine with
an NVIDIA GPU. It serves one model, Qwen4-35B-A3B, so its only roster entry is
`extensa-qwen4-35b` (model id `extensa-qwen4`). Upstream's speed figures (one RTX 5060 laptop)
are **not measured by free-agents**; treat them as the README's claim until a hardware receipt
exists.

1. On the CUDA box, start the server with `--model-name extensa-qwen4` (default port 8087; add
   `--api-key-file F` if the box is reachable by anyone else).
2. From this machine, reach it through an SSH tunnel, because the provider's base URL is fixed
   at `http://127.0.0.1:8087/v1` and plain-http LAN traffic would expose the bearer key:
   `ssh -L 8087:127.0.0.1:8087 HOST`
3. `~/.api_keys/extensa` must exist. On the box itself, `install-backend.sh --backend cuda-extensa`
   creates it with a placeholder when it is missing (it never overwrites one). On a machine that
   only tunnels to the box, create it yourself: any non-empty value works when the server runs
   without `--api-key-file`; otherwise use that key. `bin/remote-keys.sh --check extensa` confirms
   it is usable.
4. Sessions: pick *Qwen4 35B-A3B (your Extensa CUDA box)* in the picker. Dispatch: the lane is
   last in the ladder and untested, so it runs only with `FA_DISPATCH_INCLUDE_UNTESTED=1`
   (or pinned with `"lanes": ["extensa-qwen4-35b"]`, which also needs that variable).

If the tunnel is down the lane fails in well under a second (`Connection refused`, class
`conn`) and the dispatcher falls over to the next lane; it never waits out a timeout.
`free-agent-tool.py --list` shows the lane as `not smoke-tested yet` until you opt in, and as `no key` once you opt in but have no `~/.api_keys/extensa`; either way it is never tried.

## Privacy

A remote session sends prompts, file excerpts, and tool results to the provider.
The launch banner says so every time. Telemetry is disabled
(`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`) so a third party is not also
receiving harness reporting, and the session is marked with
`CLAUDE_IS_REMOTE_API=true` (distinct from `CLAUDE_IS_LOCAL`).

For anything confidential, use a local session instead.

### Mid-stream provider cuts

If the provider closes the stream mid-response (NVIDIA NIM does this after ~300 s of silence,
typically while buffering one large tool call), the proxy now ends the turn VALIDLY with a
`[free-agents] The provider closed this response mid-stream …` hint instead of a 500 — the
partial text is kept and the next message carries the hint. Write files over ~6,000 characters
in parts (first Write, then append via Edit), and emit brief visible progress during long work.
