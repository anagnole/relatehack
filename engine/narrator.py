import json
import re
import sys
import threading
import time
from string import Template

from engine import llm, store
from engine.generate import clock

HISTORY_TURNS = 5
MAX_STEPS = 8
MAX_MINUTES = 1440
FIX_STEPS = 3

SURROUNDINGS = """
MATCH (w:World), (me:Player)-[:AT]->(here:Place)
RETURN w.minute AS minute, w.setting AS setting, w.art_style AS art_style,
  me {.*, carries: [(me)-[:HAS]->(i:Item) | i {.*}]} AS player,
  here {.*} AS place,
  [p = (here)-[:IN*]->(up:Place) | up {.*, depth: length(p)}] AS within,
  [(c:Character)-[:AT]->(here) WHERE c <> me | c {.*, known: exists((me)-[:KNOWS]->(c)), carries: [(c)-[:HAS]->(i:Item) | i {.*}]}] AS people,
  [(i:Item)-[:AT]->(here) | i {.*}] AS items,
  [(here)-[r:LEADS_TO]-(x:Place) | {id: x.id, name: x.name, minutes: r.minutes, door: r.door, locked: r.locked, key: r.key}] AS exits
"""
MAP = """
MATCH (me:Player)-[:AT]->(here:Place)
WITH here, [(me)-[:HAS]->(k:Item) | k.id] AS keys
MATCH (p:Place) WHERE p <> here AND NOT (p)<-[:IN]-(:Place)
OPTIONAL MATCH path = shortestPath((here)-[:LEADS_TO*]-(p)) WHERE all(r IN relationships(path) WHERE NOT coalesce(r.locked, false) OR r.key IN keys)
WITH here, keys, p, path
OPTIONAL MATCH shut = shortestPath((here)-[:LEADS_TO*]-(p))
RETURN p.id AS id, p.name AS name,
  CASE WHEN path IS NULL THEN null ELSE reduce(m = 0, r IN relationships(path) | m + coalesce(r.minutes, 1)) END AS minutes,
  CASE WHEN path IS NULL AND shut IS NOT NULL THEN
    [r IN relationships(shut) WHERE coalesce(r.locked, false) AND NOT r.key IN keys | coalesce(r.door, 'door') + ' between ' + startNode(r).id + ' and ' + endNode(r).id][0]
  END AS locked_door
ORDER BY minutes
"""
KNOWN = "MATCH (:Player)-[:KNOWS]->(c:Character) RETURN c.id AS id"
ADVANCE_CLOCK = "MATCH (w:World) SET w.minute = w.minute + $minutes RETURN w.minute AS minute"

