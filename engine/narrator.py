import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from string import Template

from engine import llm, store
from engine.generate import clock

HISTORY_TURNS = 5
MAX_STEPS = 8
MAX_MINUTES = 1440
FIX_STEPS = 3
PICTURE_CHARS = 950
PICTURE_PEOPLE = 3
PICTURE_MOST = 4
COUNTS = {1: "one", 2: "two", 3: "three", 4: "four"}
SPOTS = {1: [""], 2: ["on the left", "on the right"], 3: ["on the left", "in the centre", "on the right"],
         4: ["on the far left", "centre left", "centre right", "on the far right"]}
OPEN_KINDS = {"street", "square", "road", "lane", "alley", "yard", "court", "dock", "quay", "pier", "wharf", "wilds", "field", "garden", "walkway", "island", "beach", "shore", "path", "market", "plaza"}
PICTURE_TRIMS = ((5, 3, 4, 2), (4, 3, 3, 1), (4, 2, 2, 0), (3, 2, 1, 0), (3, 1, 0, 0), (2, 1, 0, 0), (1, 1, 0, 0))

SURROUNDINGS = """
MATCH (w:World), (me:Player)-[:AT]->(here:Place)
RETURN w.minute AS minute, w.setting + coalesce('\nLaws of this world: ' + w.laws, '') AS setting, w.art_style AS art_style,
  me {.*, carries: [(me)-[:HAS]->(i:Item) | i {.*}],
    ties: [(me)-[r]-(x) WHERE NOT type(r) IN ['AT', 'HAS', 'INVOLVED_IN', 'VISITED'] | {type: type(r), with: x.id, outgoing: startNode(r) = me, props: properties(r)}]} AS player,
  here {.*} AS place,
  [p = (here)-[:IN*]->(up:Place) | up {.*, depth: length(p)}] AS within,
  [(c:Character)-[:AT]->(here) WHERE c <> me | c {.*, known: exists((me)-[:KNOWS]->(c)), carries: [(c)-[:HAS]->(i:Item) | i {.*}]}] AS people,
  [(i:Item)-[:AT]->(here) | i {.*}] AS items,
  [(here)-[r:LEADS_TO]-(x:Place) | {id: x.id, name: x.name, minutes: r.minutes, door: r.door, locked: r.locked, key: r.key, way: r.way}] AS exits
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
NEARBY = """
MATCH (me:Player)-[:AT]->(here:Place)-[r:LEADS_TO]-(p:Place)
RETURN p.id AS id, p.name AS name, p.description AS description, r.minutes AS minutes, r.door AS door, r.locked AS locked, r.way AS way,
  [(c:Character)-[:AT]->(p) | c {.id, .name, .looks, .powers, known: exists((me)-[:KNOWS]->(c)), carries: [(c)-[:HAS]->(i:Item) WHERE NOT coalesce(i.hidden, false) | i.id]}] AS people,
  [(i:Item)-[:AT]->(p) | i {.id, .name, .hidden}] AS items
ORDER BY minutes
"""
MAP_ONLY = ("map_x", "map_y")
CHANNELS = ("call", "message", "letter", "radio", "other")
CHANNEL_NOUNS = {"call": "call", "message": "message", "letter": "letter", "radio": "radio call", "other": "message"}
MAX_DELAY = 10080
MINDS = "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id AS id, c.name AS name ORDER BY id"
LEVELS = ("easy", "normal", "hard")
DIFFICULTY = {
    "easy": """
- This game is played on easy. Lean toward yes: a plan that could plausibly work does, a risky try usually comes off, and a setback is small. Extras you play are friendly and willing, believe the player unless something plainly contradicts them, and help when asked. Add a place the player heads for whenever it could plausibly exist in this setting. This world's laws still hold on easy: no power, device or spell it has not given, no move without a route, no locked door opened without its key or a tool, time passes as it must, and nothing appears from nowhere.""",
    "hard": """
- This game is played on hard. Be strict: a plan works only if it truly would, here and now, with what the player has and knows; a risky try often fails or costs something (a wound, a lost item, coins, being seen), and consequences last. Extras you play are wary and busy and look after themselves: they help only for a reason or a price, and doubt what they are told. Add a place the player heads for only when it would certainly exist in this setting.""",
}
READ_EVERY = 1440
READING = """
- The player has a power of reading (trace_power): laying a hand on someone here, they follow one thing that person believes back through the minds, teller by teller, to whoever first knew it. $ready When the player uses it on someone here with a mind of their own (extra false), add to the answer "read": {"who": "their id", "about": "what the player asks after, a few words", "ids": ["ids of the people, items or events it concerns"]}. outcome tells only that the player lays a hand on them and reaches into what they believe, and that they feel it: never what is seen, which the engine adds from their mind. Give an event too, with them in others_did: being read is notable. On someone not here, an extra, or while the power is spent, possible is false and outcome says why."""
CONTEXT_ONLY = ("known", "extra", "carries", "depth", "ties")
KNOWN = "MATCH (:Player)-[:KNOWS]->(c:Character) RETURN c.id AS id"
ADVANCE_CLOCK = "MATCH (w:World) SET w.minute = w.minute + $minutes RETURN w.minute AS minute"

