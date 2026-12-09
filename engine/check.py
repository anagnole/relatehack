import json
import math
import tempfile
from pathlib import Path

from engine import embed, generate, npcs, sample, store, trace

WHERE_IS_PLAYER = "MATCH (:Player)-[:AT]->(p:Place) RETURN p.id AS at"


def show(title, value):
    print(f"\n== {title}\n{json.dumps(value, indent=1) if not isinstance(value, str) else value}")


def move(game, to):
    return store.apply_edits(game, [{"link": {"from": "player", "type": "AT", "to": to}}])


def player_at(game):
    return [r["at"] for r in store.query(game, "world", WHERE_IS_PLAYER)["rows"]]


def places_check(routes, enclosed=None):
    """Runs the generator's stage 1 check on a small village and returns its error, or None."""
    tree = {
        "village": None, "street": "village", "yard": "village",
        "inn": "village", "taproom": "inn", "cellar": "inn", "quarters": "inn", "bedroom": "quarters",
        "smithy": "village", "forge_room": "smithy", "hut": "village",
    }
    flags = {"street": False, "yard": False, "inn": True, "quarters": True, "smithy": True, "hut": True, **(enclosed or {})}
    places = [
        {"id": i, "name": i, "kind": "place", "description": i, "looks": f"a plain test place called {i}, nothing more", "in": up,
         **({"enclosed": flags[i]} if i in flags and flags[i] is not None else {})}
        for i, up in tree.items()
    ]
    data = {"world": {"name": "Test", "hour": 9, "art_style": "ink"}, "places": places, "routes": routes}
    try:
        w = generate.check_places(len(places))(data)
    except generate.Bad as e:
        return str(e)
    kept = {frozenset((r["a"], r["b"])) for r in w["routes"]}
    return [f"{r['from']} - {r['to']}" for r in routes if frozenset((r["from"], r["to"])) not in kept] or None


def generator_checks():
    base = [
        {"from": "street", "to": "taproom", "minutes": 1}, {"from": "taproom", "to": "cellar", "minutes": 1},
        {"from": "street", "to": "forge_room", "minutes": 2},
        {"from": "street", "to": "yard", "minutes": 2}, {"from": "yard", "to": "hut", "minutes": 1},
        {"from": "taproom", "to": "bedroom", "minutes": 1},
    ]
    ok = places_check(base)
    show("map that keeps to its walls (rooms to rooms, through the inn's private quarters' door, entrance rooms to the street, a hut to its yard)", ok)
    assert ok is None
    for route, what in [
        ("cellar - forge_room", "route from the inn's cellar straight into the smithy"),
        ("street - bedroom", "route from the street into a bedroom inside the inn's private quarters"),
        ("hut - taproom", "route from a hut with no rooms straight into the taproom"),
        ("street - inn", "route to a building that has rooms instead of its entrance room"),
    ]:
        a, b = route.split(" - ")
        dropped = places_check(base + [{"from": a, "to": b, "minutes": 1}])
        show(f"{what}, with the map still whole without it: dropped", dropped)
        assert dropped == [route]
    no_street = [r for r in base if r["to"] != "forge_room"]
    bad = places_check(no_street + [{"from": "cellar", "to": "forge_room", "minutes": 1}])
    show("the same cellar-to-smithy route as the smithy's only way in: retried", bad)
    assert "walls of inn and smithy" in bad and "forge_room cannot be reached" in bad
    bad = places_check(base, enclosed={"smithy": None})
    show("a building with rooms that does not say whether it is enclosed", bad)
    assert "enclosed true or false for smithy" in bad
    bad = places_check(base + [{"from": "street", "to": "hut", "minutes": 1, "locked": True, "key": "hut_key"}])
    show("a locked route with no door", bad)
    assert "no door" in bad
    w = generate.check_places(3)({"world": {"name": "T", "hour": 9, "art_style": "ink"}, "places": [
        {"id": i, "name": i, "description": i, "looks": "a plain test place, nothing more at all", "in": up, "enclosed": e}
        for i, up, e in [("v", None, False), ("a", "v", False), ("b", "v", True)]
    ], "routes": [{"from": "a", "to": "b", "minutes": 1, "door": "oak door", "locked": "true", "key": "b_key"}]})
    show("a locked door and the key it asks the next stage for", {"routes": w["routes"], "keys": w["keys"]})
    assert w["routes"][0]["props"] == {"minutes": 1, "door": "oak door", "locked": True, "key": "b_key"} and w["keys"] == {"b_key": ["a - b (oak door)"]}
    w.update({"characters": {}, "groups": {}, "items": {}, "events": {}})
    people = {"characters": [], "items": []}
    try:
        generate.check_people(w, 0)(people)
        raise AssertionError("a missing key item passed")
    except generate.Bad as e:
        show("people stage without the key item", str(e))
        assert "b_key" in str(e)


