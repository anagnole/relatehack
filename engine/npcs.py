import json
import queue
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

import relate

from engine import llm, store
from engine.generate import clock
from engine.narrator import ask_json, fill, now, slug

MEANWHILE_EVERY = 15
MEANWHILE_STEP = 180
MEANWHILE_STEPS = 4
MAX_MEETINGS = 3
RECALL_STEPS = 4
MEMORIES = 6
MIND_LABELS = {"Memory", "Goal", "Routine", "Character", "Place", "Item", "Group", "Event"}
BELIEFS = ("Character", "Place", "Item", "Group", "Event")
SELF_IDS = {"self", "me"}
_pending = {}

SENSES = """
MATCH (me:Character {id: $id})-[:AT]->(here:Place)
RETURN here {.id, .name, .looks} AS place,
  [p = (here)-[:IN*]->(up:Place) | up {.id, .name, .looks, depth: length(p)}] AS within,
  [(c:Character)-[:AT]->(here) WHERE c <> me | c {.id, .name, .looks, .coins, holds: [(c)-[:HAS]->(i:Item) | i {.id, .name, .looks}]}] AS people,
  [(i:Item)-[:AT]->(here) | i {.id, .name, .looks, .coins}] AS items,
  [(here)-[r:LEADS_TO]-(x:Place) | {id: x.id, name: x.name, minutes: r.minutes, door: r.door, locked: r.locked, key: r.key}] AS exits,
  me {.*, holds: [(me)-[:HAS]->(i:Item) | i {.id, .name}]} AS you
"""
EVENT_TIES = """
MATCH (e:Event {id: $id})-[:AT]->(p:Place)
RETURN p.name AS place, [(c:Character)-[r:INVOLVED_IN]->(e) WHERE r.role = 'did' | c.id] AS did, [(e)-[:ABOUT]->(x) | x.id] AS about
"""
POSITIONS = "MATCH (c:Character)-[:AT]->(p:Place) RETURN c.id AS id, c.name AS name, p.id AS place, p.name AS place_name"
STATUS = "MATCH (c:Character {id: $id})-[:AT]->(p:Place) RETURN p.id AS at, p.name AS place, c {.*} AS props, [(c)-[:HAS]->(i:Item) | i.id] AS holds"
PLACES = "MATCH (p:Place) RETURN p.id AS id, p.name AS name, p.kind AS kind ORDER BY id"
ROUTES = "MATCH (a:Place)-[r:LEADS_TO]->(b:Place) RETURN a.id AS a, b.id AS b, r.minutes AS minutes, r.locked AS locked, r.key AS key ORDER BY a, b"
WORLD = "MATCH (w:World) RETURN w.minute AS minute, w.meanwhile_at AS last, w.setting AS setting"
PLAYER_AT = "MATCH (:Player)-[:AT]->(p:Place) RETURN p.id AS id"
ITEMS = (
    "MATCH (i:Item) OPTIONAL MATCH (i)-[:AT]->(p:Place) OPTIONAL MATCH (c:Character)-[:HAS]->(i) "
    "RETURN i.id AS id, i.name AS name, p.id AS at, c.id AS held_by ORDER BY id"
)
MEANWHILE_AT = "MATCH (w:World) SET w.meanwhile_at = $minute"

SELF = "MATCH (s:Self) RETURN s {.*} AS me"
TASKS = "MATCH (:Self)-[:WANTS]->(g:Goal) WHERE NOT coalesce(g.done, false) RETURN g {.id, .text, .when, .at} AS task ORDER BY g.id"
ROUTINE = "MATCH (r:Routine) OPTIONAL MATCH (r)-[:AT]->(p) RETURN r {.what, .days, .from, .to, place: p.id} AS routine"
PEOPLE = "MATCH (c:Character) WHERE c.id IN $ids OPTIONAL MATCH (:Self)-[f:FEELS]->(c) RETURN c {.*, trust: f.trust, liking: f.liking} AS person"
STRONGEST = (
    "MATCH (:Self)-[f:FEELS]->(c:Character) RETURN c.id AS id, f.trust AS trust, f.liking AS liking "
    "ORDER BY abs(coalesce(f.trust, 0)) + abs(coalesce(f.liking, 0)) DESC LIMIT 3"
)
ABOUT = """
MATCH (m:Memory)-[:ABOUT]->(x) WHERE x.id IN $ids
WITH DISTINCT m OPTIONAL MATCH (m)-[:TOLD_BY]->(t)
RETURN m.text AS text, m.at AS at, t.id AS told_by
ORDER BY coalesce(m.importance, 5) + m.at / 1440.0 DESC LIMIT $n
"""
RECENT = """
MATCH (m:Memory) OPTIONAL MATCH (m)-[:TOLD_BY]->(t)
RETURN m.text AS text, m.at AS at, t.id AS told_by
ORDER BY coalesce(m.importance, 5) + m.at / 1440.0 DESC LIMIT $n
"""
KNOWN = "MATCH (n) WHERE n:Character OR n:Place OR n:Item OR n:Group RETURN n.id AS id, n.name AS name ORDER BY id"
UNNAMED_TASKS = "MATCH (g:Goal) WHERE g.id IS NULL RETURN elementId(g) AS e"
NAME_TASK = "MATCH (g:Goal) WHERE elementId(g) = $e SET g.id = $id"

MIND_EDITS_HELP = """  {"create": {"label": "Memory", "text": "your own read of it, first person", "importance": 6, "about": ["ids"]}}
  {"link": {"from": "$id", "type": "FEELS", "to": "character id", "set": {"trust": 0.2, "liking": -0.4}}}: how you feel about them now, each -1 to 1
  {"create": {"label": "Goal", "text": "a new task", "when": "tonight"}} (when is plain words as of now; each task shows when it was set, so a task set yesterday "for tomorrow" is due today); {"update": {"id": "task id", "set": {"done": true}}} once a task is done; {"update": {"id": "task id", "set": {"text": "...", "when": "..."}}}; {"delete": "task id"} to drop it
  {"update": {"id": "any id", "set": {"description": "what you now believe about it"}}}"""

