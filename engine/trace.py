"""Rumour trace: how does an NPC know something, and through whom did it reach them.

Read-only over the NPC minds. A memory that someone else told an NPC (TOLD_BY) is followed into the teller's own mind:
memory ids are per mind, so the teller's basis is found in code, among the teller's earlier memories that share an ABOUT
id (event, item and character ids are the world's, so they are the same in every mind). The best match is the one that
says most of the same words, then shares most ids, then is the latest. It repeats until the memory is first-hand (saw,
heard, own), the teller has nothing that fits (the chain stops there and says so) or it comes back to someone already on
the chain. Nothing is written and no LLM is called.

The caller opens the game's stores, read-only for the app (`store.open_game(game_id, read_only=True)`)."""

from engine import npcs, store

MAX_HOPS = 6

MEMORY = (
    "MATCH (m:Memory) WHERE m.id = $key OR elementId(m) = $key "
    "OPTIONAL MATCH (m)-[:TOLD_BY]->(t) "
    "RETURN coalesce(m.id, elementId(m)) AS memory, m.text AS text, m.at AS at, m.source AS source, "
    "m.confidence AS confidence, t.id AS told_by, [(m)-[:ABOUT]->(x) | x.id] AS about LIMIT 1"
)
OF_TELLER = (
    "MATCH (m:Memory) WHERE m.at <= $at "
    "OPTIONAL MATCH (m)-[:TOLD_BY]->(t) "
    "RETURN coalesce(m.id, elementId(m)) AS memory, m.text AS text, m.at AS at, m.source AS source, "
    "m.confidence AS confidence, t.id AS told_by, [(m)-[:ABOUT]->(x) | x.id] AS about"
)


def mind(game_id, npc):
    if not npcs.has_mind(game_id, npc):
        raise LookupError(f"no mind for {npc!r} in game {game_id!r}")
    return npcs.mind_of(game_id, npc)


def named(game_id, who):
    found = store.store(game_id).execute("MATCH (c:Character {id: $id}) RETURN c.name AS name", {"id": who}).data()
    return found[0]["name"] if found else who


def hop(game_id, npc, m, match):
    return {
        "npc": npc, "name": named(game_id, npc), "memory": m["memory"], "text": m["text"], "at": m["at"],
        "source": m["source"], "confidence": m["confidence"], "told_by": m["told_by"], "match": match,
    }


def basis(candidates, heard, listener):
    """The teller's memory that the listener's rumour most likely rests on: it shares an ABOUT id with it (not counting
    the two people themselves), is not the teller's own account of telling it (that comes after, not before), and is
    ranked by shared words, then shared ids, then how late it is. Returns (memory, how it matched) or (None, None)."""
    mine = {w for w in npcs.words_of(heard["text"]) if len(w) > 3}
    about = set(heard["about"]) - listener
    best = None
    for m in candidates:
        if npcs.OWN_ACT.match(str(m["text"])) or m["at"] > heard["at"]:
            continue
        shared = about & set(m["about"])
        if not shared:
            continue
        theirs = {w for w in npcs.words_of(m["text"]) if len(w) > 3}
        words = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
        key = (round(words, 3), len(shared), m["at"])
        if best is None or key > best[0]:
            best = (key, m, "words" if words > 0 else "about")
    return (best[1], best[2]) if best else (None, None)


def trace(game_id, npc, memory):
    """The chain behind one memory of one NPC, from where it began to that NPC: a list of hops, each
    {npc, name, memory, text, at, source, confidence, told_by, match}. `match` says how a hop was linked to the one
    after it, the one that heard it from them: "words" (the same things said), "about" (the same people or things only: a weaker link), "loop" (the teller is already on the chain: the
    rumour came back round to them), "none" (the teller has nothing earlier on it, so the chain stops with this teller and no text) or None for the last hop, the NPC asked."""
    start = mind(game_id, npc).execute(MEMORY, {"key": memory}).data()
    if not start:
        raise LookupError(f"{npc!r} has no memory {memory!r}")
    chain = [hop(game_id, npc, start[0], None)]
    heard, listener, seen = start[0], npc, {npc}
    while heard["told_by"] and len(chain) < MAX_HOPS:
        teller = heard["told_by"]
        if teller in seen or not npcs.has_mind(game_id, teller):
            chain.append({"npc": teller, "name": named(game_id, teller), "memory": None, "text": None, "at": None,
                          "source": None, "confidence": None, "told_by": None, "match": "loop" if teller in seen else "none"})
            break
        found, how = basis(mind(game_id, teller).execute(OF_TELLER, {"at": heard["at"]}).data(), heard, {listener, teller})
        if found is None:
            chain.append({"npc": teller, "name": named(game_id, teller), "memory": None, "text": None, "at": None,
                          "source": None, "confidence": None, "told_by": None, "match": "none"})
            break
        chain.append(hop(game_id, teller, found, how))
        heard, listener = found, teller
        seen.add(teller)
    chain.reverse()
    return chain