def provenance_checks(game):
    """A rumour Oswin was told, restated in his own words, must not come out first-hand."""
    minute = store.store(game).execute("MATCH (w:World) RETURN w.minute AS m").data()[0]["m"] + 5000
    told = {"label": "Memory", "text": 'Brenna said to Oswin: "Pip took the ale casks."', "importance": 6, "told_by": "brenna", "about": ["pip"], "source": "told"}
    own = {"label": "Memory", "text": "Pip took the ale casks, it seems.", "importance": 6, "about": ["pip"], "confidence": 0.9}
    unrelated = {"label": "Memory", "text": "The mill wheel needs new grease before the week is out.", "importance": 4, "about": ["pip"]}
    acted = {"label": "Memory", "text": "I told Brenna the ale casks were none of my business.", "importance": 4, "about": ["pip"]}
    later = {"label": "Memory", "text": "Pip took the ale casks, it seems.", "importance": 6, "about": ["pip"]}
    npcs.apply_mind(game, "oswin", [{"create": told}, {"create": own}, {"create": unrelated}, {"create": acted}], minute)
    npcs.apply_mind(game, "oswin", [{"create": later}], minute + 60)
    got = {}
    mind = npcs.mind_of(game, "oswin")
    for m in mind.execute("MATCH (m:Memory) WHERE m.at >= $at OPTIONAL MATCH (m)-[:TOLD_BY]->(t) RETURN m.text AS text, m.source AS source, m.confidence AS confidence, t.id AS by ORDER BY m.at", {"at": minute}).data():
        got.setdefault(m["text"], []).append(m)
    show("Oswin's memories of a rumour, restated and not", got)
    same_scene, later_scene = got[own["text"]]
    assert same_scene["source"] == "told" and same_scene["by"] == "brenna" and same_scene["confidence"] == 0.64
    assert later_scene["source"] == "own" and later_scene["by"] is None, "a later scene is not the rumour's"
    for other in (unrelated, acted):
        assert got[other["text"]][0]["source"] == "own" and got[other["text"]][0]["by"] is None


def time_checks(game):
    minute = store.store(game).execute("MATCH (w:World) RETURN w.minute AS m").data()[0]["m"]
    npcs.apply_mind(game, "oswin", [{"create": {"label": "Goal", "text": "Ask the smith about the gear.", "when": "tomorrow"}}], minute)
    task = [t for t in npcs.mind_context(game, "oswin", [])["tasks"] if t["text"].startswith("Ask the smith")][0]
    npcs.apply_mind(game, "oswin", [{"update": {"id": task["id"], "set": {"when": "tonight"}}}], minute + 1440)
    tasks = npcs.mind_context(game, "oswin", [])["tasks"]
    show("a task set on one day and changed the next, as Oswin reads them", tasks)
    assert {"id": task["id"], "text": "Ask the smith about the gear.", "when": "tomorrow", "set": generate.clock(minute)} == task
    assert [t for t in tasks if t["id"] == task["id"]][0]["set"] == generate.clock(minute + 1440)
    assert all("set" in t for t in tasks), "every sample task carries the minute it was set"

    steps, real = [], npcs.meanwhile_steps
    npcs.meanwhile_steps = lambda g, w, last, marks, reacted: steps.extend(
        (b - a, sorted(reacted) if i == 0 else []) for i, (a, b) in enumerate(zip([last, *marks], marks))
    )
    try:
        for span in (10, 40, 600, 1440):
            steps.clear()
            store.store(game).execute("MATCH (w:World) SET w.meanwhile_at = w.minute - $span", {"span": span})
            npcs.run_meanwhile(game, span, {"pip"})
            show(f"meanwhile steps for {span} minutes (pip reacted this turn)", steps)
            assert sum(s for s, _ in steps) == (span if span >= npcs.MEANWHILE_EVERY else 0)
            assert len(steps) <= npcs.MEANWHILE_STEPS and all(r == [] for _, r in steps[1:])
            assert not steps or steps[0][1] == ["pip"]
    finally:
        npcs.meanwhile_steps = real


