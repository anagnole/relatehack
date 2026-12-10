import argparse
import json
import random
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
LOOKS_BATCH = 15
EFFORT = "low"
STAGE_TIMEOUT = 180
RESERVED = {"world", "player"}
FIXED_TYPES = {"IN", "LEADS_TO", "AT", "HAS", "MEMBER_OF", "INVOLVED_IN"}
ROLES = {"did", "saw", "heard"}
SLUG = re.compile(r"[a-z0-9_]+")
CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
FREE_TYPE = re.compile(r"[A-Z][A-Z0-9_]*")
MEMORY = (
    "MATCH (x) WHERE x.id IN $about AND NOT x:Self "
    "WITH collect(x) AS xs "
    "CREATE (m:Memory {text: $text, at: $at, importance: $importance, source: $source, confidence: $confidence}) "
    "FOREACH (x IN xs | CREATE (m)-[:ABOUT]->(x)) "
    "WITH m MATCH (t:Character {id: $told_by}) CREATE (m)-[:TOLD_BY]->(t)"
)


class Bad(Exception):
    pass


def dropped(what):
    print(f"    dropped {what}", flush=True)


def fill(template, **values):
    return Template(template).substitute(values)


def clock(minute):
    return f"day {minute // 1440 + 1}, {minute % 1440 // 60:02d}:{minute % 60:02d}"


def ask(label, prompt, check, timings):
    messages = [{"role": "system", "content": prompts.SYSTEM}, {"role": "user", "content": prompt}]
    start, tokens, errors = time.time(), 0, []
    for attempt in (1, 2):
        message, usage = llm.chat(messages, json_mode=True, effort=EFFORT, timeout=STAGE_TIMEOUT)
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
    if node_id == "player" and w.get("player"):
        return "Character"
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


def check_relations(rels, allowed, people):
    out = []
    for r in rels:
        kind = re.sub(r"[^A-Za-z0-9]+", "_", str(r["type"])).strip("_").upper()
        if not FREE_TYPE.fullmatch(kind) or kind in FIXED_TYPES:
            dropped(f"relation {r['from']} {r['type']} {r['to']}: not a free type")
            continue
        if r["from"] not in allowed or r["to"] not in allowed:
            dropped(f"relation {r['from']} {kind} {r['to']}: unknown id")
            continue
        if kind == "KNOWS" and r["to"] not in people:
            kind = "KNOWS_ABOUT"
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
        laws = str(world.get("laws") or "").strip()
        by_id = {p["id"]: node(p, **{"in": p.get("in")}) for p in places}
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
        links, pairs, keys, walled = [], set(), {}, []
        for r in data["routes"]:
            a, b = r["from"], r["to"]
            for end in (a, b):
                if end not in by_id:
                    raise Bad(f"route {a} -> {b}: {end!r} is not a place")
            if a == b:
                raise Bad(f"route from {a} to itself")
            inside = next((end for end in (a, b) if end in parents and by_id[end].get("enclosed")), None)
            if inside:
                walled.append(f"route {a} - {b} ends at {inside}, which has rooms inside it; the route goes to the room you enter it by")
                continue
            way = str(r.get("way") or "").strip() if laws else ""
            crossed = [] if way else walls(by_id, a, b)
            if len(crossed) > 1:
                walled.append(
                    f"route {a} - {b} goes through the walls of {' and '.join(crossed)}; a route passes through one outer wall at most: "
                    "from just outside a building into the room you enter it by. Two buildings connect over the street, yard or ground between them"
                )
                continue
            if frozenset((a, b)) in pairs:
                continue
            pairs.add(frozenset((a, b)))
            route = {"minutes": max(1, int(r.get("minutes") or 1))}
            if way:
                route["way"] = way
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
        if cut_off and walled:
            raise Bad(f"{walled[0]}. Without that route {', '.join(cut_off)} cannot be reached")
        if cut_off:
            raise Bad(f"no route from {standing[0]} to {', '.join(cut_off)}; every place with nothing inside it must be reachable over routes")
        for reason in walled:
            dropped(reason.split(";")[0])
        return {
            "name": str(world["name"]),
            "slug": str(world.get("slug") or world["name"]),
            "description": str(world.get("description") or ""),
            "art_style": art_style,
            **({"laws": laws} if laws else {}),
            "minute": (START_DAY - 1) * 1440 + hour * 60,
            "places": by_id,
            "routes": links,
            "keys": keys,
            "standing": standing,
        }

    return check