REACT_SYSTEM = """You are $name, a person in a narrative game world, never a narrator or an assistant. Setting: $setting

Who you are: $personality
How you talk: $voice

You know only what you see now, what you remember and what you were told. Whether you speak up, gossip, lie, threaten, help, leave or keep quiet comes only from who you are. Saying and doing nothing is fine.

Your memory is a graph. To search it, reply with only {"recall": "one read-only Cypher statement"} and the next message gives you the rows. It reaches your own mind and nothing else. Recall only when you need to, one query per reply:
$schema

When you have decided, reply with one JSON object only:
{"says": "your words aloud, or empty", "to": "id of who you speak to, or null", "does": "what you visibly do, short, or empty", "about": ["ids of the people, places, items or events you speak of"],
 "world": [], "mind": []}

world: edits for what your own body does right now, applied in order; the engine refuses what breaks its rules:
  {"link": {"from": "$id", "type": "AT", "to": "place id"}}: walk away, only along the exits; a locked exit only if you hold its key, or open it first: {"link": {"from": "place id", "type": "LEADS_TO", "to": "place id", "set": {"locked": false}}} (you unlock it or break it), and set locked true to lock it behind you
  {"link": {"from": "$id", "type": "HAS", "to": "item id"}}: pick up or take an item; {"link": {"from": "other id", "type": "HAS", "to": "item id"}} hands it over; {"link": {"from": "item id", "type": "AT", "to": "place id"}} puts it down
  {"create": {"label": "Item", "id": "new_slug", "name": "...", "description": "...", "looks": "material, colour, size, condition"}} and then a HAS or AT link for it: something new comes into being (a mug of ale poured, a note written)
  {"update": {"id": "item id or $id", "set": {"looks": "...", "burning": false}}}: a visible change; keep looks and properties true to what happened
  When coins go from one purse to another, change both sides: {"update": {"id": "$id", "set": {"coins": new total}}} and the same for the other person (people's coins are listed for this bookkeeping only; you cannot see into their purse, so never mention the amount).
  Coins lying out as an Item (put on a table, offered) have already left the giver's purse: to take them, {"delete": "item id"} and add its coins to yours, and leave the giver's coins alone.
  Food or drink you serve goes on the table or counter ({"link": {"from": "item id", "type": "AT", "to": "place id"}}), never into someone's hands as HAS unless they will carry it away; serve a portion as a new small Item rather than the whole dish. {"delete": "item id"} when something is eaten, drunk up or used up.
  Whatever your "does" says you pick up, put down, hand over, pour, break or move must be in these edits, or it did not happen. Gestures, faces and words need no edit.
Bodies, clothes and things look exactly as their looks say: never invent a scar, a missing finger or an object that is not there.
mind: edits on your own mind, applied in order; your own id there is $id:
""" + MIND_EDITS_HELP

REACT_USER = """Now: $time.
$event

Where you are and what you see:
$senses

Your routine: $routine
Your tasks: $tasks
The people concerned, as you know them (trust and liking from -1 to 1): $people
What you remember about them:
$memories
Also on your mind:
$recent
Ids you know: $known

What do you do?"""

MEANWHILE_SYSTEM = """You move the people of a narrative game world through time while the player is busy elsewhere. Setting: $setting

Each person acts only from their own routine, tasks, feelings and memories: they go to work or home, get on with their tasks, look for someone they need, avoid someone they fear. Nothing happens to them by chance.

The time is split into steps, each ending at a checkpoint given below. Give one step per checkpoint, in order: what changed by that time. Someone who goes out and comes back within one step needs no edit for it.

Reply with one JSON object only:
{"steps": [{"until": "the checkpoint", "edits": [], "minds": {}, "meetings": []}], "summary": "one or two sentences: what everyone did"}

Each step has:
edits: world edits by that checkpoint, applied in order; the engine refuses what breaks its rules:
  {"link": {"from": "person id", "type": "AT", "to": "place id"}}: walk somewhere, only along routes; several hops are fine if there is time. A locked route lets through only someone who holds its key; anyone else stays out unless someone opens it
  {"link": {"from": "person id", "type": "HAS", "to": "item id"}}: pick up or take an item
  {"update": {"id": "item or person id", "set": {...}}}: work done or a visible change (a gear finished, a door mended)
  When coins or goods change hands, change both sides: the payer's coins go down and the receiver's go up by the same amount (coins lying out as an Item already left the giver: delete the item and add to the taker only).
  Only the people listed; leave everyone else alone. Someone whose routine keeps them where they are needs no edit.
minds: for a person whose tasks changed, their id to a list of edits on their own mind:
  {"update": {"id": "task id", "set": {"done": true}}}, {"create": {"label": "Goal", "text": "...", "when": "..."}}, {"delete": "task id"}
meetings: in the step when it happens, when a task or a feeling makes one person on the list seek out another, or two of them end up in the same place with something to say:
  {"from": "who starts it", "with": "the other", "purpose": "Olaf looks for Brenna: he wants to know who took his axe"}
  Put both in the same place with that step's edits (move the one who seeks the other). At most $max over all steps, the most important first, and each person in one at most. Each meeting is played as its own scene later; do not write what they say.
  "with" can be "player" when someone has open business with the player (an offer they made, a debt, a question, a grudge, a task that needs the player): move them to where the player is, and they speak to the player on the player's next turn. A meeting where the player is also plays in front of the player on their next turn."""

MEANWHILE_USER = """Time passes from $start to $end: $minutes minutes.
Steps end at: $marks.

Places: $places
Routes, walking minutes: $routes
Items: $items
The player (id player, known to people here as $player_name) is at $player.

The people:
$people"""

