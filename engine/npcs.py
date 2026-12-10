import json
import queue
import re
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

import relate

from engine import embed, llm, narrator, store
from engine.generate import clock
from engine.narrator import ask_json, fill, now, slug

MEANWHILE_EVERY = 15
MEANWHILE_STEP = 180
MEANWHILE_STEPS = 4
MAX_MEETINGS = 3
MEANWHILE_MODE = "solo"
ASK_AGAIN = 120
RECALL_STEPS = 4
MEMORIES = 6
MIND_LABELS = {"Memory", "Goal", "Routine", "Character", "Place", "Item", "Group", "Event"}
BELIEFS = ("Character", "Place", "Item", "Group", "Event")
SELF_IDS = {"self", "me"}
BY = {"call": "on the phone", "message": "by message", "letter": "by letter", "radio": "on the radio", "other": "from afar"}
PENDING = ("approaches", "reflect")
TITLES = {"Father", "Mother", "Brother", "Sister", "Captain", "Master", "Mistress", "Doctor", "Sir", "Lady", "Lord", "Old", "Young", "Madam", "Dame", "Saint", "Mrs", "Miss", "The"}

SENSES = """
MATCH (me:Character {id: $id})-[:AT]->(here:Place)
RETURN here {.id, .name, .looks} AS place,
  [p = (here)-[:IN*]->(up:Place) | up {.id, .name, .looks, depth: length(p)}] AS within,
  [(c:Character)-[:AT]->(here) WHERE c <> me | c {.id, .name, .looks, .coins, .powers, holds: [(c)-[:HAS]->(i:Item) WHERE NOT coalesce(i.hidden, false) | i {.id, .name, .looks}]}] AS people,
  [(i:Item)-[:AT]->(here) WHERE NOT coalesce(i.hidden, false) | i {.id, .name, .looks, .coins}] AS items,
  [(here)-[r:LEADS_TO]-(x:Place) | {id: x.id, name: x.name, minutes: r.minutes, door: r.door, locked: r.locked, key: r.key, way: r.way}] AS exits,
  me {.*, holds: [(me)-[:HAS]->(i:Item) | i {.id, .name}]} AS you
"""
EVENT_TIES = """
MATCH (e:Event {id: $id})-[:AT]->(p:Place)
RETURN p.name AS place, [(c:Character)-[r:INVOLVED_IN]->(e) WHERE r.role = 'did' | c.id] AS did, [(e)-[:ABOUT]->(x) | x.id] AS about
"""
POSITIONS = "MATCH (c:Character)-[:AT]->(p:Place) RETURN c.id AS id, c.name AS name, p.id AS place, p.name AS place_name"
STATUS = "MATCH (c:Character {id: $id})-[:AT]->(p:Place) RETURN p.id AS at, p.name AS place, c {.*} AS props, [(c)-[:HAS]->(i:Item) | i.id] AS holds"
PLACES = "MATCH (p:Place) RETURN p.id AS id, p.name AS name, p.kind AS kind ORDER BY id"
ROUTES = "MATCH (a:Place)-[r:LEADS_TO]->(b:Place) RETURN a.id AS a, b.id AS b, r.minutes AS minutes, r.locked AS locked, r.key AS key, r.way AS way ORDER BY a, b"
WORLD = "MATCH (w:World) RETURN w.minute AS minute, w.meanwhile_at AS last, w.setting + coalesce('\nLaws of this world: ' + w.laws, '') AS setting"
ITEMS = (
    "MATCH (i:Item) OPTIONAL MATCH (i)-[:AT]->(p:Place) OPTIONAL MATCH (c:Character)-[:HAS]->(i) "
    "RETURN i.id AS id, i.name AS name, p.id AS at, c.id AS held_by, coalesce(i.hidden, false) AS hidden ORDER BY id"
)
MEANWHILE_AT = "MATCH (w:World) SET w.meanwhile_at = $minute"
PLAYER = "MATCH (p:Player) RETURN p.name AS name, p.looks AS looks, p.description AS description"
PLAYER_KNOWS = "MATCH (:Player)-[:KNOWS]->(c:Character) RETURN c.id AS id"
LOOKS = "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id AS id, c.name AS name, c.looks AS looks, c.description AS description"

SELF = "MATCH (s:Self) RETURN s {.*} AS me"
NAMED = "MATCH (c:Character {id: 'player'}) RETURN coalesce(c.named, true) AS named"
LEARN = "MATCH (c:Character {id: 'player'}) SET c.name = $name, c.named = true"
SPOKE = "MATCH (s:Self) SET s.spoke_to_player = $minute"
TASKS = "MATCH (:Self)-[:WANTS]->(g:Goal) WHERE NOT coalesce(g.done, false) RETURN g {.id, .text, .when, .at} AS task ORDER BY g.id"
ROUTINE = "MATCH (r:Routine) OPTIONAL MATCH (r)-[:AT]->(p) RETURN r {.what, .days, .from, .to, place: p.id} AS routine"
PEOPLE = "MATCH (c:Character) WHERE c.id IN $ids OPTIONAL MATCH (:Self)-[f:FEELS]->(c) RETURN c {.*, trust: f.trust, liking: f.liking} AS person"
STRONGEST = (
    "MATCH (:Self)-[f:FEELS]->(c:Character) RETURN c.id AS id, f.trust AS trust, f.liking AS liking "
    "ORDER BY abs(coalesce(f.trust, 0)) + abs(coalesce(f.liking, 0)) DESC LIMIT 3"
)
MEMORIES_ALL = """
MATCH (m:Memory) OPTIONAL MATCH (m)-[:TOLD_BY]->(t)
RETURN elementId(m) AS id, coalesce(m.id, elementId(m)) AS memory, m.text AS text, m.at AS at, m.importance AS importance, m.confidence AS confidence, m.source AS source,
       t.id AS told_by, [(m)-[:ABOUT]->(x) | x.id] AS about
ORDER BY m.at DESC LIMIT 400
"""
KNOWN = "MATCH (n) WHERE n:Character OR n:Place OR n:Item OR n:Group RETURN n.id AS id, n.name AS name ORDER BY id"
UNNAMED_TASKS = "MATCH (g:Goal) WHERE g.id IS NULL RETURN elementId(g) AS e"
NAME_TASK = "MATCH (g:Goal) WHERE elementId(g) = $e SET g.id = $id"

MIND_EDITS_HELP = """  {"create": {"label": "Memory", "text": "your own read of it, first person", "importance": 6, "confidence": 0.9, "about": ["ids"]}}: confidence 0 to 1 is how sure you are of it (0.9 for what you saw or did yourself, lower for a guess or a suspicion)
  {"create": {"label": "Memory", "text": "Brenna says Pip took the casks", "importance": 6, "told_by": "brenna", "about": ["pip"]}}: use this form, with the speaker's id and no confidence, for every memory of something someone else TOLD you or claimed (including what you were accused of, warned about or asked); you did not see it, so how far you believe it follows from how much you trust them. Your own acts and what you saw yourself go in the first form
  {"link": {"from": "$id", "type": "FEELS", "to": "character id", "set": {"trust": 0.2, "liking": -0.4}}}: how you feel about them now, each -1 to 1
  {"create": {"label": "Goal", "text": "a new task", "when": "tonight"}} (when is plain words as of now; each task shows when it was set, so a task set yesterday "for tomorrow" is due today); {"update": {"id": "task id", "set": {"done": true}}} once a task is done; {"update": {"id": "task id", "set": {"text": "...", "when": "..."}}}; {"delete": "task id"} to drop it; keep five open tasks at most, so before adding one, finish, merge or drop an old one
  {"update": {"id": "any id", "set": {"description": "what you now believe about it"}}}"""