RESOLVE_SYSTEM = """You are the narrator of a narrative game. The player types anything they want to do; you decide what really happens and give the edits that make the world graph match it. You do not write the story text in this step.

Setting: $setting

$schema

How to resolve the action:
- Everything about the player's surroundings is given below: their place, who and what is one exit away, and every other place people can stand in with its walking minutes from here by the shortest route (null: the player cannot get there; locked_door, when given, is the locked door in the way, which the player can walk up to but not through without its key; no locked_door means there is no route at all). The player's ties (who they know, owe, work for, where they live) are in player.ties. For a move, or an action in a place one exit away, you need not look anything up: the narration sees the new place afterwards. If you need more (someone further off, who owns what, what lies in a place you act on further away), look it up: reply with only {"query": "one read-only Cypher statement"} and the next message gives you the rows. Ask one query per reply, only when you need it. Never guess an id.
- What is one exit away is for your judgement only. The player sees into a neighbouring place only when their action lets them (through an open way, a window, a door they open) and hears only what is loud enough to carry. outcome tells only what the player does, sees and hears: people elsewhere appear in it only as far as the player perceives them (a voice through the door, a face at the window), never what they are doing out of the player's sight. The story is written from outcome alone.
- Decide what is possible in this world, for this character, here and now. The world's own laws decide it: the setting (and the laws of this world, when given) says what exists and what can be done, whether that is the plain physics of our world, magic, technology far beyond ours or the powers of gods. Hold every world to its own laws as firmly as ours holds to physics. A power works as the world says, for whoever has it (their powers, with its limits), within its limits and at its cost; nobody gains a power, a device or a spell the world has not given them. Where the world says nothing, it works like ours: nobody flies, opens a locked box or a locked door without a key or a tool, or reaches a place on the map that has no route. A way of travel the laws allow (a god's flight, a portal, a ship's jump, a power that carries someone from place to place) counts as a route: link LEADS_TO from here to there with the minutes it takes and way, how one travels it and who can ("the god's flight; gods only"), so the map stays true; a route with a way is for those it names, not for walking. If the action is impossible under these laws or makes no sense, set possible to false, give no edits, and say why in outcome.
- The map is not the whole world. When the player heads for a place that is not on it but that the setting clearly implies (the harbour of a port town, the baker's in a market town, the upstairs rooms of an inn), add it rather than refuse: create the Place with id, name, description, looks, kind, and enclosed: true when it has walls; link it IN the place it belongs to; link LEADS_TO from the place it would really open off, with minutes that fit the walking times already on the map (and door if it has one); then move the player there. Never contradict the map: if a place of that kind is already on it, use that one, and never join places the map keeps apart with a shortcut.
- Do what the player typed and no more. Move the player only where their words take them. The player does not know where anyone is: if someone they speak to or act on in person is not here, set possible to false and say they are not here; never walk the player to them. Reaching someone at a distance is different (see below).
- Ordinary trade at the usual price with someone whose trade it is (ale or a bed from the innkeeper, a loaf from the baker) simply happens: resolve all of it, goods and coins. What needs someone's goodwill (a favour, a loan, credit, an odd deal, a secret) waits for their answer: resolve only the asking, and they answer after you. That holds only for people with minds of their own; extras and anyone else without a mind you play, and you decide their goodwill yourself.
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
- Except extras: people with extra: true have no mind of their own (passers-by, anyone you create). You play them: decide what they say and do and put it in outcome, their words in quotes. A Character you create is an extra.
- Reaching someone who is not here: a call, a text or chat message, a letter, a radio message, a messenger, whatever this setting has and the player has the means for (no phones in a world without them; a letter needs something to write on and someone or something to carry it). It reaches them wherever they are, so it is possible although they are not here: give contact. People with minds of their own are listed below; they answer for themselves after you, so resolve only the reaching and never write their reply. Anyone else (family or a firm from the player's background, the police, a shop, an extra) has no mind: you play them, and their reply goes in outcome, their words in quotes, in character, from what the world and the player's background say about them. If such a person will matter again, create them as a Character (name, description, looks), link them AT where they are (a new Place with no route when it is far off), and give their id in contact. A line still open from the last turns (the player is still on the phone, still chatting) needs no new call: whatever the player says or asks now goes down it, as a new contact to the same person, and a question like "what does he say?" gets the answer (theirs, or yours for someone without a mind), never another description of the player waiting. A call, a chat or a radio talk is answered at once (delay 0). A letter, a messenger or anything slow takes the time it really takes there and back, given as delay in minutes: outcome says only that it is sent, and for someone without a mind write their reply now in contact.reply; it reaches the player when the delay has passed. Replies on their way are listed below with when they arrive: when that time falls within this action, outcome says the reply arrives (its words are added after you, so do not write them); before then it has not come.
- minutes: how long the action takes, your estimate, travel included; a route's minutes are walking time, and the engine never counts less than the walk. At most 1440 (one day): a longer wait or journey stops after a day, and the player decides again.
- event: when the action is notable, people would remember it or talk about it (talking to someone, a theft, a fight, a gift, a deal, a threat, a loud noise). Looking around, walking, waiting and thinking are not: then event is null. A short wait is an event only in the middle of an exchange, when someone here has just been asked, ordered or accused and has not answered or acted yet: then the event is the player waiting on them ("the stable boy waits for Zeus's answer"), so the people here carry on from what was just said. Never create Event nodes yourself; the engine records the event with who saw and heard it. In the event's name and description, refer to the player by role or looks ("the pedlar"), never by name, unless the player says their name aloud in this action.$difficulty

When you know enough, reply with the answer, one JSON object only, no prose:
{"possible": true, "outcome": "what really happened as the player perceives it, plain facts, one to three sentences", "edits": [], "minutes": 5, "contact": null,
 "event": {"name": "short title", "description": "what happened, as a witness would see and hear it, without the content of anything the player asserted", "claim": null, "claim_to": [], "private": false, "loud": false, "others_did": ["ids of other characters who took part"], "about": ["ids of items, places or groups it concerned"],
   "place": "id of where it happened: where the player starts or ends up", "after": 0}}
event.claim: when the player tells someone something, accuses, boasts, claims to be or know something, passes on a rumour or lies, put what they asserted here in one plain sentence, third person, the player by role or looks ("a pedlar says a traveller told her the miller cuts the flour with chalk"), and keep it out of the description, which says only that they said it ("the pedlar murmurs something to the innkeeper"). Null when nothing was asserted. Questions, orders and plain trade are not claims. event.claim_to: ids of the people addressed (empty when said to the whole room). event.private: true when only those addressed can hear it (whispered, said low).
event.after: minutes into the action when the notable part happened: 0 when it happens first (paying, then sleeping all night), the walking minutes when it happens on arrival.
contact: when the player reaches someone who is not here, {"who": "their id, or null when they are not in the graph", "name": "who they are to the player (Dad, the hire firm)", "by": "call, message (a text or chat), letter (anything written and carried: a note, a letter, a telegram), radio, or other", "says": "the player's words to them, as they hear or read them", "delay": 0, "reply": "only for someone without a mind and a delay above 0: their reply"}; otherwise null. A contact is always notable: give an event too, at the player's place, as people there would see and hear it. The words of a contact go in contact.says, not in event.claim: people near the player hear only what the player says aloud on a call, never what they write or type."""