MEETING_SYSTEM = """You write one short scene between two people of a narrative game, as a neutral third party. Setting: $setting

Rules:
- Each speaks and acts only from their own mind, given below. Neither knows what the other knows unless it is said aloud in this scene.
- Whether they share, lie, hint or hold back follows their personality; they talk in their own voice.
- The one who started it opens with their purpose. 2 to 8 lines in all. They may part on bad terms, strike a deal or hand something over.

Reply with one JSON object only:
{"exchange": [{"who": "id", "says": "words aloud, or empty", "does": "a short visible action, or empty", "about": ["ids of the people, places, items or events this line speaks of"]}],
 "world": [], "minds": {"id": []}, "summary": "one sentence: what happened, as a witness would tell it"}

world: edits for what they physically do, applied in order: {"link": {"from": "id", "type": "HAS", "to": "item id"}} hands an item over or picks it up, {"link": {"from": "item id", "type": "AT", "to": "place id"}} puts it down, {"link": {"from": "id", "type": "AT", "to": "place id"}} walks off, {"create": {"label": "Item", "id": "new_slug", "name": "...", "description": "...", "looks": "..."}} plus a HAS or AT link makes something new, {"update": {"id": "id", "set": {"looks": "...", ...}}} is a visible change. Any object a "does" picks up, puts down, hands over, pours or breaks must be in these edits, or it did not happen. When coins change hands, update both people's coins by the same amount; coins already lying out as an Item left the giver's purse, so taking them is deleting the item and adding to the taker only. Served food or drink goes AT the place (a portion as a new small Item), not HAS; {"delete": "item id"} when it is eaten or drunk up. Bodies, clothes and things look exactly as their looks say.
minds: for each of the two, their id to edits on their own mind:
""" + MIND_EDITS_HELP.replace("$id", "their id") + """
The engine itself records what each one heard the other say."""

MEETING_USER = """Now: $time, at $place.
$opener
Ids they know: $known

$first

$second"""


class Owner:
    def __init__(self):
        self.thread, self.jobs = threading.current_thread(), queue.Queue()

    def call(self, fn, *args):
        if threading.current_thread() is self.thread:
            return fn(*args)
        done = Future()
        self.jobs.put((fn, args, done))
        return done.result()

    def run(self, tasks):
        with ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
            futures = [pool.submit(task) for task in tasks]
            while not all(f.done() for f in futures):
                try:
                    fn, args, done = self.jobs.get(timeout=0.05)
                except queue.Empty:
                    continue
                try:
                    done.set_result(fn(*args))
                except Exception as e:
                    done.set_exception(e)
            return [f.result() for f in futures]


def mind_of(game_id, npc):
    return store.store(game_id, f"npc:{npc}")


def has_mind(game_id, npc):
    return (store.SAVES / game_id / "npcs" / f"{npc}.rl").exists()


def rows(db, cypher, **params):
    return store.plain(db.execute(cypher, params).data())


def listed(value):
    return value if isinstance(value, list) else [value] if isinstance(value, dict) else []


def mapping(value):
    return value if isinstance(value, dict) else {}


def ids(value):
    value = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return list(dict.fromkeys(x for x in value if isinstance(x, str) and x))


def scale(value, low, high, default):
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return default


def log(game_id, entry):
    with (store.SAVES / game_id / "npcs.jsonl").open("a") as f:
        f.write(json.dumps(entry) + "\n")


def numbered(mind, prefix):
    n = 1
    while mind.execute(store.NODE, {"id": f"{prefix}_{n}"}).data():
        n += 1
    return f"{prefix}_{n}"


def ensure(mind, world, node_id):
    if not isinstance(node_id, str) or not node_id:
        return False
    if mind.execute(store.NODE, {"id": node_id}).data():
        return True
    found = world.execute(store.NODE, {"id": node_id}).data()
    label = next((x for x in BELIEFS if found and x in found[0]["labels"]), None)
    if label is None:
        return False
    props = found[0]["props"]
    belief = {"id": node_id, "name": props.get("name") or node_id, "description": props.get("looks") or props.get("description") or ""}
    if "at" in props:
        belief["at"] = props["at"]
    mind.execute(f"CREATE (n:{label}) SET n = $props", {"props": belief})
    return True


def mind_node(mind, world, node_id):
    if not ensure(mind, world, node_id):
        raise store.Refused(f"you know nothing called {node_id!r}")
    return mind.execute(store.NODE, {"id": node_id}).data()[0]


def _create(mind, world, npc, body, minute):
    label = body.get("label")
    props = {k: v for k, v in body.items() if k not in ("label", "about", "told_by") and v is not None}
    if label not in MIND_LABELS:
        raise store.Refused(f"label must be one of {', '.join(sorted(MIND_LABELS))}")
    needs = {"Memory": "text", "Goal": "text", "Routine": "what"}.get(label, "name")
    if not str(props.get(needs) or "").strip():
        raise store.Refused(f"a new {label} needs {needs}")
    if label == "Memory":
        props.update(id=numbered(mind, f"memory_{minute}"), at=minute, importance=round(scale(props.get("importance"), 1, 10, 5)))
    elif label == "Goal":
        props.update(id=numbered(mind, "task"), done=props.get("done") is True, at=minute)
    elif label == "Routine":
        props["id"] = numbered(mind, "routine")
    node_id = props.get("id")
    if not isinstance(node_id, str) or not store.SLUG.fullmatch(node_id):
        raise store.Refused(f"id {node_id!r} must be a lowercase slug")
    if mind.execute(store.NODE, {"id": node_id}).data():
        raise store.Refused(f"id {node_id!r} is taken")
    mind.execute(f"CREATE (n:{label}) SET n = $props", {"props": store._flat(props)})
    if label == "Goal":
        mind.execute("MATCH (s:Self), (g:Goal {id: $id}) CREATE (s)-[:WANTS]->(g)", {"id": node_id})
    if label == "Memory":
        for x in ids(body.get("about")):
            if x != npc and x not in SELF_IDS and ensure(mind, world, x):
                mind.execute("MATCH (m:Memory {id: $m}), (x {id: $x}) CREATE (m)-[:ABOUT]->(x)", {"m": node_id, "x": x})
        told_by = body.get("told_by")
        if told_by and told_by != npc and ensure(mind, world, told_by):
            mind.execute("MATCH (m:Memory {id: $m}), (t {id: $t}) CREATE (m)-[:TOLD_BY]->(t)", {"m": node_id, "t": told_by})


