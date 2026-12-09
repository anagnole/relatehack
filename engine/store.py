import math
import re
from pathlib import Path

import relate

SAVES = Path(__file__).resolve().parent.parent / "saves"
MAX_ROWS = 50
TIMEOUT_SECONDS = 5
LABELS = {"Place", "Character", "Item", "Group", "Event"}
NEEDS_LOOKS = {"Place", "Character", "Item"}
DELETABLE = {"Item", "Group"}
KEPT = {"id", "name", "description", "looks"}
MAP_KEYS = {"map_x", "map_y"}
ENGINE_TYPES = {"VISITED"}
MAP_UNIT = 100
MAP_GAP = 90
ENDS = {
    "AT": ({"Character", "Item", "Event"}, {"Place"}),
    "HAS": ({"Character"}, {"Item"}),
    "IN": ({"Place"}, {"Place"}),
    "LEADS_TO": ({"Place"}, {"Place"}),
    "MEMBER_OF": ({"Character"}, {"Group"}),
    "INVOLVED_IN": ({"Character"}, {"Event"}),
}
SLUG = re.compile(r"[a-z0-9_]+")


def rate(told_by, trust=None, overheard=False):
    """How a memory was come by and how sure its owner is: first-hand is certain, what someone told you is
    weighed by your trust in them (-1 to 1 gives 0.15 to 0.85, a stranger 0.5), overheard speech a little less."""
    if not told_by:
        return {"source": "saw", "confidence": 1.0}
    t = max(-1.0, min(1.0, float(trust or 0)))
    return {"source": "overheard" if overheard else "told", "confidence": round(max(0.05, 0.5 + 0.35 * t - (0.1 if overheard else 0)), 2)}
REL_TYPE = re.compile(r"[A-Z][A-Z0-9_]*")

WORLD_SCHEMA = """World graph, queried with Cypher.
Fixed part, the engine and the app rely on it:
- Labels: World (one node, id 'world': setting, art_style = the look of every picture, kept for the whole game, and minute = the clock, minutes since day 1 00:00), Place, Character (the player is also :Player), Item, Group (family, guild, gang, crew), Event (something that happened in public, with at = the minute it happened).
- Every node has id (a lowercase slug, unique), name, description. Every Place, Character and Item also has looks: concrete visual facts only (a character's age, build, hair, clothes, marks; a place's materials, size, light, furnishings; an item's material, colour, size, condition). Pictures are drawn from looks, so update it when something visible changes. A new kind of thing goes in a kind property, never a new label: Place kind street/building/room, Item kind weapon/food/vehicle.
- (Place)-[:IN]->(Place): room in building in district. enclosed: true on a place with walls (a building, ship, cave) that has places inside it.
- (Place)-[:LEADS_TO {minutes, door, locked, key}]->(Place): a walkable route; one edge works both ways. door (optional) says what closes it ("oak door", "iron gate"); locked: true means it is locked now; key is the id of the Item that opens it.
- (Character|Item|Event)-[:AT]->(Place): where it is, one place each. A carried item has HAS instead of AT.
- (Character)-[:HAS]->(Item), (Character)-[:MEMBER_OF]->(Group).
- (Character)-[:INVOLVED_IN {role}]->(Event): who took part in it; role is did, saw or heard.
- (Player)-[:VISITED {first, last}]->(Place): places the player has been to, with the world minutes of the first and latest arrival. map_x and map_y on a Place are its spot on the player's map. The engine keeps both; never edit them.
Free part: any other relationship between existing nodes, in UPPER_SNAKE_CASE (OWNS, WORKS_AT, MARRIED_TO, KNOWS {as}, OWES {amount}); reuse the types in use before inventing one. Any properties; health, money and the like are plain properties (wounded: true, coins: 12).
Rules the engine enforces: a character moves only along LEADS_TO routes, otherwise the move is refused. A locked route lets through only someone who holds its key; anyone else needs it unlocked first (link the route again with set {locked: false}: unlocked, picked, forced, opened from the other side). Time is the narrator's estimate; a route's minutes are walking time, a guide."""