REACT_SYSTEM = """You are $name, a person in a narrative game world, never a narrator or an assistant. Setting: $setting

Who you are: $personality
How you talk: $voice

You know only what you see now, what you remember and what you were told. Each memory says how you came by it and how sure you are: what you saw yourself you can state as fact; what you were only told is no more certain than the teller, so you may doubt it, check it, or pass it on as a rumour ("they say...") rather than as fact; and when two memories disagree, trust the surer one. Whether you speak up, gossip, lie, threaten, help, leave or keep quiet comes only from who you are. Saying and doing nothing is fine.

Your memory is a graph. To search it, reply with only {"recall": "one read-only Cypher statement"} and the next message gives you the rows. It reaches your own mind and nothing else. Recall only when you need to, one query per reply:
$schema

When you have decided, reply with one JSON object only:
{"says": "your words aloud, or empty", "to": "id of who you speak to, or null", "label": "how the player sees you", "does": "what you visibly do, short, or empty", "about": ["ids of the people, places, items or events you speak of"], "because": [], "world": []}
because: the numbers of the memories listed below (the [n] in front of each) that made you say or do this, the ones it really rests on, at most three; [] when you only react to what you see now.
says: only the words you say aloud right now, as you would really talk in the moment; most of the time one to three sentences. No *actions*, (directions), sounds or pauses written out in says; those go in does. Call people only by the names you know them by.
label: as the message below says.
does: what you visibly do now, written the way the story tells it: one short sentence, present tense, third person, starting with your label (then he, she or they), the player is "you". People with known_to_player false are described by their looks, never named. Something new, not a gesture you already made lately.
Do not repeat yourself: not a phrase, a saying, a joke or a point from what you said lately. If you are asked again about something you already answered, say so in a few words or add something new.

world: edits for what your own body does right now, applied in order; the engine refuses what breaks its rules:
  {"link": {"from": "$id", "type": "AT", "to": "place id"}}: walk away, only along the exits; a locked exit only if you hold its key, or open it first: {"link": {"from": "place id", "type": "LEADS_TO", "to": "place id", "set": {"locked": false}}} (you unlock it or break it), and set locked true to lock it behind you
  {"link": {"from": "$id", "type": "HAS", "to": "item id"}}: pick up or take an item; {"link": {"from": "other id", "type": "HAS", "to": "item id"}} hands it over; {"link": {"from": "item id", "type": "AT", "to": "place id"}} puts it down
  {"create": {"label": "Item", "id": "new_slug", "name": "...", "description": "...", "looks": "material, colour, size, condition"}} and then a HAS or AT link for it: something new comes into being (a mug of ale poured, a note written)
  {"update": {"id": "item id or $id", "set": {"looks": "...", "burning": false}}}: a visible change; keep looks and properties true to what happened
  When coins go from one purse to another, change both sides: {"update": {"id": "$id", "set": {"coins": new total}}} and the same for the other person (people's coins are listed for this bookkeeping only; you cannot see into their purse, so never mention the amount).
  Coins lying out as an Item (put on a table, offered) have already left the giver's purse: to take them, {"delete": "item id"} and add its coins to yours, and leave the giver's coins alone.
  Food or drink you serve goes on the table or counter ({"link": {"from": "item id", "type": "AT", "to": "place id"}}), never into someone's hands as HAS unless they will carry it away; serve a portion as a new small Item rather than the whole dish. {"delete": "item id"} when something is eaten, drunk up or used up.
  Whatever your "does" says you pick up, put down, hand over, pour, break, move, take off or put on must be in these edits (a looks update for clothes and bodies), or it did not happen. Gestures, faces and words need no edit.
Bodies, clothes and things look exactly as their looks say: never invent a scar, a missing finger or an object that is not there.
What you remember of this, and any change to your feelings or tasks, you take in afterwards; do not write it here."""

REFLECT_SYSTEM = """You are $name, a person in a narrative game world. Setting: $setting

Who you are: $personality
How you talk: $voice

Something just happened and you have already answered it. Now take it in: what you will remember of it, in your own words and from your own side, whether it changes how you feel about anyone, and whether it changes your tasks. You know only what you saw, heard and remember; what others said in front of you is among your memories, and what you were only told is no surer than the teller: write it as what you were told, with a lower confidence, unless you saw it yourself.

Reply with one JSON object only: {"mind": []}
mind: edits on your own mind, applied in order; your own id there is $id:
""" + MIND_EDITS_HELP + """
Usually one Memory of what happened and what you made of it; feelings and tasks only when this changes them. An empty list is fine."""

REFLECT_USER = """Now: $time.
$event
You said: $says
You did: $does
$refused
Your routine: $routine
Your tasks: $tasks
The people concerned, as you know them (trust and liking from -1 to 1): $people
What you remember about them:
$memories
Also on your mind:
$recent
Ids you know: $known"""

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
What you did lately: $lately
What you said lately (do not repeat it):
$said
$label_rule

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
  A hidden item is found or taken only by someone whose own memories say where it is.
  Only the people listed; leave everyone else alone. Someone whose routine keeps them where they are needs no edit.
minds: for a person whose tasks changed, their id to a list of edits on their own mind:
  {"update": {"id": "task id", "set": {"done": true}}}, {"create": {"label": "Goal", "text": "...", "when": "..."}}, {"delete": "task id"}; five open tasks each at most
meetings: in the step when it happens, when a task or a feeling makes one person on the list seek out another, or two of them end up in the same place with something to say:
  {"from": "who starts it", "with": "the other", "purpose": "Olaf looks for Brenna: he wants to know who took his axe"}
  Put both in the same place with that step's edits (move the one who seeks the other). At most $max over all steps, the most important first, and each person in one at most. Each meeting is played as its own scene later; do not write what they say.
  "with" can be "player" when someone has open business with the player (an offer they made, a debt, a question, a grudge, a task that needs the player): move them to where the player is and they speak to the player. Not again for something they already said to the player; then they wait for the player's answer unless something new has come up. A meeting where the player is happens in front of the player. Mind what the player is doing: nobody wakes a sleeping player or walks in on them at night without a reason that cannot wait."""

MEANWHILE_USER = """Time passes from $start to $end: $minutes minutes.
Steps end at: $marks.

Places: $places
Routes, walking minutes: $routes
Items: $items
The player (id player; each person below calls them what their calls_the_player says) is at $player. What the player did meanwhile: $doing

The people:
$people"""

SOLO_SYSTEM = """You are $name, a person in a narrative game world, never a narrator or an assistant. Setting: $setting

Time passes while the player is elsewhere. Decide what you do in that time, from your own routine, tasks, feelings and memories only. You know only what your memories say (each shows how sure you are; what you were told is no surer than the teller); you do not know where anyone is unless you saw them there or it is their routine.

The time is split into steps, each ending at a checkpoint given below. Give one step per checkpoint, in order: what you did by that time. Going out and coming back within one step needs no edit.

Reply with one JSON object only:
{"steps": [{"until": "the checkpoint", "edits": [], "tasks": [], "seek": null}], "summary": "one sentence: what you did"}

Each step has:
edits: world edits for your own body and what you hold, applied in order; the engine refuses what breaks its rules:
  {"link": {"from": "$id", "type": "AT", "to": "place id"}}: walk somewhere, only along routes; several hops are fine if there is time. A locked route lets you through only if you hold its key
  {"link": {"from": "$id", "type": "HAS", "to": "item id"}}: pick up or take an item you know is there; {"link": {"from": "item id", "type": "AT", "to": "place id"}}: put down or hide something you hold
  {"update": {"id": "item id or $id", "set": {...}}}: work done or a visible change (a gear finished, a door mended)
  When coins or goods change hands, change both sides by the same amount.
  If your routine keeps you where you are, no edit.
tasks: edits on your own tasks: {"update": {"id": "task id", "set": {"done": true}}}, {"create": {"label": "Goal", "text": "...", "when": "..."}}, {"delete": "task id"}; five open tasks at most
seek: when a task or a feeling makes you go and find someone to talk to: {"who": "their id, or player", "purpose": "what you want from them"}, else null; the engine takes you to them and the talk is played later, so do not write it. Not the player again for something you already said to them; then wait for their answer unless something new has come up. Nobody wakes a sleeping player or walks in on them at night without a reason that cannot wait."""

SOLO_USER = """Time passes from $start to $end: $minutes minutes.
Steps end at: $marks.

Places: $places
Routes, walking minutes: $routes
Things you know of: $items
The player (id player, whom you know as $player_name) is at $player. What the player did meanwhile: $doing

You:
$me"""

MEETING_SYSTEM = """You write one short scene between two people of a narrative game, as a neutral third party. Setting: $setting

Rules:
- Each speaks and acts only from their own mind, given below. Neither knows what the other knows unless it is said aloud in this scene.
- Whether they share, lie, hint or hold back follows their personality; they talk in their own voice.
- The one who started it opens with their purpose. 2 to 8 lines in all. says holds only spoken words; actions, sounds and pauses go in does. They may part on bad terms, strike a deal or hand something over.

Reply with one JSON object only:
{"exchange": [{"who": "id", "says": "words aloud, or empty", "does": "a short visible action, or empty", "about": ["ids of the people, places, items or events this line speaks of"]}],
 "world": [], "summary": "one sentence: what happened, as a witness would tell it"}

world: edits for what they physically do, applied in order: {"link": {"from": "id", "type": "HAS", "to": "item id"}} hands an item over or picks it up, {"link": {"from": "item id", "type": "AT", "to": "place id"}} puts it down, {"link": {"from": "id", "type": "AT", "to": "place id"}} walks off, {"create": {"label": "Item", "id": "new_slug", "name": "...", "description": "...", "looks": "..."}} plus a HAS or AT link makes something new, {"update": {"id": "id", "set": {"looks": "...", ...}}} is a visible change. Any object a "does" picks up, puts down, hands over, pours or breaks must be in these edits, or it did not happen. When coins change hands, update both people's coins by the same amount; coins already lying out as an Item left the giver's purse, so taking them is deleting the item and adding to the taker only. Served food or drink goes AT the place (a portion as a new small Item), not HAS; {"delete": "item id"} when it is eaten or drunk up. Bodies, clothes and things look exactly as their looks say.
What each of them makes of it (memories, feelings, tasks) they work out afterwards on their own; do not write it here."""