def _update(mind, world, npc, body, minute):
    node_id = npc if body.get("id") in SELF_IDS else body.get("id")
    node = mind_node(mind, world, node_id)
    if "Memory" in node["labels"]:
        raise store.Refused("a memory stays as it was; add a new Memory instead")
    sets = body.get("set") or {}
    removes = [*(body.get("remove") or []), *(k for k, v in sets.items() if v is None)]
    sets = store._flat({k: v for k, v in sets.items() if v is not None})
    if "id" in sets or "id" in removes:
        raise store.Refused("id cannot change")
    if "done" in sets:
        sets["done"] = sets["done"] is True or str(sets["done"]).lower() == "true"
    if "Goal" in node["labels"] and ("when" in sets or "text" in sets):
        sets["at"] = minute
    props = {k: v for k, v in {**node["props"], **sets}.items() if k not in removes}
    mind.execute("MATCH (n {id: $id}) SET n = $props", {"id": node_id, "props": props})


def _ends(mind, world, npc, body):
    a, b = (npc if x in SELF_IDS else x for x in (body.get("from"), body.get("to")))
    kind = store._type(body.get("type"))
    if a == b:
        raise store.Refused(f"{kind} from {a} to itself")
    mind_node(mind, world, a)
    return a, b, kind, mind_node(mind, world, b)


def _link(mind, world, npc, body, minute):
    a, b, kind, target = _ends(mind, world, npc, body)
    props = store._flat(body.get("set") or {})
    if kind == "FEELS":
        if a != npc or "Character" not in target["labels"]:
            raise store.Refused("FEELS goes from you to a character")
        props = {k: round(scale(props[k], -1, 1, 0), 2) for k in ("trust", "liking") if k in props}
    mind.execute(f"MATCH (a {{id: $a}}), (b {{id: $b}}) MERGE (a)-[r:{kind}]->(b) SET r += $props", {"a": a, "b": b, "props": props})


def _unlink(mind, world, npc, body, minute):
    a, b, kind, _ = _ends(mind, world, npc, body)
    gone = mind.execute(f"MATCH (a {{id: $a}})-[r:{kind}]->(b {{id: $b}}) DELETE r RETURN count(*) AS n", {"a": a, "b": b}).data()
    if not gone or not gone[0]["n"]:
        raise store.Refused(f"there is no {a} {kind} {b} to remove")


def _delete(mind, world, npc, node_id, minute):
    found = mind.execute(store.NODE, {"id": node_id}).data()
    if not found or "Goal" not in found[0]["labels"]:
        raise store.Refused("only a task (Goal) can be dropped; change anything else with update")
    mind.execute("MATCH (n:Goal {id: $id}) DETACH DELETE n", {"id": node_id})


MIND_EDITS = {"create": _create, "update": _update, "link": _link, "unlink": _unlink, "delete": _delete}


def apply_mind(game_id, npc, edits, minute):
    mind, world = mind_of(game_id, npc), store.store(game_id)
    result = {"applied": [], "refused": [], "moves": []}
    for edit in listed(edits):
        try:
            if not isinstance(edit, dict) or len(edit) != 1 or next(iter(edit)) not in MIND_EDITS:
                raise store.Refused(f"an edit is one object with one key: {', '.join(MIND_EDITS)}")
            verb, body = next(iter(edit.items()))
            if verb != "delete" and not isinstance(body, dict):
                raise store.Refused(f"{verb} takes an object")
            MIND_EDITS[verb](mind, world, npc, body, minute)
        except store.Refused as e:
            result["refused"].append({"edit": edit, "reason": str(e)})
        except relate.Error as e:
            result["refused"].append({"edit": edit, "reason": f"the store refused it: {e}"})
        else:
            result["applied"].append(edit)
    return result


def see(game_id, npc, place, people, minute):
    mind, world = mind_of(game_id, npc), store.store(game_id)
    ensure(mind, world, place)
    for person in people:
        if not ensure(mind, world, person["id"]):
            continue
        mind.execute("MATCH ({id: $id})-[r:AT|HAS]->() DELETE r", {"id": person["id"]})
        mind.execute("MATCH (c {id: $id}), (p {id: $place}) CREATE (c)-[:AT {seen: $minute}]->(p)", {"id": person["id"], "place": place, "minute": minute})
        for item in person["holds"]:
            if ensure(mind, world, item["id"]):
                mind.execute("MATCH (c {id: $id}), (i {id: $item}) CREATE (c)-[:HAS {seen: $minute}]->(i)", {"id": person["id"], "item": item["id"], "minute": minute})


HOLDS = "MATCH (c:Character {id: $id}) RETURN [(c)-[:HAS]->(i:Item) | i {.id, .name}] AS holds"
NAME = "MATCH (n {id: $id}) RETURN n.name AS name"