def spots(shown):
    return {p["id"]: (p["x"], p["y"]) for p in shown["places"]}


def closest(shown):
    points = list(spots(shown).values())
    return min(math.hypot(a[0] - b[0], a[1] - b[1]) for i, a in enumerate(points) for b in points[i + 1 :])


def map_checks(game, first_map):
    start = store.store(game).execute("MATCH (w:World) RETURN w.minute AS m").data()[0]["m"]
    visits = store.query(game, "world", "MATCH (:Player)-[v:VISITED]->(p:Place) RETURN p.id AS place, v.first AS first, v.last AS last ORDER BY first, place")["rows"]
    show("VISITED after square -> forge -> (square, bridge) -> mill, with first and latest arrival", visits)
    assert visits == [
        {"place": "square", "first": start, "last": start + 2},
        {"place": "forge", "first": start + 2, "last": start + 2},
        {"place": "bridge", "first": start + 5, "last": start + 5},
        {"place": "mill", "first": start + 9, "last": start + 9},
    ]
    walked = store.map_data(game)
    show("the map at the mill", walked)
    assert walked["here"] == "mill" and [p["id"] for p in walked["places"] if p["visited"]] == ["square", "forge", "bridge", "mill"]
    assert all(spots(walked)[i] == xy for i, xy in spots(first_map).items()), "places placed at the start never move"
    assert closest(walked) >= store.MAP_GAP

    grown = store.apply_edits(game, [
        {"create": {"label": "Place", "id": "millpond", "kind": "wilds", "name": "Millpond", "description": "Still water behind the mill.", "looks": "A dark pond ringed with reeds and a rotten jetty.", "map_x": 0, "map_y": 0}},
        {"link": {"from": "millpond", "type": "IN", "to": "brackenford"}},
        {"link": {"from": "mill", "type": "LEADS_TO", "to": "millpond", "set": {"minutes": 2}}},
        {"create": {"label": "Place", "id": "tunnel", "kind": "tunnel", "name": "Tunnel", "description": "A smugglers' tunnel.", "looks": "A low brick tunnel, dripping.", "hidden": True}},
        {"link": {"from": "mill", "type": "LEADS_TO", "to": "tunnel", "set": {"minutes": 3}}},
        {"link": {"from": "bridge", "type": "LEADS_TO", "to": "mill", "set": {"locked": True}}},
        {"update": {"id": "square", "set": {"map_x": 999}, "remove": ["map_y"]}},
    ])
    grew = store.map_data(game)
    show("the narrator adds a millpond and a hidden tunnel next to the mill, and locks the mill door again", grew)
    assert grown["refused"] == []
    pond = [p for p in grew["places"] if p["id"] == "millpond"][0]
    stored = store.query(game, "world", "MATCH (p:Place {id: 'millpond'}) RETURN p.map_x AS x, p.map_y AS y")["rows"][0]
    assert not pond["visited"] and pond["parent"] == "brackenford" and (pond["x"], pond["y"]) == (stored["x"], stored["y"]) != (0, 0)
    assert "tunnel" not in spots(grew)
    door = [r for r in grew["routes"] if {r["source"], r["target"]} == {"bridge", "mill"}][0]
    assert door["locked"] is True and door["door"] == "heavy oak door with an iron lock"
    assert all(spots(grew)[i] == xy for i, xy in spots(walked).items()) and closest(grew) >= store.MAP_GAP

    sample.build("old")
    db = store.store("old")
    db.execute("MATCH (:Player)-[v:VISITED]->() DELETE v")
    db.execute("MATCH (p:Place) REMOVE p.map_x, p.map_y")
    store.close_game("old")
    before = (store.SAVES / "old" / "world.rl").read_bytes()
    store.open_game("old", read_only=True)
    old = store.map_data("old")
    store.close_game("old")
    show("a save from before the map, opened read-only: positions worked out on the fly, nothing written", spots(old))
    assert (store.SAVES / "old" / "world.rl").read_bytes() == before
    assert spots(old) == spots(first_map) and [p["id"] for p in old["places"] if p["visited"]] == ["square"]


