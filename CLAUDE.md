# Relate by Neo4j Hackathon

Our entry to the Relate by Neo4j Hackathon on Devpost: https://relate.devpost.com/. Set up on Mon 7 Dec 2026, late in the contest (submissions opened 11 Nov). `relatehack` is the folder, mygrid profile and repo name. Repo: https://github.com/anagnole/relatehack, public, created 7 Dec with topics `relate` and `relate-neo4j-hackathon`, `origin` set; no commits pushed yet. Idea decided 7 Dec, see "The idea".

Layout (empty skeleton, 7 Dec): `engine/` is the game engine (Leonidas: schemas, store layer, world generator, narrator, NPC agents, clock); `app/` is what players and judges see (Christos: `server.py`, `image.py` for fal, `web/` with the graph panel); `explore.py` runs keyless queries over a save; `saves/<game>/world.rl` and `saves/<game>/npcs/<npc>.rl` hold the stores. Proposed contract between the two, not yet agreed with Christos: `new_game(setting, size, npc_count) -> game_id`, `play_turn(game_id, prompt) -> {narration, image_prompt, minutes_passed, changed}`, `graph(game_id, "world" | "npc:<id>") -> {nodes, edges}`. The repo will be public, so nothing committed may hold keys or private details.

Claude project memory lives in `.claude/memory/` (committed with the repo) and is symlinked from `~/.claude/projects/-Users-anagnole-Projects-relatehack/memory`. Update this file and the memory in the same turn as any decision.

Team: Leonidas and Christos. Use names in this file, not "the user", because both of them may drive Claude in this folder.

Details and quotes: `docs/hackathon/devpost-2026-12-07.md` (overview, rules, schedule, updates, read in Chrome on 7 Dec) and `docs/hackathon/relate-resources.md` (what Relate is, from its README and the ideas repo). Re-check the live pages before relying on a detail.

## The idea (decided by Leonidas and Christos, 7 Dec)

A narrative game in an AI-generated world. The player talks to the world in free text; a narrator runs it; every NPC has its own Relate graph as its mind. No name yet.

- **World graph**: one Relate store, owned and updated by the narrator. Everything about the world: NPCs, map, places, buildings, vehicles, items. Rich and detailed.
- **NPC minds**: one Relate store per NPC. Personal things that are not world state: past interactions with the player and other NPCs, what they did, today's goal. Works like a log. Character comes from a system prompt. NPCs can get AI-generated tasks and act on the world graph.
- **New game**: generate a world in any setting (a Viking village, a modern Chicago-style city). Configurable size (how large and detailed the world graph is) and number of NPCs. Generation builds the world graph, the NPC characters, and their memories and past interactions with each other. Then the player spawns, with or without items.
- **A turn**: the player sends a prompt to do anything. The narrator updates the world graph. NPCs affected by the action (nearby, or involved) get their minds updated and react. Time passes according to the action; meanwhile NPCs follow their own goals and interact with each other, which may change the world graph or only their minds. Then an image model renders the player's situation as a still, with a text description.
- **Images**: fal.ai. Leonidas has a key; it goes in a gitignored `.env`, never in the repo or the chat.

Verified 7 Dec: `relate-db==1.5.0` (pinned in `requirements.txt`, project venv `.venv` on Python 3.12 via `uv`). One Python process opened `world.rl` plus two NPC `.rl` files at once, wrote to each, closed them; a second process reopened all three `read_only=True` and read the data back, including a "who is at or next to the player's place" query. Each store is one file (36 KB when small). The pip package has no `relate` CLI; that is a separate install. fal.ai key is in `.env` since 7 Dec; fal.ai not tested yet (Leonidas asked to hold off).

Before deciding, the field scan (7 Dec, `gh` search, topic `relate`, 394 repos) found nothing on NPCs, gossip or simulation; multi-agent entries all share one graph between coding agents. Closest judge idea: "Living Worlds for NPCs" in jexp/relate-ideas. Dropped: Diavgeia follow-the-money, and the GTA-style witness city (GTA 6 itself has no mod hook and is not ours to use).

## Deadline

Devpost shows GMT+2, which is Athens time. The rules say Pacific time.

- **Submissions close Fri 11 Dec 18:00 PST = Sat 12 Dec 04:00 Athens.** Late entries are not accepted. Treat Friday evening as the real end.
- The submission can be edited until the deadline, so submit a complete draft early and update it.
- Judging 12 to 16 Dec, winners Thu 17 Dec (PT), 18 Dec 04:00 Athens. The repo must stay public with the `relate` topic until then.
- Public voting (Community Choice) runs in the project gallery until 17 Dec; details "to come".

