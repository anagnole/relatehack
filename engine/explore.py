import argparse
import sys
import textwrap

from engine import narrator, store, trace
from engine.generate import clock

WIDTH = 100
SOURCES = {"saw": "saw it", "heard": "heard it", "own": "first-hand", "told": "told by {}", "overheard": "overheard from {}"}

GAMES_INFO = "MATCH (w:World) RETURN w.name AS name, w.minute AS minute"
SUMMARY = """
MATCH (w:World)
OPTIONAL MATCH (p:Player)-[:AT]->(here:Place)
RETURN w.name AS name, w.setting AS setting, w.laws AS laws, w.minute AS minute,
       p.name AS player, p.role AS role, here.name AS here,
       COUNT { MATCH (:Place) } AS places, COUNT { MATCH (:Character) } AS people,
       COUNT { MATCH (:Item) } AS items, COUNT { MATCH (:Event) } AS events,
       COUNT { MATCH ()-[:LEADS_TO]->() } AS routes, COUNT { MATCH ()-[r]->() } AS edges, COUNT { MATCH (n) } AS nodes
"""
STANDING = """
MATCH (p:Place) WHERE EXISTS { MATCH (p)-[:LEADS_TO]-() }
OPTIONAL MATCH (p)-[:IN]->(area:Place)
RETURN p.id AS id, p.name AS name, area.name AS area,
       [(c:Character)-[:AT]->(p) | c.name + CASE WHEN c:Player THEN ' (player)' ELSE '' END] AS people,
       [(i:Item)-[:AT]->(p) | i.name + CASE WHEN i.hidden THEN ' (hidden)' ELSE '' END] AS things
ORDER BY area, name
"""
ROUTES = """
MATCH (a:Place)-[r:LEADS_TO]->(b:Place)
OPTIONAL MATCH (k:Item {id: r.key})
RETURN a.name AS a, b.name AS b, r.minutes AS minutes, r.door AS door, r.locked AS locked, r.way AS way, k.name AS key
ORDER BY a, b
"""
CARRIED = "MATCH (c:Character)-[:HAS]->(i:Item) RETURN c.name AS who, collect(i.name + CASE WHEN i.hidden THEN ' (hidden)' ELSE '' END) AS things ORDER BY who"
SELF = "MATCH (s:Self) RETURN s.name AS name, s.personality AS personality"
MEMORIES = """
MATCH (m:Memory) OPTIONAL MATCH (m)-[:TOLD_BY]->(t)
RETURN m.text AS text, m.at AS at, m.source AS source, m.confidence AS confidence, t.name AS teller
ORDER BY m.at, m.importance DESC
"""
FEELINGS = "MATCH (:Self)-[f:FEELS]->(c:Character) RETURN c.name AS who, f.trust AS trust, f.liking AS liking ORDER BY f.trust DESC"
TASKS = "MATCH (:Self)-[:WANTS]->(g:Goal) RETURN g.id AS id, g.text AS text, g.done AS done ORDER BY g.id"


def when(minute):
    if minute is None:
        return "?"
    return "before day 1" if minute < 0 else clock(minute)


