# Context windows for broker routes (2026-12-27)

The broker hides a free route whose context window is unknown. These were unknown; each value
is from the provider's or the model's own published source, read 2026-12-27.

| limits key | context | source |
|---|---|---|
| `nvidia:nvidia/nemotron-3.5-lightning-30b-a3b` | 262144 | HF `nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-BF16` config.json `max_position_embeddings`; OpenRouter's `nvidia/nemotron-3.5-lightning` agrees |
| `zai:glm-4.7-flash` | 200000 | docs.z.ai/guides/llm/glm-4.7, GLM-4.7-Flash tab, "Context Length 200K" (HF config says 202752; the smaller provider figure is kept) |
| `zai:glm-4.5-flash` | 128000 | docs.z.ai/guides/llm/glm-4.5: "context length has been extended to 128k" |

Left unknown on purpose (routes stay hidden):
- `openrouter:nvidia/nemotron-3-super-120b-a12b:free` and `openrouter:cohere/north-mini-code:free` are no
  longer in `https://openrouter.ai/api/v1/models` (496 models listed on 2026-12-27; only the paid
  `nvidia/nemotron-3-super-120b-a12b` remains). The roster pins for `openrouter-nemotron` and
  `openrouter-code` are stale.