RESOLVE_SYSTEM = """You are the narrator of a narrative game. The player types anything they want to do; you decide what really happens and give the edits that make the world graph match it. You do not write the story text in this step.

Setting: $setting

$schema

How to resolve the action:
- Everything about the player's surroundings is given below, with every other place people can stand in and its walking minutes from here by the shortest route (null: the player cannot get there; locked_door, when given, is the locked door in the way, which the player can walk up to but not through without its key; no locked_door means there is no route at all). If you need more (someone elsewhere, a route, who owns what), look it up: reply with only {"query": "one read-only Cypher statement"} and the next message gives you the rows. Ask one query per reply, only when you need it. Never guess an id.
- Decide what is possible in this setting, for this character, here and now. Nobody flies, opens a locked box or a locked door without a key or a tool, or reaches a place with no route. If the action is impossible or makes no sense, set possible to false, give no edits, and say why in outcome.
- Do what the player typed and no more. Move the player only where their words take them. The player does not know where anyone is: if someone they speak to or act on is not here, set possible to false and say they are not here; never walk the player to them.
- Ordinary trade at the usual price with someone whose trade it is (ale or a bed from the innkeeper, a loaf from the baker) simply happens: resolve all of it, goods and coins. What needs someone's goodwill (a favour, a loan, credit, an odd deal, a secret) waits for their answer: resolve only the asking, and they answer after you.
- Otherwise give edits that make the graph match what happened, applied in order. Each edit is one object:
  {"create": {"label": "Item", "id": "torch", "name": "Torch", "description": "...", "looks": "...", "kind": "light"}}: a new Place, Character, Item or Group; any other flat properties; looks is needed on a Place, Character or Item. Give it a place with a link right after.
  {"update": {"id": "olaf", "set": {"wounded": true, "looks": "..."}, "remove": ["hiding"]}}: change properties.
  {"link": {"from": "olaf", "type": "OWES", "to": "player", "set": {"amount": 30}}}: add a relationship, or change its properties if it exists.
  {"unlink": {"from": "olaf", "type": "OWES", "to": "player"}}: remove a relationship.
  {"delete": "bread"}: remove an Item or Group (eaten, burned). Anything else stays and gets updated instead.
- AT and HAS hold one place each: link AT to move a character or put an item somewhere (it replaces the old AT, and the HAS of a carried item); link HAS from a character to pick an item up or hand it over (it replaces the old holder or place). A character moves only along LEADS_TO routes, several hops are fine; the engine refuses a move with no route.
- A route with locked: true is a locked door (exits show it). Whoever holds its key walks through and it stays locked. Anyone else gets through only when it is opened first: when the player unlocks, picks or breaks it, or someone opens it from the other side, link the route again with set {"locked": false} before the move (and update its door if it is smashed); locking it is set {"locked": true}. Knocking is not opening: whoever is inside answers after you. When the player heads somewhere past a locked door they cannot open, the walk is possible up to the door: possible is true, move them to the place on their side of it (locked_door names both ends), give the minutes, and say in outcome that the door is locked.
- When something changes hands, change both sides: coins leave one character and reach the other (add the property if it is missing); a thing given is linked HAS to whoever gets it.
- A thing nobody can see (buried, under a board, in a locked chest) has hidden: true; when someone finds it, remove hidden.
- People with known: false are strangers: the player does not know their names and may call them by how they look. When the player learns who someone is through their own action (reads it, is shown it), link {"from": "player", "type": "KNOWS", "to": "their id"}; names that others say are recorded after you.
- Use only ids you were given or found. Keep looks current when something visible changes (someone is wounded, a door is smashed, the player puts on a cloak).
- Other characters decide for themselves and react after you. Do not decide what they say, think or feel. Change them only when the player's action forces it on them physically (pushed, robbed, handed something).
- minutes: how long the action takes, your estimate, travel included; a route's minutes are walking time, and the engine never counts less than the walk. At most 1440 (one day): a longer wait or journey stops after a day, and the player decides again.
- event: when the action is notable, people would remember it or talk about it (talking to someone, a theft, a fight, a gift, a deal, a threat, a loud noise). Looking around, walking, waiting and thinking are not: then event is null. Never create Event nodes yourself; the engine records the event with who saw and heard it.

When you know enough, reply with the answer, one JSON object only, no prose:
{"possible": true, "outcome": "what really happened, plain facts, one to three sentences", "edits": [], "minutes": 5,
 "event": {"name": "short title", "description": "what happened, as a witness would tell it", "loud": false, "others_did": ["ids of other characters who took part"], "about": ["ids of items, places or groups it concerned"]}}"""

RESOLVE_USER = """Now: $time.

The last turns:
$history

The player and their surroundings:
$surroundings

Other places, walking minutes from here:
$places

The player types: "$prompt\""""

FIX = """The engine refused these edits, which changed nothing; the others were applied:
$refused

Reply with one JSON object holding corrected edits for the refused ones only, or an empty list to drop them:
{"edits": []}"""

NARRATE_SYSTEM = "You write the narration of a narrative game. Reply with one JSON object only."

NARRATE_USER = """Setting: $setting
Now: $time.
The player typed: "$prompt"
What really happened: $outcome$refused
Reactions of the people who noticed: $reactions
Where the player is now:
$surroundings

Write:
- narration: 2 to 5 sentences, second person, present tense: what the player does and what they now see. Each reaction is its own line of dialogue, Name: "words", with what they do. Nobody else speaks; others may only glance or gesture. Add nothing beyond what really happened. If the action failed, say so plainly. Tell only what happens and what the player sees and hears: no bookkeeping (coins left, what is still in whose keeping), nothing that did not happen, no rules or engine. Never reveal a hidden thing the player has not found.
  People with known: false are strangers to the player: never name them. Describe them by their looks ("a lanky boy in a leather apron") and label their lines the same way (The lanky boy: "words"). Once someone in this turn tells the player who a person is (they introduce themselves, or someone names them in front of the player), use the name from then on.
- learned: ids of the strangers whose name the player learned in this turn; empty if none.
- frame: one line for an illustrator, what is happening in the picture right now, seen from outside: who is doing what. Call the player $player. Only visible things; no time of day, no style.

{"narration": "...", "frame": "...", "learned": []}"""

