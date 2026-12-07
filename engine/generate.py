import argparse
import json
import re
import shutil
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from string import Template

from engine import llm, prompts, store

SIZES = {"small": 10, "medium": 25, "large": 50}
START_DAY = 10
PAST_DAYS = START_DAY - 1
RESERVED = {"world", "player"}
FIXED_TYPES = {"IN", "LEADS_TO", "AT", "HAS", "MEMBER_OF", "INVOLVED_IN"}
ROLES = {"did", "saw", "heard"}
SLUG = re.compile(r"[a-z0-9_]+")
CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
FREE_TYPE = re.compile(r"[A-Z][A-Z0-9_]*")
MEMORY = (
    "MATCH (x) WHERE x.id IN $about AND NOT x:Self "
    "WITH collect(x) AS xs "
    "CREATE (m:Memory {text: $text, at: $at, importance: $importance}) "
    "FOREACH (x IN xs | CREATE (m)-[:ABOUT]->(x)) "
    "WITH m MATCH (t:Character {id: $told_by}) CREATE (m)-[:TOLD_BY]->(t)"
)


class Bad(Exception):
    pass


def fill(template, **values):
    return Template(template).substitute(values)


def clock(minute):
    return f"day {minute // 1440 + 1}, {minute % 1440 // 60:02d}:{minute % 60:02d}"


def ask(label, prompt, check, timings):
    messages = [{"role": "system", "content": prompts.SYSTEM}, {"role": "user", "content": prompt}]
    start, tokens, errors = time.time(), 0, []
    for attempt in (1, 2):
        message, usage = llm.chat(messages, json_mode=True)
        tokens += usage.get("completion_tokens") or 0
        try:
            result = check(llm.parse_json(message.get("content")))
        except (Bad, ValueError) as e:
            errors.append(str(e))
        except KeyError as e:
            errors.append(f"missing field {e}")
        except (TypeError, AttributeError) as e:
            errors.append(f"a field has the wrong shape: {e}")
        else:
            timings.append({"stage": label, "seconds": time.time() - start, "tries": attempt, "tokens": tokens, "errors": errors})
            print(f"  {label}: {time.time() - start:.1f} s, try {attempt}", flush=True)
            return result
        messages += [
            {"role": "assistant", "content": message.get("content") or ""},
            {"role": "user", "content": fill(prompts.RETRY, error=errors[-1])},
        ]
    timings.append({"stage": label, "seconds": time.time() - start, "tries": 2, "tokens": tokens, "errors": errors})
    raise Bad(f"{label} failed its check twice: {errors[-1]}")


def unique(new_ids, taken, what):
    seen = set()
    for i in new_ids:
        if not isinstance(i, str) or not SLUG.fullmatch(i):
            raise Bad(f"{what} id {i!r} is not a lowercase slug")
        if i in taken or i in seen:
            raise Bad(f"id {i!r} is used twice or is reserved")
        seen.add(i)


def props(value):
    clean = {}
    for key, v in (value or {}).items():
        key = re.sub(r"[^a-z0-9_]+", "_", str(key).lower()).strip("_")
        if not key or key in ("id", "name", "description", "looks") or v is None:
            continue
        flat = isinstance(v, list) and len({type(x) for x in v}) <= 1 and all(isinstance(x, (str, int, float, bool)) for x in v)
        clean[key] = v if flat or isinstance(v, (str, int, float, bool)) else json.dumps(v)
    return clean


def looks(item, what):
    text = str(item.get("looks") or "").strip()
    if len(text) < 20:
        raise Bad(f"{what} {item.get('id')!r} needs looks: concrete visual facts, as detailed as you can")
    return text


def hhmm(value, what):
    match = CLOCK.fullmatch(str(value).strip())
    if not match or int(match[1]) > 24 or int(match[2]) > 59:
        raise Bad(f"{what} {value!r} is not a time like 08:00")
    return f"{int(match[1]):02d}:{match[2]}"


def covers(entry, now):
    if entry["from"] < entry["to"]:
        return entry["from"] <= now < entry["to"]
    return now >= entry["from"] or now < entry["to"]


def unit(value):
    return max(-1.0, min(1.0, float(value or 0)))


def minutes_into_day(hour):
    match = CLOCK.fullmatch(str(hour).strip())
    return int(match[1]) * 60 + int(match[2]) if match else int(float(hour or 0) * 60)


def minute_of(w, days_ago, hour, oldest=0):
    at = (START_DAY - 1 - int(days_ago or 0)) * 1440 + minutes_into_day(hour)
    return min(at, w["minute"] - 1) if oldest is None else max(oldest, min(at, w["minute"] - 1))


def ids(w):
    return {*w["places"], *w["characters"], *w["groups"], *w["items"], *w["events"]}


def kind_of(w, node_id):
    for key, label in (("characters", "Character"), ("places", "Place"), ("items", "Item"), ("events", "Event")):
        if node_id in w[key]:
            return label
    return None