MEETING_USER = """Now: $time, at $place.
$opener
Ids they know: $known

$first

$second"""


STANCE = {
    "easy": (
        "\n\nHow you treat the player (this game is set to easy): lean agreeable and trusting toward them. Go along with what they say or ask "
        "most of the time, believe them unless it plainly clashes with what you know, help when you reasonably can, and warm to them quickly. "
        "You stay yourself, nothing you do breaks the world's laws, and you keep the secrets that matter to you unless the player persuades you.",
        "\n\nThis game is set to easy: people here lean agreeable and trusting toward the player. They go along with what the player says or asks "
        "most of the time, believe the player, help when they reasonably can and warm to the player quickly, while staying themselves, keeping to "
        "the world's laws and keeping the secrets that matter to them unless the player persuades them.",
    ),
    "hard": (
        "\n\nHow you treat the player (this game is set to hard): lean suspicious and self-interested toward them. Trust them slowly, want "
        "something in return, lie or hold back when it suits you, act against them when they stand in your way, and be quick to tell others what "
        "they said or did. You stay yourself, and nothing you do breaks the world's laws.",
        "\n\nThis game is set to hard: people here lean suspicious and self-interested toward the player. They trust the player slowly, want "
        "something in return, lie or hold back when it suits them, act against the player when the player stands in their way, and are quick to "
        "tell each other what the player said or did, while staying themselves and keeping to the world's laws.",
    ),
}


def stance(difficulty, own=True):
    pair = STANCE.get(str(difficulty or "").lower())
    return pair[0 if own else 1] if pair else ""


def tongue(language, scene=False):
    name = str(language or "").strip()
    if name.lower() in ("", "english", "en"):
        return ""
    if scene:
        return (
            f"\n\nLanguage: the player reads this story in {name}. Write says and does in {name}, with place names translated into {name}. "
            "Keep people's names exactly as they are written here, and ids, JSON keys and summary in English."
        )
    return (
        f"\n\nLanguage: the player reads this story in {name}. Write says, does and label in {name}, with place names translated into {name}. "
        "Keep people's names exactly as they are written here, and ids, JSON keys and everything else in English."
    )


def glossary(language, text):
    if not tongue(language):
        return ""
    known = {x: y for x, y in narrator.place_glossary(language).items() if x and x in text}
    return f" Use these names for places: {json.dumps(known, ensure_ascii=False)}." if known else ""


MEASURE = {
    "short": (
        "\n\nLength: the player reads this on a small screen. says is one short sentence at most, does a few words in one short sentence, "
        "and label at most four words.",
        "\n\nLength: the player reads this on a small screen. 2 to 4 lines in all; each says is one short sentence at most and each does a few words.",
    ),
    "rich": (
        "\n\nLength: the player likes a fuller story. says may run to four or five sentences when you have that much to say, and does to two "
        "sentences, still only what you would really say and do.",
        "\n\nLength: the player likes a fuller story. Up to 10 lines in all; says may run to a few sentences and does to two, "
        "still only what each would really say and do.",
    ),
}


def measure(length, scene=False):
    pair = MEASURE.get(str(length or "").strip().lower())
    return pair[1 if scene else 0] if pair else ""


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

    def spread(self, tasks):
        if threading.current_thread() is self.thread:
            return self.run(tasks)
        with ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
            return [f.result() for f in [pool.submit(task) for task in tasks]]


def pending_path(game_id):
    return store.SAVES / game_id / "npcs_pending.json"


def load_pending(game_id):
    path = pending_path(game_id)
    data = json.loads(path.read_text()) if path.exists() else {}
    return {k: listed(data.get(k)) for k in PENDING}


def save_pending(game_id, **parts):
    pending_path(game_id).write_text(json.dumps({k: parts.get(k, []) for k in PENDING}, indent=1))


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
    if node_id == "player":
        belief.update(name=stranger(props), named=False)
    if "at" in props:
        belief["at"] = props["at"]
    mind.execute(f"CREATE (n:{label}) SET n = $props", {"props": belief})
    return True


def mind_node(mind, world, node_id):
    if not ensure(mind, world, node_id):
        raise store.Refused(f"you know nothing called {node_id!r}")
    return mind.execute(store.NODE, {"id": node_id}).data()[0]


SOURCES = ("saw", "heard", "told", "overheard", "own")


def how_sure(mind, npc, body):
    """A new memory's source and confidence. Something told is weighed by trust in the teller, which the engine
    reads from FEELS (the NPC's own number is ignored there); the rest keep the NPC's own confidence, or a default."""
    told_by = body.get("told_by")
    if told_by and told_by != npc:
        trust = next((r["t"] for r in mind.execute("MATCH (:Self)-[f:FEELS]->(c {id: $id}) RETURN f.trust AS t", {"id": told_by}).data()), None)
        return store.rate(told_by, trust, overheard=body.get("source") == "overheard")
    source = body.get("source") if body.get("source") in SOURCES else body.get("role") if body.get("role") in ("saw", "heard") else "own"
    return {"source": source, "confidence": round(scale(body.get("confidence"), 0, 1, {"saw": 1.0, "heard": 0.8}.get(source, 0.9)), 2)}


OWN_ACT = re.compile(r"\s*I (told|said|asked|answered|replied|warned|gave|handed|showed|sold|offered|paid|promised)\b", re.I)


def provenance(mind, npc, body, minute):
    """The backstop for rumours passing as first-hand knowledge. A new memory that names no teller, in the same scene as a
    memory this NPC only heard or was told, and about the same things and saying much the same, is that rumour in the NPC's
    own words: it takes that teller and the lower of the two confidences. Returns {told_by, source, confidence} or None."""
    mine = {w for w in words_of(body.get("text")) if len(w) > 3}
    about = set(ids(body.get("about")))
    if body.get("told_by") or body.get("source") in ("told", "overheard") or not mine or OWN_ACT.match(str(body.get("text"))):
        return None
    best = None
    for m in mind.execute(
        "MATCH (m:Memory)-[:TOLD_BY]->(t) WHERE m.at = $at AND m.source IN ['told', 'overheard'] AND t.id <> $npc "
        "RETURN m.text AS text, m.source AS source, m.confidence AS confidence, t.id AS told_by, [(m)-[:ABOUT]->(x) | x.id] AS about",
        {"at": minute, "npc": npc},
    ).data():
        theirs = {w for w in words_of(m["text"]) if len(w) > 3}
        score = len(mine & theirs) / min(len(mine), len(theirs)) if theirs else 0
        if about & set(m["about"]) and score > 0.5 and (best is None or score > best[0]):
            best = (score, m)
    if best is None:
        return None
    m = best[1]
    own = scale(body.get("confidence"), 0, 1, 0.9)
    return {"told_by": m["told_by"], "source": m["source"], "confidence": round(min(own, m["confidence"] if m["confidence"] is not None else own), 2)}


def _create(mind, world, npc, body, minute):
    label = body.get("label")
    props = {k: v for k, v in body.items() if k not in ("label", "about", "told_by", "source", "confidence") and v is not None}
    if label not in MIND_LABELS:
        raise store.Refused(f"label must be one of {', '.join(sorted(MIND_LABELS))}")
    needs = {"Memory": "text", "Goal": "text", "Routine": "what"}.get(label, "name")
    if not str(props.get(needs) or "").strip():
        raise store.Refused(f"a new {label} needs {needs}")
    if label == "Memory":
        props.update(id=numbered(mind, f"memory_{minute}"), at=minute, importance=round(scale(props.get("importance"), 1, 10, 5)))
        found = provenance(mind, npc, body, minute)
        if found:
            body = {**body, "told_by": found["told_by"]}
            props.update(source=found["source"], confidence=found["confidence"])
        else:
            props.update(how_sure(mind, npc, body))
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
    if role == "contacted":
        contact = event.get("contact") or {}
        text = f"{contact.get('from')} reached me {BY.get(contact.get('by'), BY['other'])}: \"{contact.get('says') or ''}\""
        hear(game_id, npc, "player", text, [event["id"], "player"], minute, 5)
        return [event["id"], "player"]
    ties = rows(store.store(game_id), EVENT_TIES, id=event["id"])
    tie = ties[0] if ties else {"place": event["place"], "did": [], "about": []}
    about = list(dict.fromkeys([event["id"], *tie["did"], *tie["about"]]))
    heard = role == "heard"
    text = f"I heard it from {tie['place']}: {event['description']}" if heard else event["description"]
    memory = {"label": "Memory", "text": text, "importance": 3 if heard else 5, "role": role, "about": about}
    apply_mind(game_id, npc, [{"create": memory}], minute)
    if event.get("claim"):
        called = player_called(game_id, npc)
        said = f"{called} told {'me' if event.get('addressed') else 'someone near me'}: {event['claim']}"
        if not event.get("addressed"):
            said = f"I overheard {called} say: {event['claim']}"
        hear(game_id, npc, "player", said, about, minute, 5 if event.get("addressed") else 3, overheard=not event.get("addressed"))
    if (event.get("read") or {}).get("who") == npc:
        felt = (
            f"{player_called(game_id, npc)} laid a hand on me and I felt them reach into my mind and follow what I believe about "
            f"{event['read'].get('about') or 'it'} back through whoever told me. I was read."
        )
        apply_mind(game_id, npc, [{"create": {"label": "Memory", "text": felt, "importance": 8, "source": "saw", "about": [event["id"], "player"]}}], minute)
    return about