MIND_SCHEMA = """Mind graph of one NPC, queried with Cypher. It holds what this NPC believes, which may differ from the world.
- (Self {id, name, personality, voice}): one node, id = the NPC's world id; it becomes the NPC's system prompt. personality says how talkative, honest and gossipy the NPC is, which decides how news spreads.
- Character, Place, Item, Event nodes use the world's ids but hold this NPC's version (name, description, anything it believes). Add one when first met or heard of.
- (Memory {text, at, importance, role, source, confidence}): at = the world minute, importance 1 to 10; role (saw or heard) when it records an event this NPC perceived; source = saw, heard, told, overheard or own; confidence 0 to 1, how sure the NPC is (1 for what it saw itself; what it was told is weighed by its trust in the teller). -[:ABOUT]-> every Character, Place, Item or Event it involves; -[:TOLD_BY]->(Character) when heard second-hand.
- (Character)-[:AT {seen}]->(Place) and (Character)-[:HAS {seen}]->(Item): where this NPC last saw someone and what they held; seen is the world minute.
- (Self)-[:FEELS {trust, liking}]->(Character): each from -1 to 1.
- (Routine {what, days, from, to})-[:AT]->(Place): where the NPC usually is; from and to are HH:MM, days in plain words ("every day but the rest day").
- (Self)-[:WANTS]->(Goal {id, text, when, done, at}): a task, id task_1, task_2, ...; when is optional plain words ("tonight", "tomorrow") as of at, the world minute the task was set or last changed; done is true once it is done. Nothing expires on a timer; the NPC changes its own tasks."""

OPEN = "all(r IN relationships(p) WHERE NOT coalesce(r.locked, false) OR r.key IN $keys)"
ROUTE = (
    "MATCH (a:Place {id: $a}), (b:Place {id: $b}) "
    f"MATCH p = shortestPath((a)-[:LEADS_TO*]-(b)) WHERE {OPEN} "
    "RETURN reduce(m = 0, r IN relationships(p) | m + coalesce(r.minutes, 1)) AS minutes, "
    "[i IN range(1, size(relationships(p)) - 1) | {place: nodes(p)[i].id, "
    "after: reduce(m = 0, r IN relationships(p)[0..i] | m + coalesce(r.minutes, 1))}] AS via"
)
LOCKED_ON_ROUTE = (
    "MATCH (a:Place {id: $a}), (b:Place {id: $b}) "
    "MATCH p = shortestPath((a)-[:LEADS_TO*]-(b)) "
    "UNWIND relationships(p) AS r WITH r WHERE coalesce(r.locked, false) AND NOT coalesce(r.key IN $keys, false) "
    "RETURN startNode(r).id AS a, endNode(r).id AS b, coalesce(r.door, 'door') AS door"
)
HAS_ROUTE = "MATCH (:Place {id: $a})-[r:LEADS_TO]-(:Place {id: $b}) RETURN r LIMIT 1"
KEYS = "MATCH (:Character {id: $id})-[:HAS]->(k:Item) RETURN collect(k.id) AS keys"
NODE = "MATCH (n {id: $id}) RETURN labels(n) AS labels, properties(n) AS props"
PLACE_OF = "MATCH ({id: $id})-[:AT]->(p:Place) RETURN p.id AS at"
DROP_OTHER_AT = "MATCH (a {id: $a})-[r:AT]->(x) WHERE x.id <> $b DELETE r RETURN a.id AS source, x.id AS target"
DROP_HOLDERS = "MATCH (x)-[r:HAS]->(a {id: $a}) DELETE r RETURN x.id AS source, a.id AS target"
DROP_OTHER_HOLDERS = "MATCH (x)-[r:HAS]->(b {id: $b}) WHERE x.id <> $a DELETE r RETURN x.id AS source, b.id AS target"
DROP_ITEM_AT = "MATCH (b {id: $b})-[r:AT]->(x) DELETE r RETURN b.id AS source, x.id AS target"
SAW = "MATCH (c:Character)-[:AT]->(:Place {id: $place}) WHERE NOT c:Player RETURN c.id AS id ORDER BY id"
HEARD = (
    "MATCH (c:Character)-[:AT]->(:Place)-[:LEADS_TO]-(:Place {id: $place}) "
    "WHERE NOT c:Player RETURN DISTINCT c.id AS id ORDER BY id"
)
TYPES_IN_USE = "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY n DESC, type"
WHERE_PLAYER = (
    "MATCH (w:World), (me:Player)-[:AT]->(here:Place) OPTIONAL MATCH (me)-[v:VISITED]->(p:Place) "
    "RETURN w.minute AS minute, me.id AS me, here.id AS here, "
    "[x IN collect({id: p.id, first: v.first}) WHERE x.id IS NOT NULL] AS visited"
)
VISIT = (
    "MATCH (me:Player), (p:Place {id: $place}) MERGE (me)-[v:VISITED]->(p) "
    "ON CREATE SET v.first = $minute, v.last = $minute"
)
ARRIVE = f"{VISIT} ON MATCH SET v.last = $minute"
MAP_EXITS = (
    "MATCH (a:Place)-[r:LEADS_TO]-(b:Place) WHERE a.id IN $ids "
    "AND (b.id IN $ids OR NOT (coalesce(r.hidden, false) OR coalesce(b.hidden, false))) "
    "RETURN a.id AS a, b.id AS b, r.minutes AS minutes, r.door AS door, coalesce(r.locked, false) AS locked"
)
MAP_PLACES = (
    "MATCH (p:Place) WHERE p.id IN $ids OPTIONAL MATCH (p)-[:IN]->(up:Place) "
    "RETURN p.id AS id, p.name AS name, p.kind AS kind, p.map_x AS x, p.map_y AS y, collect(up.id)[0] AS parent"
)
MAP_AREAS = (
    "MATCH (p:Place)-[:IN*]->(up:Place) WHERE p.id IN $ids WITH DISTINCT up OPTIONAL MATCH (up)-[:IN]->(top:Place) "
    "RETURN up.id AS id, up.name AS name, up.kind AS kind, collect(top.id)[0] AS parent ORDER BY id"
)
SET_POSITIONS = "UNWIND $rows AS r MATCH (p:Place {id: r.id}) SET p.map_x = r.x, p.map_y = r.y"
NODES = "MATCH (n) RETURN coalesce(n.id, elementId(n)) AS id, labels(n) AS labels, properties(n) AS props"
EDGES = (
    "MATCH (a)-[r]->(b) RETURN coalesce(a.id, elementId(a)) AS source, "
    "coalesce(b.id, elementId(b)) AS target, type(r) AS type, properties(r) AS props"
)