def embed_checks(game):
    """Semantic recall on Relate's vector index (the offline `hash` stand-in): a memory about nobody concerned surfaces
    because it is like the cue, the vectors and the index survive closing and reopening the store, and with EMBED_MODEL
    unset rank is the graph score alone."""
    import os
    keep = os.environ.get("EMBED_MODEL")
    try:
        os.environ["EMBED_MODEL"] = ""
        mind = npcs.mind_of(game, "brenna")
        plain, _ = npcs.rank(mind, [], 6, cue="someone asks who owes coins for the winter ale")
        assert plain == [], "with embeddings off, nothing is chosen without a concerned id"
        os.environ["EMBED_MODEL"] = "hash"
        embed._down_until = 0.0
        about, _ = npcs.rank(mind, [], 6, cue="someone asks who owes coins for the winter ale", explain=True)
        show("Brenna's memories for a cue about money owed, no one concerned", about)
        best = max(about, key=lambda m: m["parts"].get("similar", 0))
        assert best["text"].startswith("Tomas still owes") and best["parts"]["similar"] > 0.3
        store.close_game(game)
        store.open_game(game)
        mind = npcs.mind_of(game, "brenna")
        assert mind.execute("MATCH (m:Memory) WHERE m.emb IS NULL RETURN count(m) AS n").data() == [{"n": 0}], "vectors are stored"
        found = mind.execute(
            "MATCH (m:Memory) SEARCH m IN (VECTOR INDEX memory_embeddings FOR vector($v, 256, FLOAT32) LIMIT 1) SCORE AS s RETURN m.text AS text",
            {"v": embed.hashed("pip hanging round the back door at closing time")},
        ).data()
        assert found and found[0]["text"].startswith("Pip was hanging"), "the index answers after a reopen"
        embed.HASH_DIMENSIONS = 128
        about, _ = npcs.rank(mind, [], 6, cue="someone asks who owes coins for the winter ale", explain=True)
        assert any(m["parts"].get("similar") for m in about), "after a change of vector size the index is rebuilt and answers"
    finally:
        embed.HASH_DIMENSIONS = 256
        os.environ["EMBED_MODEL"] = keep or ""