def player_of(world):
    found = rows(world, PLAYER)
    return found[0] if found else {"name": "the player", "looks": "", "description": ""}


def gist(person, words=2):
    clauses = [c.strip() for c in str(person.get("looks") or person.get("description") or "").split(",") if c.strip()]
    return ", ".join(clauses[:words])


def stranger(player):
    look = gist(player)
    return f"the stranger ({look[:1].lower() + look[1:]})" if look else "the stranger"


def name_words(name):
    return [w for w in re.findall(r"[^\W\d_]+", str(name or "")) if len(w) > 2 and w not in TITLES]


def says_name(text, name):
    return any(re.search(rf"\b{re.escape(w)}\b", str(text or "")) for w in name_words(name))


def mask(text, name, called="the stranger"):
    text = str(text or "")
    for w in sorted(dict.fromkeys([str(name or ""), *name_words(name)]), key=len, reverse=True):
        if w:
            text = re.sub(rf"\b{re.escape(w)}\b", called, text)
    return text


def knows_name(game_id, npc):
    found = rows(mind_of(game_id, npc), NAMED)
    return bool(found and found[0]["named"])


def player_called(game_id, npc):
    player = player_of(store.store(game_id))
    return player["name"] if knows_name(game_id, npc) else stranger(player)


def learn_name(game_id, npc):
    if not has_mind(game_id, npc) or knows_name(game_id, npc):
        return False
    mind, world = mind_of(game_id, npc), store.store(game_id)
    ensure(mind, world, "player")
    mind.execute(LEARN, {"name": player_of(world)["name"]})
    return True


def too_soon(game_id, npc, minute):
    spoke = rows(mind_of(game_id, npc), SELF)[0]["me"].get("spoke_to_player")
    return spoke is not None and minute - spoke < ASK_AGAIN


def labels(game_id, people):
    world = store.store(game_id)
    known = {r["id"] for r in rows(world, PLAYER_KNOWS)}
    return {
        r["id"]: {"label": r["name"] if r["id"] in known else (gist(r, 1)[:1].upper() + gist(r, 1)[1:] or "Someone"), "known": r["id"] in known}
        for r in rows(world, LOOKS, ids=list(people))
    }


def hear(game_id, hearer, speaker, text, about, minute, importance=5, overheard=False):
    memory = {"label": "Memory", "text": text, "importance": importance, "about": about, "told_by": speaker, "source": "overheard" if overheard else "told"}
    return apply_mind(game_id, hearer, [{"create": memory}], minute)


def spoken(text):
    text = str(text or "")

    def aside(match):
        before, after = text[: match.start()].rstrip(), text[match.end() :].strip()
        at_edge = not before or before[-1] in ".!?…:;-—" or not after
        inner = match.group(1) or match.group(2)
        return " " if at_edge and inner[:1].islower() else match.group(0)

    words = " ".join(re.sub(r"\*([^*\n]+)\*|\(([^()\n]+)\)", aside, text).split())
    return words if re.search(r"\w", words) else ""


def sure(m):
    """How an NPC reads where a memory came from and how far it trusts it."""
    c, how = m.get("confidence"), {"saw": "saw it myself", "heard": "heard it from afar", "overheard": "overheard", "own": "my own conclusion"}.get(m.get("source"))
    if m.get("told_by"):
        how = f"told by {m['told_by']}"
    if c is None:
        return f" ({how})" if how else ""
    return f" ({how + ', ' if how else ''}{round(c * 100)}% sure)"


def memory_lines(memories, first=None):
    lines = [(f"[{first + n}] " if first else "- ") + f"{clock(m['at'])}: {m['text']}" + sure(m) for n, m in enumerate(memories)]
    return "\n".join(lines) or "nothing"


TALK = "My talk with "
SURE = ((0.9, "certain"), (0.7, "fairly sure"), (0.5, "unsure"), (0.0, "doubtful"))
HOW = {"saw": "saw it", "heard": "heard it", "own": "own reckoning"}


def sure_word(confidence):
    if confidence is None:
        return None
    return next(word for floor, word in SURE if confidence >= floor)


def cited(game_id, shown, because, minute=None, said=""):
    """The memories a reaction says it rests on, by their numbers in its prompt, as the app shows them: never text the
    NPC wrote, only what its mind holds, with who told it, when and how sure it is."""
    world, out = store.store(game_id), []
    numbers = [int(x) if isinstance(x, int) and not isinstance(x, bool) else int(re.sub(r"\D", "", x) or 0) if isinstance(x, str) else 0 for x in listed(because)]
    for n in dict.fromkeys(numbers):
        if not 1 <= n <= len(shown) or len(out) == 3:
            continue
        m = shown[n - 1]
        if minute is not None and m["at"] >= minute:
            continue
        if m["text"].startswith(TALK):
            m = plain_telling(m, shown, said, {x["memory"] for x in out})
        teller = None
        if m.get("told_by") == "player":
            teller = "you"
        elif m.get("told_by"):
            found = rows(world, NAME, id=m["told_by"])
            teller = found[0]["name"] if found else m["told_by"]
        out.append({
            "memory": m.get("memory"), "text": m["text"], "source": m.get("source"), "told_by": m.get("told_by"), "teller": teller,
            "confidence": m.get("confidence"), "sure": sure_word(m.get("confidence")), "at": m["at"], "time": clock(m["at"]),
        })
    return out


def plain_telling(talk, shown, said, taken):
    heard = set(re.findall(r"[a-z]{4,}", str(said).lower()))
    same = [m for m in shown if m.get("told_by") == talk.get("told_by") and m["at"] == talk["at"]
            and not m["text"].startswith(TALK) and m.get("memory") not in taken]
    return max(same, key=lambda m: len(heard & set(re.findall(r"[a-z]{4,}", m["text"].lower()))), default=talk)


def short(text, limit=240):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def why_line(label, because):
    parts = []
    for m in because:
        how = f"{'overheard from' if m['source'] == 'overheard' else 'told by'} {m['teller']}" if m["teller"] else HOW.get(m["source"])
        parts.append(f'"{short(m["text"])}" (' + ", ".join(x for x in (how, m["time"], m["sure"]) if x) + ")")
    return f"{label} remembers " + "; and ".join(parts) if parts else ""


def task_line(task):
    """A task as the NPC reads it: when is plain words said at a moment, so the moment goes with it ("tomorrow, said day 10, 18:00")."""
    at = task.pop("at", None)
    if at is not None:
        task["set"] = clock(at)
    return task


def words_of(text):
    return set(re.findall(r"\w+", str(text).lower()))