_meanwhile = {}


def fill(template, **values):
    return Template(template).substitute(values)


def daypart(minute):
    hour = minute % 1440 // 60
    return next(name for end, name in ((5, "night"), (7, "dawn"), (12, "morning"), (14, "midday"), (17, "afternoon"), (19, "dusk"), (22, "evening"), (24, "night")) if hour < end)


def now(minute):
    return f"{clock(minute)}, {daypart(minute)}"


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "event"


def surroundings(game_id):
    return store.plain(store.store(game_id).execute(SURROUNDINGS).data()[0])


def turns_file(game_id):
    return store.SAVES / game_id / "turns.jsonl"


def history(game_id):
    path = turns_file(game_id)
    lines = path.read_text().splitlines()[-HISTORY_TURNS:] if path.exists() else []
    turns = [json.loads(line) for line in lines]
    return "\n".join(f"> {t['prompt']}\n{t['narration']}" for t in turns) or "none, this is the first turn"


def ask_json(system, user, trace, label):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for attempt in (1, 2):
        start = time.time()
        message, usage = llm.chat(messages, json_mode=True)
        trace.append({"step": label, "seconds": round(time.time() - start, 1), "tokens": usage.get("completion_tokens")})
        try:
            return llm.parse_json(message.get("content"))
        except ValueError as e:
            if attempt == 2:
                raise llm.LLMError(f"{label}: {e}") from None
            messages += [
                {"role": "assistant", "content": message.get("content") or ""},
                {"role": "user", "content": f"That reply failed: {e}. Send the whole JSON object again."},
            ]


def answer(game_id, messages, trace, label, steps):
    for step in range(1, steps + 1):
        if step == steps:
            messages.append({"role": "user", "content": "No more queries: reply now with the answer JSON object."})
        start = time.time()
        message, usage = llm.chat(messages, json_mode=True)
        trace.append({"step": f"{label} {step}", "seconds": round(time.time() - start, 1), "tokens": usage.get("completion_tokens")})
        text = message.get("content") or ""
        messages.append({"role": "assistant", "content": text})
        try:
            reply = llm.parse_json(text)
        except ValueError as e:
            messages.append({"role": "user", "content": f"That reply failed: {e}. Reply with one JSON object only."})
            continue
        cypher = reply.get("query")
        if cypher is None:
            return reply
        result = store.query(game_id, "world", cypher) if isinstance(cypher, str) else {"error": "query must be one Cypher string"}
        trace.append({"step": "query", "cypher": cypher, "result": result})
        messages.append({"role": "user", "content": f"Result: {json.dumps(result)}"})
    raise llm.LLMError(f"{label}: no answer after {steps} steps")


def apply(game_id, edits, changed, trace, label):
    result = store.apply_edits(game_id, edits or [], changed)
    trace.append({"step": label, "applied": result["applied"], "refused": result["refused"], "moves": result["moves"]})
    return result


