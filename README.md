# relatehack

A narrative game where a narrator runs the world graph and every NPC has its own Relate graph as its mind.

Our entry to the [Relate by Neo4j Hackathon](https://relate.devpost.com/), by Leonidas and Christos. Work in progress.

## Use case

You spawn in an AI-generated world (a Viking village, a modern city, any setting) and type what you want to do. A narrator decides what happens and updates the world. NPCs nearby notice, remember and react, and the rest of the town keeps living its day while time passes. After every turn you see a picture of where you are and a short description.

Who it is for: TBD.

The relationships that matter:

- World: which places connect, who and what is where, who holds what.
- Minds: what each NPC saw, did and was told, by whom and when, and how it feels about the people it knows.

## How it uses Relate

- Mode: single file. One `.rl` file for the world and one per NPC.
- Why this mode: Relate keeps one graph per store. Each NPC's mind is its own graph, so it is its own file you can open and query on its own.
- What the graph models: the world graph holds places, NPCs, the player, items, vehicles and the game clock. Each mind graph holds that NPC's memories, linked to the people, places and items they are about, plus who told it what and its goals for the day.

- Vector search: with `EMBED_MODEL` set, each Memory in a mind also carries a Relate vector (`emb`) under a `memory_embeddings` vector index, and recall combines `SEARCH ... IN (VECTOR INDEX ...)` similarity with the graph (importance, recency, ABOUT the people concerned, confidence, TOLD_BY). `python -m engine.embed <game> <npc> "what is on its mind"` prints the ranking with each part.

## Setup and run

Prerequisites: Python 3.12 and [uv](https://docs.astral.sh/uv/).

```
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env
```

Commands to reach a first result: TBD.

## Keys

Bring your own. They go in `.env`, which git ignores.

- Images: [fal.ai](https://fal.ai), as `FAL_KEY`.
- LLM: provider and model TBD.
- Embeddings (optional): `EMBED_MODEL` (and `EMBED_API_KEY` if it is not your LLM key) turns on semantic recall in the NPC minds, see below. `EMBED_MODEL=hash` runs it offline with no key, matching shared words only.

## Where the data lives

`saves/<game>/world.rl` for the world and `saves/<game>/npcs/<npc>.rl` for each mind. A played game will be committed under `saves/` so you can explore it without any keys.

## Built with

- [Relate](https://github.com/relatedb/relate) `relate-db` 1.5.0 (Python, single-file stores)
- [fal.ai](https://fal.ai) for images
- AI coding tools: Claude Code

## License

[Apache-2.0](LICENSE)