## The challenge

- "Context, connected": build something that shows how connected data helps agents, apps or people find and use the relationships that matter. No categories.
- **Must make meaningful use of Relate**, Neo4j's open-source embedded graph database (Rust, Cypher, Apache-2.0): CLI, Python (`pip install relate-db`), Node (`@relate/relate`), Rust, WASM in the browser, MCP/Bolt/HTTP via `relate serve`, hybrid vector search, or a connection to Neo4j or Aura. Prompts or AI-generated text with no running Relate are not considered.
- **New project, started on or after 11 Nov 2026.** Our own earlier code is allowed only if disclosed, and only contest-period work is judged. Related own work that would need disclosing if reused: the thesis graph-vs-SQL EHR work (`~/Projects/ThesisBrainifai`, Kuzu) and Brainifai (Kuzu personal knowledge graph served over MCP).
- Persistent store required: a directory or single `.rl` file (or markdown folder) committed to the repo or shown in the demo, so judges can inspect the graph.
- If we use an LLM or paid API, judges bring their own key: the README names provider, model and where the key goes. No real keys in the repo. Key-gated features must be shown in the video.
- Team of 1 to 4. One prize per entry, one named recipient. Nobody may be on two teams.
- AI coding tools allowed; significant AI use must be described in the submission.
- Relate is experimental and changes daily (pushed 7 Dec). Pin the version we build against.

## Judging (100 points, Neo4j judges only)

| Criterion | Points |
|---|---|
| Relate and connected context: graph relationships carry the use case, and judges can follow the README, run it and explore it | 30 |
| Functionality and completeness: how much of the core use case works | 25 |
| Usefulness: a real problem for a named user, shown clearly | 20 |
| Documentation and reproducibility: README clarity | 15 |
| Creativity | 10 |

Half the points (30 + 15, plus part of 25) reward "clone, run, see the graph without asking us anything". Michael Hunger, one of the judges, keeps the ideas list at github.com/jexp/relate-ideas.

## Prizes

Hardware, one per winning entry: 1st Mac Studio M5 Max 64 GB / 1 TB (~$3,799), 2nd Mac mini M6 32 GB (~$1,499), 3rd Mac mini M6 16 GB (~$899). Shipped to one address; the recipient pays import duties, customs and taxes (relevant for shipping into Greece) and must reply within 7 days of the winner email.

## Submission checklist

- [ ] Devpost: Leonidas and Christos each registered for the hackathon (they do this themselves; the Chrome session showed "Join hackathon" on 7 Dec)
- [ ] Devpost project created by one of them, the other added as a teammate (they do this themselves)
- [ ] Public GitHub repo with the topic `relate` (required) and `relate-neo4j-hackathon` (recommended); check it shows on github.com/topics/relate (repo and topics done 7 Dec; topic page not checked until content is pushed)
- [ ] Licence in the repo (MIT or Apache-2.0 encouraged) (Apache-2.0 `LICENSE` added 7 Dec, same as Relate; not committed yet)
- [ ] README in the organisers' template: one-line pitch, use case and which relationships matter, how it uses Relate (mode: in memory, directory or single file, why that mode, what the graph models), setup and run to a first result, where the data lives
- [ ] Persistent Relate store committed (directory, `.rl` file or markdown folder)
- [ ] Relate actually running in the code, not just prompts
- [ ] Demo video, 1 to 2 minutes, our own work, viewable without login (screen share is fine); show any key-gated features
- [ ] Devpost text: title, what it does and why it is useful, Relate capabilities used, third-party tools, AI tools used, any reused earlier code disclosed
- [ ] If an LLM is used: provider, model and where the judge puts their key, in the README
- [ ] No keys, tokens or .env files in the repo
- [ ] Relate logo or mascot only unmodified and only to name the product; nothing implying Neo4j endorsement

## Open decisions

1. LLM provider and model for the narrator and NPCs (judges bring their own key). To check first: whether fal.ai's LLM endpoint lets one fal key cover both text and images.
2. Surface. Proposed by Claude, not agreed: Python backend on `relate-db` plus one web page.
3. Storage mode. Proposed by Claude, not agreed: one `.rl` file for the world and one per NPC mind, in a folder per saved game, with one played save committed so judges can explore without keys.
4. Who submits on Devpost, and who would receive a prize.
5. Christos's GitHub username, to add him as a collaborator on `anagnole/relatehack`.
6. The game's name.