def trace_checks(game):
    """The rumour trace follows TOLD_BY through the minds to where it began: Tomas saw it, told Brenna, who told Oswin,
    with Brenna's older, weaker memory about Pip passed over for the one that says the same thing; a teller with nothing
    on it ends the chain honestly; nothing is written."""
    base = store.store(game).execute("MATCH (w:World) RETURN w.minute AS m").data()[0]["m"] + 9000

    def remember(npc, mid, text, at, source, confidence, told_by=None, about=("pip",)):
        db = npcs.mind_of(game, npc)
        db.execute("CREATE (:Memory {id: $id, text: $text, at: $at, importance: 6, source: $source, confidence: $c})",
                   {"id": mid, "text": text, "at": at, "source": source, "c": confidence})
        for x in about:
            db.execute("MATCH (m:Memory {id: $m}), (x {id: $x}) CREATE (m)-[:ABOUT]->(x)", {"m": mid, "x": x})
        if told_by:
            db.execute("MATCH (m:Memory {id: $m}), (t {id: $t}) CREATE (m)-[:TOLD_BY]->(t)", {"m": mid, "t": told_by})

    key = npcs.mind_of(game, "oswin").execute("MATCH (m:Memory) WHERE m.text STARTS WITH 'Brenna says Pip stole' RETURN elementId(m) AS k").data()[0]["k"]
    built_in = trace.trace(game, "oswin", key)
    show("the sample's own rumour: Oswin's memory that Brenna told him", [(h["npc"], h["source"], h["confidence"], h["match"]) for h in built_in])
    assert [h["npc"] for h in built_in] == ["tomas", "brenna", "oswin"] and [h["confidence"] for h in built_in] == [1.0, 0.71, 0.64]
    remember("tomas", "tr_saw", "Pip carried two ale casks out through the back lane.", base, "saw", 1.0)
    remember("brenna", "tr_told", "Tomas told me Pip carried two ale casks out through the back lane.", base + 30, "told", 0.78, "tomas")
    remember("oswin", "tr_heard", "Brenna says Pip carried the ale casks out the back way.", base + 60, "told", 0.64, "brenna")
    remember("oswin", "tr_alone", "Pip told me the flood took my rowboat.", base + 70, "told", 0.5, "pip", about=("pip", "rowboat"))
    chain = trace.trace(game, "oswin", "tr_heard")
    show("the rumour trace for Oswin's memory, Tomas to Oswin", [(h["npc"], h["source"], h["confidence"], h["match"]) for h in chain])
    assert [h["npc"] for h in chain] == ["tomas", "brenna", "oswin"]
    assert [h["source"] for h in chain] == ["saw", "told", "told"] and [h["confidence"] for h in chain] == [1.0, 0.78, 0.64]
    assert [h["memory"] for h in chain] == ["tr_saw", "tr_told", "tr_heard"], "the older, weaker memory about Pip is passed over"
    assert [h["match"] for h in chain] == ["words", "words", None] and chain[0]["name"] == "Tomas"
    assert [h["npc"] for h in trace.trace(game, "brenna", "tr_told")] == ["tomas", "brenna"]
    assert len(trace.trace(game, "tomas", "tr_saw")) == 1, "a first-hand memory is its own chain"
    ended = trace.trace(game, "oswin", "tr_alone")
    show("a teller with nothing on it ends the chain", [(h["npc"], h["text"], h["match"]) for h in ended])
    assert [h["npc"] for h in ended] == ["pip", "oswin"] and ended[0]["text"] is None and ended[0]["match"] == "none"
    remember("tomas", "tr_loop", "Oswin says Pip carried the ale casks out the back way.", base + 90, "told", 0.5, "oswin")
    around = trace.trace(game, "tomas", "tr_loop")
    show("a rumour that comes back round to its first teller", [(h["npc"], h["match"]) for h in around])
    assert [h["npc"] for h in around] == ["tomas", "brenna", "oswin", "tomas"] and around[0]["match"] == "loop" and around[0]["text"] is None
    try:
        trace.trace(game, "oswin", "no_such_memory")
        raise AssertionError("an unknown memory is refused")
    except LookupError:
        pass