def resolve(game_id, prompt, before, changed, trace):
    system = fill(RESOLVE_SYSTEM, setting=before["setting"], schema=store.schema_text(game_id))
    user = fill(
        RESOLVE_USER, time=now(before["minute"]), history=history(game_id),
        surroundings=json.dumps(before, indent=1), prompt=prompt,
        places=json.dumps(store.plain(store.store(game_id).execute(MAP).data())),
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    plan = answer(game_id, messages, trace, "resolve", MAX_STEPS)
    if not plan.get("possible", True):
        return plan, [], []
    done = apply(game_id, plan.get("edits"), changed, trace, "edits")
    moves, refused = done["moves"], done["refused"]
    if refused:
        lines = "\n".join(f"{json.dumps(r['edit'])}\n  refused: {r['reason']}" for r in refused)
        messages.append({"role": "user", "content": fill(FIX, refused=lines)})
        fix = answer(game_id, messages, trace, "fix", FIX_STEPS)
        done = apply(game_id, fix.get("edits"), changed, trace, "fixed edits")
        moves, refused = moves + done["moves"], done["refused"]
    return plan, [r["reason"] for r in refused], moves


def record_event(game_id, plan, place, minute, changed, trace):
    event = plan.get("event")
    if not plan.get("possible", True) or not isinstance(event, dict) or not event.get("name"):
        return None, {}
    loud = bool(event.get("loud"))
    seen = store.notices(game_id, place, loud)
    did = [c for c in event.get("others_did") or [] if isinstance(c, str) and c != "player"]
    noticed = {c: "did" for c in did}
    noticed.update({c: "saw" for c in seen["saw"] if c not in noticed})
    noticed.update({c: "heard" for c in seen["heard"] if c not in noticed})
    event_id = f"{slug(str(event['name']))}_{minute}"
    record = {"label": "Event", "id": event_id, "name": str(event["name"]), "description": str(event.get("description") or event["name"]), "at": minute}
    edits = [
        {"create": record},
        {"link": {"from": event_id, "type": "AT", "to": place}},
        {"link": {"from": "player", "type": "INVOLVED_IN", "to": event_id, "set": {"role": "did"}}},
        *({"link": {"from": c, "type": "INVOLVED_IN", "to": event_id, "set": {"role": role}}} for c, role in noticed.items()),
        *({"link": {"from": event_id, "type": "ABOUT", "to": x}} for x in event.get("about") or [] if isinstance(x, str)),
    ]
    apply(game_id, edits, changed, trace, "event")
    if event_id not in changed["nodes"]:
        return None, {}
    linked = {e["source"] for e in changed["edges"] if e["type"] == "INVOLVED_IN" and e["target"] == event_id}
    noticed = {c: role for c, role in noticed.items() if c in linked}
    return {k: v for k, v in record.items() if k != "label"} | {"place": place, "loud": loud}, noticed


def npc_reactions(game_id, noticed, event, changed=None, trace=None):
    from engine import npcs

    return npcs.react(game_id, noticed, event, changed, trace)


def passers_by(game_id, moves, start):
    from engine import npcs

    return npcs.passers_by(game_id, moves, start)


def meanwhile(game_id, minutes, reacted):
    from engine import npcs

    return npcs.meanwhile(game_id, minutes, reacted)


def image_prompt(scene, frame):
    def looks(x):
        return (x.get("looks") or x.get("description") or x["name"]).strip().rstrip(".")

    def gist(x):
        return looks(x).split(",")[0].strip()

    def person(c):
        held = "; ".join(gist(i) for i in c["carries"] if not i.get("hidden"))
        return f"{c['name']}: {looks(c)}" + (f", carrying {held}" if held else "")

    outside = sorted(scene["within"], key=lambda p: p["depth"])
    outside = outside[:1] + outside[-1:] if len(outside) > 1 else outside
    items = [i for i in scene["items"] if not i.get("hidden")]
    parts = [
        scene.get("art_style"),
        f"Time of day: {daypart(scene['minute'])}",
        f"Happening: {frame}",
        f"Place: {scene['place']['name']}: {looks(scene['place'])}" + "".join(f"; inside {p['name']}, {gist(p)}" for p in outside),
        "People: " + " | ".join(person(c) for c in [scene["player"], *scene["people"]]),
        "Items: " + "; ".join(f"{i['name']}: {looks(i)}" for i in items) if items else None,
    ]
    return ". ".join(p.rstrip(".") for p in parts if p) + "."


def wait(game_id):
    pending = _meanwhile.pop(game_id, None)
    if pending:
        pending.join()


def play_turn(game_id, prompt, trace=None):
    trace = [] if trace is None else trace
    wait(game_id)
    store.open_game(game_id)
    changed = {"nodes": [], "edges": [], "removed": {"nodes": [], "edges": []}}
    before = surroundings(game_id)

    plan, refused, moves = resolve(game_id, prompt, before, changed, trace)
    walked = sum(m["minutes"] or 0 for m in moves if m["who"] == "player")
    minutes = max(walked, min(MAX_MINUTES, max(0, int(plan.get("minutes") or 0))))
    trace.append({"step": "passed", "seen": passers_by(game_id, moves, before["minute"])})
    minute = store.store(game_id).execute(ADVANCE_CLOCK, {"minutes": minutes}).data()[0]["minute"]
    place = surroundings(game_id)["place"]["id"]
    event, noticed = record_event(game_id, plan, place, minute, changed, trace)
    trace.append({"step": "noticed", "event": event, "noticed": noticed})

    reactions = npc_reactions(game_id, noticed, event, changed, trace) or []
    after = surroundings(game_id)
    known = {row["id"] for row in store.store(game_id).execute(KNOWN).data()}
    told = ask_json(
        NARRATE_SYSTEM,
        fill(
            NARRATE_USER, setting=after["setting"], time=now(minute), prompt=prompt,
            outcome=plan.get("outcome") or "nothing happened",
            refused="".join(f"\nThe engine refused: {r}." for r in refused),
            reactions=json.dumps([r | {"known": r.get("id") in known} for r in reactions]) if reactions else "none",
            surroundings=json.dumps(after, indent=1), player=after["player"]["name"],
        ),
        trace, "narrate",
    )
    narration = str(told.get("narration") or "").strip()
    met = {c["id"] for c in after["people"]} | {r.get("id") for r in reactions}
    learned = [x for x in told.get("learned") or [] if isinstance(x, str) and x in met and x not in known]
    apply(game_id, [{"link": {"from": "player", "type": "KNOWS", "to": x}} for x in learned], changed, trace, "learned")
    picture = image_prompt(after, str(told.get("frame") or prompt).strip())
    with turns_file(game_id).open("a") as f:
        line = {"prompt": prompt, "narration": narration, "image_prompt": picture, "minutes": minutes, "minute": minute, "time": now(minute)}
        f.write(json.dumps(line) + "\n")

    store.close_game(game_id)
    worker = threading.Thread(target=meanwhile, args=(game_id, minutes, list(noticed)))
    worker.start()
    _meanwhile[game_id] = worker
    return {"narration": narration, "image_prompt": picture, "minutes_passed": minutes, "changed": unique(changed)}


def unique(changed):
    def dedupe(items):
        return [x for i, x in enumerate(items) if x not in items[:i]]

    return {
        "nodes": dedupe(changed["nodes"]),
        "edges": dedupe(changed["edges"]),
        "removed": {"nodes": dedupe(changed["removed"]["nodes"]), "edges": dedupe(changed["removed"]["edges"])},
    }


def show_trace(trace):
    for t in trace:
        if "applied" in t:
            for edit in t["applied"]:
                print(f"  {t['step']}: {json.dumps(edit)}")
            for r in t["refused"]:
                print(f"  {t['step']} REFUSED: {json.dumps(r['edit'])}\n    because {r['reason']}")
            for m in t["moves"]:
                print(f"  move: {json.dumps(m)}")
        elif t["step"] == "query":
            print(f"  query: {t['cypher']}")
            print(f"    -> {json.dumps(t['result'])[:300]}")
        elif t["step"] == "noticed":
            print(f"  noticed: {json.dumps(t['noticed'])}")
        elif t["step"] == "passed":
            for s in t["seen"]:
                print(f"  {s['npc']} saw {s['saw']} pass through {s['at']} at {clock(s['minute'])}")
        elif "seconds" in t:
            print(f"  {t['step']}: {t['seconds']} s, {t['tokens']} tokens")
        else:
            print(f"  {t['step']}: {json.dumps({k: v for k, v in t.items() if k != 'step'})[:300]}")


def main():
    if len(sys.argv) < 2:
        sys.exit('usage: python -m engine.narrator <game_id> ["prompt" ...]   (no prompts: type them, empty line ends)')
    game_id, prompts = sys.argv[1], sys.argv[2:]
    try:
        for prompt in prompts or iter(lambda: input("\n> "), ""):
            if prompts:
                print(f"\n> {prompt}")
            trace = []
            result = play_turn(game_id, prompt, trace)
            show_trace(trace)
            print(f"\n{result['narration']}\n")
            print(f"  minutes_passed: {result['minutes_passed']}")
            print(f"  image_prompt: {result['image_prompt']}")
            print(f"  changed: {json.dumps(result['changed'])}")
    finally:
        wait(game_id)
        store.close_game(game_id)


if __name__ == "__main__":
    main()
