#!/usr/bin/env bash
# remote-agents.sh — the REMOTE cloud-API session roster.
#
# Deliberately a SEPARATE list from the local MLX aliases in config.local.sh:
# a remote agent runs on someone else's hardware over the network, so it is
# selected on its own menu and never mixed into the local model list.
#
# Each entry:  alias|provider|model-id|display|tier|notes|autocompact_default
# provider must have a key mapping and a remote-session.sh proxy route.
# tier: renewing_free | trial | unknown | paid_only
# autocompact_default: default LA_AUTO_COMPACT_WINDOW for this model (e.g., 1m for 1M-context models),
#                      or "-" for no default, or empty. Only used when LA_AUTO_COMPACT_WINDOW is not set.
# SELECT requires an explicit --remote-model ID or an interactive model choice.
#
# Recheck pinned ids with remote-session.sh --verify <alias> (catalog GET only).
# Launch does not consume a separate generation probe. A catalog listing is not
# evidence of working tool calls, remaining quota, or an account billing limit.

# >>> generated from config/remote-registry.yaml by bin/remote-registry-generate.py --write: do not edit >>>
LA_REMOTE_AGENTS=(
  # remote-agents.sh — the REMOTE cloud-API session roster.
  #
  # Deliberately a SEPARATE list from the local MLX aliases in config.local.sh:
  # a remote agent runs on someone else's hardware over the network, so it is
  # selected on its own menu and never mixed into the local model list.
  #
  # Each entry:  alias|provider|model-id|display|tier|notes|autocompact_default
  # provider must have a key mapping and a remote-session.sh proxy route.
  # tier: renewing_free | trial | unknown | paid_only
  # autocompact_default: default LA_AUTO_COMPACT_WINDOW for this model (e.g., 1m for 1M-context models),
  #                      or "-" for no default, or empty. Only used when LA_AUTO_COMPACT_WINDOW is not set.
  # SELECT requires an explicit --remote-model ID or an interactive model choice.
  #
  # Recheck pinned ids with remote-session.sh --verify <alias> (catalog GET only).
  # Launch does not consume a separate generation probe. A catalog listing is not
  # evidence of working tool calls, remaining quota, or an account billing limit.
  # Catalogs checked 2026-09-14. Newly added rows are CATALOG ONLY: no generation
  # probes were spent. Historical tool checks are identified individually below.
  # ════════════════════════════════════════════════════════════════════════════════
  # ★ TIER 1 — NVIDIA NIM: THE PREFERRED REMOTE LANE. Listed first, and first is the
  # Enter-default in every picker that reads this roster in order.
  #
  # WHY IT LEADS, and why this is evidence and not enthusiasm: the rate limits are very
  # generous and there is no known DAILY quota — the constraint other providers hit first
  # and hardest. The operator has run several successful sessions here across different
  # models (reported 2026-09-15).
  #
  # The one real downside was NIM reasoning models returning `reasoning_content`, which is
  # not an Anthropic thinking block — the translation layer died with "Content block is not
  # a thinking block" and took the session's endpoint with it. FIXED: write_proxy_config now
  # sends chat_template_kwargs.enable_thinking=false for nvidia unless thinking is asked for.
  # That fix is a PREREQUISITE of this promotion; without it the default lane breaks sessions.
  #
  # ⚠️ Tier stays `unknown` deliberately — NVIDIA publishes no per-account quota, so
  # `renewing_free` would be a promise the provider does not make.
  # Leading the roster is about PREFERENCE ORDER, not about a billing guarantee.
  # ★ MEASURED 2026-09-19 (operator): there is no known DAILY quota at all, and the one
  # real ceiling is ~40 requests per MINUTE. So `unknown` is the honest ENUM value but an
  # understatement as a LABEL — _tier_label() in bin/remote-session.sh renders these rows
  # as "no daily cap/40/min" for the user while this field stays a valid enum member.
  # Because the limit is per-MINUTE, bursty/parallel probing is what trips it: a 429 here
  # is evidence about OUR request rate, never about the model.
  # ⚠️ NVIDIA's catalog reports tools:"unknown" for EVERY row, so tool capability cannot be
  # read from the catalog — a new row here is catalog-only until a real tool session proves it.
  # ════════════════════════════════════════════════════════════════════════════════
  # Ordered by USER PREFERENCE first, then GENERATION EVIDENCE: confirmed lanes first,
  # partially-working next, never-produced-a-token last (each row states its evidence).
  # 2026-10-15 user preference for the session picker: GLM 5.3 Flash leads, then GLM 5.3,
  # Ultra, Super, Lightning, Laguna, then the remaining visible models and the hidden broken
  # rows follow. 2026-11-02: the separate -thinking variant rows were REMOVED — one entry per
  # model; thinking is the picker's `j` toggle, not a second roster row (the duplicates crashed
  # the Lowkey api chooser with OptionList DuplicateID).
  # 2026-10-31: z-ai/glm-5.3 (GLM full) retired by NVIDIA — 410 Gone, EOL 2026-10-28T08:00:00Z
  # (live catalog 2026-10-31 no longer lists it). Its rows moved to the hidden section below;
  # 2026-12-15: Mistral Large 4 retired too (410 EOL, hidden via broken-nvidia-models.json);
  # GLM 5.3 Flash leads the visible order.
  # Re-probe with: bin/remote-probe-log.py probe --all-nvidia ; report
  # Hand-curated nvidia order (user 2026-10-20; top pick updated 2026-10-29: Mistral Large 4
  # leads after GLM 5.3's retirement from the NVIDIA API).
  "nvidia-mistral-large4|nvidia|mistralai/mistral-large-4-1t-a52b|Mistral Large 4 (Le Chonk)|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone — \"reached its end of life on 2026-12-15T09:00:00Z and is no longer available\" (direct probe 2026-12-18). Hidden via broken-nvidia-models.json. Mistral's native API answers 403 tier_not_allowed for mistral-large-4-0 on this key. Was: TOP PICK for full free sessions (2026-10-29 to 2026-12-15) — 1.05T total / 52B active MoE, 1M context, faster and more responsive than GLM 5.3 Flash (user 2026-10-31). GLM 5.3 Flash is the top pick now.|1m"
  "nvidia-glm53|nvidia|z-ai/glm-5.3-flash|Z.ai GLM 5.3 Flash|unknown|TOP PICK for full free sessions since 2026-12-18 (Mistral Large 4 retired; user: slower, but doing good work). Quality work: inherits GLM 5.3's sharpness at investigating context — finds problems and solutions on its own; the quality successor of the retired GLM 5.3 full (410 EOL 2026-10-28). Speed caveat: the 1-4s figure is a stateless single-prompt ping — in a full session no model is that fast and Le Chonk is faster and more responsive (user 2026-10-31). Always-thinking on NIM (chat_template_kwargs inert, measured 2026-10-13; reasoning_effort is the only dial). Non-streaming fine for small outputs. Earlier 'empty' verdicts were the probe max_tokens artifact.|-"
  "nvidia-step5-preview|nvidia|stepfun-ai/step-5-preview|StepFun Step 5 Preview|unknown|SESSION-PROVEN (user 2026-10-24): an 18-hour session, 589 turns, ZERO API errors — shipped cost-tracker 0.16.0-0.18.0 across three worktrees. Median turn 23 s. Now ranks above Nemotron 3 Ultra; also in the dispatch order and session fallbacks. Blazingly fast, but quality varies: it tends to loop back and forth on misapplied tool uses it struggles with (user 2026-10-31).|1m"
  "nvidia-deepseek-v4|nvidia|deepseek-ai/deepseek-v4.1-flash|DeepSeek V4.1 Flash|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone — \"reached its end of life on 2026-11-16T08:00:00Z and is no longer available\" (dispatch fall-over detail, 2026-11-17). Live catalog check 2026-11-18 (remote-session.sh --models, GET only): no deepseek rows listed. Hidden via broken-nvidia-models.json. Was: WORKS, SLOW — a 4-file review dispatch answered in ~10 min with a substantive result (2026-10-21). Use Step 5 Preview or Nemotron 3 Ultra for reasoning/validator dispatches.|-"
  "nvidia-nemotron-ultra|nvidia|nvidia/nemotron-3-ultra-550b-a55b|NVIDIA Nemotron 3 Ultra 550B-A55B|unknown|★ PREFERRED DEFAULT (user preference, 2026-09-19). GENERATION-CONFIRMED 2/2 probes (2026-09-15). Largest NIM model; reasoning disabled by default.|1m"
  "nvidia-nemotron3|nvidia|nvidia/nemotron-3-super-120b-a12b|NVIDIA Nemotron 3 Super 120B-A12B|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone — \"reached its end of life on 2026-10-03T09:00:00Z\" (direct probe 2026-12-18; the roster had kept listing it). Hidden via broken-nvidia-models.json. Was: GENERATION-CONFIRMED 2/2 probes + a live session (2026-09-15).|-"
  "nvidia-lightning|nvidia|nvidia/nemotron-3.5-lightning-30b-a3b|NVIDIA Nemotron 3.5 Lightning 30B-A3B|unknown|GENERATION-CONFIRMED 2/2 probes (2026-09-15). Small/fast MoE — best utility pick. Reasoning disabled by default.|-"
  "nvidia-laguna|nvidia|poolside/laguna-xs-2.1|Poolside Laguna XS 2.1|unknown|PARTIAL: Generation OK 1/2 probes (1x 503 worker-limit) 2026-09-15. Code-oriented; capacity-constrained (worker limit 32). 33B params / 3B active / 256K context (poolside.ai, 2026-10-15) — sits below the non-thinking models by size; auto-compact window 200k.|200k"
  "nvidia-nemotron-35-super-vl|nvidia|nvidia/nemotron-3.5-super-vl-120b-a12b|NVIDIA Nemotron 3.5 Super VL 120B-A12B|unknown|The 2026-12-18/19 ladder tournament's only full session-trial pass (docs/tournament-nvidia-2026-12.md): hidden 6/6, visible 7/7, 27 turns, median turn 3.2 s, 0 tool errors, committed its own fix in the scratch repo. Probes 3/3 stream (ttft 0.47 s median), exact needle retrieval at ~128K and ~245K prompt tokens; frozen suite code 0.75, other dims 1.00 — contended-day run, n=1. Dispatch #5, conservative. Session membership waits on the user-ordered head-to-head vs nvidia/nemotron-3-ultra-550b-a55b (2026-12-21): joins a chain only if genuinely better in quality. The enable_thinking switch is UNVERIFIED either way — proxy logs carry no request bodies (reasoning_effort IS dropped, measured 2026-12-18); provider-default thinking applies as far as receipts show.|-"
  "nvidia-yi-large|nvidia|01-ai/yi-large|01.AI Yi Large|unknown|BROKEN on the free NVIDIA account 2026-11-04: HTTP 404 \"Function not found for account\" (account_provisioning) — hidden via broken-nvidia-models.json. 102.6B MoE MoE (PARAM_COUNT_OVERRIDES; InferenceBench 2024-05-13).|-"
  "nvidia-kosmos-2|nvidia|microsoft/kosmos-2|Microsoft Kosmos 2|unknown|BROKEN on the free NVIDIA account 2026-11-04: HTTP 404 \"Function not found for account\" (account_provisioning) — hidden via broken-nvidia-models.json. 1.7B params (PARAM_COUNT_OVERRIDES; build.nvidia.com card) — local-capable, so hidden from the API list by default since 0.52.1 anyway.|-"
  "nvidia-minimax-m3-1-flash|nvidia|minimaxai/minimax-m3.1-flash|MiniMax M3.1 Flash|unknown|QUALIFIED 2026-11-04 (0.53.0 live qualification, waypoint 0-52-0-live-qualification-of): one bounded dispatch generation on the free NVIDIA account returned HTTP 200 with a correct answer. 428B total / 23B active (open weights; PARAM_COUNT_OVERRIDES). Not local-capable at 4-bit on this device, so it stays in the API list. Placed after the curated leading block so pinned positions 0-7 are unchanged.|-"
  "nvidia-muse-glimmer|nvidia|meta/muse-glimmer-30b|Meta Muse Glimmer 30B|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone — \"reached its end of life on 2026-11-24T09:00:00Z and is no longer available\" (direct probe 2026-12-18). Hidden via broken-nvidia-models.json. Was: RESTORED 2026-10-13 — earlier 'empty' verdicts were the probe max_tokens=24 artifact; fixed probe (512 budget) answers OK. Occasional HTTP 500 historically (1/5).|-"
  "nvidia-gemma4|nvidia|google/gemma-4-31b-it|Google Gemma 4 31B IT|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone — \"reached its end of life on 2026-11-24T09:00:00Z and is no longer available\" (direct probe 2026-12-18). Hidden via broken-nvidia-models.json. Was: RESTORED 2026-10-13 — the 2026-10-11 timeouts were transient capacity; fixed probe answers OK.|-"
  "nvidia-qwen4|nvidia|qwen/qwen4-35b-a3b|Alibaba Qwen4 35B-A3B|unknown|session_fallbacks tail (0.88.2, user decision 2026-12-18): the penultimate choice before falling over to local since it is the same model but running it remotely is preferred. Probed 2026-12-18: HTTP 200 in 0.6 s. Session capability unverified until the tournament.|-"
  "nvidia-kimi-k3-1-pro|nvidia|moonshotai/kimi-k3.1-pro|Moonshot Kimi K3.1 Pro|unknown|Listed 2026-12-19 for manual testing (user request). NVIDIA tags it model_type vlm with supports_tools true, 1M context. NOT qualified: two tool-call probes timed out at 100 s while the shared NVIDIA limiter was crowded, so the result is inconclusive, not a failure (the retired Kimi K3 also timed out before NVIDIA ended it).|-"
  "nvidia-inkling-2-small|nvidia|thinkingmachines/inkling-2-small|Thinking Machines Inkling 2 Small|unknown|Listed 2026-12-19 (594B, Apache-2.0, thinks). Probed 2026-12-19 through the shared limiter: HTTP 200 in 11.3 s with a correct structured tool_call. Session capability unverified until a real session test.|-"
  "nvidia-kimi-k3|nvidia|moonshotai/kimi-k3|Moonshot Kimi K3|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone since 2026-10-15 (end of life). Earlier probes timed out (2026-10-10/13). Hidden via broken-nvidia-models.json.|-"
  "nvidia-glm53-full|nvidia|z-ai/glm-5.3|Z.ai GLM 5.3|unknown|⚠️ RETIRED: NVIDIA returns 410 Gone — \"reached its end of life on 2026-10-28T08:00:00Z\" (session error, 2026-10-31). Live catalog check 2026-10-31 (remote-session.sh --models, GET only): z-ai/glm-5.3 no longer listed, only z-ai/glm-5.3-flash. Hidden via broken-nvidia-models.json. Was: SLOW LANE — ~1min NVIDIA-side door charge before first token + reasoning volume; excellent quality. Use nvidia-glm53 (Flash) or nvidia-step5-preview; Mistral Large 4 was retired 2026-12-15, so do not use it.|-"
  "nvidia-gptoss|nvidia|openai/gpt-oss-20b|OpenAI GPT-OSS 20B|unknown|⚠️ BROKEN: connect/read timeouts — deployment unresponsive (re-audit 2026-10-13 with fixed probe; earlier 'empty' verdicts were partly the max_tokens=24 artifact). Hidden via broken-nvidia-models.json.|-"
  "nvidia-kimi-k26|nvidia|moonshotai/kimi-k2.6|Moonshot Kimi K2.6|unknown|⚠️ BROKEN: HTTP 404 on probes — not provisioned for account. Hidden via broken-nvidia-models.json.|-"
  "nvidia-nano3|nvidia|nvidia/nemotron-nano-3-30b-a3b|NVIDIA Nemotron Nano 3 30B-A3B|unknown|⚠️ BROKEN: HTTP 404 on probes — not provisioned. Hidden via broken-nvidia-models.json.|-"
  # Additional NVIDIA models as requested
  "nvidia-nemotron4|nvidia|nvidia/nemotron-4-340b-instruct|NVIDIA Nemotron 4 340B Instruct|unknown|⚠️ BROKEN: HTTP 404 on probe — not provisioned. Hidden via broken-nvidia-models.json.|-"
  "nvidia-minitron|nvidia|nvidia/minitron-12b|NVIDIA Minitron 12B|unknown|⚠️ BROKEN: HTTP 404 on probe — not provisioned. Hidden via broken-nvidia-models.json.|-"
  # --- TIER 2 — Gemini: still VERIFIED for tool-calling, but DEMOTED from the default.
  # The free quota is reached annoyingly fast, leaving little headroom to get real work
  # done in one sitting (operator, 2026-09-15) — a lane you cannot finish a task on is not
  # the right Enter-default however good its tool-calling is. Kept high because when it has
  # quota it is the best-behaved of the free lanes.
  # ★ 3.8 FIRST, preferred over 3.6 for as long as it stays available (operator, 2026-09-15).
  # If 3.8 is withdrawn or starts erroring, 3.6 below is the fallback and is still VERIFIED.
  "gemini-3.8-flash|gemini|gemini-3.8-flash|Google Gemini 3.8 Flash|renewing_free|★ PREFERRED Gemini. Catalog-listed; newer than 3.6. Thinking off for latency.|-"
  "gemini-flash|gemini|gemini-3.6-flash|Google Gemini 3.6 Flash|renewing_free|FALLBACK. VERIFIED chat+tools over multiple sessions; use when 3.8 is unavailable.|-"
  "gemini-flash-lite|gemini|gemini-3.1-flash-lite|Google Gemini 3.1 Flash Lite|renewing_free|VERIFIED in catalogue. Utility tier: cheapest/fastest, weaker tool use.|-"
  # --- Groq: fastest tokens/sec of any free lane
  "groq-oss120|groq|openai/gpt-oss-120b|OpenAI GPT-OSS 120B|renewing_free|VERIFIED chat+tools. Very fast; best once Gemini quota is spent.|-"
  "groq-oss20|groq|openai/gpt-oss-20b|OpenAI GPT-OSS 20B|renewing_free|Smaller/faster sibling for utility work.|-"
  "groq-qwen36|groq|qwen/qwen3.6-27b|Alibaba Qwen 3.6 27B|renewing_free|Catalog only; account quotas apply.|-"
  "groq-qwen38|groq|qwen/qwen3.8-27b|Alibaba Qwen 3.8 27B|renewing_free|Catalog only; account quotas apply.|-"
  # --- OpenRouter: explicit free router or zero-priced, tool-capable catalog rows
  "openrouter-free|openrouter|openrouter/free|OpenRouter free router|renewing_free|Catalog only. Routes among free models; account limits still apply.|-"
  "openrouter-nemotron|openrouter|nvidia/nemotron-3-super-120b-a12b:free|NVIDIA Nemotron 3 Super 120B-A12B (free)|renewing_free|Catalog lists zero token prices and tools; no generation probe.|-"
  "openrouter-code|openrouter|cohere/north-mini-code:free|Cohere North Mini Code (free)|renewing_free|Catalog lists zero token prices and tools; no generation probe.|-"
  # --- Cloudflare Workers AI: account-specific OpenAI-compatible endpoint
  "cloudflare-oss20|cloudflare|@cf/openai/gpt-oss-20b|OpenAI GPT-OSS 20B|unknown|Catalog only. Requires cloudflare token and cloudflare-account-id; account billing applies.|-"
  "cloudflare-qwen38|cloudflare|@cf/qwen/qwen3.8-27b|Alibaba Qwen 3.8 27B|unknown|Catalog only; free allocation and paid overage depend on the account.|-"
  # --- Cerebras: retain explicit trial opt-in until this account is requalified.
  "cerebras-oss120|cerebras|gpt-oss-120b|OpenAI GPT-OSS 120B|trial|Catalog only. Use --include-trials; account billing not verified.|-"
  "cerebras-qwen38|cerebras|qwen-3.8-27b|Alibaba Qwen 3.8 27B|trial|Catalog only. Use --include-trials; account billing not verified.|-"
  # Provider selections intentionally pin no speculative default model. General
  # account API endpoints; ZAI Coding Plan is a distinct endpoint, not this route.
  "meta|meta|SELECT|Meta (choose model)|unknown|Provider-level pick-model row: Meta Model API ids vary by team access; no key here.|-"
  "meta-muse-ember|meta|muse-ember-1.1|Meta Muse Ember 1.1|paid|PAID by design (Meta Model API, pay-as-you-go; user-approved 2026-12-21): reached only when a dispatch names it or the paid-fallback opt-in is on. Not probed — no key here.|1m"
  "unorouter|unorouter|SELECT|UnoRouter (choose model)|unknown|Provider-level pick-model row: 242 ids, 108 of them :free (1 request/min per user per model). No key here.|-"
  "unorouter-gpt-oss-120b|unorouter|gpt-oss-120b:free|OpenAI gpt-oss-120b|renewing_free|UnoRouter's own quickstart example of a free model; 1 request/min per user, so dispatch only. Untested — no key here.|-"
  "moonshot|moonshot|SELECT|Moonshot (choose model)|unknown|Provider-level pick-model row: Moonshot's own API, \$1 minimum top-up before any call. No key here.|-"
  "moonshot-kimi-k3-1-pro|moonshot|kimi-k3.1-pro|Moonshot Kimi K3.1 Pro|paid|PAID by design (\$2 in / \$10 out per million tokens after a \$1 minimum top-up): the maker's own API, a route around NVIDIA's Kimi outage (since 2026-12-18). Reached only when named or with the paid-fallback opt-in. Untested — no key here.|1m"
  "radeon|radeon|SELECT|AMD Radeon Cloud (choose model)|unknown|Provider-level pick-model row: AMD Token Factory free models (China site, phone verification). No key here.|-"
  "radeon-deepseek-v4-1-flash|radeon|DeepSeek-V4.1-Flash|DeepSeek V4.1 Flash|renewing_free|AMD Token Factory, on AMD GPUs (independent of NVIDIA). 1M context; thinking off by default (reasoning_effort none..max). Free with a daily points cap. Untested — no key here.|1m"
  "radeon-glm-5-3-flash|radeon|GLM-5.3-Flash|Z.ai GLM 5.3 Flash|renewing_free|AMD Token Factory copy of the model free-agents leans on most via NVIDIA, so it is the closest like-for-like stand-in when NVIDIA is down. reasoning_effort up to high (xhigh answers 422). Untested — no key here.|-"
  "mistral|mistral|SELECT|Mistral (choose model)|unknown|Select a catalog model; free experiment and paid plans differ. Tool session untested.|-"
  # Mistral: explicit working models (verified 2026-10-10)
  "mistral-codestral|mistral|codestral-2508|Mistral Codestral 2508|unknown|WORKING - coding specialist, 256K context, tools confirmed|256k"
  "mistral-medium|mistral|mistral-medium-2604|Mistral Medium 2604|paid_only|Paid-only on our key: 2026-12-21 live chat/completions = HTTP 429 with x-ratelimit-limit-req-minute 0 (same on 2026-12-20). 262K context, tools confirmed.|256k"
  "mistral-small|mistral|mistral-small-2603|Mistral Small 2603|paid_only|Paid-only on our key: 2026-12-21 live chat/completions = HTTP 429 with x-ratelimit-limit-req-minute 0 (same on 2026-12-20). 262K context, tools confirmed.|256k"
  "mistral-large-4|mistral|mistral-large-4-0|Mistral Large 4|paid_only|Catalog listed - flagship, 1M context, tools confirmed, requires paid subscription|1m"
  "zai|zai|SELECT|ZAI general API (choose model)|unknown|Explicit model required. General API billing; not the GLM Coding Plan endpoint. Tool session untested.|-"
  "zai-glm-4.5-flash|zai|glm-4.5-flash|Z.ai GLM 4.5 Flash (free)|renewing_free|FREE on the general API (docs.z.ai pricing: \$0 in/out). Re-probe 2026-12-02 answered 200, including a 29 766-token request. Context is below the 262K session floor, so it suits dispatch; tool session untested.|-"
  "zai-glm-4.7-flash|zai|glm-4.7-flash|Z.ai GLM 4.7 Flash (free)|renewing_free|FREE on the general API (docs.z.ai pricing: \$0 in/out). Re-probe 2026-12-02 answered 200 (always reasons; ~19 s for a short reply). Context is below the 262K session floor, so it suits dispatch; tool session untested.|-"
  "siliconflow|siliconflow|SELECT|SiliconFlow (choose model)|unknown|International .com endpoint. Free and paid models differ; select explicitly. Tool session untested.|-"
  "llm7|llm7|SELECT|LLM7 (choose model)|unknown|Catalog contains free and paid models; inspect pricing and tools. Tool session untested.|-"
  "kilo|kilo|SELECT|Kilo Gateway (choose model)|unknown|Free and paid models differ; inspect catalog pricing. Tool session untested.|-"
  "vercel|vercel|SELECT|Vercel Gateway (choose model)|unknown|Credits and paid account billing apply; select explicitly. Tool session untested.|-"
  "sambanova|sambanova|SELECT|SambaNova (choose model)|unknown|Account trial, credit and paid billing vary. Tool session untested.|-"
  "modelscope|modelscope|SELECT|ModelScope (choose model)|unknown|Explicit API-Inference model required; account quota and tool use untested.|-"
  "streamlake|streamlake|SELECT|Streamlake (choose model)|unknown|Select a catalog model; https://console.streamlake.ai/console/wanqing/api-key. Tool session untested.|-"
  "huggingface|huggingface|SELECT|Hugging Face (choose model)|paid_only|Select a catalog model; needs Inference credits (free accounts have none, PRO: 2 USD/month). https://huggingface.co/settings/tokens. Tool session untested.|-"
  "extensa|extensa|SELECT|Extensa (choose model)|unknown|Select the model your server was compiled for (upstream v0.7.0 builds one model: Qwen4-35B-A3B) via --remote-model, or use the lane alias extensa-qwen4-35b. Self-hosted CUDA box reachable at 127.0.0.1:8087 (SSH tunnel from a remote box). Tool session untested.|-"
  "extensa-qwen4-35b|extensa|extensa-qwen4|Qwen4 35B-A3B (your Extensa CUDA box)|unknown|Self-hosted: needs your own NVIDIA CUDA box running extensa v0.7.0 (Linux/WSL2) reachable at 127.0.0.1:8087, e.g. via ssh -L 8087:127.0.0.1:8087 HOST. Speed is per the upstream README (one RTX 5060 laptop), not measured here. Tool session untested.|-"
)
LA_PAID_PROVIDERS="cerebras huggingface llm7 meta mistral moonshot siliconflow vercel"
# <<< generated roster <<<