def with_powers(row, raw, w):
    value = raw.get("powers") or (raw.get("props") or {}).get("powers")
    text = "; ".join(str(v).strip() for v in value if str(v).strip()) if isinstance(value, list) else str(value or "").strip()
    if re.fullmatch(r"(none|no powers?|only if (they have )?any|n/?a|-)\.?", text, re.I):
        text = ""
    row.pop("powers", None)
    if text and not w.get("laws"):
        dropped(f"powers of {row['id']}: a world without laws has none")
    elif text:
        row["powers"] = text
    return row


def check_intro(data):
    text = str(data.get("intro") or "").strip()
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) == 1:
        paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
    if not 3 <= len(paragraphs) <= 6:
        raise Bad(f"{len(paragraphs)} paragraphs; write 3 to 5, separated by a blank line")
    if len(text) < 300 or re.search(r"^\s*(#|[-*] |\d+\. )|\*\*", text, re.M):
        raise Bad("plain paragraphs of prose, 3 to 5, with no headings, lists or markdown")
    return "\n\n".join(paragraphs)


def intro_job(told, world, day, time_of_day, w, player, timings):
    p = player["player"]
    names = {**{c["id"]: c["name"] for c in w["characters"].values()}, **{x["id"]: x["name"] for x in w["places"].values()}}
    prompt = fill(
        prompts.INTRO, setting=told, world=world, day=day, time=time_of_day,
        player=f"{p['name']}. {p['description']} Role: {p['role']}. Here because: {p['reason']}" + (f" Powers: {p['powers']}." if p.get("powers") else ""),
        place=f"{names[p['at']]}: {w['places'][p['at']]['description']}",
        items=", ".join(f"{i['name']} ({i['description']})" for i in player["items"]) or "nothing",
        knows="; ".join(f"{names[k['b']]} ({k['props'].get('as') or 'known'}): {w['characters'][k['b']]['description']}" for k in player["knows"]) or "nobody",
        known=", ".join(names[x] for x in player["known_places"]),
    )
    try:
        return ask("4b intro", prompt, check_intro, timings)
    except Exception as e:
        dropped(f"intro: {e}; the app builds its own from the player")
        return None


