---
name: project_rumour_trace_plan
description: Planned next feature (not built): rumour trace and belief-vs-truth view over the NPC minds, with where each piece goes
metadata:
  type: project
---

Update 9 Dec: Part A is BUILT (not committed yet): `engine/trace.py`, `GET /api/games/<id>/trace?npc=&memory=`, a "Trace this rumour" button in the graph view's memory box, `trace_checks` in `engine.check`, and `engine/sample.py` now has a three-hop chain (Tomas, Brenna, Oswin). Part B (belief versus truth) is still not built and was left out for the deadline. The plan below is the original; details in CLAUDE.md open decision 9.

Original note: Christos chose on 9 Dec to pick this up after the vector recall (`3bcc7af`, `engine/embed.py`). It was number 1 in Claude's list of graph improvements for the hackathon: it shows connected context on one screen and needs no new data and no LLM calls.

**Part A, rumour trace** ("how does Oswin know about the casks?"):
- New `engine/trace.py`, `trace(game_id, npc, about)` returns `[{npc, text, at, source, confidence, told_by}]` from the origin to that NPC. Read-only.
- Memory ids are per mind, so the chain is assembled in code: from the NPC's memory ABOUT the topic and TOLD_BY Y, look in Y's mind for the earlier memory with the same ABOUT set (event ids are shared across minds, so exact for generated events) and the closest earlier `at`; repeat until the source is `own` or `saw`. Reuse the matching in `npcs.provenance` (ABOUT set plus word overlap). A broken link ends the chain honestly rather than guessing.
- Route `GET /api/games/<id>/trace?npc=&about=` next to `graph` in `app/server.py`, through the `reading()` helper; refuse when minds are hidden in Settings, as the graph route does.
- UI in `app/web/index.html`: a "Trace" button in the memory node's box in the graph view, drawing the chain with confidence falling per hop (1.0, 0.9, 0.64 for Pip, Brenna, Oswin).

**Part B, belief versus truth**:
- `trace.beliefs(game_id, npc)` returns `[{what, believes, truth, seen}]`: compare the NPC's `AT {seen}` and `HAS {seen}` and node props with the world node of the same id (minds copy world ids). Example: "Brenna thinks Pip is at the woods (seen day 3, 19:00); he is in the square".
- Route `GET .../beliefs?npc=`; in the mind graph mark stale or wrong edges (dashed red) and list what the NPC gets wrong.

**Size and risks:** about 150 lines for trace.py, 10 for routes, 150 of JS, plus a check in `engine.check` (the sample's casks give Pip, Brenna, Oswin). Roughly half a day. Heuristic linking can miss a rumour restated in new words; a short demo has little drift, so use a `gull_cove` save or a short scripted game for the demo screen. Hide it when minds are hidden (it exposes false beliefs).

**Also found while planning:** CLAUDE.md names an `explore.py` (keyless queries over a save) but there is no `explore.py` in the repo root; the README's "explore the graph" story needs it or a replacement. Related: [[relatehack_context]].