_open = {}


def _path(game_id, target):
    name = "world" if target == "world" else target.removeprefix("npc:")
    if not re.fullmatch(r"[a-z0-9_-]+", game_id) or not re.fullmatch(r"[a-z0-9_-]+", name):
        raise ValueError(f"bad game or target: {game_id!r}, {target!r}")
    if target == "world":
        return SAVES / game_id / "world.rl"
    if target.startswith("npc:"):
        return SAVES / game_id / "npcs" / f"{name}.rl"
    raise ValueError(f"target must be 'world' or 'npc:<id>', not {target!r}")


def store(game_id, target="world", create=False, read_only=False):
    key = (game_id, target)
    if key not in _open:
        path = _path(game_id, target)
        if not path.exists() and not create:
            raise FileNotFoundError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        db = relate.connect(str(path), read_only=read_only)
        db.statement_timeout = TIMEOUT_SECONDS
        _open[key] = db
    return _open[key]


def open_game(game_id, create=False, read_only=False):
    store(game_id, "world", create, read_only)
    npcs = sorted(p.stem for p in (SAVES / game_id / "npcs").glob("*.rl"))
    for npc in npcs:
        store(game_id, f"npc:{npc}", read_only=read_only)
    return npcs


def close_game(game_id):
    for key in [k for k in list(_open) if k[0] == game_id]:
        _open.pop(key).close()


def plain(value):
    if isinstance(value, relate.Node):
        return {"labels": value.labels, **plain(value.properties)}
    if isinstance(value, relate.Relationship):
        return {"type": value.type, **plain(value.properties)}
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _rows(rows):
    result = {"rows": plain(rows[:MAX_ROWS])}
    if len(rows) > MAX_ROWS:
        result["note"] = f"showing {MAX_ROWS} of {len(rows)} rows"
    return result


def query(game_id, target, cypher, params=None):
    db = store(game_id, target)
    db.autocommit = False
    try:
        cursor = db.execute(cypher, params or {})
        rows = cursor.data()
        if any(cursor.stats.values()):
            return {"error": "query is read only and changed nothing; use write to change the graph"}
        return _rows(rows)
    except relate.Error as e:
        return {"error": str(e)}
    finally:
        db.rollback()
        db.autocommit = True


class Refused(Exception):
    pass


def _node(db, node_id):
    rows = db.execute(NODE, {"id": node_id}).data()
    return rows[0] if rows else None