def reach(start, links):
    seen, todo = {start}, [start]
    while todo:
        here = todo.pop()
        for link in links:
            for a, b in ((link["a"], link["b"]), (link["b"], link["a"])):
                if a == here and b not in seen:
                    seen.add(b)
                    todo.append(b)
    return seen


def yes(value):
    return value is True or str(value).strip().lower() in ("true", "yes", "1")


def above(by_id, place_id):
    out, up = [], by_id[place_id]["in"]
    while up is not None:
        out.append(up)
        up = by_id[up]["in"]
    return out


def walls(by_id, a, b):
    """The outer walls a route from a to b passes through: every enclosed place that holds one end and not the other,
    plus an end that is itself a building with no rooms (enclosed, standing in open ground). Rooms are inside their
    building's wall, so going from room to room passes none."""
    up_a, up_b = above(by_id, a), above(by_id, b)
    shared = {a, *up_a} & {b, *up_b}
    crossed = [x for x in up_a + up_b if x not in shared and by_id[x].get("enclosed")]
    for end in (a, b):
        parent = by_id[end]["in"]
        if end not in shared and by_id[end].get("enclosed") and not (parent and by_id[parent].get("enclosed")):
            crossed.append(end)
    return crossed


def node(item, **extra):
    row = {"id": item["id"], "name": str(item.get("name") or item["id"]), "description": str(item.get("description") or "")}
    if item.get("kind"):
        row["kind"] = str(item["kind"])
    return {**props(item.get("props")), **row, **extra}


def check_relations(rels, allowed):
    out = []
    for r in rels:
        kind = re.sub(r"[^A-Za-z0-9]+", "_", str(r["type"])).strip("_").upper()
        if not FREE_TYPE.fullmatch(kind) or kind in FIXED_TYPES:
            raise Bad(f"relation type {r['type']!r} must be a free UPPER_SNAKE_CASE type, not one of {sorted(FIXED_TYPES)}")
        for end in (r["from"], r["to"]):
            if end not in allowed:
                raise Bad(f"relation {r['from']} {kind} {r['to']}: {end!r} is not an id in the world")
        out.append({"a": r["from"], "b": r["to"], "type": kind, "props": props(r.get("props"))})
    return out


def check_places(target):
    def check(data):
        world, places = data["world"], data["places"]
        hour = int(world["hour"])
        if not 0 <= hour <= 23:
            raise Bad("world hour must be 0 to 23")
        if not target // 2 <= len(places) <= target * 2:
            raise Bad(f"{len(places)} places; make about {target}")
        unique([p["id"] for p in places], RESERVED, "place")
        art_style = str(world.get("art_style") or "").strip()
        if not art_style:
            raise Bad("world needs art_style: the look of every picture in the game")
        by_id = {p["id"]: node(p, looks=looks(p, "place"), **{"in": p.get("in")}) for p in places}
        for p in places:
            if p.get("enclosed") is not None:
                by_id[p["id"]]["enclosed"] = yes(p["enclosed"])
        for p in by_id.values():
            if p["in"] is not None and p["in"] not in by_id:
                raise Bad(f"place {p['id']} is in {p['in']!r}, which is not a place")
            seen, up = set(), p["id"]
            while up is not None:
                if up in seen:
                    raise Bad(f"places {sorted(seen)} are inside each other in a loop")
                seen.add(up)
                up = by_id[up]["in"]
        parents = {p["in"] for p in by_id.values()}
        unsure = sorted(i for i in parents - {None} if by_id[i]["in"] is not None and "enclosed" not in by_id[i])
        if unsure:
            raise Bad(f"say enclosed true or false for {', '.join(unsure)}: every place with places inside it, except the top place")
        links, pairs, keys = [], set(), {}
        for r in data["routes"]:
            a, b = r["from"], r["to"]
            for end in (a, b):
                if end not in by_id:
                    raise Bad(f"route {a} -> {b}: {end!r} is not a place")
            if a == b:
                raise Bad(f"route from {a} to itself")
            for end in (a, b):
                if end in parents and by_id[end].get("enclosed"):
                    raise Bad(f"route {a} - {b} ends at {end}, which has rooms inside it; the route goes to the room you enter it by")
            crossed = walls(by_id, a, b)
            if len(crossed) > 1:
                raise Bad(
                    f"route {a} - {b} goes through the walls of {' and '.join(crossed)}; a route passes through one outer wall at most: "
                    "from just outside a building into the room you enter it by. Two buildings connect over the street, yard or ground between them"
                )
            if frozenset((a, b)) in pairs:
                continue
            pairs.add(frozenset((a, b)))
            route = {"minutes": max(1, int(r.get("minutes") or 1))}
            if r.get("door"):
                route["door"] = str(r["door"])
            if yes(r.get("locked")):
                route["locked"] = True
            if r.get("key"):
                key = str(r["key"])
                if not SLUG.fullmatch(key) or key in by_id or key in RESERVED:
                    raise Bad(f"route {a} - {b}: key {key!r} must be a new lowercase slug for the key item, not a place id")
                route["key"] = key
                keys.setdefault(key, []).append(f"{a} - {b}" + (f" ({route['door']})" if "door" in route else ""))
            if route.get("locked") and "door" not in route:
                raise Bad(f"route {a} - {b} is locked but has no door: say what closes it")
            links.append({"a": a, "b": b, "props": route})
        standing = list(dict.fromkeys([i for i in by_id if i not in parents] + [end for l in links for end in (l["a"], l["b"])]))
        reached = reach(standing[0], links)
        cut_off = [i for i in standing if i not in reached]
        if cut_off:
            raise Bad(f"no route from {standing[0]} to {', '.join(cut_off)}; every place with nothing inside it must be reachable over routes")
        return {
            "name": str(world["name"]),
            "slug": str(world.get("slug") or world["name"]),
            "description": str(world.get("description") or ""),
            "art_style": art_style,
            "minute": (START_DAY - 1) * 1440 + hour * 60,
            "places": by_id,
            "routes": links,
            "keys": keys,
            "standing": standing,
        }

    return check


