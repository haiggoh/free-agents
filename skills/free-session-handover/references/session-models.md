# Session models versus dispatch models

Moved verbatim from `SKILL.md` ("Dispatch or session?") on 2026-12-01 to keep the skill body
under its word budget. These are dated roster facts: resolve the live roster
(`la-roles.sh`, `config/dispatch-preferences.json`) before relying on a name.

**Session model preferences differ from dispatch (maintainer, 2026-10-21):**
- **Gemini 3.8 Flash**: best dispatch model, poor session model. A full session burns its free
  daily quota within a short run.
- **DeepSeek V4.1 Flash on NVIDIA**: good for dispatch, too slow per turn for a full session.
  The same holds for local DeepSeek V4 Flash: very slow as a session, feasible as a dispatch.
- **Mistral Large 4 (Le Chonk) on NVIDIA and GLM 5.3 Flash (thinking)**: the session workhorses.
  Le Chonk is the top pick (user 2026-10-29): 1.05T total / 52B active MoE, 1M context, fast and
  strong on tool use. GLM 5.3 Flash is fast and sharp. GLM 5.3 full is GONE — NVIDIA retired it
  (410 Gone, EOL 2026-10-28T08:00:00Z; live catalog no longer lists z-ai/glm-5.3) and it is off
  every list: pins, dispatch order, fallback chains.
- NVIDIA can rate-limit one model **upstream** for hours (429), independent of free-agents' own
  40 RPM limiter. A session pinned to that model then stalls; plan a successor on another model.