def _existing(db, node_id):
    if not isinstance(node_id, str):
        raise Refused(f"{node_id!r} is not an id")
    node = _node(db, node_id)
    if node is None:
        raise Refused(f"no node with id {node_id!r}")
    return node


def _flat(props):
    for key, value in props.items():
        simple = isinstance(value, (str, int, float, bool))
        if not simple and not (isinstance(value, list) and all(isinstance(v, (str, int, float, bool)) for v in value)):
            raise Refused(f"property {key} must be a string, number, boolean or a list of those")
    return props


def _type(kind):
    if not isinstance(kind, str) or not REL_TYPE.fullmatch(kind):
        raise Refused(f"relationship type {kind!r} must be UPPER_SNAKE_CASE")
    return kind


def _create(db, body, changed, moves):
    label = body.get("label")
    props = {k: v for k, v in body.items() if k != "label" and k not in MAP_KEYS and v is not None}
    if label not in LABELS:
        raise Refused(f"label must be one of {', '.join(sorted(LABELS))}")
    node_id = props.get("id")
    if not isinstance(node_id, str) or not SLUG.fullmatch(node_id):
        raise Refused(f"id {node_id!r} must be a lowercase slug")
    if _node(db, node_id):
        raise Refused(f"id {node_id!r} is taken")
    for key in ("name", "description", *(["looks"] if label in NEEDS_LOOKS else [])):
        if not isinstance(props.get(key), str) or not props[key].strip():
            raise Refused(f"a new {label} needs {key}")
    db.execute(f"CREATE (n:{label}) SET n = $props", {"props": _flat(props)})
    changed["nodes"].append(node_id)


def _update(db, body, changed, moves):
    node = _existing(db, body.get("id"))
    sets = body.get("set") or {}
    removes = [k for k in [*(body.get("remove") or []), *(k for k, v in sets.items() if v is None)] if k not in MAP_KEYS]
    sets = _flat({k: v for k, v in sets.items() if v is not None and k not in MAP_KEYS})
    if "id" in sets or KEPT & set(removes):
        raise Refused(f"id cannot change, and {', '.join(sorted(KEPT))} cannot be removed")
    if body["id"] == "world" and "minute" in [*sets, *removes]:
        raise Refused("the engine keeps the clock; give minutes instead")
    props = {k: v for k, v in {**node["props"], **sets}.items() if k not in removes}
    db.execute("MATCH (n {id: $id}) SET n = $props", {"id": body["id"], "props": props})
    changed["nodes"].append(body["id"])


def _ends(db, body):
    a, b, kind = body.get("from"), body.get("to"), _type(body.get("type"))
    if kind in ENGINE_TYPES:
        raise Refused(f"the engine records {kind} by itself")
    source, target = _existing(db, a), _existing(db, b)
    if a == b:
        raise Refused(f"{kind} from {a} to itself")
    if kind in ENDS:
        froms, tos = ENDS[kind]
        if not froms & set(source["labels"]) or not tos & set(target["labels"]):
            raise Refused(f"{kind} goes from {' or '.join(sorted(froms))} to {' or '.join(sorted(tos))}")
    return a, b, kind, source


def _drop(db, cypher, a, b, kind, changed):
    for row in db.execute(cypher, {"a": a, "b": b}).data():
        changed["removed"]["edges"].append({"source": row["source"], "type": kind, "target": row["target"]})


def _link(db, body, changed, moves):
    a, b, kind, source = _ends(db, body)
    props = _flat(body.get("set") or {})
    if kind == "AT" and "Character" in source["labels"]:
        old = next((r["at"] for r in db.execute(PLACE_OF, {"id": a}).data()), None)
        if old and old != b:
            keys = db.execute(KEYS, {"id": a}).data()[0]["keys"]
            minutes, via = route(db, old, b, keys)
            if minutes is None:
                shut = db.execute(LOCKED_ON_ROUTE, {"a": old, "b": b, "keys": keys}).data()
                if shut:
                    doors = ", ".join(f"the {d['door']} between {d['a']} and {d['b']}" for d in shut)
                    raise Refused(f"locked: {doors}; {a} has no key, so unlock it first (link the route with set locked false) or {a} stays at {old}")
                raise Refused(f"no LEADS_TO route from {old} to {b}; {a} stays at {old}")
            moves.append({"who": a, "from": old, "to": b, "minutes": minutes, "via": via})
    if kind == "AT":
        _drop(db, DROP_OTHER_AT, a, b, "AT", changed)
        _drop(db, DROP_HOLDERS, a, b, "HAS", changed)
    if kind == "HAS":
        _drop(db, DROP_OTHER_HOLDERS, a, b, "HAS", changed)
        _drop(db, DROP_ITEM_AT, a, b, "AT", changed)
    if kind == "LEADS_TO" and "minutes" not in props and not db.execute(HAS_ROUTE, {"a": a, "b": b}).data():
        raise Refused(f"there is no route between {a} and {b} to change; a new route needs minutes")
    pattern = "(a)-[r:LEADS_TO]-(b)" if kind == "LEADS_TO" else f"(a)-[r:{kind}]->(b)"
    db.execute(f"MATCH (a {{id: $a}}), (b {{id: $b}}) MERGE {pattern} SET r += $props", {"a": a, "b": b, "props": props})
    changed["edges"].append({"source": a, "type": kind, "target": b})