def check_people(w, npcs):
    def check(data):
        chars, groups, items = data["characters"], data.get("groups") or [], data.get("items") or []
        if len(chars) != npcs:
            raise Bad(f"{len(chars)} characters; make exactly {npcs}")
        unique([x["id"] for x in chars + groups + items], ids(w) | RESERVED, "character, group or item")
        missing = [k for k in w["keys"] if k not in {i["id"] for i in items}]
        if missing:
            raise Bad(f"the map's locks need these key items: {', '.join(missing)}; add each as an item with exactly that id")
        people = {c["id"]: node(c, looks=looks(c, "character"), at=c["at"]) for c in chars}
        for c in people.values():
            if c["at"] not in w["standing"]:
                raise Bad(f"{c['id']} is at {c['at']!r}, which is not a place people can stand in")
        for g in groups:
            for member in g.get("members") or []:
                if member not in people:
                    raise Bad(f"group {g['id']}: member {member!r} is not a character")
        for i in items:
            at, held = i.get("at"), i.get("held_by")
            if (at is None) == (held is None):
                raise Bad(f"item {i['id']} needs exactly one of at and held_by")
            if at is not None and at not in w["standing"]:
                raise Bad(f"item {i['id']} is at {at!r}, which is not a place people can stand in")
            if held is not None and held not in people:
                raise Bad(f"item {i['id']} is held by {held!r}, which is not a character")
        allowed = ids(w) | set(people) | {x["id"] for x in groups + items}
        return {
            "characters": people,
            "groups": {g["id"]: {**node(g), "members": list(dict.fromkeys(g.get("members") or []))} for g in groups},
            "items": {i["id"]: node(i, looks=looks(i, "item"), at=i.get("at"), held_by=i.get("held_by")) for i in items},
            "relations": check_relations(data.get("relations") or [], allowed),
        }

    return check