def passers_by(game_id, moves, start):
    """Code only, no LLM: whoever stands at a place a mover walks through sees them pass. Each such NPC gets the
    sighting (AT {seen}, what they held) and a small memory, at the minute the mover was there."""
    world, seen = store.store(game_id), []
    positions = rows(world, POSITIONS)
    for move in moves:
        holds = rows(world, HOLDS, id=move["who"])[0]["holds"]
        stops = [*(move.get("via") or []), {"place": move["to"]}]
        for stop, ahead in zip(stops, stops[1:]):
            minute = start + stop["after"]
            for npc in [r["id"] for r in positions if r["place"] == stop["place"] and r["id"] != move["who"]]:
                if not has_mind(game_id, npc):
                    continue
                mind = mind_of(game_id, npc)
                see(game_id, npc, stop["place"], [{"id": move["who"], "holds": holds}], minute)
                who, here, toward = (
                    (rows(mind, NAME, id=x) or rows(world, NAME, id=x))[0]["name"] for x in (move["who"], stop["place"], ahead["place"])
                )
                memory = {"label": "Memory", "text": f"I saw {who} pass through {here}, going toward {toward}.", "importance": 2, "role": "saw", "about": [move["who"], stop["place"]]}
                apply_mind(game_id, npc, [{"create": memory}], minute)
                seen.append({"npc": npc, "saw": move["who"], "at": stop["place"], "minute": minute})
    return seen


def perceive(game_id, npc, senses, event, role, minute):
    see(game_id, npc, senses["place"]["id"], senses["people"], minute)
    if not event:
        return []
    ties = rows(store.store(game_id), EVENT_TIES, id=event["id"])
    tie = ties[0] if ties else {"place": event["place"], "did": [], "about": []}
    about = list(dict.fromkeys([event["id"], *tie["did"], *tie["about"]]))
    heard = role == "heard"
    text = f"I heard it from {tie['place']}: {event['description']}" if heard else event["description"]
    memory = {"label": "Memory", "text": text, "importance": 3 if heard else 5, "role": role, "about": about}
    apply_mind(game_id, npc, [{"create": memory}], minute)
    return about


def hear(game_id, hearer, speaker, text, about, minute):
    memory = {"label": "Memory", "text": text, "importance": 5, "about": about, "told_by": speaker}
    return apply_mind(game_id, hearer, [{"create": memory}], minute)


def memory_lines(memories):
    lines = [f"- {clock(m['at'])}: {m['text']}" + (f" (told by {m['told_by']})" if m.get("told_by") else "") for m in memories]
    return "\n".join(lines) or "nothing"


def task_line(task):
    """A task as the NPC reads it: when is plain words said at a moment, so the moment goes with it ("tomorrow, said day 10, 18:00")."""
    at = task.pop("at", None)
    if at is not None:
        task["set"] = clock(at)
    return task


def mind_context(game_id, npc, concerned):
    mind = mind_of(game_id, npc)
    for row in mind.execute(UNNAMED_TASKS).data():
        mind.execute(NAME_TASK, {"e": row["e"], "id": numbered(mind, "task")})
    about = rows(mind, ABOUT, ids=concerned, n=MEMORIES)
    return {
        "self": rows(mind, SELF)[0]["me"],
        "routine": [r["routine"] for r in rows(mind, ROUTINE)],
        "tasks": [task_line(r["task"]) for r in rows(mind, TASKS)],
        "people": [r["person"] for r in rows(mind, PEOPLE, ids=concerned)],
        "about": about,
        "recent": [m for m in rows(mind, RECENT, n=4) if m not in about],
        "strongest": rows(mind, STRONGEST),
        "known": [f"{r['id']} ({r['name']})" for r in rows(mind, KNOWN)],
    }


def prepare(game_id, npc, role, event, minute):
    world = store.store(game_id)
    senses = rows(world, SENSES, id=npc)[0]
    about = perceive(game_id, npc, senses, event, role, minute)
    context = mind_context(game_id, npc, list(dict.fromkeys([p["id"] for p in senses["people"]] + about)))
    context["setting"] = rows(world, WORLD)[0]["setting"]
    return senses, context


def commit(game_id, npc, answer, minute, changed):
    world = store.apply_edits(game_id, listed(answer.get("world")), changed)
    return world, apply_mind(game_id, npc, answer.get("mind"), minute)


def think(owner, game_id, npc, messages, trace):
    for step in range(1, RECALL_STEPS + 1):
        if step == RECALL_STEPS:
            messages.append({"role": "user", "content": "No more recall: reply now with your answer JSON object."})
        start = time.time()
        message, usage = llm.chat(messages, json_mode=True)
        trace.append({"step": f"{npc} {step}", "seconds": round(time.time() - start, 1), "tokens": usage.get("completion_tokens")})
        text = message.get("content") or ""
        messages.append({"role": "assistant", "content": text})
        try:
            reply = llm.parse_json(text)
        except ValueError as e:
            messages.append({"role": "user", "content": f"That reply failed: {e}. Reply with one JSON object only."})
            continue
        cypher = reply.get("recall")
        if cypher is None:
            return reply
        result = owner.call(store.query, game_id, f"npc:{npc}", cypher) if isinstance(cypher, str) else {"error": "recall must be one Cypher string"}
        trace.append({"step": "query", "cypher": f"{npc} recalls: {cypher}", "result": result})
        messages.append({"role": "user", "content": f"Result: {json.dumps(result)}"})
    raise llm.LLMError(f"{npc}: no answer after {RECALL_STEPS} steps")


def event_line(event, role):
    told = f"{event['name']}: {event['description']}"
    if role == "heard":
        return f"You heard this from {event['place_name']}, nearby: {told}"
    return f"You took part in this, just now: {told}" if role == "did" else f"You saw this happen here, just now: {told}"


