---
name: feedback_christos_haiku
description: On Christos's machine, run LLM calls through the claude-cli wrapper with claude-haiku-5-5, not Sonnet or Opus
metadata:
  type: feedback
---

When Christos (lasdasx) drives Claude on his Linux machine, the engine's LLM calls go through Leonidas's claude-cli wrapper with `LLM_MODEL=claude-haiku-5-5`.

**Why:** Christos said on 7 Dec "use haiku to limit usage" of his Claude subscription.
**How to apply:** keep `.env` on his machine at claude-haiku-5-5 (full id; the bare `haiku` alias fails in the wrapper). Ask before switching a run to Sonnet or Opus there. Setup steps are in CLAUDE.md, "LLM". Related: [[relatehack_context]].