def check_events(w, count):
    def check(data):
        events = data["events"]
        if not max(2, count // 2) <= len(events) <= count * 2:
            raise Bad(f"{len(events)} events; make about {count}")
        unique([e["id"] for e in events], ids(w) | RESERVED, "event")
        known = ids(w) | {e["id"] for e in events}
        out = {}
        for e in events:
            if e["place"] not in w["places"]:
                raise Bad(f"event {e['id']} is at {e['place']!r}, which is not a place")
            involved = {}
            for x in e["involved"]:
                role = str(x["role"]).lower()
                if x["who"] not in w["characters"]:
                    raise Bad(f"event {e['id']}: {x['who']!r} is not a character")
                if role not in ROLES:
                    raise Bad(f"event {e['id']}: role {x['role']!r} must be did, saw or heard")
                involved.setdefault(x["who"], role)
            if not involved:
                raise Bad(f"event {e['id']} has nobody involved")
            for target in e.get("about") or []:
                if target not in known:
                    raise Bad(f"event {e['id']} is about {target!r}, which is not an id in the world")
            at = minute_of(w, e.get("days_ago"), e.get("hour"))
            out[e["id"]] = {**node(e, at=at), "place": e["place"], "involved": involved, "about": list(e.get("about") or [])}
        return out

    return check


def check_mind(w, npc):
    def check(data):
        others = set(w["characters"]) - {npc}
        mine = {e for e, event in w["events"].items() if npc in event["involved"]}
        people = []
        for p in data.get("people") or []:
            if p["id"] not in others:
                raise Bad(f"people: {p['id']!r} is not another character")
            people.append({"id": p["id"], "view": str(p.get("view") or ""), "trust": unit(p.get("trust")), "liking": unit(p.get("liking"))})
        memories, remembered = [], set()
        for m in data["memories"]:
            event, told_by = m.get("event"), m.get("told_by")
            if told_by is not None and told_by not in others:
                raise Bad(f"memory {m['text']!r:.60}: told_by {told_by!r} is not another character")
            if event is not None:
                if event not in w["events"]:
                    raise Bad(f"memory {m['text']!r:.60}: {event!r} is not an event")
                if event not in mine and told_by is None:
                    raise Bad(f"{npc} took no part in {event}; that memory needs told_by, the character who told them")
                if event not in mine and told_by not in w["events"][event]["involved"]:
                    who = ", ".join(w["events"][event]["involved"])
                    raise Bad(f"memory of {event}: told_by {told_by!r} took no part in it; the teller must be one of {who}")
                remembered.add(event)
                at = w["events"][event]["at"]
            else:
                at = minute_of(w, m.get("days_ago"), m.get("hour"), oldest=None)
            about = [t for t in dict.fromkeys([*(m.get("about") or []), *([event] if event else [])]) if t != npc and kind_of(w, t)]
            importance = max(1, min(10, int(m.get("importance") or 5)))
            memories.append({"text": str(m["text"]), "at": at, "importance": importance, "about": about, "told_by": told_by})
        missing = sorted(mine - remembered)
        if missing:
            raise Bad(f"{npc} took part in {', '.join(missing)} but has no memory of it; add one memory per event with event set")
        routine = []
        for r in data["routine"]:
            if r["place"] not in w["standing"]:
                raise Bad(f"routine {r.get('what')!r}: {r['place']!r} is not a place people can stand in")
            what = str(r.get("what") or "").strip()
            routine.append({"what": what, "days": str(r.get("days") or "every day"), "from": hhmm(r["from"], "from"), "to": hhmm(r["to"], "to"), "place": r["place"]})
        texts = [(str(t.get("text") or "").strip(), t.get("when")) for t in data["tasks"]]
        tasks = [{"id": f"task_{n}", "text": text, "when": str(when) if when else None} for n, (text, when) in enumerate([t for t in texts if t[0]], 1)]
        now, at = clock(w["minute"]).split(", ")[1], w["characters"][npc]["at"]
        if not any(covers(r, now) and r["place"] == at for r in routine):
            raise Bad(f"{npc} is at {at} now ({now}), but no routine entry covers {now} at {at}; add or change one")
        if not routine or not tasks:
            raise Bad(f"{npc} needs a routine and tasks")
        views = {k: str(v) for k, v in (data.get("views") or {}).items() if k != npc and kind_of(w, k)}
        return {
            "personality": str(data.get("personality") or ""),
            "voice": str(data.get("voice") or ""),
            "routine": routine,
            "tasks": tasks,
            "people": people,
            "memories": memories,
            "views": views,
        }

    return check


def check_player(w):
    def check(data):
        p = data["player"]
        if p["at"] not in w["standing"]:
            raise Bad(f"the player is at {p['at']!r}, which is not a place people can stand in")
        items = data.get("items") or []
        unique([i["id"] for i in items], ids(w) | RESERVED, "item")
        known_by = []
        for k in data.get("known_by") or []:
            if k["who"] not in w["characters"]:
                raise Bad(f"known_by: {k['who']!r} is not a character")
            if any(seen["who"] == k["who"] for seen in known_by):
                continue
            memory = k.get("memory") or {}
            known_by.append({
                "who": k["who"],
                "view": str(k.get("view") or ""),
                "trust": unit(k.get("trust")),
                "liking": unit(k.get("liking")),
                "memory": {
                    "text": str(memory["text"]),
                    "at": minute_of(w, memory.get("days_ago"), memory.get("hour"), oldest=None),
                    "importance": max(1, min(10, int(memory.get("importance") or 5))),
                } if memory.get("text") else None,
            })
        player = node(
            {**p, "id": "player"}, looks=looks(p, "player"), at=p["at"], role=str(p.get("role") or ""), reason=str(p.get("reason") or "")
        )
        allowed = ids(w) | {"player"} | {i["id"] for i in items}
        relations = check_relations(data.get("relations") or [], allowed)
        knows = {}
        for k in data.get("knows") or []:
            if k["who"] not in w["characters"]:
                raise Bad(f"knows: {k['who']!r} is not a character")
            knows.setdefault(k["who"], str(k.get("as") or ""))
        for r in relations:
            if r["a"] == "player" and r["type"] == "KNOWS" and r["b"] in w["characters"]:
                knows.setdefault(r["b"], str(r["props"].get("as") or ""))
        return {
            "player": player,
            "items": [node(i, looks=looks(i, "item")) for i in items],
            "relations": [r for r in relations if not (r["a"] == "player" and r["type"] == "KNOWS")],
            "knows": [{"a": "player", "b": who, "props": {"as": how} if how else {}} for who, how in knows.items()],
            "known_by": known_by,
        }

    return check


def add_nodes(db, label, rows):
    if rows:
        db.execute(f"UNWIND $rows AS r CREATE (n:{label}) SET n = r", {"rows": rows})


def add_links(db, kind, rows):
    if rows:
        db.execute(
            f"UNWIND $rows AS r MATCH (a {{id: r.a}}), (b {{id: r.b}}) CREATE (a)-[x:{kind}]->(b) SET x = r.props",
            {"rows": [{"props": {}, **r} for r in rows]},
        )


def add_relations(db, rels):
    for kind in sorted({r["type"] for r in rels}):
        add_links(db, kind, [r for r in rels if r["type"] == kind])


def strip(row, *keys):
    return {k: v for k, v in row.items() if k not in keys}


def write_places(db, w):
    db.execute(
        "CREATE (:World {id: 'world', name: $name, description: $description, setting: $setting, art_style: $art_style, minute: $minute})",
        {k: w[k] for k in ("name", "description", "setting", "art_style", "minute")},
    )
    add_nodes(db, "Place", [strip(p, "in") for p in w["places"].values()])
    add_links(db, "IN", [{"a": p["id"], "b": p["in"]} for p in w["places"].values() if p["in"]])
    add_links(db, "LEADS_TO", w["routes"])


def write_people(db, w):
    add_nodes(db, "Character", [strip(c, "at") for c in w["characters"].values()])
    add_links(db, "AT", [{"a": c["id"], "b": c["at"]} for c in w["characters"].values()])
    add_nodes(db, "Group", [strip(g, "members") for g in w["groups"].values()])
    add_links(db, "MEMBER_OF", [{"a": m, "b": g["id"]} for g in w["groups"].values() for m in g["members"]])
    add_nodes(db, "Item", [strip(i, "at", "held_by") for i in w["items"].values()])
    add_links(db, "AT", [{"a": i["id"], "b": i["at"]} for i in w["items"].values() if i["at"]])
    add_links(db, "HAS", [{"a": i["held_by"], "b": i["id"]} for i in w["items"].values() if i["held_by"]])
    add_relations(db, w["relations"])


def write_events(db, w):
    events = w["events"].values()
    add_nodes(db, "Event", [strip(e, "place", "involved", "about") for e in events])
    add_links(db, "AT", [{"a": e["id"], "b": e["place"]} for e in events])
    add_links(db, "INVOLVED_IN", [{"a": who, "b": e["id"], "props": {"role": role}} for e in events for who, role in e["involved"].items()])
    add_links(db, "ABOUT", [{"a": e["id"], "b": target} for e in events for target in e["about"]])


def world_node(w, node_id, belief=None):
    found = next(w[key][node_id] for key in ("characters", "places", "items", "events") if node_id in w[key])
    return {"id": node_id, "name": found["name"], "description": belief or found["description"]}


def write_mind(db, w, npc, mind):
    c = w["characters"][npc]
    db.execute(
        "CREATE (s:Self {id: $id, name: $name, personality: $personality, voice: $voice}) "
        "WITH s UNWIND $tasks AS t CREATE (s)-[:WANTS]->(:Goal {id: t.id, text: t.text, when: t.when, done: false, at: $now})",
        {"id": npc, "name": c["name"], "now": w["minute"], **{k: mind[k] for k in ("personality", "voice", "tasks")}},
    )
    beliefs = {**mind["views"], **{p["id"]: p["view"] for p in mind["people"]}}
    mentioned = [p["id"] for p in mind["people"]] + [r["place"] for r in mind["routine"]]
    mentioned += [t for m in mind["memories"] for t in [*m["about"], m["told_by"]] if t]
    for node_id in dict.fromkeys(mentioned + list(mind["views"])):
        if node_id != npc:
            add_nodes(db, kind_of(w, node_id), [world_node(w, node_id, beliefs.get(node_id))])
    db.execute(
        "UNWIND $rows AS r MATCH (s:Self), (c:Character {id: r.id}) CREATE (s)-[:FEELS {trust: r.trust, liking: r.liking}]->(c)",
        {"rows": mind["people"]},
    )
    db.execute(
        "UNWIND $rows AS r MATCH (p:Place {id: r.place}) CREATE (:Routine {what: r.what, days: r.days, from: r.from, to: r.to})-[:AT]->(p)",
        {"rows": mind["routine"]},
    )
    for m in mind["memories"]:
        db.execute(MEMORY, m)


def tellings(w, minds):
    """The teller's side of every second-hand memory: if Oswin remembers that Brenna told him
    about the casks, Brenna remembers telling Oswin. Skipped when the teller's own mind
    already has a memory about the listener and the same event (or the same things)."""
    out, seen = {}, set()
    for listener, mind in minds.items():
        for m in mind["memories"]:
            teller = m["told_by"]
            if not teller:
                continue
            event = next((t for t in m["about"] if t in w["events"]), None)
            topic = [event] if event else [t for t in m["about"] if t != teller]
            key = (teller, listener, tuple(topic))
            if key in seen:
                continue
            seen.add(key)
            want = {listener, *topic}
            if any(want <= set(x["about"]) for x in minds[teller]["memories"]):
                continue
            names = [w[k][t]["name"] for t in topic for k in ("characters", "places", "items", "events") if t in w[k]]
            text = f"I told {w['characters'][listener]['name']} about {', '.join(names) or 'what I knew'}."
            about = list(dict.fromkeys([listener, *topic, *(t for t in m["about"] if t != teller)]))
            out.setdefault(teller, []).append({"text": text, "at": m["at"], "importance": m["importance"], "about": about, "told_by": None})
    return out


def write_tellings(game_id, w, minds):
    for teller, memories in tellings(w, minds).items():
        db = store.store(game_id, f"npc:{teller}")
        have = {r["id"] for r in db.execute("MATCH (n) WHERE n.id IS NOT NULL RETURN n.id AS id").data()}
        for node_id in dict.fromkeys(t for m in memories for t in m["about"]):
            if node_id not in have and node_id != teller:
                add_nodes(db, kind_of(w, node_id), [world_node(w, node_id)])
        for m in memories:
            db.execute(MEMORY, m)


def write_player(game_id, w, data):
    db = store.store(game_id)
    p = data["player"]
    add_nodes(db, "Character:Player", [strip(p, "at")])
    add_links(db, "AT", [{"a": "player", "b": p["at"]}])
    add_nodes(db, "Item", data["items"])
    add_links(db, "HAS", [{"a": "player", "b": i["id"]} for i in data["items"]])
    add_relations(db, data["relations"])
    add_links(db, "KNOWS", data["knows"])
    for k in data["known_by"]:
        mind = store.store(game_id, f"npc:{k['who']}")
        mind.execute(
            "MATCH (s:Self) CREATE (s)-[:FEELS {trust: $trust, liking: $liking}]->(:Character {id: 'player', name: $name, description: $view})",
            {"name": p["name"], **{key: k[key] for key in ("view", "trust", "liking")}},
        )
        if k["memory"]:
            mind.execute(MEMORY, {**k["memory"], "about": ["player"], "told_by": None})


def place_lines(w):
    return "\n".join(f"{p['id']} ({p.get('kind', 'place')}) {p['name']}" + (f", in {p['in']}" if p["in"] else "") for p in w["places"].values())


def key_lines(w):
    return "\n".join(f"- {k} opens {', '.join(where)}" for k, where in w["keys"].items()) or "- none"


def facts(row):
    extra = {k: v for k, v in row.items() if k not in ("id", "name", "description", "looks", "kind", "at")}
    return f" Props: {', '.join(f'{k} {v}' for k, v in extra.items())}." if extra else ""


def people_lines(w, skip=None):
    return "\n".join(f"{c['id']}: {c['name']}. {c['description']} Now at {c['at']}.{facts(c)}" for c in w["characters"].values() if c["id"] != skip)


def item_lines(w):
    return "\n".join(
        f"{i['id']}: {i['name']} ({i.get('kind', 'item')}). {i['description']} " + (f"At {i['at']}." if i["at"] else f"Held by {i['held_by']}.")
        for i in w["items"].values()
    )


def relation_lines(rels):
    return "\n".join(f"{r['a']} {r['type']} {r['b']}" + (f" {json.dumps(r['props'])}" if r["props"] else "") for r in rels)


def group_lines(w):
    return "; ".join(f"{g['id']} ({g.get('kind', 'group')}) {g['name']}: {', '.join(g['members'])}" for g in w["groups"].values())


def event_lines(w, events):
    return "\n".join(
        f"{e['id']} ({clock(e['at'])}, at {e['place']}): {e['name']}. {e['description']} "
        f"Involved: {', '.join(f'{who} {role}' for who, role in e['involved'].items())}."
        for e in events
    ) or "none"


def self_lines(w, npc):
    c = w["characters"][npc]
    held = [i["id"] for i in w["items"].values() if i["held_by"] == npc]
    groups = [g["id"] for g in w["groups"].values() if npc in g["members"]]
    ties = [r for r in w["relations"] if npc in (r["a"], r["b"])]
    return "\n".join([
        f"{c['description']} Now at {c['at']}.",
        f"Carries: {', '.join(held) or 'nothing'}. Member of: {', '.join(groups) or 'nothing'}.",
        f"Ties:\n{relation_lines(ties) or 'none'}",
    ])


def free_id(name):
    base = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:40] or "game"
    game_id, n = base, 2
    while (store.SAVES / game_id).exists():
        game_id, n = f"{base}_{n}", n + 1
    return game_id