def react_one(owner, game_id, npc, role, event, minute, changed, trace, purpose=None):
    try:
        senses, c = owner.call(prepare, game_id, npc, role, event, minute)
        me = c["self"]
        player = next((p["name"] for p in senses["people"] if p["id"] == "player"), "the player")
        sought = f"You came here to find {player} (id player), who is here now. Why: {purpose}"
        happening = sought if role == "approach" else event_line(event, role) + (f"\n{sought}" if purpose else "")
        system = fill(
            REACT_SYSTEM, name=me["name"], id=npc, setting=c["setting"], personality=me.get("personality") or "",
            voice=me.get("voice") or "", schema=store.MIND_SCHEMA,
        )
        user = fill(
            REACT_USER, time=now(minute), event=happening,
            senses=json.dumps({k: senses[k] for k in ("place", "within", "people", "items", "exits", "you")}, indent=1),
            routine=json.dumps(c["routine"]), tasks=json.dumps(c["tasks"]), people=json.dumps(c["people"]),
            memories=memory_lines(c["about"]), recent=memory_lines(c["recent"]), known="; ".join(c["known"]),
        )
        answer = think(owner, game_id, npc, [{"role": "system", "content": system}, {"role": "user", "content": user}], trace)
        world, mind = owner.call(commit, game_id, npc, answer, minute, changed)
    except llm.LLMError as e:
        trace.append({"step": f"{npc} failed", "error": str(e)})
        return None
    trace.append({"step": f"{npc} world", **{k: world[k] for k in ("applied", "refused", "moves")}})
    trace.append({"step": f"{npc} mind", **mind})
    return {
        "id": npc, "name": me["name"], "role": role, "says": str(answer.get("says") or "").strip(), "to": answer.get("to") if isinstance(answer.get("to"), str) else None,
        "does": str(answer.get("does") or "").strip(), "about": ids(answer.get("about")),
        "refused": [r["reason"] for r in world["refused"]], "mind": mind["applied"],
    }


def overhear(game_id, reaction, positions, event, minute):
    speaker = reaction["id"]
    where = positions.get(speaker, {}).get("place")
    if not reaction["says"] or where is None:
        return []
    to = positions.get(reaction["to"], {}).get("name") if reaction.get("to") else None
    text = f"{reaction['name']} said" + (f" to {to}" if to else "") + f": \"{reaction['says']}\""
    about = ([event["id"]] if event else []) + reaction["about"]
    hearers = [n for n, p in positions.items() if p["place"] == where and n != speaker and has_mind(game_id, n)]
    for hearer in hearers:
        hear(game_id, hearer, speaker, text, about, minute)
    return hearers


def react(game_id, noticed, event, changed=None, trace=None):
    trace = [] if trace is None else trace
    noticed = {npc: role for npc, role in (noticed or {}).items() if has_mind(game_id, npc)} if event else {}
    waiting = _pending.pop(game_id, [])
    purposes = {m["from"]: m["purpose"] for m in waiting if m["with"] == "player" and m["from"] in noticed}
    waiting = [m for m in waiting if not {m["from"], m["with"]} & set(noticed)]
    if not noticed and not waiting:
        return []
    world = store.store(game_id)
    positions = {r["id"]: r for r in rows(world, POSITIONS)}
    here = positions.get("player", {}).get("place")
    _pending[game_id] = [m for m in waiting if m["with"] != "player" and m["place"] != here]
    pending = [m for m in waiting if m["place"] == here and all(positions.get(x, {}).get("place") == here for x in (m["from"], m["with"]))]
    if not noticed and not pending:
        return []
    w = rows(world, WORLD)[0]
    minute = event["at"] if event else w["minute"]
    if event:
        event = {**event, "place_name": next((p["place_name"] for p in positions.values() if p["place"] == event["place"]), event["place"])}
    approaches = [m for m in pending if m["with"] == "player"]
    meetings = [m for m in pending if m["with"] != "player"]
    owner = Owner()
    tasks = [
        lambda npc=npc, role=role: react_one(owner, game_id, npc, role, event, minute, changed, trace, purposes.get(npc))
        for npc, role in noticed.items()
    ]
    tasks += [lambda m=m: react_one(owner, game_id, m["from"], "approach", None, minute, changed, trace, m["purpose"]) for m in approaches]
    tasks += [lambda m=m: meet(owner, game_id, m, minute, w["setting"], trace, changed) for m in meetings]
    results = owner.run(tasks)
    split = len(noticed) + len(approaches)
    reactions, scenes = [r for r in results[:split] if r], results[split:]
    for r in reactions:
        r["heard_by"] = overhear(game_id, r, positions, event, minute)
    log(game_id, {"kind": "reactions", "minute": minute, "time": now(minute), "event": event and event["id"], "reactions": reactions, "meetings": scenes})
    lines = [
        {"id": x["who"], "name": positions[x["who"]]["name"], "says": x.get("says"), "does": x.get("does")}
        for scene in scenes if scene.get("place") == here for x in scene.get("exchange", [])
    ]
    shown = [{k: r[k] for k in ("id", "name", "says", "to", "does", "refused") if r.get(k)} for r in reactions]
    return shown + [{k: v for k, v in x.items() if v} for x in lines]


def brief(game_id, npc):
    status = rows(store.store(game_id), STATUS, id=npc)[0]
    c = mind_context(game_id, npc, ["player"])
    player = c["people"][0] if c["people"] else None
    return {
        "id": npc, "name": c["self"]["name"], "personality": c["self"].get("personality"), "at": status["at"],
        "holds": status["holds"], "routine": c["routine"], "tasks": c["tasks"], "feels": c["strongest"],
        "remembers": memory_lines(c["recent"]).splitlines(),
        "the_player": {"trust": player.get("trust"), "liking": player.get("liking"), "remembers": memory_lines(c["about"][:3]).splitlines()}
        if player else "has not met the player",
    }


def person(game_id, npc, other):
    status = rows(store.store(game_id), STATUS, id=npc)[0]
    c = mind_context(game_id, npc, [other])
    me = c["self"]
    visible = {k: v for k, v in status["props"].items() if k not in ("id", "name", "description")}
    block = {
        "id": npc, "name": me["name"], "personality": me.get("personality"), "voice": me.get("voice"),
        "status": {"where": status["place"], "holds": status["holds"], **visible}, "tasks": c["tasks"],
        "about_the_other": c["people"][0] if c["people"] else "has never met them",
        "remembers_about_the_other": memory_lines(c["about"]).splitlines(),
        "also_on_their_mind": memory_lines(c["recent"]).splitlines(),
    }
    return block, c["known"]