RESOLVE_USER = """Now: $time.

The last turns:
$history

The player and their surroundings:
$surroundings

One exit away (for your judgement only; the player does not see into these places unless their action lets them):
$nearby

Other places, walking minutes from here:
$places

People with minds of their own, wherever they are (they answer for themselves; ids for contact):
$minds

Replies on their way to the player: $replies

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
Where the player is now:
$surroundings

Write:
- narration: $size, second person, present tense: what the player does and what they now see. The people who noticed answer after you in their own lines, so never tell what they say or do in reply, and do not say that the player waits for an answer. Add nothing beyond what really happened. If the action failed, say so plainly. Tell only what happens and what the player sees and hears: no bookkeeping (coins left, what is still in whose keeping), nothing that did not happen, no rules or engine. Never reveal a hidden thing the player has not found. People with known: false are strangers to the player: never name them; describe them by their looks ("a lanky boy in a leather apron"). Words said in what really happened by extras (extra: true) or by someone the player reached at a distance go in the narration as their own line, Label: "words"; for someone at a distance the label says how they are heard ("Dad, on the phone", "The hire firm, by message").
- learned: ids of the strangers whose name was said or shown to the player in what really happened (an extra giving their name, a name the player read); empty if none.
- frame: one line for an illustrator, what is happening in the picture right now, seen from outside: who is doing what. Call the player $player. Only visible things; no time of day, no style.$language

{"narration": "...", "learned": [], "frame": "..."}"""

SCENE_USER = """Setting: $setting
Now: $time.
The player's last turn: "$prompt"
$told

While that time passed, at the player's place, $place:
$changes
Said and done in front of the player, numbered, in order: $lines
Where the player is now:
$surroundings

Write what the player witnessed, told right after their last turn:
- narration: $size, second person, present tense: who comes or goes and what the player notices, leading into the lines; do not list who is still there. If the player was asleep, only what wakes them or what they find on waking. Leave the words out: they follow in lines. Add nothing beyond what is given here. People with known: false are strangers to the player: never name them; describe them by their looks.
- lines: one per numbered line, in order: {"n": its number, "label": "who speaks", "does": "what they do, or empty"}. label is their name, or for a stranger a short description by looks ("The lanky boy"); once their name has been said in front of the player, use the name. does is one short sentence in this story's voice: present tense, the player is "you", strangers described and not named. Their words are printed after it exactly as they said them, so never repeat or change them.
- learned: ids of the strangers whose name was said in front of the player here; empty if none.
- frame: one line for an illustrator, what is happening in the picture right now, seen from outside: who is doing what. Call the player $player. Only visible things; no time of day, no style.$language

{"narration": "...", "lines": [], "learned": [], "frame": "..."}"""
SIZES = {
    "short": ("one or two short sentences, 30 words at most", "one short sentence, 20 words at most"),
    "normal": ("2 to 4 sentences", "1 to 3 sentences"),
    "rich": ("4 to 7 sentences of fuller prose, with the sights, sounds and smells of the moment", "2 to 5 sentences of fuller prose"),
}
IN_LANGUAGE = {
    "narrate": "\n- Write narration, and the words of extras, in {language}. Keep people's names exactly as they are, and translate the names of places into {language}. frame stays in English.",
    "scene": "\n- Write narration, and each line's label and does, in {language}. Keep people's names exactly as they are, and translate the names of places into {language}. frame stays in English.",
}
PHRASES = {
    "comes_over": "{label} comes over {from_place}.",
    "voice_known": "{name}, {from_place}",
    "voice_man": "A man's voice {from_place}",
    "voice_woman": "A woman's voice {from_place}",
    "voice_boy": "A boy's voice {from_place}",
    "voice_girl": "A girl's voice {from_place}",
    "voice": "A voice {from_place}",
    "from_nearby": "from nearby",
    "someone": "Someone",
    "stranger": "The stranger",
    "reached": "{name}, {by}",
    "by_call": "on the phone",
    "by_message": "by message",
    "by_letter": "in a letter",
    "by_radio": "on the radio",
    "by_other": "from afar",
    "in_mind": "In {name}'s mind",
    "trail_ends": "The trail ends with {name}, who has nothing more on it.",
    "trail_loops": "The trail comes back round to {name}.",
}
PHRASES_USER = """Translate into $language, for the story text of a narrative game:
- phrases: keep each key, and keep every {placeholder} exactly as written.
- places: for each place name, how it reads in a story in that language: name, the translated name; from, the phrase for coming from that place, with whatever article or case the language needs (in English, "from Bracken Woods").
Reply with one JSON object only: {"phrases": {the same keys}, "places": {"name as given": {"name": "translated name", "from": "from that place"}}}.
$todo"""
PLACE_NAMES = "MATCH (p:Place) RETURN p.name AS name"
TITLES = {"The", "Old", "Young", "Mr", "Mrs", "Miss", "Master", "Mistress", "Brother", "Sister", "Father", "Mother", "Widow", "Captain"}
WHERE = "MATCH (c:Character)-[:AT]->(p:Place) WHERE c.id IN $ids RETURN c.id AS id, c.looks AS looks, p.id AS place, p.name AS place_name"
NAMES = "MATCH (c:Character) WHERE NOT c:Player RETURN c.id AS id, c.name AS name"

_meanwhile = {}
_scenes = {}
_phrases = {}
_place_names = {}


def fill(template, **values):
    return Template(template).substitute(values)


def daypart(minute):
    hour = minute % 1440 // 60
    return next(name for end, name in ((5, "night"), (7, "dawn"), (12, "morning"), (14, "midday"), (17, "afternoon"), (19, "dusk"), (22, "evening"), (24, "night")) if hour < end)


def now(minute):
    return f"{clock(minute)}, {daypart(minute)}"


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "event"


def has_mind(game_id, character):
    return (store.SAVES / game_id / "npcs" / f"{character}.rl").exists()


def surroundings(game_id):
    scene = store.plain(store.store(game_id).execute(SURROUNDINGS).data()[0])
    for c in scene["people"]:
        c["extra"] = not has_mind(game_id, c["id"])
    for p in [scene["place"], *scene["within"]]:
        for key in MAP_ONLY:
            p.pop(key, None)
    return scene


def nearby(game_id):
    places = store.plain(store.store(game_id).execute(NEARBY).data())
    for p in places:
        for c in p["people"]:
            c["extra"] = not has_mind(game_id, c["id"])
    return places