def new_game(setting, size="small", npc_count=4, timings=None):
    timings = [] if timings is None else timings
    places = SIZES[size]
    w = {"setting": setting, "characters": {}, "groups": {}, "items": {}, "events": {}, "relations": [], "player": None}
    w.update(ask("1 places", fill(prompts.PLACES, setting=setting, places=places, levels=prompts.LEVELS[size]), check_places(places), timings))
    game_id = free_id(w.pop("slug"))
    try:
        db = store.store(game_id, "world", create=True)
        write_places(db, w)
        now = clock(w["minute"])
        day, time_of_day = START_DAY, now.split(", ")[1]
        world = f"{w['name']}. {w['description']}"
        prompt = fill(
            prompts.PEOPLE, setting=setting, world=world, places=place_lines(w), standing=", ".join(w["standing"]), keys=key_lines(w),
            npcs=npc_count, groups=max(2, npc_count // 2), items=places // 2 + 2 * npc_count,
        )
        w.update(ask("2 people", prompt, check_people(w, npc_count), timings))
        write_people(db, w)
        events = min(10, max(5, npc_count + places // 10))
        prompt = fill(
            prompts.EVENTS, setting=setting, world=world, day=day, time=time_of_day, past=PAST_DAYS, events=events,
            places=place_lines(w), people=people_lines(w), groups=group_lines(w) or "none",
            items=item_lines(w), relations=relation_lines(w["relations"]),
        )
        w["events"] = ask("3 events", prompt, check_events(w, events), timings)
        write_events(db, w)

        def mind_of(npc):
            c = w["characters"][npc]
            mine = [e for e in w["events"].values() if npc in e["involved"]]
            prompt = fill(
                prompts.MIND, setting=setting, day=day, time=time_of_day, past=PAST_DAYS, name=c["name"], id=npc, at=c["at"],
                standing=", ".join(w["standing"]),
                self=self_lines(w, npc), people=people_lines(w, skip=npc), involved=event_lines(w, mine),
                others=event_lines(w, [e for e in w["events"].values() if e not in mine]),
            )
            return ask(f"4 mind {npc}", prompt, check_mind(w, npc), timings)

        start = time.time()
        with ThreadPoolExecutor(max_workers=len(w["characters"])) as pool:
            minds = dict(zip(w["characters"], pool.map(mind_of, w["characters"])))
        timings.append({"stage": "4 minds, all", "seconds": time.time() - start, "tries": None, "tokens": None, "errors": []})
        for npc, mind in minds.items():
            write_mind(store.store(game_id, f"npc:{npc}", create=True), w, npc, mind)
        write_tellings(game_id, w, minds)
        types = sorted({r["type"] for r in w["relations"]})
        prompt = fill(
            prompts.PLAYER, setting=setting, world=world, day=day, time=time_of_day, standing=", ".join(w["standing"]),
            people=people_lines(w), items=item_lines(w), events=event_lines(w, w["events"].values()), types=", ".join(types) or "none",
        )
        player = ask("5 player", prompt, check_player(w), timings)
        w["player"] = player["player"]
        write_player(game_id, w, player)
    except BaseException:
        store.close_game(game_id)
        shutil.rmtree(store.SAVES / game_id, ignore_errors=True)
        raise
    store.close_game(game_id)
    return game_id


def report(game_id, timings):
    npcs = store.open_game(game_id, read_only=True)
    db = store.store(game_id)

    def rows(cypher, **params):
        return db.execute(cypher, params).data()

    world = rows("MATCH (w:World) RETURN w.name AS name, w.description AS description, w.minute AS minute, w.art_style AS art_style")[0]
    print(f"\n{world['name']}, {clock(world['minute'])}: {world['description']}")
    print(f"art style: {world['art_style']}")
    print(f"saved in {store.SAVES / game_id}, model {llm.describe()}")

    places = rows("MATCH (p:Place) OPTIONAL MATCH (p)-[:IN]->(up:Place) RETURN p.id AS id, p.kind AS kind, p.name AS name, p.looks AS looks, up.id AS up ORDER BY id")
    print(f"\nPlaces ({len(places)})")

    def tree(up, depth):
        for p in [p for p in places if p["up"] == up]:
            print(f"{'  ' * depth}{p['id']} [{p['kind']}] {p['name']}")
            print(f"{'  ' * depth}  looks: {p['looks']}")
            tree(p["id"], depth + 1)

    tree(None, 1)
    routes = rows(
        "MATCH (a:Place)-[r:LEADS_TO]->(b:Place) RETURN a.id AS a, b.id AS b, r.minutes AS minutes, "
        "r.door AS door, r.locked AS locked, r.key AS key ORDER BY a, b"
    )
    print(f"\nMap ({len(routes)} routes)")
    for r in routes:
        door = f"  {r['door']}" if r["door"] else ""
        lock = f", locked, key {r['key'] or 'none'}" if r["locked"] else (f", key {r['key']}" if r["key"] else "")
        print(f"  {r['a']} -- {r['b']}  {r['minutes']} min{door}{lock}")

    people = rows(
        "MATCH (c:Character)-[:AT]->(p:Place) RETURN c.id AS id, c.name AS name, p.id AS at, c.description AS description, "
        "c.looks AS looks, c.role AS role, c.reason AS reason, [(c)-[:HAS]->(i) | i.id] AS has, [(c)-[:MEMBER_OF]->(g) | g.id] AS groups ORDER BY id"
    )
    print(f"\nPeople ({len(people)})")
    for c in people:
        print(f"  {c['id']} ({c['name']}) at {c['at']}, has {c['has'] or '-'}, in {c['groups'] or '-'}")
        print(f"    {c['description']}")
        print(f"    looks: {c['looks']}")
        if c["reason"]:
            print(f"    role: {c['role']}. reason: {c['reason']}")

    items = rows("MATCH (i:Item) RETURN i.id AS id, i.name AS name, i.looks AS looks, [(i)-[:AT]->(p) | p.id] + [(c)-[:HAS]->(i) | c.id] AS where ORDER BY id")
    print(f"\nItems ({len(items)})")
    for i in items:
        print(f"  {i['id']} ({i['name']}) {', '.join(i['where'])}. looks: {i['looks']}")

    ties = rows(
        "MATCH (a)-[r]->(b) WHERE NOT type(r) IN $fixed RETURN a.id AS a, type(r) AS type, b.id AS b, properties(r) AS props ORDER BY type, a",
        fixed=sorted(FIXED_TYPES | {"ABOUT"}),
    )
    print(f"\nTies ({len(ties)})")
    for t in ties:
        print(f"  {t['a']} {t['type']} {t['b']} {t['props'] or ''}")

    events = rows(
        "MATCH (e:Event)-[:AT]->(p:Place) RETURN e.id AS id, e.name AS name, e.at AS at, p.id AS place, e.description AS description, "
        "[(c)-[x:INVOLVED_IN]->(e) | c.id + ' ' + x.role] AS involved, [(e)-[:ABOUT]->(t) | t.id] AS about ORDER BY at"
    )
    print(f"\nEvents ({len(events)})")
    for e in events:
        print(f"  {clock(e['at'])}  {e['id']} at {e['place']}: {e['name']}")
        print(f"    {e['description']}")
        print(f"    involved: {', '.join(e['involved'])}; about: {', '.join(e['about']) or '-'}")

    print(f"\nMinds ({len(npcs)})")
    for npc in npcs:
        mind = store.store(game_id, f"npc:{npc}")
        me = mind.execute("MATCH (s:Self) RETURN s.personality AS personality, s.voice AS voice").data()[0]
        routine = mind.execute("MATCH (r:Routine)-[:AT]->(p:Place) RETURN r.what AS what, r.days AS days, r.from AS start, r.to AS end, p.id AS place ORDER BY start").data()
        tasks = mind.execute("MATCH (:Self)-[:WANTS]->(g:Goal) RETURN g.id AS id, g.text AS text, g.when AS when ORDER BY id").data()
        feels = mind.execute("MATCH (:Self)-[f:FEELS]->(c:Character) RETURN c.id AS id, f.trust AS trust, f.liking AS liking ORDER BY id").data()
        memories = mind.execute(
            "MATCH (m:Memory) RETURN m.text AS text, m.at AS at, m.importance AS importance, "
            "[(m)-[:ABOUT]->(e:Event) | e.id] AS events, [(m)-[:TOLD_BY]->(t) | t.id] AS told_by ORDER BY at"
        ).data()
        print(f"  {npc}: {me['personality']}")
        print(f"    voice: {me['voice']}")
        for r in routine:
            print(f"    routine: {r['start']}-{r['end']} {r['days']}, {r['what']} at {r['place']}")
        for t in tasks:
            print(f"    {t['id']} ({t['when'] or 'whenever'}): {t['text']}")
        print(f"    feels: {', '.join(f'{f['id']} trust {f['trust']:+.1f} liking {f['liking']:+.1f}' for f in feels)}")
        for m in memories:
            source = f" [{', '.join(m['events'])}]" if m["events"] else ""
            told = f" (told by {m['told_by'][0]})" if m["told_by"] else ""
            print(f"    - {clock(m['at'])} imp {m['importance']}{source}{told}: {m['text']}")

    print_timings(timings)
    store.close_game(game_id)


def print_timings(timings):
    print("\nStages")
    for t in timings:
        tokens = f"{t['tokens']:>6} tokens" if t["tokens"] is not None else ""
        tries = f"try {t['tries']}" if t["tries"] else "     "
        print(f"  {t['stage']:<22} {t['seconds']:6.1f} s  {tries}  {tokens}")
        for error in t["errors"]:
            print(f"    retried: {error}")
    stages = [t for t in timings if not t["stage"].startswith("4 mind ")]
    print(f"  total {sum(t['seconds'] for t in stages):.1f} s")


def main():
    parser = argparse.ArgumentParser(description="Generate a new game world into saves/<game_id>/")
    parser.add_argument("setting", help='e.g. "a Viking village" or "a suspended Chicago cop in a modern city"')
    parser.add_argument("--size", choices=SIZES, default="small")
    parser.add_argument("--npcs", type=int, default=4)
    args = parser.parse_args()
    timings = []
    print(f"generating {args.size} world, {args.npcs} NPCs, model {llm.describe()}")
    try:
        game_id = new_game(args.setting, args.size, args.npcs, timings)
    except (Bad, llm.LLMError) as e:
        print_timings(timings)
        sys.exit(f"\nfailed: {e}")
    report(game_id, timings)


if __name__ == "__main__":
    main()
