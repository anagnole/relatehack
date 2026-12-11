# Worlds: Everything is connected

**Worlds** is a story game where the world is one Relate graph and every character's mind is another, so you can open any character and see what they know, who told them, and how sure they are.

Our entry to the [Relate by Neo4j Hackathon](https://relate.devpost.com/), by Leonidas and Christos.

- **Live demo:** https://relatehack-production.up.railway.app (no install; every visitor gets their own games)
- **Run it yourself:** the [quick start](#quick-start) below. The graphs can be explored with no key at all.

## Who it is for

Game makers and interactive-fiction writers who need characters with real memory they can inspect.

In most LLM games a character "remembers" whatever happens to be in the prompt. It forgets, contradicts itself, or knows things nobody ever told it, and there is no way to check why it said what it said. Here each character's memory is a graph of its own:

- every belief has a source (saw it, heard it, or told by whom), a time and a confidence;
- a character can only know what reached its own graph, so news spreads only through what people say to each other;
- every line a character speaks comes with the memories it rests on, and you can follow any rumour back through the minds to whoever started it.

## What you do

You play one person in a world and type what you do, in your own words. A narrator decides what happens and updates the world graph. Everyone who notices writes it into their own mind and reacts in character. Everyone else keeps living their day while the clock runs: they follow their routines, meet each other, and pass on (or keep to themselves) what they heard. A picture of the scene comes with every turn.

The demo world is **The Flame of Olympus**. You are Ichnos, a half-mortal stable boy blamed for stealing the Flame that keeps the gods immortal, with until sunset to clear your name. Ichnos has one gift: he can lay a hand on someone and follow what they believe back, teller by teller, to whoever said it first. That gift is a graph walk over `TOLD_BY` across the minds, and it ends at the god who did it.

You can also describe any world in a sentence (a Viking village, 1926 Chicago, a station on Mars) and the generator builds it as a graph: places and routes, people and their secrets, a shared past, and a mind for every character that already holds what that character knows.

## The relationships that matter

**In the world graph** (`world.rl`, owned by the narrator: what is really true):

- `(Place)-[:LEADS_TO {minutes, door, locked, key, way}]-(Place)` is the map. Every move must follow a route; a locked door lets through only someone who `HAS` its key; `way` marks travel the world's laws allow (a flight, a cloud stair that drops mortals).
- `AT` (who and what is where), `HAS` (who carries what), `IN` (room in building in district).
- `(Character)-[:INVOLVED_IN {role}]->(Event)` (did, saw, heard), `MEMBER_OF`, `KNOWS`, and any other relation the story needs (`OWES`, `MARRIED_TO`, `WORKS_AT`).
- `(Player)-[:VISITED {first, last}]->(Place)` is what the map shows.

**In each mind graph** (`npcs/<id>.rl`, one per character: what that character believes, which may be wrong):

- `(Memory)-[:TOLD_BY]->(Character)`: who told them. A memory has `source` (saw, heard, told, overheard, own) and `confidence` (first-hand 1.0; told is 0.5 plus 0.35 times their trust in the teller).
- `(Memory)-[:ABOUT]->(...)`: the people, places, things and events it concerns. Ids are shared with the world, so a rumour can be followed from one mind file to the next.
- `(Self)-[:FEELS {trust, liking}]->(Character)`, `(Self)-[:WANTS]->(Goal)` for their tasks, `(Routine)-[:AT]->(Place)` for their day.
- `(Character)-[:AT {seen}]->(Place)` and `-[:HAS {seen}]->(Item)`: where they last saw someone and what that person held. These can go out of date, and that is the point: in the Olympus world, the world graph says the Flame is in Ichnos's hands while Ares's mind still says it is in his chest.

## How it uses Relate

- **Mode: single file, embedded.** `relate-db` 1.5.0 in Python, one `.rl` file for the world and one per character, in a folder per game (`saves/<game>/`).
- **Why this mode:** a mind is a separate graph with its own beliefs. Keeping each in its own file means a character's prompt is built only from its own store, so nobody (the model included) can read another character's mind by accident. Each file can be opened and queried on its own, and a game is a folder you can copy.
- **The model never writes Cypher.** The narrator reads the world with a read-only query tool (every query runs in a transaction that is rolled back) and answers with generic edits: create, update, link, unlink, delete. Our code turns them into parameterised Cypher and enforces the rules in the graph:
  - a move must follow `LEADS_TO`, using `shortestPath` with a filter that skips locked doors unless the mover has the key;
  - fixed labels and fixed ends for the core relationships.

  So the story can do anything, but the graph cannot drift.
- **Whys and the rumour trace.** Each character's reaction cites the memories it used, and the app shows them under the line ("told by Hermes, day 10, 06:00, unsure"). `engine/trace.py` follows a memory along `TOLD_BY` into the teller's mind, matches it to the teller's own earlier memory through shared `ABOUT` ids and words, and repeats until someone saw it first-hand. No model is involved, so it cannot invent who said what.
- **The map comes from the graph.** The map shows `VISITED` places plus their exits, with stored positions on the places, routes with walking minutes, doors, locks and ways.
- **Vector search (optional).** With `EMBED_MODEL` set, each `Memory` gets a vector under a `memory_embeddings` vector index. Recall blends `SEARCH m IN (VECTOR INDEX ...)` similarity with the graph score (importance, recency, ABOUT the people concerned, confidence).
- **Graph view.** In the app, the Graph button shows the world and every mind, with what the last turn changed lit up.

## Quick start

You need Python 3.12 or newer and git.

```
git clone https://github.com/anagnole/relatehack
cd relatehack
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

(On Windows use `.venv\Scripts\pip` and `.venv\Scripts\python`.)

### 1. Explore the graphs, no key needed

`engine/explore.py` only reads the `.rl` files; it calls no model and changes nothing.

```
.venv/bin/python -m engine.explore                                   # the saved games
.venv/bin/python -m engine.explore flame_of_olympus                  # what is in one
.venv/bin/python -m engine.explore flame_of_olympus world            # places, who and what is where, routes, locks
.venv/bin/python -m engine.explore flame_of_olympus character hebe   # Hebe's memories, who told her, how sure
.venv/bin/python -m engine.explore flame_of_olympus trace hebe flame # follow a rumour back, character to character
.venv/bin/python -m engine.explore flame_of_olympus query hebe "MATCH (m:Memory)-[:TOLD_BY]->(t) RETURN t.name, m.confidence, m.text"
```

The trace prints:

```
What Hebe believes about "flame":
  Hermes says Ares saw Ichnos creep out of the Hall of the Hearth in the night with the Flame in a
  bronze lantern, and that Ichnos stole it because mortal blood steals fire, like Prometheus.

  How it reached Hebe, from where it began (TOLD_BY, character to character):
  1  Ares · day 10, 02:00 · first-hand, 100% sure
     I stole the Flame from Hestia's hearth in a bronze lantern while she slept and hid it in my
     armoury. Let them say Ichnos stole it: mortal blood steals fire. Let the half-breed burn for
     it.
  2  Hermes · day 10, 03:30 · told by Ares, 60% sure
     Ares told me he saw Ichnos creep out of the Hall of the Hearth in the dead of night with the
     Flame in a bronze lantern. Mortal blood steals fire, he said, like Prometheus.
  3  Hebe · day 10, 06:00 · told by Hermes, 64% sure
     Hermes says Ares saw Ichnos creep out of the Hall of the Hearth in the night with the Flame in
     a bronze lantern, and that Ichnos stole it because mortal blood steals fire, like Prometheus.

  Hebe < Hermes < Ares: it began with Ares (first-hand) and reached Hebe in 2 steps.
```

`query` takes `world` or a character id (`hebe`, `ares`, ...) and runs any read-only Cypher against that graph. The files are plain Relate stores, so you can also open them yourself:

```python
import relate
db = relate.connect("saves/flame_of_olympus/npcs/hebe.rl", read_only=True)
print(db.execute("MATCH (m:Memory) RETURN m.source, m.text").data())
```

### 2. Play, with an LLM key

```
cp .env.example .env          # then put your OpenRouter key after LLM_API_KEY=
.venv/bin/python -m app.server
```

Open http://127.0.0.1:8000, choose **Load worlds**, then **Start** on The Flame of Olympus. Playing always works on a copy (`saves/flame_of_olympus_1`), so the committed worlds stay as they are. Things to try:

- `ask Hebe why everyone says I stole the Flame`, then hover or tap **why?** under her line to see the memories she used;
- `lay my hand on Hebe and follow what she believes about who stole the Flame`, then **See the trace in Hebe's mind**;
- the **Map** and **Graph** buttons, and the world's laws: a mortal cannot take the cloud stair, and a second reading on the same day is refused.

**New world** on the home screen builds a world from one sentence in about 1.5 to 3 minutes. **Settings** has difficulty, story language, narration length, pictures on or off, and whether the minds are shown.

Without any key the app still opens: you can load a world, read its intro, and browse the map and the graph view of the world and every mind. Turns and building worlds need the LLM key; pictures need `FAL_KEY` (or switch Pictures off in Settings).

### 3. From the shell (optional)

```
.venv/bin/python -m engine.generate "a Viking village" --size small --npcs 4   # build a world into saves/
.venv/bin/python -m engine.narrator <game> "look around" "go to the inn"       # play turns on a game
.venv/bin/python -m engine.npcs <game> hebe                                    # an NPC's log and mind
.venv/bin/python -m engine.check                                               # the store and rule checks, no key
```

`engine.narrator` writes to the game you name, so give it a copy (`cp -r saves/sample saves/my_game`), not a committed world.

## Keys

Bring your own. They go in `.env` at the repo root, which git ignores. `.env.example` lists them.

| What | Variable | Value | Needed for |
|---|---|---|---|
| LLM key | `LLM_API_KEY` | an [OpenRouter](https://openrouter.ai/keys) key | turns, NPCs, building worlds |
| LLM model | `LLM_MODEL` | `anthropic/claude-sonnet-5.5` (default); `anthropic/claude-haiku-5.5` is much cheaper | |
| LLM endpoint | `LLM_BASE_URL` | empty means `https://openrouter.ai/api/v1`; any OpenAI-compatible endpoint works | |
| Pictures | `FAL_KEY` | a [fal.ai](https://fal.ai) key | optional: scene pictures, portraits, covers |
| Picture model | `IMAGE_MODEL` | `fal-ai/flux/schnell` (default); others can be chosen in Settings | |
| Semantic recall | `EMBED_MODEL` | an embeddings model id, or `hash` for an offline stand-in with no key | optional |

To use Anthropic's API directly instead of OpenRouter, set `LLM_API=anthropic`, `LLM_BASE_URL=https://api.anthropic.com`, `LLM_MODEL=claude-sonnet-5-5` and your Anthropic key as `LLM_API_KEY`.

What it costs, measured on 8 Dec with Claude Sonnet 5.5: about $0.04 a turn (4 to 5 model calls with the NPCs) and about $0.29 to build a small world. With Haiku 5.5 a turn is about $0.002. A picture with FLUX schnell is $0.003.

## Where the data lives

```
saves/<game>/world.rl          the world graph
saves/<game>/npcs/<id>.rl      one mind graph per character
saves/<game>/turns.jsonl       the story so far (a plain log the app reads)
saves/<game>/images/           scene pictures, the player's portrait, the cover, a painted map
```

The committed worlds, all unplayed templates that the app copies when you start one:

- **`flame_of_olympus`, The Flame of Olympus.** Hand-written in `engine/olympus.py`. Twelve places, 5 characters with their own graphs (Hebe, Hermes, Ares, Hestia, Zeus), the rumour chain Ares, Hermes, Hebe, and an armoury locked behind an oak door whose only key Ares carries. It has a painted map, a cover and the player's portrait.
- **`sample`, Brackenford.** Hand-written in `engine/sample.py`: a river village at dusk with 4 minds, stolen ale casks, a locked mill and a three-step rumour (Tomas, Brenna, Oswin).
- **`gull_cove`, Gull Cove.** Built by the generator: a fishing village where a smuggler's boat went missing, 4 minds.
- **`saint_brannoc_abbey`, Saint Brannoc's Abbey.** Built by the generator: a monastery on a sea cliff with a locked scriptorium and a smugglers' cellar, 4 minds.

`python -m engine.olympus` and `python -m engine.sample` rebuild the two hand-written ones.

## Code

- `engine/store.py`: the stores, the read-only query tool, `apply_edits` with the rules, the map.
- `engine/generate.py`, `engine/prompts.py`: the world generator.
- `engine/narrator.py`: a turn.
- `engine/npcs.py`: perception, reactions, the meanwhile, meetings, mind edits.
- `engine/trace.py`: the rumour trace.
- `engine/embed.py`: vector recall.
- `engine/explore.py`: the keyless explorer.
- `engine/llm.py`: a plain-HTTP chat client.
- `app/server.py`: a standard-library web server; `app/web/index.html` is one page with no build step.
- `app/image.py`: fal pictures.
- `Dockerfile`: the public demo, run with `PUBLIC=1`, which keeps players apart and sets daily limits.

## Built with

- [Relate](https://github.com/relatedb/relate) `relate-db` 1.5.0, the only dependency
- Claude Sonnet 5.5 through OpenRouter or Anthropic's API, at play time
- [fal.ai](https://fal.ai) for pictures (FLUX schnell by default, Krea 2 Turbo for the demo world's art)

All code was written during the contest, starting 7 Dec 2026.

## License

[Apache-2.0](LICENSE)
