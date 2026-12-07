import json
import tempfile
from pathlib import Path

from engine import sample, store

WHERE_IS_PLAYER = "MATCH (:Player)-[:AT]->(p:Place) RETURN p.id AS at"


def show(title, value):
    print(f"\n== {title}\n{json.dumps(value, indent=1) if not isinstance(value, str) else value}")


def move(game, to):
    return store.apply_edits(game, [{"link": {"from": "player", "type": "AT", "to": to}}])


def player_at(game):
    return [r["at"] for r in store.query(game, "world", WHERE_IS_PLAYER)["rows"]]


def main():
    store.SAVES = Path(tempfile.mkdtemp())
    game = "check"
    sample.build(game)
    print(f"npcs: {store.open_game(game)}")

    seen = store.notices(game, "forge")
    show("who notices a quiet action at the forge", seen)
    assert seen == {"saw": ["tomas"], "heard": []}
    seen = store.notices(game, "square", loud=True)
    show("who notices a loud action in the square (pip is in the woods, two hops away)", seen)
    assert seen == {"saw": [], "heard": ["brenna", "oswin", "tomas"]}

    moved = move(game, "forge")
    show("move player square -> forge, one LEADS_TO hop", moved)
    assert moved["moves"] == [{"who": "player", "from": "square", "to": "forge", "minutes": 2}]
    assert moved["changed"]["edges"] == [{"source": "player", "type": "AT", "target": "forge"}]
    assert moved["changed"]["removed"]["edges"] == [{"source": "player", "type": "AT", "target": "square"}]
    assert player_at(game) == ["forge"]

    moved = move(game, "mill")
    show("move player forge -> mill, no direct edge, route forge-square-bridge-mill", moved)
    assert moved["moves"] == [{"who": "player", "from": "forge", "to": "mill", "minutes": 9}]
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
        {"update": {"id": "world", "set": {"minute": 0}}},
        {"update": {"id": "tomas", "remove": ["looks"]}},
        {"delete": "tomas"},
        {"teleport": "player"},
    ])
    show("edits that break the schema are refused, each with a reason", refused["refused"])
    assert refused["applied"] == [] and len(refused["refused"]) == 11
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

    store.close_game(game)
    print("\nall checks passed")


if __name__ == "__main__":
    main()