def settle(game_id, m, scene, minute, changed=None):
    a, b = m["from"], m["with"]
    names = {x["id"]: x["name"] for x in m["people"]}
    lines = [x for x in listed(scene.get("exchange")) if isinstance(x, dict) and x.get("who") in (a, b)]
    summary = str(scene.get("summary") or f"{names[a]} and {names[b]} talked.").strip()
    event_id = f"{slug(names[a] + ' talks to ' + names[b])}_{minute}"
    bystanders = m.get("bystanders")
    if bystanders is None:
        bystanders = [r["id"] for r in rows(store.store(game_id), POSITIONS) if r["place"] == m["place"] and r["id"] not in (a, b)]
    edits = [
        {"create": {"label": "Event", "id": event_id, "name": f"{names[a]} talks to {names[b]}", "description": summary, "at": minute}},
        {"link": {"from": event_id, "type": "AT", "to": m["place"]}},
        *({"link": {"from": x, "type": "INVOLVED_IN", "to": event_id, "set": {"role": "did"}}} for x in (a, b)),
        *({"link": {"from": x, "type": "INVOLVED_IN", "to": event_id, "set": {"role": "saw"}}} for x in bystanders),
    ]
    world = store.apply_edits(game_id, edits + listed(scene.get("world")), changed)
    minds = {x: apply_mind(game_id, x, mapping(scene.get("minds")).get(x), minute) for x in (a, b)}
    for speaker, other in ((a, b), (b, a)):
        said = [x for x in lines if x["who"] == speaker and str(x.get("says") or "").strip()]
        if not said:
            continue
        words = " ".join(f"\"{str(x['says']).strip()}\"" for x in said)
        about = [event_id, *(i for x in said for i in ids(x.get("about")))]
        hear(game_id, other, speaker, f"{names[speaker]} told me: {words}", about, minute)
        for bystander in bystanders:
            if has_mind(game_id, bystander):
                hear(game_id, bystander, speaker, f"I overheard {names[speaker]} say to {names[other]}: {words}", about, minute)
    return {
        "from": a, "with": b, "place": m["place"], "purpose": m["purpose"], "event": event_id, "exchange": lines, "summary": summary,
        "bystanders": bystanders, "refused": [r["reason"] for r in world["refused"]] + [r["reason"] for x in minds.values() for r in x["refused"]],
        "minds": {x: r["applied"] for x, r in minds.items()},
    }


def meet(owner, game_id, m, minute, setting, trace, changed=None):
    a, b = m["from"], m["with"]
    try:
        (first, known_a), (second, known_b) = owner.call(lambda: [person(game_id, a, b), person(game_id, b, a)])
        m["people"] = [first, second]
        place = owner.call(lambda: rows(store.store(game_id), store.NODE, id=m["place"])[0]["props"]["name"])
        scene = ask_json(
            fill(MEETING_SYSTEM, setting=setting),
            fill(
                MEETING_USER, time=now(minute), place=place, opener=f"{first['name']} started it. {m['purpose']}",
                known="; ".join(dict.fromkeys(known_a + known_b)), first=json.dumps(first, indent=1), second=json.dumps(second, indent=1),
            ),
            trace, f"meeting {a} {b}",
        )
        return owner.call(settle, game_id, m, scene, minute, changed)
    except llm.LLMError as e:
        return {"from": a, "with": b, "error": str(e)}


def pick(meetings, npcs, positions, chosen=None, minute=None):
    """Adds the meetings that can play to chosen (shared across steps: at most MAX_MEETINGS, each person in one);
    returns chosen and the meetings left out."""
    player = positions.get("player", {}).get("place")
    chosen = [] if chosen is None else chosen
    busy, noted = {x for m in chosen for x in (m["from"], m["with"])} - {"player"}, []
    for m in listed(meetings):
        m = mapping(m)
        a, b = (x if isinstance(x, str) else None for x in (m.get("from"), m.get("with")))
        together = a in positions and b in positions and positions[a]["place"] == positions[b]["place"]
        ok = a in npcs and (b in npcs or b == "player") and a != b and together and a not in busy and b not in busy
        if ok and len(chosen) < MAX_MEETINGS:
            place = positions[a]["place"]
            meeting = {"from": a, "with": b, "purpose": str(m.get("purpose") or ""), "place": place, "here": place == player}
            if minute is not None and not meeting["here"]:
                meeting.update(minute=minute, bystanders=[x for x, r in positions.items() if r["place"] == place and x not in (a, b)])
            chosen.append(meeting)
            busy |= {a, b} - {"player"}
        else:
            noted.append(m)
    return chosen, noted


def meanwhile(game_id, minutes, reacted):
    store.open_game(game_id)
    try:
        return run_meanwhile(game_id, minutes, set(reacted or []))
    except llm.LLMError as e:
        log(game_id, {"kind": "meanwhile", "error": str(e)})
    finally:
        store.close_game(game_id)


