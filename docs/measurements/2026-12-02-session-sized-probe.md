# Measurement — session-sized probes and known-free re-probes (2026-12-02)

Follow-up to `2026-11-20-remote-quota-probe.md`. That probe sent 4-token requests and read rate-limit
headers. This one asks the two questions a full Claude Code session actually depends on:

1. Can the provider take ONE request the size of a real session turn (about 30 000 prompt tokens)?
2. Is a provider marked "not free" refusing on PRICE, or did the probe just pick a paid model?

## Method

One request per `provider:model`, `max_tokens=8`, filler code as the prompt, the key read from
`~/.api_keys/<provider>` into a header (never printed). Script used: a one-off session probe
(`session_probe.py`, kept outside the repo); providers resolve through
`bin/remote_provider_registry.py`. Known-free models were taken from each provider's own `/models`
catalog (`:free` / `-free` ids or $0 pricing) or its pricing docs.

## Session-sized requests (~30 000 prompt tokens)

| provider:model | result | reading |
|---|---|---|
| nvidia:mistralai/mistral-large-4-1t-a52b | 200, 29 776 prompt tokens | positive control: the payload is sane |
| mistral:codestral-2508 | 200, 29 764 tokens; then 200 at **44 640** tokens with a 40 000 TPM cap | `x-ratelimit-tokens-query-cost: 14946` = 44 640 − 29 696 cached: cached prefix tokens are not charged against TPM. Real ceiling is 2 RPM |
| groq:openai/gpt-oss-120b | **413** "Request too large … TPM: Limit 8000, Requested 29839" | cannot take one session turn |
| zai:glm-4.5-flash | 200, 29 766 tokens | free model takes a session-sized request |

Correction to the 2026-11-20 record: Groq's `x-ratelimit-limit-requests: 1000` is requests per
**day** (Groq docs: "Always refers to Requests Per Day"), not per minute. gpt-oss-120b free limits:
30 RPM / 1K RPD / 8K TPM / 200K tokens per day. `config/provider-limits.json` is updated.

## Known-free re-probe of the "not free" verdicts

| provider | model(s) tried | result | verdict |
|---|---|---|---|
| cerebras | gpt-oss-120b (both catalog models) | 402 payment_required | **paid** |
| llm7 | deepseek-v4.1-flash, Qwen3.8-Flash; keyless call | 402 "balance is too low"; keyless 401 | **paid** |
| siliconflow | Qwen/Qwen3.5-9B, deepseek-ai/DeepSeek-V4.1-Flash | 402 "account balance is insufficient" | **paid** |
| huggingface | meta-llama/Llama-3.1-8B-Instruct | 402 "Purchase pre-paid credits" | **paid** |
| vercel | nvidia/nemotron-3.5-lightning-free ($0) | 403 "To use free AI Gateway credit, add a credit card" | **paid** (card-gated) |
| zai | glm-4.7-flash, glm-4.5-flash | 200 | **free**: the old verdict probed a paid model |
| kilo | nvidia/nemotron-3-ultra-550b-a55b:free, kilo-auto/free | 401 INVALID_TOKEN | **key expired**, not pricing: the catalog lists 16 `:free` models |

## Consequence (0.69.0)

The five paid providers carry `tier: paid` in `config/remote-registry.yaml`; their models are hidden
by default and labelled `💳 paid — fails without credits` wherever shown. zai's two free Flash models
joined the roster. Session ladder unchanged: NVIDIA remains the only remote provider measured to
carry a full session (Mistral is session-capable at 2 RPM; Groq is not).