def cut(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def wrap(text, indent=4, limit=300):
    return textwrap.fill(cut(text, limit), WIDTH, initial_indent=" " * indent, subsequent_indent=" " * indent)


def source(m):
    kind = SOURCES.get(m.get("source") or "", m.get("source") or "first-hand")
    said = kind.format(m.get("teller") or "someone")
    sure = f", {round(m['confidence'] * 100)}% sure" if isinstance(m.get("confidence"), (int, float)) else ""
    return said + sure


def rows(game, target, cypher, **params):
    return store.plain(store.store(game, target).execute(cypher, params).data())


def games():
    found = []
    for path in sorted(store.SAVES.glob("*/world.rl")):
        game = path.parent.name
        if (path.parent / "building").exists():
            continue
        try:
            store.store(game, read_only=True)
            info = rows(game, "world", GAMES_INFO)[0]
            minds = len(list((path.parent / "npcs").glob("*.rl")))
            found.append(f"  {game:<32} {cut(info['name'], 34):<34} {minds} characters, {when(info['minute'])}")
        except Exception as e:
            found.append(f"  {game:<32} (could not open: {cut(e, 40)})")
        finally:
            store.close_game(game)
    print(f"Saved games in {store.SAVES}:\n" + "\n".join(found))
    print("\nTry: python -m engine.explore flame_of_olympus")


def summary(game, minds):
    s = rows(game, "world", SUMMARY)[0]
    print(f"{s['name']} · {when(s['minute'])}")
    print(wrap(s["setting"], 2, 240))
    if s.get("laws"):
        print(wrap("Laws: " + s["laws"], 2, 240))
    print(f"\n  You play {s['player']}" + (f", {cut(s['role'], 70)}" if s.get("role") else "") + f", at {s['here']}.")
    print(f"\n  World graph  saves/{game}/world.rl: {s['nodes']} nodes, {s['edges']} relationships")
    print(f"               {s['places']} places, {s['routes']} routes, {s['people']} people, {s['items']} items, {s['events']} events")
    print(f"  Characters   saves/{game}/npcs/<id>.rl, one graph each:")
    for npc in minds:
        count = rows(game, f"npc:{npc}", "MATCH (m:Memory) RETURN count(m) AS n, COUNT { MATCH (m2:Memory)-[:TOLD_BY]->() } AS told")[0]
        print(f"    {npc:<12} {count['n']:>3} memories, {count['told']} told by someone else")
    print(f"\n  More: world · character <id> · trace <id> <topic> · query <world|id> \"<cypher>\"")


def world(game):
    s = rows(game, "world", SUMMARY)[0]
    print(f"{s['name']} · {when(s['minute'])} · who and what is where (saves/{game}/world.rl)\n")
    area = None
    for p in rows(game, "world", STANDING):
        if p["area"] != area:
            area = p["area"]
            print(f"  {area or 'Elsewhere'}")
        here = ", ".join(p["people"]) or "nobody"
        things = f" · {', '.join(p['things'])}" if p["things"] else ""
        print(f"    {cut(p['name'], 26):<26} {cut(here + things, WIDTH - 32)}")
    carried = rows(game, "world", CARRIED)
    if carried:
        print("\n  Carrying")
        for c in carried:
            print(f"    {cut(c['who'], 26):<26} {cut(', '.join(c['things']), WIDTH - 32)}")
    print("\n  Routes (LEADS_TO, minutes on foot unless a way is given)")
    routes = rows(game, "world", ROUTES)
    pair = max((len(f"{cut(r['a'], 26)} – {cut(r['b'], 26)}") for r in routes), default=0)
    for r in routes:
        minutes = f"{r['minutes']} min" if r["minutes"] is not None else "? min"
        print(f"    {cut(r['a'], 26) + ' – ' + cut(r['b'], 26):<{pair}}  {minutes:>7}")
        if r.get("door"):
            key = f" (key: {r['key']})" if r.get("locked") and r.get("key") else ""
            print(wrap(("locked " if r.get("locked") else "") + "door: " + r["door"] + key, 8, 160))
        if r.get("way"):
            print(wrap("way: " + r["way"], 8, 160))


def no_character(game, npc, minds):
    sys.exit(f"no character {npc!r} with a graph of its own in {game}; characters: {', '.join(minds)}")


def character(game, npc, minds):
    if npc not in minds:
        no_character(game, npc, minds)
    target = f"npc:{npc}"
    me = (rows(game, target, SELF) or [{"name": npc}])[0]
    memories = rows(game, target, MEMORIES)
    print(f"{me['name']} (saves/{game}/npcs/{npc}.rl): what {me['name']} believes, which may differ from the world\n")
    print(f"  Memories, oldest first ({len(memories)})")
    for m in memories[-12:]:
        print(f"  {when(m['at'])} · {source(m)}")
        print(wrap(m["text"], 4, 240))
    feelings = rows(game, target, FEELINGS)
    if feelings:
        print("\n  Feelings (FEELS, -1 to 1)")
        for f in feelings:
            print(f"    {cut(f['who'], 20):<20} trust {f['trust']:+.1f}  liking {f['liking']:+.1f}")
    tasks = rows(game, target, TASKS)
    if tasks:
        print("\n  Tasks (WANTS)")
        for t in tasks:
            print(f"    {t['id']:<8} {'done ' if t['done'] else ''}{cut(t['text'], WIDTH - 14)}")


def rumour(game, npc, topic, minds):
    if npc not in minds:
        no_character(game, npc, minds)
    ids = [w.strip(".,?!").lower() for w in topic.split()]
    held = narrator.belief(game, npc, topic, [*ids, narrator.slug(topic)])
    if not held:
        sys.exit(f"{npc} has no memory about {topic!r}")
    chain = trace.trace(game, npc, held["memory"])
    asked = chain[-1]
    print(f"What {asked['name']} believes about \"{topic}\":")
    print(wrap(held["text"], 2, 240))
    print(f"\n  How it reached {asked['name']}, from where it began (TOLD_BY, character to character):")
    for n, h in enumerate(chain, 1):
        if h["text"] is None:
            ending = "is already on the chain: the rumour came back round" if h["match"] == "loop" else "has nothing earlier on it: the trail ends here"
            print(f"  {n}  {h['name']} {ending}")
            continue
        teller = next((x["name"] for x in chain if x["npc"] == h["told_by"]), h["told_by"])
        print(f"  {n}  {h['name']} · {when(h['at'])} · {source({**h, 'teller': teller})}" + ("  (~ linked by the same people or things, not the same words)" if h["match"] == "about" else ""))
        print(wrap(h["text"], 5, 240))
    names = [h["name"] for h in reversed(chain)]
    first = chain[0]
    if len(chain) == 1:
        print(f"\n  Nobody told {asked['name']}: {source(first).split(',')[0]}.")
    elif first["text"] is None:
        print(f"\n  {' < '.join(names)}: the trail ends with {first['name']}.")
    else:
        print(f"\n  {' < '.join(names)}: it began with {first['name']} ({source(first).split(',')[0]}) and reached {asked['name']} in {len(chain) - 1} step{'s' * (len(chain) > 2)}.")


def query(game, target, cypher, minds):
    where = "world" if target == "world" else f"npc:{target}"
    if where != "world" and target not in minds:
        sys.exit(f"no character {target!r} with a graph of its own in {game}; use world or one of: {', '.join(minds)}")
    result = store.query(game, where, cypher)
    if "error" in result:
        if result["error"].startswith("query is read only"):
            sys.exit("explore only reads: that query would change the graph, so it was rolled back and nothing was written")
        sys.exit(f"Cypher error: {result['error']}")
    found = result["rows"]
    if not found:
        print("(no rows)")
        return
    columns = list(found[0])
    widths = [min(30, max(len(c), *(len(cut(r.get(c), 30)) for r in found))) for c in columns[:-1]]
    widths.append(max(20, WIDTH - sum(widths) - 2 * len(widths)))
    print("  ".join(f"{cut(c, w):<{w}}" for c, w in zip(columns, widths)).rstrip())
    for row in found:
        print("  ".join(f"{cut(row.get(c), w):<{w}}" for c, w in zip(columns, widths)).rstrip())
    if result.get("note"):
        print(result["note"])


def main():
    parser = argparse.ArgumentParser(prog="python -m engine.explore", description="Explore a saved game's Relate stores, read-only. No LLM or image key needed.")
    parser.add_argument("game", help="a folder under saves/, e.g. flame_of_olympus; run with no arguments to list them")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("world", help="places, who and what is where, routes with minutes, doors and ways")
    sub.add_parser("character", help="one character's graph: memories with who told them and how sure, feelings, tasks").add_argument("npc")
    t = sub.add_parser("trace", help="follow what a character believes about a topic back through the characters to where it began")
    t.add_argument("npc")
    t.add_argument("topic", nargs="+")
    q = sub.add_parser("query", help="run read-only Cypher against the world or one character's graph")
    q.add_argument("target", help="world, or a character id, e.g. hebe")
    q.add_argument("cypher")
    if len(sys.argv) == 1:
        return games()
    args = parser.parse_args(["character" if n == 2 and a == "mind" else a for n, a in enumerate(sys.argv[1:], 1)])
    if not (store.SAVES / args.game / "world.rl").exists():
        sys.exit(f"no saved game {args.game!r} in {store.SAVES}; run python -m engine.explore to list them")
    minds = store.open_game(args.game, read_only=True)
    try:
        if args.command == "world":
            world(args.game)
        elif args.command == "character":
            character(args.game, args.npc, minds)
        elif args.command == "trace":
            rumour(args.game, args.npc, " ".join(args.topic), minds)
        elif args.command == "query":
            query(args.game, args.target, args.cypher, minds)
        else:
            summary(args.game, minds)
    finally:
        store.close_game(args.game)


if __name__ == "__main__":
    main()