def _unlink(db, body, changed, moves):
    a, b, kind, source = _ends(db, body)
    if kind == "AT" and "Character" in source["labels"]:
        raise Refused("a character always has one AT; link a new AT to move them")
    pattern = "-[r:LEADS_TO]-" if kind == "LEADS_TO" else f"-[r:{kind}]->"
    gone = db.execute(f"MATCH (a {{id: $a}}){pattern}(b {{id: $b}}) DELETE r RETURN count(*) AS n", {"a": a, "b": b}).data()
    if not gone or not gone[0]["n"]:
        raise Refused(f"there is no {a} {kind} {b} to remove")
    changed["removed"]["edges"].append({"source": a, "type": kind, "target": b})


def _delete(db, node_id, changed, moves):
    node = _existing(db, node_id)
    if not DELETABLE & set(node["labels"]):
        raise Refused(f"only {' and '.join(sorted(DELETABLE))} nodes can be deleted; update {node_id} instead")
    db.execute("MATCH (n {id: $id}) DETACH DELETE n", {"id": node_id})
    changed["removed"]["nodes"].append(node_id)


EDITS = {"create": _create, "update": _update, "link": _link, "unlink": _unlink, "delete": _delete}


def apply_edits(game_id, edits, changed=None):
    db = store(game_id)
    changed = changed if changed is not None else {"nodes": [], "edges": [], "removed": {"nodes": [], "edges": []}}
    result = {"applied": [], "refused": [], "moves": [], "changed": changed}
    for edit in edits if isinstance(edits, list) else [edits]:
        try:
            if not isinstance(edit, dict) or len(edit) != 1 or next(iter(edit)) not in EDITS:
                raise Refused(f"an edit is one object with one key: {', '.join(EDITS)}")
            verb, body = next(iter(edit.items()))
            if verb != "delete" and not isinstance(body, dict):
                raise Refused(f"{verb} takes an object")
            EDITS[verb](db, body, changed, result["moves"])
        except Refused as e:
            result["refused"].append({"edit": edit, "reason": str(e)})
        except relate.Error as e:
            result["refused"].append({"edit": edit, "reason": f"the store refused it: {e}"})
        else:
            result["applied"].append(edit)
    _on_map(db, result["moves"], changed)
    return result


def _visit(db, cypher, me, place, minute, changed):
    cursor = db.execute(cypher, {"place": place, "minute": minute})
    cursor.data()
    if cursor.stats["relationships_created"]:
        changed["edges"].append({"source": me, "type": "VISITED", "target": place})


def _on_map(db, moves, changed):
    rows = db.execute(WHERE_PLAYER).data()
    if not rows:
        return
    me, minute = rows[0]["me"], rows[0]["minute"]
    for move in (m for m in moves if m["who"] == me):
        for stop in [*move["via"], {"place": move["to"], "after": move["minutes"]}]:
            _visit(db, ARRIVE, me, stop["place"], minute + stop["after"], changed)
        minute += move["minutes"]
    _visit(db, VISIT, me, rows[0]["here"], rows[0]["minute"], changed)
    new = _map(db)[1]
    if new:
        db.execute(SET_POSITIONS, {"rows": [{"id": i, "x": x, "y": y} for i, (x, y) in new.items()]})


def place_on_map(game_id):
    _on_map(store(game_id), [], {"nodes": [], "edges": [], "removed": {"nodes": [], "edges": []}})


def map_data(game_id):
    return _map(store(game_id))[0]