def check_people(w, npcs):
    def check(data):
        chars, groups, items = data["characters"], data.get("groups") or [], data.get("items") or []
        if len(chars) != npcs:
            raise Bad(f"{len(chars)} characters; make exactly {npcs}")
        unique([x["id"] for x in chars + groups + items], ids(w) | RESERVED, "character, group or item")
        people = {c["id"]: with_powers(node(c, at=c["at"]), c, w) for c in chars}
        for c in people.values():
            if c["at"] not in w["standing"]:
                raise Bad(f"{c['id']} is at {c['at']!r}, which is not a place people can stand in")
        members = {}
        for g in groups:
            members[g["id"]] = [m for m in dict.fromkeys(g.get("members") or []) if m in people]
            if len(members[g["id"]]) < len(g.get("members") or []):
                dropped(f"unknown members of group {g['id']}")
        placed = {}
        for i in items:
            held = i.get("held_by") if i.get("held_by") in people else None
            at = None if held else i.get("at")
            if held is None and at not in w["standing"]:
                dropped(f"item {i['id']}: at {i.get('at')!r}, held by {i.get('held_by')!r}")
                continue
            placed[i["id"]] = node(i, at=at, held_by=held)
        missing = [k for k in w["keys"] if k not in placed]
        if missing:
            raise Bad(f"the map's locks need these key items: {', '.join(missing)}; add each as an item with exactly that id, at a place people can stand in or held by a character")
        allowed = ids(w) | set(people) | {g["id"] for g in groups} | set(placed)
        return {
            "characters": people,
            "groups": {g["id"]: {**node(g), "members": members[g["id"]]} for g in groups},
            "items": placed,
            "relations": check_relations(data.get("relations") or [], allowed, set(people)),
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
            involved, knows = {}, {}
            for x in e["involved"]:
                role = str(x.get("role")).lower()
                if x["who"] not in w["characters"]:
                    dropped(f"event {e['id']}: {x['who']!r} is not a character")
                    continue
                if x["who"] in involved:
                    continue
                involved[x["who"]] = role if role in ROLES else "saw"
                knows[x["who"]] = str(x.get("knows") or "").strip()
                if not knows[x["who"]]:
                    dropped(f"event {e['id']}: no knows for {x['who']}; they know only its name")
                    knows[x["who"]] = str(e.get("name") or e["id"])
            if len(involved) < min(2, len(w["characters"])):
                raise Bad(f"event {e['id']} has {len(involved)} person involved; every event needs two people or more")
            about = [t for t in dict.fromkeys(e.get("about") or []) if t in known and t != e["id"]]
            at = minute_of(w, e.get("days_ago"), e.get("hour"))
            out[e["id"]] = {**node(e, at=at), "place": e["place"], "involved": involved, "knows": knows, "about": about}
        left_out = sorted(set(w["characters"]) - {who for e in out.values() for who in e["involved"]})
        if left_out:
            raise Bad(f"{', '.join(left_out)} took part in no event; every character is in one event at least")
        return out

    return check


def routine_place(w, npc, place, what):
    place = str(place or "")
    if place not in w["places"]:
        place = max((p for p in w["places"] if place.startswith(p + "_")), key=len, default=place)
    if place in w["standing"] or place not in w["places"]:
        return place
    inside = [x for x in w["standing"] if place in above(w["places"], x)]
    if not inside:
        return place
    beds = [x for x in inside if re.search(r"bed|sleep|cubicul|quarters|chamber|loft|bunk", f"{x} {w['places'][x]['name']}", re.I)]
    if beds and re.search(r"sleep|bed|night|rest", what, re.I):
        return beds[0]
    here = w["characters"][npc]["at"]
    return here if here in inside else inside[0]


def check_mind(w, npc):
    def check(data):
        others = set(w["characters"]) - {npc}
        mine = {e for e, event in w["events"].items() if npc in event["involved"]}
        people = []
        for p in data.get("people") or []:
            if p["id"] not in others | {"player"} or any(q["id"] == p["id"] for q in people):
                continue
            people.append({"id": p["id"], "view": str(p.get("view") or ""), "trust": unit(p.get("trust")), "liking": unit(p.get("liking"))})
        memories, remembered = [], set()
        for m in data["memories"]:
            event, told_by = m.get("event"), m.get("told_by")
            told_by = told_by if told_by in others else None
            event = event if event in w["events"] else None
            if event is not None and event not in mine and told_by not in w["events"][event]["involved"]:
                dropped(f"{npc}'s memory of {event}: told by {told_by!r}, who took no part in it")
                continue
            if event is not None:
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
            r["place"] = routine_place(w, npc, r.get("place"), str(r.get("what") or ""))
            if r.get("place") not in w["standing"]:
                dropped(f"{npc}'s routine {r.get('what')!r} at {r.get('place')!r}")
                continue
            what = str(r.get("what") or "").strip()
            routine.append({"what": what, "days": str(r.get("days") or "every day"), "from": hhmm(r["from"], "from"), "to": hhmm(r["to"], "to"), "place": r["place"]})
        texts = [(str(t.get("text") or "").strip(), t.get("when")) for t in data["tasks"]]
        tasks = [{"id": f"task_{n}", "text": text, "when": str(when) if when else None} for n, (text, when) in enumerate([t for t in texts if t[0]], 1)]
        now, at = clock(w["minute"]).split(", ")[1], w["characters"][npc]["at"]
        if not any(covers(r, now) and r["place"] == at for r in routine):
            raise Bad(f"{npc} is at {at} now ({now}), but no routine entry covers {now} at {at}; add or change one")
        if not routine or not tasks:
            raise Bad(f"{npc} needs a routine and tasks")
        gaps = [f"{h:02d}:30" for h in range(24) if not any(covers(r, f"{h:02d}:30") for r in routine)]
        if gaps:
            raise Bad(f"no routine entry of {npc} covers {', '.join(gaps)}; together the entries must cover all 24 hours, sleep included")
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


def open_area(w):
    links = [link for link in w["routes"] if not link["props"].get("locked")]
    best = set()
    for place in w["standing"]:
        if place not in best:
            area = reach(place, links)
            best = area if len(area) > len(best) else best
    return best


def check_player(w):
    def check(data):
        p = data["player"]
        if p["at"] not in w["standing"]:
            raise Bad(f"the player is at {p['at']!r}, which is not a place people can stand in")
        free = open_area(w)
        fits = sorted({c["at"] for c in w["characters"].values()} & free) or sorted(free)
        if p["at"] not in free:
            raise Bad(f"{p['at']} is behind a locked door; start the player where they can walk out without a key and someone is now: {', '.join(fits)}")
        if not any(c["at"] == p["at"] for c in w["characters"].values()) and fits != sorted(free):
            raise Bad(f"nobody is at {p['at']}; start the player where someone is now: {', '.join(fits)}")
        items = data.get("items") or []
        unique([i["id"] for i in items], ids(w) | RESERVED, "item")
        player = with_powers(node({**p, "id": "player"}, at=p["at"], role=str(p.get("role") or ""), reason=str(p.get("reason") or "")), {**p, "id": "player"}, w)
        allowed = ids(w) | {"player"} | {i["id"] for i in items}
        relations = check_relations(data.get("relations") or [], allowed, set(w["characters"]))
        knows = {}
        for k in data.get("knows") or []:
            if k["who"] in w["characters"]:
                knows.setdefault(k["who"], str(k.get("as") or ""))
        for r in relations:
            if r["a"] == "player" and r["type"] == "KNOWS" and r["b"] in w["characters"]:
                knows.setdefault(r["b"], str(r["props"].get("as") or ""))
        known = [x for x in dict.fromkeys([p["at"], *(str(x) for x in data.get("known_places") or [])]) if x in free]
        return {
            "player": player,
            "known_places": known,
            "items": [node(i) for i in items],
            "relations": [r for r in relations if not (r["a"] == "player" and r["type"] == "KNOWS")],
            "knows": [{"a": "player", "b": who, "props": {"as": how} if how else {}} for who, how in knows.items()],
        }

    return check


def check_looks(wanted, best):
    def check(data):
        found = {str(k): str(v or "").strip() for k, v in data["looks"].items()}
        best.update({i: found[i] for i in wanted if len(found.get(i, "")) >= 20})
        short = [i for i in wanted if i not in best]
        if short:
            raise Bad(f"looks missing or too short for {', '.join(short)}: concrete visual facts, as detailed as you can")
        return dict(best)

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
    if w.get("laws"):
        db.execute("MATCH (w:World) SET w.laws = $laws", {"laws": w["laws"]})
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
    add_nodes(db, "Event", [strip(e, "place", "involved", "knows", "about") for e in events])
    add_links(db, "AT", [{"a": e["id"], "b": e["place"]} for e in events])
    add_links(db, "INVOLVED_IN", [
        {"a": who, "b": e["id"], "props": {"role": role, "knows": e["knows"][who]}} for e in events for who, role in e["involved"].items()
    ])
    add_links(db, "ABOUT", [{"a": e["id"], "b": target} for e in events for target in e["about"]])


def world_node(w, node_id, belief=None):
    """A mind's belief node copied from the world. With no belief of its own, a mind gets what anyone can see:
    a place's description, a person's or an item's looks, an event's name; never the true description of a
    person, item or event, which can hold what only some people know (who stole the box, what someone hides)."""
    if node_id == "player":
        found = w["player"]
    else:
        found = next(w[key][node_id] for key in ("characters", "places", "items", "events") if node_id in w[key])
    seen = found["description"] if node_id in w["places"] else w.get("looks", {}).get(node_id) or found["name"]
    return {"id": node_id, "name": found["name"], "description": belief or seen}


def event_belief(w, npc, memories, event_id):
    """What npc believes about an event: what it knows itself if it took part, else what it was told."""
    event = w["events"][event_id]
    if npc in event["knows"]:
        return event["knows"][npc]
    return next((m["text"] for m in memories if event_id in m["about"] and m["told_by"]), None)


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
    for event_id in dict.fromkeys(t for t in mentioned + list(mind["views"]) if t in w["events"]):
        beliefs.setdefault(event_id, event_belief(w, npc, mind["memories"], event_id))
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
    trust = {r["id"]: r["trust"] for r in mind["people"]}
    for m in mind["memories"]:
        db.execute(MEMORY, {**m, **store.rate(m["told_by"], trust.get(m["told_by"]))})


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
                belief = w["events"][node_id]["knows"].get(teller) if node_id in w["events"] else None
                add_nodes(db, kind_of(w, node_id), [world_node(w, node_id, belief)])
        for m in memories:
            db.execute(MEMORY, {**m, "source": "own", "confidence": 1.0})


def write_player(db, data):
    p = data["player"]
    add_nodes(db, "Character:Player", [strip(p, "at")])
    add_links(db, "AT", [{"a": "player", "b": p["at"]}])
    add_nodes(db, "Item", data["items"])
    add_links(db, "HAS", [{"a": "player", "b": i["id"]} for i in data["items"]])
    add_relations(db, data["relations"])
    add_links(db, "KNOWS", data["knows"])


def place_lines(w):
    return "\n".join(f"{p['id']} ({p.get('kind', 'place')}) {p['name']}" + (f", in {p['in']}" if p["in"] else "") for p in w["places"].values())


def key_lines(w):
    return "\n".join(f"- {k} opens {', '.join(where)}" for k, where in w["keys"].items()) or "- none"


def facts(row):
    extra = {k: v for k, v in row.items() if k not in ("id", "name", "description", "looks", "kind", "at", "in", "held_by", "role", "reason")}
    return f" Props: {', '.join(f'{k} {v}' for k, v in extra.items())}." if extra else ""


def people_lines(w, skip=None):
    return "\n".join(f"{c['id']}: {c['name']}. {c['description']} Now at {c['at']}.{facts(c)}" for c in w["characters"].values() if c["id"] != skip)


def item_lines(w):
    return "\n".join(
        f"{i['id']}: {i['name']} ({i.get('kind', 'item')}). {i['description']} " + (f"At {i['at']}." if i["at"] else f"Held by {i['held_by']}.") + facts(i)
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


def known_event_lines(w, npc, events):
    """Events npc took part in, each with only what npc knows of it."""
    name = w["characters"][npc]["name"]
    return "\n".join(
        f"{e['id']} ({clock(e['at'])}, at {e['place']}): {e['name']}. {name} {e['involved'][npc]} it. "
        f"What {name} knows: {e['knows'][npc]}"
        for e in events
    ) or "none"


def told_event_lines(w, events):
    """Events seen from outside: what each person who took part knows, so second-hand news
    can only carry what its teller knew."""
    return "\n".join(
        f"{e['id']} ({clock(e['at'])}, at {e['place']}): {e['name']}. "
        + " ".join(f"{who} ({role}) knows: {e['knows'][who]}" for who, role in e["involved"].items())
        for e in events
    ) or "none"


def place_row(w, p):
    inside = f", inside {w['places'][p['in']]['name']}" if p["in"] else ""
    return f"{p['id']} ({p.get('kind', 'place')}) {p['name']}{inside}: {p['description']}"


def person_row(c):
    return f"{c['id']}: {c['name']}. {c['description']}{facts(c)}"


def item_row(i):
    where = f"At {i['at']}." if i.get("at") else f"Held by {i.get('held_by') or 'the player'}."
    return f"{i['id']}: {i['name']} ({i.get('kind', 'item')}). {i['description']} {where}{facts(i)}"


def player_lines(w, npc):
    p, name = w["player"], w["characters"][npc]["name"]
    if npc in w["knows"]:
        known = f"The player knows {name}" + (f" as {w['knows'][npc]}." if w["knows"][npc] else ".")
    else:
        known = f"The player does not know {name}."
    return f"player: {p['name']}. {p['description']} Role: {p['role']}. Here because: {p['reason']} Now at {p['at']}. {known}"


def self_lines(w, npc):
    c = w["characters"][npc]
    held = [i["id"] for i in w["items"].values() if i["held_by"] == npc]
    groups = [g["id"] for g in w["groups"].values() if npc in g["members"]]
    ties = [r for r in w["relations"] if npc in (r["a"], r["b"])]
    return "\n".join([
        f"{c['description']} Now at {c['at']}." + (f" Powers: {c['powers']}." if c.get("powers") else ""),
        f"Carries: {', '.join(held) or 'nothing'}. Member of: {', '.join(groups) or 'nothing'}.",
        f"Ties:\n{relation_lines(ties) or 'none'}",
    ])


def free_id(name):
    base = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:40] or "game"
    game_id, n = base, 2
    store.SAVES.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            (store.SAVES / game_id).mkdir()
            return game_id
        except FileExistsError:
            game_id, n = f"{base}_{n}", n + 1


GENRES = [
    ("historical", None), ("historical", None), ("historical", None), ("present day", "today"), ("present day", "today"),
    ("near future", "the {near}s"), ("far future, on another world or among the stars", "the year {far}"),
    ("fantasy, in an invented world of its own", "its own age"), ("fantasy, in an invented world of its own", "its own age"),
    ("alternate history: one thing in the past went differently", None),
]
ERAS = [
    "the Bronze Age", "classical antiquity", "late antiquity", "the early Middle Ages", "the high Middle Ages", "the 1300s and 1400s",
    "the 1500s", "the 1600s", "the 1700s", "the early 1800s", "the late 1800s", "1900 to 1920", "the 1920s and 1930s", "the 1940s",
    "the 1950s and 1960s", "the 1970s and 1980s",
]
REGIONS = [
    "Scandinavia", "the British Isles", "France and the Low Countries", "Iberia", "Italy", "the Balkans and Greece", "Central Europe",
    "Russia and the steppe", "Anatolia and the Levant", "Persia and Central Asia", "Arabia and the Red Sea", "Egypt and the Nile",
    "North Africa and the Sahara", "West Africa", "East Africa and the Swahili coast", "Southern Africa", "India", "Southeast Asia",
    "China", "Korea", "Japan", "the Pacific islands", "Australia and New Zealand", "Canada and Alaska", "the United States",
    "Mexico and Central America", "the Caribbean", "the Andes", "Brazil and the Amazon", "Patagonia and the far south",
]
PLACE_KINDS = [
    "a port town", "a mountain pass and its waystation", "a small island", "a market town", "a monastery or temple", "a mining camp",
    "a palace or great house", "a long-distance train", "a ship at sea", "a desert oasis", "a frontier fort", "one quarter of a big city",
    "a college or academy", "a festival or fair", "a hospital", "a travelling circus", "a vineyard or plantation estate",
    "a remote research base", "a border crossing", "a river delta village", "a fishing village", "a hotel", "a factory town",
    "a caravan stop",
]
SPARKS = [
    "a death nobody can explain", "a debt falling due", "a wedding that half the town opposes", "a storm that cuts the place off",
    "an election or a succession", "a theft from someone powerful", "a stranger arriving with news", "a strike or a revolt brewing",
    "a missing child", "a trial or an inquiry", "an epidemic or a quarantine", "a flood or a drought", "a treasure or a find",
    "a betrayal coming to light", "a rivalry between two families", "a forbidden love affair", "smuggling under the authorities' noses",
    "an inheritance fight", "a prophecy or an omen", "a con in progress", "an invasion or a siege on the horizon",
    "an inspection that everyone dreads", "a fire", "a contest with a great prize",
]
TONES = [
    "a tense thriller", "a dry comedy", "gothic and eerie", "warm on the surface, with dark secrets", "noir", "swashbuckling adventure",
    "a slow-burning tragedy", "a puzzle mystery", "a satire of the powerful",
]
STEPS = ["Drawing the map", "Placing people and things", "Writing the past", "Choosing who you are", "Filling the minds", "Describing looks"]


def check_invented(wanted):
    def check(data):
        setting, situation = str(data.get("setting") or "").strip(), str(data.get("situation") or "").strip()
        if len(setting) < 80:
            raise Bad("setting must be a paragraph of 3 to 5 sentences")
        if not wanted and len(situation) < 30:
            raise Bad("situation must say who the player is, where they are and why")
        return setting, wanted or situation
    return check


def invent(situation, timings):
    genre, era = random.choice(GENRES)
    picks = {
        "genre": genre, "era": (era or random.choice(ERAS)).format(near=random.randrange(2030, 2100, 10), far=random.randrange(2300, 5000, 100)),
        "region": random.choice(REGIONS), "place": random.choice(PLACE_KINDS), "spark": random.choice(SPARKS), "tone": random.choice(TONES),
    }
    print(f"  ingredients: {'; '.join(picks.values())}", flush=True)
    prompt = fill(prompts.INVENT, **picks, wanted=fill(prompts.INVENT_AROUND, situation=situation) if situation else "")
    return ask("0 setting", prompt, check_invented(situation), timings)


def new_game(setting=None, situation=None, size="small", npc_count=4, progress=None, timings=None):
    setting, situation = (setting or "").strip() or None, (situation or "").strip() or None
    if size not in SIZES:
        raise ValueError(f"size is one of {', '.join(SIZES)}")
    npc_count = 4 if npc_count is None else int(npc_count)
    if npc_count < 1:
        raise ValueError("a game needs one NPC at least")
    timings = [] if timings is None else timings
    steps = STEPS if setting else ["Inventing a setting", *STEPS]

    def step(label):
        if progress:
            progress(label, steps.index(label) if label in steps else len(steps), len(steps))

    if not setting:
        step("Inventing a setting")
        setting, situation = invent(situation, timings)
        print(f"  setting: {setting}\n  situation: {situation}", flush=True)
    told = f"{setting}\nThe player's situation: {situation}" if situation else setting
    places = SIZES[size]
    w = {"setting": setting, "characters": {}, "groups": {}, "items": {}, "events": {}, "relations": [], "player": None, "knows": {}}
    step("Drawing the map")
    w.update(ask("1 places", fill(prompts.PLACES, setting=told, places=places, levels=prompts.LEVELS[size]), check_places(places), timings))
    game_id = free_id(w.pop("slug"))
    laws = f"\nLaws of this world: {w['laws']}" if w.get("laws") else ""
    world = f"{w['name']}. {w['description']}{laws}"
    background, pending = ThreadPoolExecutor(max_workers=6), []

    def looks_job(label, prompt, chunk):
        best = {}
        try:
            return ask(label, prompt, check_looks([i for i, _, _ in chunk], best), timings)
        except (Bad, llm.LLMError) as e:
            dropped(f"{label}: {e}; descriptions stand in for the missing looks")
            return {i: best.get(i) or fallback for i, _, fallback in chunk}

    def looks_for(what, rows):
        for n in range(0, len(rows), LOOKS_BATCH):
            chunk = rows[n : n + LOOKS_BATCH]
            prompt = fill(prompts.LOOKS, setting=setting, world=world, art_style=w["art_style"], what=what, rows="\n".join(row for _, row, _ in chunk))
            pending.append(background.submit(looks_job, f"looks {what} {n // LOOKS_BATCH + 1}", prompt, chunk))

    try:
        (store.SAVES / game_id / "building").touch()
        db = store.store(game_id, "world", create=True)
        write_places(db, w)
        looks_for("places", [(p["id"], place_row(w, p), p["description"]) for p in w["places"].values()])
        now = clock(w["minute"])
        day, time_of_day = START_DAY, now.split(", ")[1]
        step("Placing people and things")
        prompt = fill(
            prompts.PEOPLE, setting=told, world=world, places=place_lines(w), standing=", ".join(w["standing"]), keys=key_lines(w),
            npcs=npc_count, groups=max(2, npc_count // 2), items=places // 2 + 2 * npc_count,
        )
        w.update(ask("2 people", prompt, check_people(w, npc_count), timings))
        write_people(db, w)
        looks_for("people and items", [(x["id"], row(x), x["description"]) for row, xs in ((person_row, w["characters"]), (item_row, w["items"])) for x in xs.values()])
        events = min(10, max(5, npc_count + places // 10))
        step("Writing the past")
        prompt = fill(
            prompts.EVENTS, setting=told, world=world, day=day, time=time_of_day, past=PAST_DAYS, events=events,
            places=place_lines(w), people=people_lines(w), groups=group_lines(w) or "none",
            items=item_lines(w), relations=relation_lines(w["relations"]),
        )
        w["events"] = ask("3 events", prompt, check_events(w, events), timings)
        write_events(db, w)
        types = sorted({r["type"] for r in w["relations"]})
        step("Choosing who you are")
        prompt = fill(
            prompts.PLAYER, setting=told, world=world, day=day, time=time_of_day, standing=", ".join(w["standing"]),
            locked=", ".join(sorted(set(w["standing"]) - open_area(w))) or "none",
            people=people_lines(w), items=item_lines(w), events=event_lines(w, w["events"].values()), types=", ".join(types) or "none",
        )
        player = ask("4 player", prompt, check_player(w), timings)
        w["player"], w["knows"] = player["player"], {k["b"]: k["props"].get("as", "") for k in player["knows"]}
        write_player(db, player)
        for place_id in player["known_places"]:
            db.execute(store.VISIT, {"place": place_id, "minute": w["minute"]})
        intro = background.submit(intro_job, told, world, day, time_of_day, w, player, timings)
        looks_for("player and their items", [("player", person_row(w["player"]), w["player"]["description"])] + [(i["id"], item_row(i), i["description"]) for i in player["items"]])

        def mind_of(npc):
            c = w["characters"][npc]
            mine = [e for e in w["events"].values() if npc in e["involved"]]
            prompt = fill(
                prompts.MIND, setting=setting + laws, day=day, time=time_of_day, past=PAST_DAYS, name=c["name"], id=npc, at=c["at"],
                standing=", ".join(w["standing"]), player=player_lines(w, npc),
                self=self_lines(w, npc), people=people_lines(w, skip=npc), involved=known_event_lines(w, npc, mine),
                others=told_event_lines(w, [e for e in w["events"].values() if e not in mine]),
            )
            return ask(f"5 mind {npc}", prompt, check_mind(w, npc), timings)

        step("Filling the minds")
        start = time.time()
        with ThreadPoolExecutor(max_workers=len(w["characters"])) as pool:
            minds = dict(zip(w["characters"], pool.map(mind_of, w["characters"])))
        timings.append({"stage": "5 minds, all", "seconds": time.time() - start, "tries": None, "tokens": None, "errors": []})
        step("Describing looks")
        start, found = time.time(), {}
        for job in pending:
            found.update(job.result())
        timings.append({"stage": "6 looks, waited", "seconds": time.time() - start, "tries": None, "tokens": None, "errors": []})
        w["looks"] = found
        if text := intro.result():
            db.execute("MATCH (w:World) SET w.intro = $intro", {"intro": text})
        for npc, mind in minds.items():
            write_mind(store.store(game_id, f"npc:{npc}", create=True), w, npc, mind)
        write_tellings(game_id, w, minds)
        db.execute("UNWIND $rows AS r MATCH (n {id: r.id}) SET n.looks = r.looks", {"rows": [{"id": i, "looks": text} for i, text in found.items()]})
        store.place_on_map(game_id)
    except BaseException:
        background.shutdown(wait=False, cancel_futures=True)
        store.close_game(game_id)
        shutil.rmtree(store.SAVES / game_id, ignore_errors=True)
        raise
    background.shutdown()
    store.close_game(game_id)
    (store.SAVES / game_id / "building").unlink(missing_ok=True)
    step("Ready")
    return game_id


def report(game_id, timings):
    npcs = store.open_game(game_id, read_only=True)
    db = store.store(game_id)

    def rows(cypher, **params):
        return db.execute(cypher, params).data()

    world = rows("MATCH (w:World) RETURN w.name AS name, w.description AS description, w.minute AS minute, w.art_style AS art_style, w.laws AS laws, w.intro AS intro")[0]
    print(f"\n{world['name']}, {clock(world['minute'])}: {world['description']}")
    print(f"art style: {world['art_style']}")
    print(f"laws: {world['laws'] or 'none, our physics'}")
    print(f"intro:\n{world['intro'] or '(none)'}")
    known = rows("MATCH (:Player)-[:VISITED]->(p:Place) RETURN p.id AS id ORDER BY id")
    print(f"known places at start: {', '.join(r['id'] for r in known)}")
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
        "r.door AS door, r.locked AS locked, r.key AS key, r.way AS way ORDER BY a, b"
    )
    print(f"\nMap ({len(routes)} routes)")
    for r in routes:
        door = f"  {r['door']}" if r["door"] else ""
        lock = f", locked, key {r['key'] or 'none'}" if r["locked"] else (f", key {r['key']}" if r["key"] else "")
        way = f"  way: {r['way']}" if r["way"] else ""
        print(f"  {r['a']} -- {r['b']}  {r['minutes']} min{door}{lock}{way}")


    people = rows(
        "MATCH (c:Character)-[:AT]->(p:Place) RETURN c.id AS id, c.name AS name, p.id AS at, c.description AS description, "
        "c.looks AS looks, c.role AS role, c.reason AS reason, c.powers AS powers, [(c)-[:HAS]->(i) | i.id] AS has, [(c)-[:MEMBER_OF]->(g) | g.id] AS groups ORDER BY id"
    )
    print(f"\nPeople ({len(people)})")
    for c in people:
        print(f"  {c['id']} ({c['name']}) at {c['at']}, has {c['has'] or '-'}, in {c['groups'] or '-'}")
        print(f"    {c['description']}")
        if c["powers"]:
            print(f"    powers: {c['powers']}")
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
        print(f"  {t['stage']:<32} {t['seconds']:6.1f} s  {tries}  {tokens}")
        for error in t["errors"]:
            print(f"    retried: {error}")
    stages = [t for t in timings if not t["stage"].startswith(("5 mind ", "looks "))]
    print(f"  total {sum(t['seconds'] for t in stages):.1f} s")


def main():
    parser = argparse.ArgumentParser(description="Generate a new game world into saves/<game_id>/")
    parser.add_argument("setting", nargs="?", help='e.g. "a Viking village"; leave out for a random world')
    parser.add_argument("--situation", help='the player\'s situation, e.g. "a getaway driver just out of prison, owing the port boss"')
    parser.add_argument("--size", choices=SIZES, default="small")
    parser.add_argument("--npcs", type=int, default=4, help="1 or more")
    args = parser.parse_args()
    timings = []
    print(f"generating {args.size} world, {args.npcs} NPCs, model {llm.describe()}")
    try:
        game_id = new_game(
            args.setting, args.situation, args.size, args.npcs, timings=timings,
            progress=lambda label, done, total: print(f"[{done}/{total}] {label}", flush=True),
        )
    except (Bad, ValueError, llm.LLMError) as e:
        print_timings(timings)
        sys.exit(f"\nfailed: {e}")
    report(game_id, timings)


if __name__ == "__main__":
    main()