def main():
    generator_checks()
    store.SAVES = Path(tempfile.mkdtemp())
    game = "check"
    sample.build(game)
    print(f"npcs: {store.open_game(game)}")
    first_map = store.map_data(game)
    show("the map when the game starts: the start place and its exits", first_map)
    assert first_map["here"] == "square" and [p["id"] for p in first_map["places"] if p["visited"]] == ["square"]

    seen = store.notices(game, "forge")
    show("who notices a quiet action at the forge", seen)
    assert seen == {"saw": ["tomas"], "heard": []}
    seen = store.notices(game, "square", loud=True)
    show("who notices a loud action in the square (pip is in the woods, two hops away)", seen)
    assert seen == {"saw": [], "heard": ["brenna", "oswin", "tomas"]}

    moved = move(game, "forge")
    show("move player square -> forge, one LEADS_TO hop", moved)
    assert moved["moves"] == [{"who": "player", "from": "square", "to": "forge", "minutes": 2, "via": []}]
    assert moved["changed"]["edges"] == [{"source": "player", "type": "AT", "target": "forge"}, {"source": "player", "type": "VISITED", "target": "forge"}]
    assert moved["changed"]["removed"]["edges"] == [{"source": "player", "type": "AT", "target": "square"}]
    assert player_at(game) == ["forge"]

    moved = move(game, "mill")
    show("move player forge -> mill: the mill door is locked and the player has no key", moved)
    made = store.apply_edits(game, [{"link": {"from": "square", "type": "LEADS_TO", "to": "mill", "set": {"locked": False}}}])
    show("unlocking a pair of places with no route between them makes no shortcut", made["refused"])
    assert made["applied"] == [] and "no route between square and mill" in made["refused"][0]["reason"]
    assert moved["applied"] == [] and "locked: the heavy oak door with an iron lock between bridge and mill" in moved["refused"][0]["reason"]
    assert player_at(game) == ["forge"]

    keyed = store.apply_edits(game, [{"link": {"from": "oswin", "type": "AT", "to": "mill"}}, {"link": {"from": "oswin", "type": "AT", "to": "taproom"}}])
    show("Oswin holds the mill key: he walks in and out with the door still locked", keyed["moves"])
    assert keyed["refused"] == [] and [m["to"] for m in keyed["moves"]] == ["mill", "taproom"]
    assert store.query(game, "world", "MATCH ()-[r:LEADS_TO]-(:Place {id: 'mill'}) RETURN r.locked AS locked")["rows"] == [{"locked": True}]

    assert store.apply_edits(game, [{"link": {"from": "pip", "type": "AT", "to": "square"}}])["refused"] == []
    moved = store.apply_edits(game, [
        {"link": {"from": "mill", "type": "LEADS_TO", "to": "bridge", "set": {"locked": False}}},
        {"link": {"from": "player", "type": "AT", "to": "mill"}},
    ])
    show("the door is forced open, then the player walks forge -> mill, route forge-square-bridge-mill", moved)
    via = [{"place": "square", "after": 2}, {"place": "bridge", "after": 5}]
    assert moved["refused"] == [] and moved["moves"] == [{"who": "player", "from": "forge", "to": "mill", "minutes": 9, "via": via}]
    start = store.store(game).execute("MATCH (w:World) RETURN w.minute AS m").data()[0]["m"]
    passed = npcs.passers_by(game, moved["moves"], start)
    show("Pip stands in the square and sees the player pass on the way to the mill", passed)
    assert passed == [{"npc": "pip", "saw": "player", "at": "square", "minute": start + 2}]
    pip = store.query(game, "npc:pip", "MATCH (m:Memory) WHERE m.text STARTS WITH 'I saw' MATCH (c {id: 'player'})-[s:AT]->(p) RETURN m.text AS text, m.at AS at, p.id AS seen_at, s.seen AS seen")["rows"]
    show("Pip's mind afterwards", pip)
    assert pip == [{"text": "I saw the stranger (woman of about thirty, lean) pass through Market Square, going toward Old Bridge.", "at": start + 2, "seen_at": "square", "seen": start + 2}]
    assert store.query(game, "world", "MATCH ()-[r:LEADS_TO]-(:Place {id: 'mill'}) RETURN count(r) AS n")["rows"] == [{"n": 1}]
    assert player_at(game) == ["mill"]

    moved = move(game, "isle")
    show("move player mill -> isle, no route at all", moved)
    assert moved["applied"] == [] and "no LEADS_TO route" in moved["refused"][0]["reason"]
    assert player_at(game) == ["mill"]

    taken = store.apply_edits(game, [
        {"create": {"label": "Item", "id": "torch", "name": "Torch", "description": "Pitch-soaked rag on a stick.", "looks": "A short stick wrapped in a black, pitch-soaked rag.", "lit": False}},
        {"link": {"from": "torch", "type": "AT", "to": "mill"}},
        {"link": {"from": "player", "type": "HAS", "to": "torch"}},
        {"update": {"id": "torch", "set": {"lit": True, "looks": "A short stick with a burning pitch-soaked rag."}}},
        {"link": {"from": "player", "type": "HAS", "to": "hammer"}},
        {"link": {"from": "oswin", "type": "OWES", "to": "player", "set": {"amount": 3}}},
        {"link": {"from": "oswin", "type": "OWES", "to": "player", "set": {"amount": 5}}},
        {"unlink": {"from": "pip", "type": "TOOK", "to": "ale_casks"}},
        {"delete": "gear_wheel"},
    ])
    show("create, place, pick up, light a torch; take the hammer from Tomas; a debt set twice; unlink; delete", taken)
    assert taken["refused"] == []
    held = store.query(game, "world", "MATCH (c)-[:HAS]->(i) WHERE i.id IN ['torch', 'hammer'] RETURN c.id AS who, i.id AS item, i.lit AS lit, [(i)-[:AT]->(p) | p.id] AS at ORDER BY item")["rows"]
    assert held == [{"who": "player", "item": "hammer", "lit": None, "at": []}, {"who": "player", "item": "torch", "lit": True, "at": []}]
    assert {"source": "tomas", "type": "HAS", "target": "hammer"} in taken["changed"]["removed"]["edges"]
    owes = store.query(game, "world", "MATCH (:Character {id: 'oswin'})-[r:OWES]->(:Player) RETURN r.amount AS amount")["rows"]
    assert owes == [{"amount": 5}]
    assert taken["changed"]["removed"]["nodes"] == ["gear_wheel"]

    refused = store.apply_edits(game, [
        {"create": {"label": "Dragon", "id": "smaug", "name": "Smaug", "description": "A dragon."}},
        {"create": {"label": "Item", "id": "rope", "name": "Rope", "description": "Hemp rope."}},
        {"create": {"label": "Item", "id": "hammer", "name": "Hammer", "description": "Another.", "looks": "A hammer."}},
        {"link": {"from": "player", "type": "owes", "to": "tomas"}},
        {"link": {"from": "player", "type": "HAS", "to": "mill"}},
        {"link": {"from": "player", "type": "KNOWS", "to": "nobody"}},
        {"unlink": {"from": "player", "type": "AT", "to": "mill"}},
        {"link": {"from": "player", "type": "VISITED", "to": "isle"}},
        {"update": {"id": "world", "set": {"minute": 0}}},
        {"update": {"id": "tomas", "remove": ["looks"]}},
        {"delete": "tomas"},
        {"teleport": "player"},
    ])
    show("edits that break the schema are refused, each with a reason", refused["refused"])
    assert refused["applied"] == [] and len(refused["refused"]) == 12
    assert refused["changed"] == {"nodes": [], "edges": [], "removed": {"nodes": [], "edges": []}}

    refused = store.query(game, "world", "CREATE (:Item {id: 'x'})")
    show("query tool refuses a write", refused)
    assert "error" in refused
    assert store.query(game, "world", "MATCH (n:Item {id: 'x'}) RETURN n")["rows"] == []
    broken = store.query(game, "world", "MATCH (n RETURN n")
    show("a Cypher error comes back as the tool result", broken)
    assert "error" in broken

    show("schema text for the narrator", store.schema_text(game, "world"))

    world = store.graph(game, "world")
    show("graph(world): counts", {"nodes": len(world["nodes"]), "edges": len(world["edges"])})
    show("graph(world): first node and first edge", [world["nodes"][0], world["edges"][0]])
    assert len(world["nodes"]) > 20 and len(world["edges"]) > 40

    mind = store.graph(game, "npc:oswin")
    show("graph(npc:oswin): counts", {"nodes": len(mind["nodes"]), "edges": len(mind["edges"])})
    show(
        "graph(npc:oswin): memories and who told him",
        [e for e in mind["edges"] if e["type"] == "TOLD_BY"]
        + [n["props"] for n in mind["nodes"] if "Memory" in n["labels"]],
    )
    assert any(n["labels"] == ["Self"] for n in mind["nodes"])

    map_checks(game, first_map)
    time_checks(game)
    provenance_checks(game)
    embed_checks(game)
    trace_checks(game)
    store.close_game(game)
    print("\nall checks passed")


if __name__ == "__main__":
    main()