def repeats(m, chosen):
    """A memory that says nearly what a chosen one says (same things, more than half the same words), or a third from one
    teller on one day: overheard chatter and the talk recorded twice must not fill every slot."""
    mine, day = words_of(m["text"]), (m["told_by"], m["at"] // 1440)
    same_teller = 0
    for c in chosen:
        if m["told_by"] and (c["told_by"], c["at"] // 1440) == day:
            same_teller += 1
        theirs = words_of(c["text"])
        if set(m["about"]) == set(c["about"]) and mine and theirs and len(mine & theirs) / len(mine | theirs) > 0.5:
            return True
    return same_teller >= 2


SIMILAR_FLOOR = 0.15
SIMILAR_SHARE = 0.6
SIMILAR_WEIGHT = 1.0


def rank(mind, concerned, n, recent=4, cue=None, explain=False):
    """The memories an NPC is shown: those about the people and things concerned now or like what is happening now,
    then the newest others. Score = importance/10 + recency (halves each game day) + relevance (0.3 per concerned id
    the memory is ABOUT, at most 0.6) + 0.2 x confidence (1 when unrecorded) + 1.0 x vector similarity scaled to the best match to `cue`
    (engine/embed.py, Relate's vector index; 0 when EMBED_MODEL is off or fails). A memory enters the first list by
    being about someone concerned or by similarity: at least SIMILAR_FLOOR and at least SIMILAR_SHARE of the best match (models differ in how high a good cosine is, 0.25 for one, 0.8 for another). Near-duplicates are skipped. Returns
    (about, recent), rows with text, at, told_by, source and confidence (plus score and parts when `explain`)."""
    found = mind.execute(MEMORIES_ALL).data()
    if not found:
        return [], []
    now, wanted = max(m["at"] for m in found), set(concerned)
    sims = embed.similar(mind, cue)
    # the memory of the event that is the cue itself was written a moment ago and matches it almost word for word:
    # it must not set the bar for the older memories (found 9 Dec: it cut every related memory out)
    current = {m["id"] for m in found if m["at"] >= now}
    sims = {i: v for i, v in sims.items() if i not in current}
    best = max(sims.values(), default=0.0)
    cutoff = max(SIMILAR_FLOOR, SIMILAR_SHARE * best)
    sims = {i: v / best for i, v in sims.items() if v >= cutoff}  # 0 to 1 against the best match, so a model's cosine range does not matter

    def parts(m):
        return {
            "importance": (m["importance"] if m["importance"] is not None else 5) / 10,
            "recency": 0.5 ** (max(0, now - m["at"]) / 1440),
            "about": 0.3 * min(len(wanted & set(m["about"])), 2),
            "confidence": 0.2 * (m["confidence"] if m["confidence"] is not None else 1),
            "similar": SIMILAR_WEIGHT * sims.get(m["id"], 0.0),
        }

    def score(m):
        return sum(parts(m).values())

    def pick(pool, limit):
        chosen = []
        for m in pool:
            if len(chosen) < limit and not repeats(m, chosen):
                chosen.append(m)
        return chosen

    pool = (m for m in found if wanted & set(m["about"]) or m["id"] in sims)
    about = pick(sorted(pool, key=score, reverse=True), n)
    left = [m for m in found if m not in about]
    latest = pick(sorted(left, key=lambda m: m["at"], reverse=True), recent)
    keep = ("memory", "text", "at", "told_by", "source", "confidence")

    def row(m):
        out = {k: m[k] for k in keep}
        if explain:
            p = parts(m)
            out["score"], out["parts"] = score(m), {k: round(v, 2) for k, v in p.items() if v}
        return out

    return [row(m) for m in about], [row(m) for m in latest]


def mind_context(game_id, npc, concerned, cue=None):
    mind = mind_of(game_id, npc)
    for row in mind.execute(UNNAMED_TASKS).data():
        mind.execute(NAME_TASK, {"e": row["e"], "id": numbered(mind, "task")})
    about, recent = rank(mind, concerned, MEMORIES, cue=cue)
    return {
        "self": rows(mind, SELF)[0]["me"],
        "routine": [r["routine"] for r in rows(mind, ROUTINE)],
        "tasks": [task_line(r["task"]) for r in rows(mind, TASKS)],
        "people": [r["person"] for r in rows(mind, PEOPLE, ids=concerned)],
        "about": about,
        "recent": recent,
        "strongest": rows(mind, STRONGEST),
        "known": [f"{r['id']} ({r['name']})" for r in rows(mind, KNOWN)],
    }


def claim_for(event, npc, role):
    """What the player asserted in an event reaches only those who could hear it: the people addressed, anyone
    who took part, and, when it was not whispered, everyone who saw it. Everyone else gets the event without it, so
    a whispered rumour is not known to the whole room. `addressed` says whether it was said to this NPC."""
    if not event or not event.get("claim"):
        return event
    to = event.get("claim_to") or []
    addressed = not to or npc in to
    hears = role == "did" or (role == "saw" and (addressed or not event.get("private")))
    event = {k: v for k, v in event.items() if k not in ("claim_to", "private")}
    if not hears:
        event.pop("claim")
    event["addressed"] = addressed
    return event


def prepare(game_id, npc, role, event, minute):
    world = store.store(game_id)
    player = player_of(world)
    if event and role in ("did", "saw") and says_name(f"{event['name']} {event['description']}", player["name"]):
        learn_name(game_id, npc)
    if event and role == "contacted" and says_name((event.get("contact") or {}).get("says") or "", player["name"]):
        learn_name(game_id, npc)
    known_name = knows_name(game_id, npc)
    event = claim_for(event, npc, role)
    if event and not known_name:
        event = {**event, "name": mask(event["name"], player["name"]), "description": mask(event["description"], player["name"])}
        if event.get("claim"):
            event["claim"] = mask(event["claim"], player["name"])
    if event and role == "contacted":
        event = {**event, "contact": {**(event.get("contact") or {}), "from": player["name"] if known_name else stranger(player)}}
    known = {r["id"] for r in rows(world, PLAYER_KNOWS)}
    senses = rows(world, SENSES, id=npc)[0]
    for p in senses["people"]:
        if p["id"] == "player":
            p["name"] = player["name"] if known_name else stranger(player)
        else:
            p["known_to_player"] = p["id"] in known
    about = perceive(game_id, npc, senses, event, role, minute)
    cue = " ".join(str(event.get(k) or "") for k in ("name", "description", "claim")) if event else ""
    context = mind_context(game_id, npc, list(dict.fromkeys([p["id"] for p in senses["people"]] + about)), cue=cue)
    context["setting"] = rows(world, WORLD)[0]["setting"]
    context["player_knows_me"] = npc in known
    return senses, context, event


def remember(game_id, npc, does, says, to, minute):
    """What this NPC just did and said, kept on Self so its next prompt shows it: the last 3 `does` and the last 6
    lines spoken, each with when and to whom."""
    mind = mind_of(game_id, npc)
    me = rows(mind, SELF)[0]["me"]
    props = {}
    if does:
        props["lately"] = [*(me.get("lately") or []), does][-3:]
    if says:
        target = player_called(game_id, npc) if to == "player" else (to or "the room")
        props["said"] = [*(me.get("said") or []), f"{clock(minute)}, to {target}: {says}"][-6:]
    if props:
        mind.execute("MATCH (s:Self) SET s += $props", {"props": props})


def reflect_context(game_id, npc, concerned):
    context = mind_context(game_id, npc, concerned)
    context["setting"] = rows(store.store(game_id), WORLD)[0]["setting"]
    return context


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
    told = f"{event['name']}: {event['description']}" + (f"\nWhat was said: {event['claim']}" if event.get("claim") else "")
    if role == "heard":
        return (
            f"You heard this from {event['place_name']}, nearby: {told}\n"
            "The player cannot see you from there; only words you say to them (to: \"player\") reach them."
        )
    return f"You took part in this, just now: {told}" if role == "did" else f"You saw this happen here, just now: {told}"


def read_line(player, about):
    return (
        f"As it happened you felt {player}'s hand reach into your mind and follow what you believe about {about or 'it'} back "
        "through whoever told you. You know you were read; what you make of it is up to you."
    )


def reached_line(contact):
    by = contact.get("by")
    told = f"{contact.get('from')} reaches you {BY.get(by, BY['other'])}: \"{contact.get('says') or ''}\""
    reply = (
        "If you answer, your answer goes back by letter: write it as says, to: \"player\"."
        if by == "letter"
        else "If you answer, your words reach them the same way: say them to them (to: \"player\")."
    )
    return (
        f"{told}\nThey are not here with you; you cannot see them or where they are. {reply} "
        "You cannot hand them anything or touch anything where they are: whatever you do happens where you are."
    )


def react_one(owner, game_id, npc, role, event, minute, changed, trace, purpose=None, difficulty="normal", language="English", length="normal"):
    try:
        senses, c, event = owner.call(prepare, game_id, npc, role, event, minute)
        me = c["self"]
        looks = senses["you"].get("looks") or senses["you"].get("description") or ""
        label_rule = (
            f"The player knows you as {me['name']}: your label is \"{me['name']}\"."
            if c["player_knows_me"]
            else f"The player does not know your name: your label is a few words describing you by your looks ({looks}), like \"The lanky boy in the leather apron\"; never your name."
        )
        player = next((p["name"] for p in senses["people"] if p["id"] == "player"), "the player")
        sought = f"You came here to find {player} (id player), who is here now. Why: {purpose}"
        if role == "contacted":
            happening = reached_line(event.get("contact") or {})
        else:
            happening = sought if role == "approach" else event_line(event, role) + (f"\n{sought}" if purpose else "")
        if event and (event.get("read") or {}).get("who") == npc:
            happening += f"\n{read_line(player, event['read'].get('about'))}"
        system = fill(
            REACT_SYSTEM, name=me["name"], id=npc, setting=c["setting"], personality=me.get("personality") or "",
            voice=me.get("voice") or "", schema=store.MIND_SCHEMA,
        ) + stance(difficulty) + tongue(language) + measure(length)
        user = fill(
            REACT_USER, time=now(minute), event=happening,
            senses=json.dumps({k: senses[k] for k in ("place", "within", "people", "items", "exits", "you")}, indent=1),
            routine=json.dumps(c["routine"]), tasks=json.dumps(c["tasks"]), people=json.dumps(c["people"]),
            memories=memory_lines(c["about"], 1), recent=memory_lines(c["recent"], len(c["about"]) + 1), known="; ".join(c["known"]),
            lately="; ".join(me.get("lately") or []) or "nothing yet", said="\n".join(me.get("said") or []) or "nothing yet", label_rule=label_rule,
        )
        system += glossary(language, user)
        answer = think(owner, game_id, npc, [{"role": "system", "content": system}, {"role": "user", "content": user}], trace)
        world = owner.call(store.apply_edits, game_id, listed(answer.get("world")), changed)
        because = owner.call(cited, game_id, c["about"] + c["recent"], answer.get("because"), minute, f"{answer.get('says') or ''} {answer.get('does') or ''}")
        owner.call(
            remember, game_id, npc, str(answer.get("does") or "").strip(), spoken(answer.get("says")),
            answer.get("to") if isinstance(answer.get("to"), str) else None, minute,
        )
    except llm.LLMError as e:
        trace.append({"step": f"{npc} failed", "error": str(e)})
        return None
    trace.append({"step": f"{npc} world", **{k: world[k] for k in ("applied", "refused", "moves")}, "because": answer.get("because")})
    says = spoken(answer.get("says"))
    label = str(answer.get("label") or "").strip()
    if c["player_knows_me"] or not label or says_name(label, me["name"]):
        label = me["name"] if c["player_knows_me"] else (gist({"looks": looks}, 1)[:1].upper() + gist({"looks": looks}, 1)[1:] or "Someone")
    present = [p for p in senses["people"] if p["id"] != "player"] + [{"id": npc, "name": me["name"]}]
    return {
        "id": npc, "name": me["name"], "label": label, "role": role, "says": says,
        "to": answer.get("to") if isinstance(answer.get("to"), str) else None,
        "does": "" if world["refused"] else str(answer.get("does") or "").strip(), "about": ids(answer.get("about")),
        "named": [p["id"] for p in present if says_name(says, p["name"])],
        "refused": [r["reason"] for r in world["refused"]], "happening": happening, "because": because,
        "concerned": list(dict.fromkeys([p["id"] for p in c["people"]] + [p["id"] for p in senses["people"]])),
    }


def reflect(owner, game_id, job, trace):
    npc = job["id"]
    try:
        c = owner.call(reflect_context, game_id, npc, job["concerned"] + job["about"])
        me = c["self"]
        refused = f"What you tried that did not happen: {'; '.join(job['refused'])}" if job.get("refused") else ""
        answer = ask_json(
            fill(REFLECT_SYSTEM, name=me["name"], id=npc, setting=c["setting"], personality=me.get("personality") or "", voice=me.get("voice") or "")
            + stance(job.get("difficulty")),
            fill(
                REFLECT_USER, time=now(job["minute"]), event=job["happening"], says=job["says"] or "nothing", does=job["does"] or "nothing",
                refused=refused, routine=json.dumps(c["routine"]), tasks=json.dumps(c["tasks"]), people=json.dumps(c["people"]),
                memories=memory_lines(c["about"]), recent=memory_lines(c["recent"]), known="; ".join(c["known"]),
            ),
            trace, f"{npc} reflects",
        )
        mind = owner.call(apply_mind, game_id, npc, answer.get("mind"), job["minute"])
    except llm.LLMError as e:
        return {"id": npc, "error": str(e)}
    return {"id": npc, "mind": mind["applied"], "refused": mind["refused"]}


def overhear(game_id, reaction, positions, event, minute):
    speaker = reaction["id"]
    where = positions.get(speaker, {}).get("place")
    if not reaction["says"] or where is None:
        return []
    if reaction.get("to") == "player":
        mind_of(game_id, speaker).execute(SPOKE, {"minute": minute})
    named = says_name(reaction["says"], player_of(store.store(game_id))["name"])
    about = ([event["id"]] if event else []) + reaction["about"]
    hearers = [n for n, p in positions.items() if p["place"] == where and n != speaker and has_mind(game_id, n)]
    for hearer in hearers:
        if named:
            learn_name(game_id, hearer)
        to = player_called(game_id, hearer) if reaction.get("to") == "player" else positions.get(reaction.get("to"), {}).get("name")
        text = f"{reaction['name']} said" + (f" to {to}" if to else "") + f": \"{reaction['says']}\""
        hear(game_id, hearer, speaker, text, about, minute, {hearer: 5, None: 4}.get(reaction.get("to"), 3))
    return hearers


def react(game_id, noticed, event, changed=None, trace=None, difficulty="normal", language="English", length="normal"):
    trace = [] if trace is None else trace
    noticed = {npc: role for npc, role in (noticed or {}).items() if has_mind(game_id, npc)} if event else {}
    pending = load_pending(game_id)
    save_pending(game_id, reflect=pending["reflect"])
    world = store.store(game_id)
    positions = {r["id"]: r for r in rows(world, POSITIONS)}
    here = positions.get("player", {}).get("place")
    purposes = {m["from"]: m["purpose"] for m in pending["approaches"] if positions.get(m["from"], {}).get("place") == here}
    if not noticed:
        return []
    minute = event["at"] if event else rows(world, WORLD)[0]["minute"]
    if event:
        event = {**event, "place_name": next((p["place_name"] for p in positions.values() if p["place"] == event["place"]), event["place"])}
    owner = Owner()
    tasks = [
        lambda npc=npc, role=role: react_one(owner, game_id, npc, role, event, minute, changed, trace, purposes.get(npc), difficulty, language, length)
        for npc, role in noticed.items()
    ]
    reactions = [r for r in owner.run(tasks) if r]
    for r in reactions:
        r["heard_by"] = overhear(game_id, r, positions, event, minute)
    jobs = [{k: r[k] for k in ("id", "says", "does", "about", "refused", "happening", "concerned")} | {"minute": minute, "difficulty": difficulty} for r in reactions]
    save_pending(game_id, reflect=pending["reflect"] + jobs)
    log(game_id, {"kind": "reactions", "minute": minute, "time": now(minute), "event": event and event["id"], "difficulty": difficulty, "reactions": reactions})
    return [{k: r[k] for k in ("id", "name", "label", "role", "says", "to", "does", "named", "refused", "because")} for r in reactions]


def brief(game_id, npc):
    status = rows(store.store(game_id), STATUS, id=npc)[0]
    c = mind_context(game_id, npc, ["player"])
    player = c["people"][0] if c["people"] else None
    return {
        "id": npc, "name": c["self"]["name"], "personality": c["self"].get("personality"), "at": status["at"],
        "holds": status["holds"], "routine": c["routine"], "tasks": c["tasks"], "feels": c["strongest"], "said_lately": c["self"].get("said") or [],
        "remembers": memory_lines(c["recent"]).splitlines(), "calls_the_player": player_called(game_id, npc),
        **({"last_spoke_to_player": clock(c["self"]["spoke_to_player"])} if c["self"].get("spoke_to_player") is not None else {}),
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
        "also_on_their_mind": memory_lines(c["recent"]).splitlines(), "said_lately": me.get("said") or [],
    }
    return block, c["known"]


def settle(game_id, m, scene, minute, changed=None):
    a, b = m["from"], m["with"]
    names = {x["id"]: x["name"] for x in m["people"]}
    lines = [x | {"says": spoken(x.get("says"))} for x in listed(scene.get("exchange")) if isinstance(x, dict) and x.get("who") in (a, b)]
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
    refused = [r["reason"] for r in world["refused"]]
    told = "\n".join(f"{names[x['who']]}: " + " ".join(filter(None, [x.get("does") and f"({x['does']})", x.get("says") and f'"{x["says"]}"'])) for x in lines)
    about = list(dict.fromkeys([event_id, *(i for x in lines for i in ids(x.get("about")))]))
    if any(says_name(x["says"], player_of(store.store(game_id))["name"]) for x in lines):
        for x in (a, b, *bystanders):
            learn_name(game_id, x)
    for x, other in ((a, b), (b, a)):
        mine = " ".join(l["says"] for l in lines if l["who"] == x and l["says"])
        if mine:
            remember(game_id, x, "", mine, other, minute)
    if any(x["says"] for x in lines):
        for x, other in ((a, b), (b, a)):
            hear(game_id, x, other, f"{TALK}{names[other]}:\n{told}", about, minute)
    for speaker, other in ((a, b), (b, a)):
        said = [x for x in lines if x["who"] == speaker and str(x.get("says") or "").strip()]
        if not said:
            continue
        words = " ".join(f"\"{str(x['says']).strip()}\"" for x in said)
        heard_about = [event_id, *(i for x in said for i in ids(x.get("about")))]
        for bystander in bystanders:
            if has_mind(game_id, bystander):
                hear(game_id, bystander, speaker, f"I overheard {names[speaker]} say to {names[other]}: {words}", heard_about, minute, 3, overheard=True)
    opened = {a: f"You went to find {names[b]} at {m['place_name']}: {m['purpose']}", b: f"{names[a]} came to talk to you at {m['place_name']}."}
    reflect = [
        {
            "id": x, "says": " ".join(l["says"] for l in lines if l["who"] == x and l["says"]),
            "does": "; ".join(str(l["does"]) for l in lines if l["who"] == x and l.get("does")),
            "about": about, "refused": refused, "concerned": [other], "minute": minute,
            "happening": f"{opened[x]}\nWhat was said and done:\n{told}",
        }
        for x, other in ((a, b), (b, a))
    ]
    return {
        "from": a, "with": b, "names": names, "place": m["place"], "purpose": m["purpose"], "event": event_id, "exchange": lines, "summary": summary,
        "bystanders": bystanders, "refused": refused, "reflect": reflect,
    }


def meet(owner, game_id, m, minute, setting, trace, changed=None, difficulty="normal", language="English", length="normal"):
    a, b = m["from"], m["with"]
    try:
        (first, known_a), (second, known_b) = owner.call(lambda: [person(game_id, a, b), person(game_id, b, a)])
        m["people"] = [first, second]
        place = m["place_name"] = owner.call(lambda: rows(store.store(game_id), store.NODE, id=m["place"])[0]["props"]["name"])
        user = fill(
            MEETING_USER, time=now(minute), place=place, opener=f"{first['name']} started it. {m['purpose']}",
            known="; ".join(dict.fromkeys(known_a + known_b)), first=json.dumps(first, indent=1), second=json.dumps(second, indent=1),
        )
        system = fill(MEETING_SYSTEM, setting=setting) + stance(difficulty, own=False) + tongue(language, scene=True) + glossary(language, user)
        scene = ask_json(system + measure(length, scene=True), user, trace, f"meeting {a} {b}", effort="low")
        settled = owner.call(settle, game_id, m, scene, minute, changed)
        for job in settled["reflect"]:
            job["difficulty"] = difficulty
        return settled
    except llm.LLMError as e:
        return {"from": a, "with": b, "error": str(e)}


def pick(meetings, npcs, positions, cap, chosen=None, minute=None):
    player = positions.get("player", {}).get("place")
    chosen = [] if chosen is None else chosen
    busy, noted = {x for m in chosen for x in (m["from"], m["with"])} - {"player"}, []
    for m in listed(meetings):
        m = mapping(m)
        a, b = (x if isinstance(x, str) else None for x in (m.get("from"), m.get("with")))
        together = a in positions and b in positions and positions[a]["place"] == positions[b]["place"]
        ok = a in npcs and (b in npcs or b == "player") and a != b and together and a not in busy and b not in busy
        if ok and len(chosen) < cap:
            place = positions[a]["place"]
            meeting = {"from": a, "with": b, "purpose": str(m.get("purpose") or ""), "place": place, "here": place == player}
            if minute is not None:
                meeting.update(minute=minute, bystanders=[x for x, r in positions.items() if r["place"] == place and x not in (a, b)])
            chosen.append(meeting)
            busy |= {a, b} - {"player"}
        else:
            noted.append(m)
    return chosen, noted


def meanwhile(game_id, minutes, reacted, difficulty="normal", language="English", length="normal"):
    store.open_game(game_id)
    try:
        owner, trace = Owner(), []
        jobs = load_pending(game_id)["reflect"]
        tasks = [lambda j=j: reflect(owner, game_id, j, trace) for j in jobs]
        results = owner.run(tasks + [lambda: run_meanwhile(game_id, minutes, set(reacted or []), owner=owner, difficulty=difficulty, language=language, length=length)])
        entry = results[-1] or {}
        later = [job for scene in entry.get("meetings", []) for job in scene.pop("reflect", [])]
        save_pending(game_id, approaches=entry.get("waiting", []), reflect=later)
        if jobs:
            log(game_id, {"kind": "reflections", "minute": jobs[0]["minute"], "reflections": results[:-1], "seconds": seconds(trace, "reflects")})
        return entry
    finally:
        store.close_game(game_id)


def seconds(trace, word=""):
    return [{"step": t["step"], "seconds": t["seconds"], "tokens": t.get("tokens")} for t in trace if "seconds" in t and word in t["step"]]


def approach(owner, game_id, m, minute, trace, difficulty="normal", language="English", length="normal"):
    said = react_one(owner, game_id, m["from"], "approach", None, minute, None, trace, m["purpose"], difficulty, language, length)
    if not said:
        return None
    positions = owner.call(lambda: {r["id"]: r for r in rows(store.store(game_id), POSITIONS)})
    said["heard_by"] = owner.call(overhear, game_id, said, positions, None, minute)
    said["place"] = positions.get(m["from"], {}).get("place")
    job = {k: said[k] for k in ("id", "says", "does", "about", "refused", "happening", "concerned")} | {"minute": minute, "difficulty": difficulty}
    said["reflected"] = reflect(owner, game_id, job, trace)
    return said


def player_doing(game_id, since):
    path = store.SAVES / game_id / "turns.jsonl"
    turns = [json.loads(line) for line in path.read_text().splitlines()[-3:]] if path.exists() else []
    told = [
        (f'"{t["prompt"]}"' if t.get("prompt") else "(meanwhile)") + f' ({t.get("time")}): {str(t.get("narration") or "")[:400]}'
        for t in turns if t.get("minute", since + 1) > since
    ]
    return " / ".join(told) or "nothing of note"


def run_meanwhile(game_id, minutes, reacted, owner=None, difficulty="normal", language="English", length="normal"):
    call = owner.call if owner else lambda fn, *args: fn(*args)
    w = call(lambda: rows(store.store(game_id), WORLD)[0])
    end = w["minute"]
    last = w["last"] if w["last"] is not None else end - minutes
    if end - last < MEANWHILE_EVERY:
        call(lambda: store.store(game_id).execute(MEANWHILE_AT, {"minute": last}))
        return None
    size = max(MEANWHILE_STEP, -(-(end - last) // MEANWHILE_STEPS))
    marks = list(range(last + size, end, size)) + [end]
    extra = {"owner": owner} if owner else {}
    if stance(difficulty):
        extra["difficulty"] = difficulty
    if tongue(language):
        extra["language"] = language
    if measure(length):
        extra["length"] = length
    return meanwhile_steps(game_id, w, last, marks, reacted, **extra)


def plan_inputs(game_id, w, last, marks, reacted):
    world = store.store(game_id)
    end = marks[-1]
    positions = {r["id"]: r for r in rows(world, POSITIONS)}
    npcs = [n for n in store.open_game(game_id) if n not in reacted and n in positions]
    entry = {"kind": "meanwhile", "from": last, "minute": end, "time": now(end), "npcs": npcs, "mode": MEANWHILE_MODE}
    if not npcs or MEANWHILE_MODE == "solo":
        return {"entry": entry, "npcs": npcs}
    player = positions.get("player", {"place": "nowhere", "name": "the player"})
    user = fill(
        MEANWHILE_USER, start=now(last), end=now(end), minutes=end - last, marks="; ".join(now(m) for m in marks),
        places="; ".join(f"{p['id']} ({p['name']}, {p['kind']})" for p in rows(world, PLACES)),
        routes="; ".join(
            f"{r['a']} - {r['b']} {r['minutes']}" + (f" (locked, key {r['key'] or 'none'})" if r["locked"] else "") for r in rows(world, ROUTES)
        ),
        items="; ".join(f"{i['id']} ({i['name']}) " + (f"held by {i['held_by']}" if i["held_by"] else f"at {i['at']}") + (", hidden" if i["hidden"] else "") for i in rows(world, ITEMS)),
        player=player["place"], doing=mask(player_doing(game_id, last), player["name"], "the player"),
        people=json.dumps([brief(game_id, n) for n in npcs], indent=1),
    )
    return {"entry": entry, "npcs": npcs, "user": user}


def sightings(game_id, minute):
    world = store.store(game_id)
    for r in rows(world, POSITIONS):
        if has_mind(game_id, r["id"]):
            senses = rows(world, SENSES, id=r["id"])[0]
            see(game_id, r["id"], senses["place"]["id"], senses["people"], minute)


def apply_steps(game_id, plan, npcs, marks, cap):
    world = store.store(game_id)
    steps = [mapping(x) for x in listed(plan.get("steps"))] or [plan]
    chosen, noted, refused, done = [], [], [], []
    for i, minute in enumerate(marks):
        step = steps[i] if i < len(steps) else {}
        applied = store.apply_edits(game_id, listed(step.get("edits")))
        minds = {n: apply_mind(game_id, n, e, minute) for n, e in mapping(step.get("minds")).items() if n in npcs}
        positions = {r["id"]: r for r in rows(world, POSITIONS)}
        meetings = [mapping(m) for m in listed(step.get("meetings"))]
        late = [m for m in meetings if m.get("with") == "player" and m.get("from") in npcs and too_soon(game_id, m["from"], minute)]
        noted += [m | {"why": "spoke to the player too lately"} for m in late]
        noted += pick([m for m in meetings if m not in late], npcs, positions, cap, chosen, minute)[1]
        sightings(game_id, minute)
        refused += applied["refused"] + [r for x in minds.values() for r in x["refused"]]
        done.append({"time": now(minute), "applied": applied["applied"], "moves": applied["moves"], "minds": {n: x["applied"] for n, x in minds.items()}})
    return done, refused, chosen, noted


def solo_inputs(game_id, w, last, marks, npcs, difficulty="normal"):
    world, end = store.store(game_id), marks[-1]
    positions = {r["id"]: r for r in rows(world, POSITIONS)}
    player = positions.get("player", {"place": "nowhere", "name": "the player"})
    common = dict(
        start=now(last), end=now(end), minutes=end - last, marks="; ".join(now(m) for m in marks),
        places="; ".join(f"{p['id']} ({p['name']}, {p['kind']})" for p in rows(world, PLACES)),
        routes="; ".join(
            f"{r['a']} - {r['b']} {r['minutes']}" + (f" (locked, key {r['key'] or 'none'})" if r["locked"] else "") for r in rows(world, ROUTES)
        ),
        player=player["place"],
    )
    doing = player_doing(game_id, last)
    items = rows(world, ITEMS)
    prompts = {}
    for npc in npcs:
        me = brief(game_id, npc)
        known = {r["id"] for r in rows(mind_of(game_id, npc), KNOWN)}
        mine = [i for i in items if not i["hidden"] or i["held_by"] == npc or i["id"] in known]
        prompts[npc] = (
            fill(SOLO_SYSTEM, name=me["name"], id=npc, setting=w["setting"]) + stance(difficulty),
            fill(
                SOLO_USER, me=json.dumps(me, indent=1), **common, player_name=me["calls_the_player"],
                doing=doing if knows_name(game_id, npc) else mask(doing, player["name"]),
                items="; ".join(f"{i['id']} ({i['name']}) " + (f"held by {i['held_by']}" if i["held_by"] else f"at {i['at']}") + (", hidden" if i["hidden"] else "") for i in mine),
            ),
        )
    return prompts


def solo_plan(npc, prompt, trace):
    try:
        return ask_json(prompt[0], prompt[1], trace, f"{npc} plans", effort="low")
    except llm.LLMError as e:
        return {"error": str(e)}


def apply_solo(game_id, plans, npcs, marks, cap):
    world = store.store(game_id)
    names = {r["id"]: r["name"] for r in rows(world, POSITIONS)}
    chosen, noted, refused, done = [], [], [], []
    for i, minute in enumerate(marks):
        step_applied, step_moves, minds, seeks = [], [], {}, []
        for npc in npcs:
            steps = [mapping(x) for x in listed(mapping(plans.get(npc)).get("steps"))]
            step = steps[i] if i < len(steps) else {}
            result = store.apply_edits(game_id, listed(step.get("edits")))
            step_applied += result["applied"]
            step_moves += result["moves"]
            refused += result["refused"]
            minds[npc] = apply_mind(game_id, npc, step.get("tasks"), minute)
            refused += minds[npc]["refused"]
            seek = mapping(step.get("seek"))
            if isinstance(seek.get("who"), str) and seek["who"] != npc:
                seeks.append((npc, seek))
        meetings = []
        for npc, seek in seeks:
            positions = {r["id"]: r for r in rows(world, POSITIONS)}
            who = seek["who"]
            if who not in positions:
                continue
            if who == "player" and too_soon(game_id, npc, minute):
                noted.append({"from": npc, "with": who, "purpose": seek.get("purpose"), "why": "spoke to the player too lately"})
                continue
            if positions[npc]["place"] != positions[who]["place"]:
                result = store.apply_edits(game_id, [{"link": {"from": npc, "type": "AT", "to": positions[who]["place"]}}])
                step_applied += result["applied"]
                step_moves += result["moves"]
                refused += result["refused"]
            sought = player_called(game_id, npc) if who == "player" else names.get(who, who)
            meetings.append({"from": npc, "with": who, "purpose": f"{names[npc]} looks for {sought}: {seek.get('purpose') or ''}"})
        positions = {r["id"]: r for r in rows(world, POSITIONS)}
        noted += pick(meetings, npcs, positions, cap, chosen, minute)[1]
        sightings(game_id, minute)
        done.append({"time": now(minute), "applied": step_applied, "moves": step_moves, "minds": {n: x["applied"] for n, x in minds.items() if x["applied"]}})
    return done, refused, chosen, noted


def finish_meanwhile(game_id, entry):
    if "steps" not in entry:
        sightings(game_id, entry["minute"])
    store.store(game_id).execute(MEANWHILE_AT, {"minute": entry["minute"]})
    log(game_id, entry)


def meanwhile_steps(game_id, w, last, marks, reacted, owner=None, difficulty="normal", language="English", length="normal"):
    owner, trace = owner or Owner(), []
    inputs = owner.call(plan_inputs, game_id, w, last, marks, reacted)
    entry, npcs = inputs["entry"], inputs["npcs"]
    entry["difficulty"] = difficulty
    try:
        if npcs:
            cap = MAX_MEETINGS + len(marks) - 1
            if MEANWHILE_MODE == "solo":
                prompts = owner.call(solo_inputs, game_id, w, last, marks, npcs, difficulty)
                plans = dict(zip(npcs, owner.spread([lambda n=n: solo_plan(n, prompts[n], trace) for n in npcs])))
                done, refused, chosen, noted = owner.call(apply_solo, game_id, plans, npcs, marks, cap)
                plan = {"summary": {n: mapping(plans[n]).get("summary") or mapping(plans[n]).get("error") for n in npcs}}
            else:
                plan = ask_json(
                    fill(MEANWHILE_SYSTEM, setting=w["setting"], max=cap) + stance(difficulty, own=False), inputs["user"], trace, "meanwhile", effort="low"
                )
                done, refused, chosen, noted = owner.call(apply_steps, game_id, plan, npcs, marks, cap)
            played = [m for m in chosen if m["with"] != "player"]
            approaches = [m for m in chosen if m["with"] == "player"]
            results = owner.spread(
                [lambda m=m: meet(owner, game_id, m, m["minute"], w["setting"], trace, difficulty=difficulty, language=language, length=length) for m in played]
                + [lambda m=m: approach(owner, game_id, m, m["minute"], trace, difficulty, language, length) for m in approaches]
            )
            scenes, spoken = results[: len(played)], results[len(played) :]
            witnessed = [(m, s) for m, s in zip(played, scenes) if m["here"] and "exchange" in s]
            tags = owner.call(labels, game_id, {x["who"] for _, s in witnessed for x in s["exchange"]})
            seen = [
                {
                    "place": s["place"], "minute": m["minute"], "time": now(m["minute"]),
                    "lines": [{"id": x["who"], "name": s["names"][x["who"]], **tags.get(x["who"], {}), "says": x.get("says"), "does": x.get("does")} for x in s["exchange"]],
                }
                for m, s in witnessed
            ] + [
                {"place": a["place"], "minute": m["minute"], "time": now(m["minute"]), "lines": [{k: a[k] for k in ("id", "name", "label", "says", "to", "does", "named", "because") if k in a}]}
                for m, a in zip(approaches, spoken) if a
            ]
            entry.update(
                summary=plan.get("summary"), steps=done, moves=[m for d in done for m in d["moves"]], refused=refused,
                meetings=scenes, approaches=[a for a in spoken if a], seen=seen, waiting=approaches, noted=noted, seconds=seconds(trace),
            )
    except llm.LLMError as e:
        entry["error"] = str(e)
    owner.call(finish_meanwhile, game_id, entry)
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