# Which spoofed Claude ids the proxy should answer to. Claude Code asks for these
# names; the proxy maps them onto the chosen remote model.
LA_REMOTE_SPOOF_IDS="claude-opus-5-5,claude-opus-5,claude-sonnet-5,claude-haiku-4-5-20251001"

# Port range scanned for a free proxy port (kept clear of the local 8000-8010 band).
# 0.67.0: widened to 4141-4190. This is the ONE definition of the band — every consumer
# reads it through la_in_proxy_band below (env override honoured, shipped default fallback).
LA_REMOTE_PROXY_PORT_MIN="${LA_REMOTE_PROXY_PORT_MIN:-4141}"
LA_REMOTE_PROXY_PORT_MAX="${LA_REMOTE_PROXY_PORT_MAX:-4190}"

# la_in_proxy_band <port> -> 0 inside [LA_REMOTE_PROXY_PORT_MIN, LA_REMOTE_PROXY_PORT_MAX],
# 1 outside, 2 non-numeric. bash 3.2-safe; a set-but-non-numeric bound falls back to default.
la_in_proxy_band() {
    local p="${1:-}" lo hi
    case "$p" in ''|*[!0-9]*) return 2 ;; esac
    lo="${LA_REMOTE_PROXY_PORT_MIN:-4141}"; hi="${LA_REMOTE_PROXY_PORT_MAX:-4190}"
    case "$lo" in ''|*[!0-9]*) lo=4141 ;; esac
    case "$hi" in ''|*[!0-9]*) hi=4190 ;; esac
    (( p >= lo && p <= hi ))
}

# 0.67.0 queue-and-wait knobs for a full proxy band (whole seconds; LA_PORT_POLL_S may be a
# decimal >= 0.1). A set-but-invalid value aborts the launch naming the variable.
LA_PORT_QUEUE_WAIT_S="${LA_PORT_QUEUE_WAIT_S:-43200}"   # 12 h backstop; 0 = pre-0.67.0 hard fail
LA_PORT_WAIT_NOTICE_S="${LA_PORT_WAIT_NOTICE_S:-300}"    # after this, write the port-wait record
LA_PORT_POLL_S="${LA_PORT_POLL_S:-5}"

# The launcher runtime dir (proxy pid/owner/log files, alloc lock, port-wait records) — ONE
# definition; remote-session.sh and handover-verify.sh both read it.
LA_REMOTE_RUNDIR="${LA_REMOTE_RUNDIR:-${TMPDIR:-/tmp}/local-agents-remote}"