def _map(db):
    rows = db.execute(WHERE_PLAYER).data()
    if not rows:
        return {"here": None, "places": [], "areas": [], "routes": []}, {}
    first = {v["id"]: v["first"] for v in rows[0]["visited"]}
    first.setdefault(rows[0]["here"], rows[0]["minute"])
    routes = {}
    for r in db.execute(MAP_EXITS, {"ids": list(first)}).data():
        key = tuple(sorted((r["a"], r["b"])))
        routes.setdefault(key, {"source": r["a"], "target": r["b"], "minutes": r["minutes"], "door": r["door"], "locked": r["locked"]})
    ids = sorted(set(first) | {i for key in routes for i in key})
    places = {p["id"]: p for p in plain(db.execute(MAP_PLACES, {"ids": ids}).data())}
    new = _layout(places, list(routes.values()), first)
    for i, (x, y) in new.items():
        places[i]["x"], places[i]["y"] = x, y
    listed = sorted(places.values(), key=lambda p: (p["id"] not in first, first.get(p["id"]) or 0, p["id"]))
    data = {
        "here": rows[0]["here"],
        "places": [{**p, "visited": p["id"] in first} for p in listed],
        "areas": plain(db.execute(MAP_AREAS, {"ids": ids}).data()),
        "routes": list(routes.values()),
    }
    return data, new


def _walk(minutes):
    return minutes if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and minutes > 0 else 1


def _layout(places, routes, first):
    placed = {i: (p["x"], p["y"]) for i, p in places.items() if p["x"] is not None and p["y"] is not None}
    near = {i: [] for i in places}
    for r in routes:
        near[r["source"]].append((_walk(r["minutes"]), r["target"]))
        near[r["target"]].append((_walk(r["minutes"]), r["source"]))
    todo = sorted((i for i in places if i not in placed), key=lambda i: (i not in first, first.get(i) or 0, i))
    new = {}
    while todo:
        place = next((i for i in todo if any(a in placed for _, a in near[i])), todo[0])
        todo.remove(place)
        anchors = sorted((m, a) for m, a in near[place] if a in placed)
        if anchors:
            minutes, anchor = anchors[0]
            new[place] = _spot(placed, anchor, minutes, [placed[n] for _, n in near[anchor] if n in placed])
        else:
            new[place] = _spot(placed, next(iter(placed)), 1, []) if placed else (0, 0)
        placed[place] = new[place]
    return new


def _spot(placed, anchor, minutes, around):
    ax, ay = placed[anchor]
    taken = [math.atan2(y - ay, x - ax) for x, y in around]

    def spread(k):
        return min((abs((k * math.pi / 8 - t + math.pi) % (2 * math.pi) - math.pi) for t in taken), default=0)

    reach = MAP_UNIT * math.sqrt(min(minutes, 16))
    angles = sorted(range(16), key=lambda k: (-spread(k), k))
    for grow in (1, 1.5, 2, 3, 4):
        for k in angles:
            x = round(ax + reach * grow * math.cos(k * math.pi / 8))
            y = round(ay + reach * grow * math.sin(k * math.pi / 8))
            if all(math.hypot(x - px, y - py) >= MAP_GAP for px, py in placed.values()):
                return x, y
    return x, y


def route(db, a, b, keys=()):
    """Walking minutes of the shortest open route from a to b, and the places passed on the way, each with the
    minutes after setting off: (None, []) when there is no open route."""
    if a == b:
        return 0, []
    rows = db.execute(ROUTE, {"a": a, "b": b, "keys": list(keys)}).data()
    return (rows[0]["minutes"], rows[0]["via"]) if rows else (None, [])


def notices(game_id, place, loud=False):
    db = store(game_id)
    saw = [r["id"] for r in db.execute(SAW, {"place": place}).data()]
    heard = [r["id"] for r in db.execute(HEARD, {"place": place}).data()] if loud else []
    return {"saw": saw, "heard": [c for c in heard if c not in saw]}


def schema_text(game_id, target="world"):
    rows = store(game_id, target).execute(TYPES_IN_USE).data()
    used = ", ".join(f"{r['type']} ({r['n']})" for r in rows) or "none yet"
    base = WORLD_SCHEMA if target == "world" else MIND_SCHEMA
    return f"{base}\nRelationship types in use: {used}."


def graph(game_id, target="world"):
    db = store(game_id, target)
    return {"nodes": plain(db.execute(NODES).data()), "edges": plain(db.execute(EDGES).data())}
