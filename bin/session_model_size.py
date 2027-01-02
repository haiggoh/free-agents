"""Offline parameter counts shared by the picker and broker."""
from pathlib import Path

BIN = Path(__file__).resolve().parent
_FOOTPRINT = None


def _footprint():
    global _FOOTPRINT
    if _FOOTPRINT is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("estimate_model_footprint",
                                                      BIN / "estimate-model-footprint.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FOOTPRINT = mod
    return _FOOTPRINT

# Vendor-documented totals for ids whose numbers the estimator cannot parse (user
# 2026-10-30): mistral-large-4-1t-a52b = 1.05T total / 52B active ("Le Chonk", Mistral
# 2026-10-06); Nemotron/Laguna totals from the roster notes.
PARAM_COUNT_OVERRIDES = {
    "mistral-large-4-1t-a52b": 1050.0,
    "nemotron-3-ultra-550b-a55b": 550.0,
    "nemotron-3-super-120b-a12b": 120.0,
    "nemotron-3.5-lightning-30b-a3b": 30.0,
    "laguna-xs-2.1": 33.0,
    # 0.50.8 (user: parameter size in every nvidia row name): the named models below. HF
    # resolves most via the warmed cache; the gated/unmapped ones come from NVIDIA docs.
    # Sources verified 2026-11-03 — HF repo safetensors for the first six:
    "glm-5.3-flash": 321.3,            # zai-org/GLM-5.3-Flash: 321,323,031,390
    "deepseek-v4.1-flash": 763.2,      # deepseek-ai/DeepSeek-V4.1-Flash: 763,205,315,794
    "kimi-k2.6": 1026.9,               # moonshotai/Kimi-K2.6: 1,026,879,376,368
    "arctic-embed-l": 0.3,             # Snowflake/snowflake-arctic-embed-l: 334,092,288
    # NVIDIA build card / vendor docs for the gated or unmapped ids:
    "yi-large": 102.6,                 # 01-ai/yi-large: 102.6 B MoE (InferenceBench 2024-05-13)
    "kosmos-2": 1.7,                   # build.nvidia.com card: Parameters 1,664,485,376
    "minimax-m3.1": 428.0,             # MiniMax M3.1 Flash: 428 B total / 23 B active (open weights)
    "mistral-large-2411": 123.0,       # Mistral Large 2 (Nov 2024): 123 B
    "mistral-small-2503": 24.0,        # Mistral Small 3 (Jan 2025): 24 B
    # 0.54.0 Task 3: FULL model ids (contain "/") so each key matches exactly one catalog id —
    # the substring patterns above are pre-existing and left alone. All nine below are HF-gated
    # (HF API answers 401, verified 2026-11-04) and sized from the vendor's own page, fetched
    # 2026-11-04: "# <id>: <count> — <source URL>, fetched 2026-11-04 (HF API 401)".
    "ai21labs/jamba-1.5-large-instruct": 398.0,   # docs.ai21.com/docs/jamba-foundation-models: Jamba Large 398B total / 94B active
    "mistralai/mistral-large": 123.0,             # mistral.ai/news/mistral-large-2407: "123 billion parameters"
    "mistralai/mistral-large-2-instruct": 123.0,  # Mistral Large 2 (2411) 123B — docs.mistral.ai/models
    "nvidia/nemotron-parse-2.0": 0.905,           # build.nvidia.com/nvidia/nemotron-parse-2.0/modelcard: "Number of model parameters: 905M"
    "nvidia/nemotron-parse": 1.0,                 # build.nvidia.com/nvidia/nemotron-parse/modelcard: "Number of Parameters: <1B" (upper bound)
    "nvidia/ai-synthetic-video-detector": 0.172,  # build.nvidia.com/nvidia/synthetic-video-detector/modelcard: "1.72 * 10^8"
}

# 0.54.0 Task 3: HF-gated NVIDIA ids with NO public parameter count — each entry names >= 2
# sources checked and their result. Marking an id unknown is legitimate only after both were
# actually fetched (2026-11-04). model_param_count returns None for these (sorts last).
PARAM_COUNT_UNKNOWN = {
    "nvidia/embed-qa-4": (
        "no public parameter count found — HF API 401 (gated, 2026-11-04); "
        "docs.api.nvidia.com/nim/reference/nvidia-embed-qa-4 fetched 2026-11-04: no count stated; "
        "build.nvidia.com/nvidia/embed-qa-4/modelcard is JS-only"),
    "nvidia/nvclip": (
        "no public parameter count found — HF API 401 (gated, 2026-11-04); "
        "docs.api.nvidia.com/nim/reference/nvidia-nvclip fetched 2026-11-04: no count stated; "
        "build.nvidia.com/nvidia/nvclip/modelcard empty"),
    "nvidia/vila": (
        "no public count for the NIM vila variant — HF API 401 (gated, 2026-11-04); "
        "docs.api.nvidia.com/nim/reference/nvidia-vila fetched 2026-11-04: no count stated; "
        "NVlabs/VILA GitHub lists family sizes 3B/8B/13B/40B but not which the NIM id serves"),
}


def model_param_count(provider, model_id, footprint=_footprint):
    """Parameter count in billions for the per-provider size sort, or None when unknown.

    Overrides first, then the count in the id (the estimator's parser); when the id states
    none, the Hugging Face count ONLY if already cached — same offline rule as the
    local-capable verdict: a render never waits on the network. None sorts after the sized
    rows."""
    def compute():
        try:
            for pat, b in PARAM_COUNT_OVERRIDES.items():
                if "/" in pat:
                    # 0.54.0: full-id keys match EXACTLY (a prefix key like
                    # "mistralai/mistral-large" would also match mistral-large-2-instruct)
                    if pat == model_id:
                        return float(b)
                elif pat in (model_id or ""):
                    return float(b)          # pre-existing substring keys, unchanged
            fp = footprint()
            total = fp.parse_params(model_id)["total_b"]
            if total is None:
                total, _repo = fp.hf_total_params(model_id, offline=True, lane="remote")
                total = round(total / 1e9, 1) if total else None   # HF counts raw params
            return float(total) if total else None
        except Exception:
            return None
    return compute()