def clean(edits):
    for edit in edits if isinstance(edits, list) else []:
        body = edit.get("create") or (edit.get("update") or {}).get("set") if isinstance(edit, dict) else None
        if isinstance(body, dict):
            for key in CONTEXT_ONLY:
                body.pop(key, None)
    return edits


def turns_file(game_id):
    return store.SAVES / game_id / "turns.jsonl"


def history(game_id):
    path = turns_file(game_id)
    lines = path.read_text().splitlines()[-HISTORY_TURNS:] if path.exists() else []
    turns = [json.loads(line) for line in lines]
    told = (f"> {t['prompt']}\n{t['narration']}" if "prompt" in t else f"(while that time passed) {t['narration']}" for t in turns)
    return "\n".join(told) or "none, this is the first turn"


def last_turn(game_id):
    path = turns_file(game_id)
    turns = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return next((t for t in reversed(turns) if "prompt" in t), {"prompt": "", "narration": ""})


def ask_json(system, user, trace, label, effort=None):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for attempt in (1, 2):
        start = time.time()
        message, usage = llm.chat(messages, json_mode=True, effort=effort)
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


def resolve(game_id, prompt, before, changed, trace, level="normal"):
    system = fill(RESOLVE_SYSTEM, setting=before["setting"], schema=store.schema_text(game_id), difficulty=DIFFICULTY.get(level, "") + reading_rule(before))
    user = fill(
        RESOLVE_USER, time=now(before["minute"]), history=history(game_id),
        surroundings=json.dumps(before, indent=1), prompt=prompt, nearby=json.dumps(nearby(game_id), indent=1),
        places=json.dumps(store.plain(store.store(game_id).execute(MAP).data())), minds=json.dumps(minds(game_id)), replies=on_the_way(game_id),
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    plan = answer(game_id, messages, trace, "resolve", MAX_STEPS)
    if not plan.get("possible", True):
        return plan, [], []
    done = apply(game_id, clean(plan.get("edits")), changed, trace, "edits")
    moves, refused = done["moves"], done["refused"]
    if refused:
        lines = "\n".join(f"{json.dumps(r['edit'])}\n  refused: {r['reason']}" for r in refused)
        messages.append({"role": "user", "content": fill(FIX, refused=lines)})
        try:
            fix = answer(game_id, messages, trace, "fix", FIX_STEPS)
            done = apply(game_id, clean(fix.get("edits")), changed, trace, "fixed edits")
            moves, refused = moves + done["moves"], done["refused"]
        except llm.LLMError as e:
            trace.append({"step": "fix failed", "error": str(e)})
    return plan, [r["reason"] for r in refused], moves


def ready_at(player):
    last = player.get("traced_at")
    return None if not isinstance(last, (int, float)) or isinstance(last, bool) else last + READ_EVERY


def reading_rule(before):
    player = before["player"]
    if player.get("trace_power") is not True:
        return ""
    back = ready_at(player)
    ready = (
        "It is ready now; it works once a day."
        if back is None or back <= before["minute"]
        else f"It was used at {now(back - READ_EVERY)} and comes back at {now(back)}: until then it fails."
    )
    return fill(READING, ready=ready)


def belief(game_id, who, about, ids):
    from engine import npcs

    words = {w for w in npcs.words_of(about) if len(w) > 3}
    wanted = {x for x in ids if isinstance(x, str)} - {who}
    best = None
    for m in npcs.mind_of(game_id, who).execute(npcs.MEMORIES_ALL).data():
        if npcs.OWN_ACT.match(str(m["text"])):
            continue
        shared = len(wanted & set(m["about"]))
        overlap = len(words & {w for w in npcs.words_of(m["text"]) if len(w) > 3}) / max(1, len(words))
        if not shared and not overlap:
            continue
        key = (shared + 2 * overlap + (0.5 if m["told_by"] else 0) + (m["importance"] or 5) / 20 - (1 if len(str(m["text"])) > 300 else 0), m["at"])
        if best is None or key > best[0]:
            best = (key, m)
    return best[1] if best else None


def reading(game_id, plan, here, minute, trace):
    """The player's power of reading: who they read and the chain behind what that person believes about what was
    asked, from engine/trace.py over the minds, never written by the model. Returns (vision, why not)."""
    from engine import trace as rumour

    read = plan.get("read")
    if not plan.get("possible", True) or not isinstance(read, dict) or not read.get("who"):
        return None, None
    player, who = here["player"], read["who"]
    if player.get("trace_power") is not True:
        return None, "the player has no such power"
    back = ready_at(player)
    if back is not None and back > minute:
        return None, f"the power is spent until {now(back)}"
    person = next((c for c in here["people"] if c["id"] == who), None)
    if person is None or not has_mind(game_id, who):
        return None, "there is nobody here to read by that name"
    about = str(read.get("about") or "").strip()
    found = belief(game_id, who, about, read.get("ids") if isinstance(read.get("ids"), list) else [])
    if found is None:
        return {"npc": who, "name": person["name"], "about": about, "memory": None, "hops": []}, None
    hops = rumour.trace(game_id, who, found["memory"])[::-1]
    trace.append({"step": "read", "who": who, "about": about, "memory": found["memory"], "hops": len(hops)})
    return {"npc": who, "name": person["name"], "about": about, "memory": found["memory"], "hops": hops}, None


def vision_lines(vision, known, people, words=PHRASES):
    from engine import npcs

    lines = []
    for hop in vision["hops"]:
        clause = (people.get(hop["npc"]) or "stranger").split(",")[0].strip()
        label = hop["name"] if hop["npc"] in known or hop["npc"] == "player" else words["stranger"] if words is not PHRASES else "the " + clause[:1].lower() + clause[1:]
        if hop["text"]:
            lines.append(f'{words["in_mind"].format(name=label)}: "{npcs.short(hop["text"])}"')
        elif hop["match"] in ("none", "loop"):
            lines.append(words["trail_ends" if hop["match"] == "none" else "trail_loops"].format(name=label))
    return lines


def minds(game_id):
    ids = [p.stem for p in (store.SAVES / game_id / "npcs").glob("*.rl")]
    return store.plain(store.store(game_id).execute(MINDS, {"ids": ids}).data())


def whole(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def reaching(game_id, plan):
    c = plan.get("contact")
    if not plan.get("possible", True) or not isinstance(c, dict):
        return None
    who = c.get("who") if isinstance(c.get("who"), str) and c.get("who") not in ("", "player") else None
    return {
        "who": who, "mind": bool(who) and has_mind(game_id, who),
        "name": str(c.get("name") or who or "someone").strip(),
        "by": c.get("by") if c.get("by") in CHANNELS else "other",
        "says": str(c.get("says") or "").strip(),
        "delay": min(MAX_DELAY, max(0, whole(c.get("delay")))),
        "reply": str(c.get("reply") or "").strip(),
    }


def replies_file(game_id):
    return store.SAVES / game_id / "replies.json"


def post(game_id, reply):
    path = replies_file(game_id)
    waiting = json.loads(path.read_text()) if path.exists() else []
    path.write_text(json.dumps(waiting + [reply]))


def on_the_way(game_id):
    path = replies_file(game_id)
    waiting = json.loads(path.read_text()) if path.exists() else []
    return json.dumps([{"from": r.get("name"), "by": r.get("by"), "arrives": now(r["due"])} for r in waiting]) if waiting else "none"


def arrivals(game_id, minute):
    path = replies_file(game_id)
    waiting = json.loads(path.read_text()) if path.exists() else []
    due = [r for r in waiting if r["due"] <= minute]
    if due:
        path.write_text(json.dumps([r for r in waiting if r["due"] > minute]))
    return due


def moment(plan, before, end_place, minutes):
    event = plan.get("event") if isinstance(plan.get("event"), dict) else {}
    place = event.get("place") if event.get("place") in (before["place"]["id"], end_place) else end_place
    try:
        after = min(max(int(event.get("after") or 0), 0), minutes)
    except (TypeError, ValueError):
        after = minutes
    return place, before["minute"] + after


def record_event(game_id, plan, place, minute, changed, trace, contact=None):
    event = plan.get("event")
    if contact and not (isinstance(event, dict) and event.get("name")):
        noun = CHANNEL_NOUNS[contact["by"]]
        event = {"name": f"A {noun} to {contact['name']}", "description": f"A {noun} to {contact['name']}."}
    if not plan.get("possible", True) or not isinstance(event, dict) or not event.get("name"):
        return None, {}
    loud = bool(event.get("loud"))
    seen = store.notices(game_id, place, loud)
    reached = contact["who"] if contact and contact["mind"] else None
    did = [c for c in event.get("others_did") or [] if isinstance(c, str) and c not in ("player", reached)]
    noticed = {c: "did" for c in did}
    noticed.update({c: "saw" for c in seen["saw"] if c not in noticed})
    if reached and reached not in noticed:
        noticed[reached] = "contacted"
    noticed.update({c: "heard" for c in seen["heard"] if c not in noticed})
    event_id = f"{slug(str(event['name']))}_{minute}"
    record = {"label": "Event", "id": event_id, "name": str(event["name"]), "description": str(event.get("description") or event["name"]), "at": minute}
    claim = str(event.get("claim") or "").strip()
    if claim:
        record["claim"] = claim
    edits = [
        {"create": record},
        {"link": {"from": event_id, "type": "AT", "to": place}},
        {"link": {"from": "player", "type": "INVOLVED_IN", "to": event_id, "set": {"role": "did"}}},
        *({"link": {"from": c, "type": "INVOLVED_IN", "to": event_id, "set": {"role": "did" if role == "contacted" else role}}} for c, role in noticed.items()),
        *({"link": {"from": event_id, "type": "ABOUT", "to": x}} for x in event.get("about") or [] if isinstance(x, str)),
    ]
    apply(game_id, edits, changed, trace, "event")
    if event_id not in changed["nodes"]:
        return None, {}
    linked = {e["source"] for e in changed["edges"] if e["type"] == "INVOLVED_IN" and e["target"] == event_id}
    noticed = {c: role for c, role in noticed.items() if c in linked}
    said = {"claim_to": [c for c in event.get("claim_to") or [] if isinstance(c, str)], "private": event.get("private") is True} if claim else {}
    if noticed.get(reached) == "contacted":
        said["contact"] = {k: contact[k] for k in ("by", "says")}
    return {k: v for k, v in record.items() if k != "label"} | {"place": place, "loud": loud} | said, noticed


def npc_reactions(game_id, noticed, event, changed=None, trace=None, level="normal", language="English", length="normal"):
    from engine import npcs

    return npcs.react(game_id, noticed, event, changed, trace, difficulty=level, language=language, length=length)


def passers_by(game_id, moves, start):
    from engine import npcs

    return npcs.passers_by(game_id, moves, start)


def meanwhile(game_id, minutes, reacted, level="normal", language="English", length="normal"):
    from engine import npcs

    return npcs.meanwhile(game_id, minutes, reacted, difficulty=level, language=language, length=length)


def speech(label, does, says):
    words = " ".join(str(says or "").split())
    return "\n".join(x for x in (does, f'{label}: "{words}"' if words else "") if x)


def name_words(names):
    return {w for name in names for w in re.findall(r"[A-Z][\w'-]{2,}", name or "") if w not in TITLES}


def mentions(text, words):
    return any(re.search(rf"\b{re.escape(w)}\b", text or "") for w in words)


def gender(looks):
    found = re.search(r"\b(man|woman|boy|girl)\b", (looks or "").split(",")[0].lower())
    return found.group(1) if found else None


def phrases(language, trace=None, places=()):
    if language == "English":
        return PHRASES
    missing = sorted({x for x in places if x and (language, x) not in _place_names})
    got = {}
    if language not in _phrases or missing:
        todo = {"phrases": {} if language in _phrases else PHRASES, "places": missing}
        try:
            got = ask_json(
                "You translate phrases for a narrative game. Reply with one JSON object only.",
                fill(PHRASES_USER, language=language, todo=json.dumps(todo, indent=1)), [] if trace is None else trace, "phrases", effort="low",
            )
        except llm.LLMError:
            got = {}
    if language in _phrases:
        words = _phrases[language]
    else:
        slots = lambda s: sorted(re.findall(r"\{\w+\}", s))
        told = got.get("phrases") if isinstance(got.get("phrases"), dict) else {}
        good = {k: v for k, v in told.items() if k in PHRASES and isinstance(v, str) and v.strip() and slots(v) == slots(PHRASES[k])}
        words = PHRASES | good
        if len(good) == len(PHRASES):
            _phrases[language] = words
    names = got.get("places") if isinstance(got.get("places"), dict) else {}
    for x in missing:
        got_place = names.get(x)
        if isinstance(got_place, dict) and all(isinstance(got_place.get(k), str) and got_place[k].strip() for k in ("name", "from")):
            _place_names[(language, x)] = {k: got_place[k].strip() for k in ("name", "from")}
    return words | {"place": {x: _place_names[(language, x)]["from"] for x in places if (language, x) in _place_names}}


def from_place(words, name):
    if not name:
        return words["from_nearby"]
    if words is PHRASES:
        return f"from {name}"
    return (words.get("place") or {}).get(name) or words["from_nearby"]


def perceived(game_id, reactions, start, event, here, known, words=PHRASES, contact=None):
    world = store.store(game_id)
    end = {r["id"]: r for r in world.execute(WHERE, {"ids": [r["id"] for r in reactions]}).data()}
    strangers = {r["id"]: r["name"] for r in world.execute(NAMES).data() if r["id"] not in known}
    unknown_words = name_words(strangers.values())
    lines, named, unseen, explained = [], [], [], []

    def explain(label, does, says):
        because = r.get("because") or []
        explained.append({
            "id": r["id"], "name": r["name"], "label": label, "says": " ".join(str(says or "").split()), "does": does or "",
            "why": because, "why_line": why_line(r["name"] if r["id"] in known else label, because),
        })

    for r in sorted(reactions, key=lambda r: r.get("role") != "contacted"):
        at, was = end.get(r["id"], {}), start.get(r["id"], {})
        if r.get("role") == "contacted":
            label = words["reached"].format(name=r["name"] if r["id"] in known else words["someone"], by=words["by_" + contact["by"]])
            if r.get("says"):
                lines.append({"line": speech(label, "", r["says"]), "name": r["name"]} if contact["delay"] else speech(label, "", r["says"]))
                named += [x for x in r.get("named") or [] if isinstance(x, str)]
                if not contact["delay"]:
                    explain(label, "", r["says"])
            continue
        stayed = was.get("place") in ((event or {}).get("place"), here)
        if stayed or at.get("place") == here:
            label = r.get("label") or ""
            if r["id"] in known:
                label = r["name"]
            elif not label or mentions(label, name_words([r["name"]])):
                label = "The " + (at.get("looks") or "stranger").split(",")[0].strip() if words is PHRASES else words["stranger"]
            does = "" if mentions(r.get("does"), unknown_words) else r.get("does")
            if not stayed:
                does = words["comes_over"].format(label=label, from_place=from_place(words, was.get("place_name")))
            lines.append(speech(label, does, r.get("says")))
            explain(label, does, r.get("says") if " ".join(str(r.get("says") or "").split()) else "")
        elif r.get("says") and r.get("to") == "player":
            who = gender(at.get("looks"))
            where = from_place(words, at.get("place_name"))
            label = words["voice_known"].format(name=r["name"], from_place=where) if r["id"] in known else words[f"voice_{who}" if who else "voice"].format(from_place=where)
            lines.append(speech(label, "", r["says"]))
            explain(label, "", r["says"])
        else:
            unseen.append(r["id"])
            continue
        if r.get("says"):
            named += [x for x in r.get("named") or [] if isinstance(x, str)]
    return lines, named, unseen, explained


def why_line(label, because):
    from engine import npcs

    return npcs.why_line(label, because)


def compose(narration, lines, reactions, known, words=PHRASES, explained=None):
    parts, shown = [narration], set()

    def explain(r, label, does):
        if explained is not None and "because" in r:
            explained.append({
                "id": r["id"], "name": r["name"], "label": label, "says": " ".join(str(r.get("says") or "").split()), "does": does,
                "why": r["because"], "why_line": why_line(label, r["because"]),
            })

    for line in lines if isinstance(lines, list) else []:
        n = line.get("n") if isinstance(line, dict) else None
        if not isinstance(n, int) or not 1 <= n <= len(reactions) or n in shown:
            continue
        shown.add(n)
        r = reactions[n - 1]
        parts.append(speech(str(line.get("label") or r.get("name")), str(line.get("does") or "").strip(), r.get("says")))
        explain(r, str(line.get("label") or r.get("name")), str(line.get("does") or "").strip())
    for n, r in enumerate(reactions, 1):
        if n not in shown:
            parts.append(speech(r.get("name") if r.get("id") in known else words["someone"], "", r.get("says")))
            explain(r, r.get("name") if r.get("id") in known else words["someone"], "")
    return "\n\n".join(p for p in parts if p)


def indoors(place, within):
    if place.get("enclosed") is not None:
        return place["enclosed"] is True
    kind = str(place.get("kind") or "").lower()
    if kind in ("room", "building"):
        return True
    if kind in OPEN_KINDS:
        return False
    return True if within and within[0].get("enclosed") is True else None


def image_prompt(scene, frame):
    def looks(x):
        return (x.get("looks") or x.get("description") or x["name"]).strip().rstrip(".")

    def clauses(x, n):
        return ", ".join(re.split(r"[,.;]\s+", looks(x))[:n]).strip()

    place, within = scene["place"], sorted(scene["within"], key=lambda p: p["depth"])
    side = {True: "Indoors, ", False: "Outdoors, ", None: ""}[indoors(place, within)]
    where = side + place["name"] + (f" in {within[0]['name']}" if within else "")
    def in_frame(c):
        words = {w for w in re.findall(r"[a-z]{4,}", clauses(c, 3).lower())}
        return (c["name"].split()[0] in frame) * 10 + sum(w in frame.lower() for w in words)

    others = sorted(scene["people"], key=in_frame, reverse=True)
    named = [c for c in others if c["name"].split()[0] in frame]
    people = [scene["player"], *others][:max(PICTURE_PEOPLE, min(1 + len(named), PICTURE_MOST))]
    shown = len(people)
    count = "each person shown once"
    if len(named) < shown:
        count = f"exactly {COUNTS[shown]} " + ("person, shown once" if shown == 1 else "people, each shown once")
    items = [i for i in scene["items"] if not i.get("hidden")]

    def build(per_person, per_place, item_count, held_count):
        def person(c, spot):
            held = [i["name"].lower() for i in c["carries"] if not i.get("hidden")][:held_count]
            told = clauses(c, per_person + 2 if c is scene["player"] else per_person)
            return f"{c['name']}{f' ({spot})' if spot else ''}: {told}" + (f", carrying {'; '.join(held)}" if held else "")

        parts = [
            scene.get("art_style"),
            f"Time of day: {daypart(scene['minute'])}",
            f"Happening: {frame}",
            f"People: {count}: " + " | ".join(person(c, spot) for c, spot in zip(people, SPOTS[shown])),
            f"Place: {where}: {clauses(place, per_place)}",
            "Items: " + "; ".join(clauses(i, 1) for i in items[:item_count]) if items[:item_count] else None,
        ]
        return ". ".join(p.rstrip(".") for p in parts if p) + "."

    options = [build(*trim) for trim in PICTURE_TRIMS]
    return next((p for p in options if len(p) <= PICTURE_CHARS), options[-1])


def place_glossary(language):
    return {x: v["name"] for (lang, x), v in dict(_place_names).items() if lang == language}


def in_language(kind, language, text="", places=()):
    if language == "English":
        return ""
    known = {x: _place_names[(language, x)]["name"] for x in places if x in text and (language, x) in _place_names}
    glossary = f" Use these names for places: {json.dumps(known, ensure_ascii=False)}." if known else ""
    return IN_LANGUAGE[kind].format(language=language) + glossary


def wait(game_id):
    pending = _meanwhile.pop(game_id, None)
    if pending:
        pending.join()
    return _scenes.pop(game_id, None)


def play_turn(game_id, prompt, trace=None, difficulty="normal", language="English", length="normal"):
    trace = [] if trace is None else trace
    level = str(difficulty or "normal").lower()
    level = level if level in LEVELS else "normal"
    language = " ".join(str(language or "").split())[:40]
    language = "English" if language.lower() in ("", "english") else language
    length = str(length or "normal").lower()
    length = length if length in SIZES else "normal"
    wait(game_id)
    store.open_game(game_id)
    try:
        result, noticed, present = turn(game_id, prompt, trace, level, language, length)
    finally:
        store.close_game(game_id)
    worker = threading.Thread(target=background, args=(game_id, result["minutes_passed"], list(noticed), present, level, language, length))
    worker.start()
    _meanwhile[game_id] = worker
    return result


def turn(game_id, prompt, trace, level="normal", language="English", length="normal"):
    changed = {"nodes": [], "edges": [], "removed": {"nodes": [], "edges": []}}
    before = surroundings(game_id)

    plan, refused, moves = resolve(game_id, prompt, before, changed, trace, level)
    walked = sum(m["minutes"] or 0 for m in moves if m["who"] == "player")
    minutes = max(walked, min(MAX_MINUTES, max(0, int(plan.get("minutes") or 0))))
    trace.append({"step": "passed", "seen": passers_by(game_id, moves, before["minute"])})
    minute = store.store(game_id).execute(ADVANCE_CLOCK, {"minutes": minutes}).data()[0]["minute"]
    here = surroundings(game_id)
    place, at = moment(plan, before, here["place"]["id"], minutes)
    vision, spent = reading(game_id, plan, here, at, trace)
    if spent:
        trace.append({"step": "read refused", "why": spent})
        plan = {**plan, "outcome": (plan.get("outcome") or "") + f" The power does not answer: {spent}.", "read": None}
    if vision:
        apply(game_id, [{"update": {"id": "player", "set": {"traced_at": at}}}], changed, trace, "read")
        event = plan.get("event") if isinstance(plan.get("event"), dict) and plan["event"].get("name") else {
            "name": f"A hand laid on {vision['name']}", "description": f"The player lays a hand on {vision['name']}, who goes still.", "place": place,
        }
        plan = {**plan, "event": {**event, "others_did": list(dict.fromkeys([*(event.get("others_did") or []), vision["npc"]]))}}
        plan["outcome"] = (plan.get("outcome") or "") + (
            " As the player's hand rests on them, a vision opens; what it shows is added after you from their minds: say only that it opens, never what it shows."
            if vision["hops"] else " The player reaches in, but they hold nothing on that."
        )
    contact = reaching(game_id, plan)
    if contact and contact["delay"] <= minute - at:
        contact["delay"] = 0
    event, noticed = record_event(game_id, plan, place, at, changed, trace, contact)
    if event and vision:
        event["read"] = {"who": vision["npc"], "about": vision["about"]}
    trace.append({"step": "noticed", "event": event, "noticed": noticed, "contact": contact})
    arrived = arrivals(game_id, minute)
    if arrived:
        trace.append({"step": "arrived", "replies": arrived})
    if contact and contact["delay"] and not contact["mind"] and contact["reply"]:
        post(game_id, {"due": at + contact["delay"], "name": contact["name"], "by": contact["by"], "reply": contact["reply"]})
    letters = "".join(
        f' A reply comes {PHRASES["by_" + r["by"]]} from {r["name"]}: "{r["reply"]}"' if r.get("reply") else f' A reply comes {PHRASES["by_" + r["by"]]} from {r["name"]}; its words follow after you.'
        for r in arrived if r.get("reply") or r.get("name")
    )
    told_plan = {**plan, "outcome": (plan.get("outcome") or "") + letters} if letters else plan

    world = store.store(game_id)
    known = {row["id"] for row in world.execute(KNOWN).data()}
    start = {r["id"]: r for r in world.execute(WHERE, {"ids": list(noticed)}).data()}
    places = [] if language == "English" else [r["name"] for r in world.execute(PLACE_NAMES).data()]
    with ThreadPoolExecutor(2) as pool:
        telling = pool.submit(narrate, prompt, told_plan, refused, here, minute, trace, language, length, places)
        wording = pool.submit(phrases, language, trace, places)
        reactions = npc_reactions(game_id, noticed, event, changed, trace, level, language, length) or []
        words = wording.result()
        try:
            told = telling.result()
        except llm.LLMError as e:
            trace.append({"step": "narrate failed", "error": str(e)})
            told = {"narration": told_plan.get("outcome") or "", "frame": prompt}
    after = surroundings(game_id)
    lines, named, unseen, explained = perceived(game_id, reactions, start, event, after["place"]["id"], known, words, contact)
    if vision:
        looks = {c["id"]: c.get("looks") for c in world.execute("MATCH (c:Character) RETURN c.id AS id, c.looks AS looks").data()}
        lines = vision_lines(vision, known, looks, words) + lines
    for later in [x for x in lines if isinstance(x, dict)]:
        post(game_id, {"due": at + contact["delay"], "line": later["line"], "name": later["name"], "by": contact["by"]})
    lines = [r["line"] for r in arrived if r.get("line")] + [x for x in lines if isinstance(x, str)]
    if unseen:
        trace.append({"step": "unseen", "ids": unseen})
    narration = "\n\n".join(x for x in [str(told.get("narration") or "").strip(), *lines] if x)
    met = {c["id"] for c in here["people"] + after["people"]} | {r.get("id") for r in reactions}
    learned = list(dict.fromkeys(x for x in [*(told.get("learned") or []), *named] if isinstance(x, str) and x in met and x not in known))
    apply(game_id, [{"link": {"from": "player", "type": "KNOWS", "to": x}} for x in learned], changed, trace, "learned")
    picture = image_prompt(after, str(told.get("frame") or prompt).strip())
    with turns_file(game_id).open("a") as f:
        line = {"prompt": prompt, "narration": narration, "image_prompt": picture, "minutes": minutes, "minute": minute, "time": now(minute), "reactions": explained}
        if vision:
            line["vision"] = vision
        f.write(json.dumps(line) + "\n")
    present = {c["id"]: c for c in after["people"]}
    result = {"narration": narration, "image_prompt": picture, "minutes_passed": minutes, "changed": unique(changed), "reactions": explained}
    if vision:
        result["vision"] = vision
    return result, noticed, present


def narrate(prompt, plan, refused, here, minute, trace, language="English", length="normal", places=()):
    seen = json.dumps(here, indent=1)
    return ask_json(
        NARRATE_SYSTEM,
        fill(
            NARRATE_USER, setting=here["setting"], time=now(minute), prompt=prompt,
            outcome=plan.get("outcome") or "nothing happened",
            refused="".join(f"\nThe engine refused: {r}." for r in refused),
            surroundings=seen, player=here["player"]["name"],
            size=SIZES[length][0], language=in_language("narrate", language, seen + (plan.get("outcome") or ""), places),
        ),
        trace, "narrate",
    )


def background(game_id, minutes, reacted, present, level="normal", language="English", length="normal"):
    entry = meanwhile(game_id, minutes, reacted, level, language, length)
    if entry and (entry.get("seen") or entry.get("moves")):
        scene = witnessed(game_id, entry, present, language, length)
        if scene:
            _scenes[game_id] = scene


def someone(c):
    return {"id": c["id"], "name": c["name"], "known": c.get("known"), "looks": c.get("looks") or c.get("description")}


def witnessed(game_id, entry, present, language="English", length="normal"):
    trace = []
    store.open_game(game_id)
    try:
        scene = surroundings(game_id)
        there = {c["id"] for c in scene["people"]}
        came = [someone(c) for c in scene["people"] if c["id"] not in present]
        left = [someone(c) for cid, c in present.items() if cid not in there]
        lines = [x | {"time": s.get("time")} for s in entry.get("seen") or [] for x in s.get("lines") or []]
        if not (came or left or lines):
            return None
        known = {row["id"] for row in store.store(game_id).execute(KNOWN).data()}
        scene_places = [] if language == "English" else [r["name"] for r in store.store(game_id).execute(PLACE_NAMES).data()]
        last = last_turn(game_id)
        changes = json.dumps({"came": came, "left": left}) if came or left else "nobody came or went"
        numbered = [{"n": n, "known": x.get("id") in known} | {k: x[k] for k in ("id", "name", "says", "to", "does", "time") if x.get(k)} for n, x in enumerate(lines, 1)]
        try:
            told = ask_json(
                NARRATE_SYSTEM,
                fill(
                    SCENE_USER, setting=scene["setting"], time=now(scene["minute"]), prompt=last["prompt"], told=last["narration"],
                    place=scene["place"]["name"], changes=changes, lines=json.dumps(numbered) if numbered else "nothing",
                    surroundings=json.dumps(scene, indent=1), player=scene["player"]["name"],
                    size=SIZES[length][1], language=in_language("scene", language, json.dumps(scene) + changes, list(scene_places)),
                ),
                trace, "scene",
            )
        except llm.LLMError as e:
            trace.append({"step": "scene failed", "error": str(e)})
            told = {}
        explained = []
        narration = compose(str(told.get("narration") or "").strip(), told.get("lines"), lines, known, phrases(language, trace), explained)
        if not narration:
            return None
        met = there | set(present) | {x.get("id") for x in lines}
        named = [n for x in lines if x.get("says") for n in x.get("named") or []]
        learned = list(dict.fromkeys(x for x in [*(told.get("learned") or []), *named] if isinstance(x, str) and x in met and x not in known))
        store.apply_edits(game_id, [{"link": {"from": "player", "type": "KNOWS", "to": x}} for x in learned])
        record = {
            "kind": "meanwhile", "narration": narration, "image_prompt": image_prompt(scene, str(told.get("frame") or "").strip()),
            "minute": scene["minute"], "time": now(scene["minute"]), "reactions": explained,
        }
        with turns_file(game_id).open("a") as f:
            f.write(json.dumps(record) + "\n")
        return record
    finally:
        store.close_game(game_id)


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
        sys.exit('usage: python -m engine.narrator <game_id> [--easy|--hard] ["prompt" ...]   (no prompts: type them, empty line ends)')
    game_id, prompts = sys.argv[1], sys.argv[2:]
    level = next((a[2:] for a in prompts if a in ("--easy", "--normal", "--hard")), "normal")
    prompts = [a for a in prompts if a not in ("--easy", "--normal", "--hard")]
    try:
        for prompt in prompts or iter(lambda: input("\n> "), ""):
            if prompts:
                print(f"\n> {prompt}")
            trace = []
            result = play_turn(game_id, prompt, trace, level)
            show_trace(trace)
            print(f"\n{result['narration']}\n")
            print(f"  minutes_passed: {result['minutes_passed']}")
            print(f"  image_prompt: {result['image_prompt']}")
            print(f"  changed: {json.dumps(result['changed'])}")
            scene = wait(game_id)
            if scene:
                print(f"\n  meanwhile, {scene['time']}:\n{scene['narration']}\n")
                print(f"  image_prompt: {scene['image_prompt']}")
    finally:
        wait(game_id)
        store.close_game(game_id)


if __name__ == "__main__":
    main()