def run_meanwhile(game_id, minutes, reacted):
    """Plays the time since the last meanwhile, split at checkpoints at least MEANWHILE_STEP minutes apart, at most
    MEANWHILE_STEPS of them, so a long wait is not one jump; still one LLM call. Those who reacted this turn sit it out."""
    world = store.store(game_id)
    w = rows(world, WORLD)[0]
    end = w["minute"]
    last = w["last"] if w["last"] is not None else end - minutes
    if end - last < MEANWHILE_EVERY:
        world.execute(MEANWHILE_AT, {"minute": last})
        return None
    size = max(MEANWHILE_STEP, -(-(end - last) // MEANWHILE_STEPS))
    marks = list(range(last + size, end, size)) + [end]
    return meanwhile_steps(game_id, w, last, marks, reacted)


def sightings(game_id, minute):
    world = store.store(game_id)
    for r in rows(world, POSITIONS):
        if has_mind(game_id, r["id"]):
            senses = rows(world, SENSES, id=r["id"])[0]
            see(game_id, r["id"], senses["place"]["id"], senses["people"], minute)


def meanwhile_steps(game_id, w, last, marks, reacted):
    """One LLM call for the whole stretch, answered as one step per checkpoint in marks; the engine applies the
    steps in order with sightings at each checkpoint, then plays the meetings in parallel, each at its own minute."""
    world = store.store(game_id)
    end = marks[-1]
    positions = {r["id"]: r for r in rows(world, POSITIONS)}
    npcs = [n for n in store.open_game(game_id) if n not in reacted and n in positions]
    trace, entry = [], {"kind": "meanwhile", "from": last, "minute": end, "time": now(end), "npcs": npcs}
    if not npcs:
        sightings(game_id, end)
    else:
        places = "; ".join(f"{p['id']} ({p['name']}, {p['kind']})" for p in rows(world, PLACES))
        routes = "; ".join(
            f"{r['a']} - {r['b']} {r['minutes']}" + (f" (locked, key {r['key'] or 'none'})" if r["locked"] else "")
            for r in rows(world, ROUTES)
        )
        player = positions.get("player", {"place": "nowhere", "name": "the player"})
        items = "; ".join(f"{i['id']} ({i['name']}) " + (f"held by {i['held_by']}" if i["held_by"] else f"at {i['at']}") for i in rows(world, ITEMS))
        people = json.dumps([brief(game_id, n) for n in npcs], indent=1)
        plan = ask_json(
            fill(MEANWHILE_SYSTEM, setting=w["setting"], max=MAX_MEETINGS),
            fill(
                MEANWHILE_USER, start=now(last), end=now(end), minutes=end - last, marks="; ".join(now(m) for m in marks),
                places=places, routes=routes, items=items, player=player["place"], player_name=player["name"], people=people,
            ),
            trace, "meanwhile",
        )
        steps = [mapping(x) for x in listed(plan.get("steps"))] or [plan]
        carried = [m for m in _pending.pop(game_id, []) if m["from"] in npcs and m["with"] in npcs]
        chosen, noted, refused, done = [], [], [], []
        for i, minute in enumerate(marks):
            step = steps[i] if i < len(steps) else {}
            applied = store.apply_edits(game_id, listed(step.get("edits")))
            minds = {n: apply_mind(game_id, n, e, minute) for n, e in mapping(step.get("minds")).items() if n in npcs}
            positions = {r["id"]: r for r in rows(world, POSITIONS)}
            noted += pick((carried if i == 0 else []) + listed(step.get("meetings")), npcs, positions, chosen, minute)[1]
            sightings(game_id, minute)
            refused += applied["refused"] + [r for x in minds.values() for r in x["refused"]]
            done.append({"time": now(minute), "applied": applied["applied"], "moves": applied["moves"], "minds": {n: x["applied"] for n, x in minds.items()}})
        _pending[game_id] = [m for m in chosen if m["here"]]
        owner = Owner()
        scenes = owner.run([lambda m=m: meet(owner, game_id, m, m["minute"], w["setting"], trace) for m in chosen if not m["here"]])
        entry.update(
            summary=plan.get("summary"), steps=done, moves=[m for d in done for m in d["moves"]], refused=refused,
            meetings=scenes, waiting=_pending.get(game_id, []), noted=noted,
            seconds=[{"step": t["step"], "seconds": t["seconds"]} for t in trace if "seconds" in t],
        )
    world.execute(MEANWHILE_AT, {"minute": end})
    log(game_id, entry)
    return entry


def show_mind(game_id, npc):
    mind = mind_of(game_id, npc)
    me = rows(mind, SELF)[0]["me"]
    print(f"\n== {me['name']} ({npc})")
    for t in rows(mind, "MATCH (:Self)-[:WANTS]->(g:Goal) RETURN g {.*} AS g ORDER BY g.id"):
        g = t["g"]
        print(f"  task {g.get('id')} [{'done' if g.get('done') else 'open'}] ({g.get('when') or 'whenever'}{', set ' + clock(g['at']) if g.get('at') is not None else ''}): {g.get('text')}")
    for f in rows(mind, "MATCH (:Self)-[f:FEELS]->(c) RETURN c.id AS id, f.trust AS trust, f.liking AS liking ORDER BY id"):
        print(f"  feels {f['id']}: trust {f['trust']}, liking {f['liking']}")
    for s in rows(mind, "MATCH (c:Character)-[r:AT]->(p) RETURN c.id AS id, p.id AS place, r.seen AS seen ORDER BY id"):
        print(f"  last saw {s['id']} at {s['place']}, {clock(s['seen']) if s['seen'] is not None else '?'}")
    memories = rows(
        mind,
        "MATCH (m:Memory) OPTIONAL MATCH (m)-[:TOLD_BY]->(t) RETURN m.text AS text, m.at AS at, t.id AS told_by, "
        "[(m)-[:ABOUT]->(x) | x.id] AS about ORDER BY m.at DESC LIMIT 8",
    )
    for m in memories:
        told = f" TOLD_BY {m['told_by']}" if m["told_by"] else ""
        print(f"  memory {clock(m['at'])}{told}: {m['text']}  ABOUT {', '.join(m['about'])}")


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: python -m engine.npcs <game_id> [npc ...]   (prints the NPC log and minds)")
    game_id = sys.argv[1]
    path = store.SAVES / game_id / "npcs.jsonl"
    for line in path.read_text().splitlines() if path.exists() else []:
        print(json.dumps(json.loads(line), indent=1))
    npcs = store.open_game(game_id, read_only=True)
    try:
        for npc in sys.argv[2:] or npcs:
            show_mind(game_id, npc)
    finally:
        store.close_game(game_id)


if __name__ == "__main__":
    main()
