"""Semantic recall for NPC minds, on Relate's vector index.

Each Memory in an NPC's mind store can carry `emb` (a Relate vector property) and `emb_model`; the store holds one
`memory_embeddings` vector index over them. At recall time `similar(mind, cue)` embeds the cue (what is happening
now), fills in any memory that has no vector yet in the same batch call (so older saves backfill themselves and the
write path never waits on the network), and runs Relate's `SEARCH ... IN (VECTOR INDEX ...)`. `npcs.rank` then
adds the similarity to its graph score (importance, recency, ABOUT the people concerned, confidence), so a memory
can surface because it is like what is happening, not only because it names the same person.

Off unless EMBED_MODEL is set. Then, in .env:
  EMBED_MODEL      an embeddings model id, e.g. openai/text-embedding-3-small on OpenRouter; or `hash`, a local,
                   offline, lexical stand-in (word hashing, no network, no key: it finds shared words, not meaning)
  EMBED_BASE_URL   OpenAI-style base URL with /embeddings; defaults to LLM_BASE_URL when LLM_API=openai, else OpenRouter
  EMBED_API_KEY    defaults to LLM_API_KEY when LLM_API=openai
Any failure (no key, network, wrong dimension) prints one line and recall falls back to the graph score alone.

`python -m engine.embed <game> <npc> "what is on its mind"` prints the hybrid ranking with its parts."""
import hashlib
import math
import os
import re
import sys
import time

from engine import llm

INDEX = "memory_embeddings"
HASH_DIMENSIONS = 256
BATCH = 64
BACKFILL = 200
TOP = 8
RETRY_AFTER = 60

_down_until = 0.0


def settings():
    """(model, base_url, key) or None when semantic recall is off."""
    llm.load_env()
    model = (os.environ.get("EMBED_MODEL") or "").strip()
    if not model:
        return None
    api, base_url, key, _ = llm.config()
    base = (os.environ.get("EMBED_BASE_URL") or (base_url if api == "openai" else llm.DEFAULT_BASE_URL)).rstrip("/")
    return model, base, os.environ.get("EMBED_API_KEY") or (key if api == "openai" else "")


def enabled():
    return settings() is not None and time.time() >= _down_until


def hashed(text):
    """Local stand-in: signed hashing of lower-cased words (crude plural stripping), L2-normalised."""
    vector = [0.0] * HASH_DIMENSIONS
    for word in re.findall(r"[^\W\d_]{3,}", text.lower()):
        word = word[:-1] if word.endswith("s") and len(word) > 3 else word
        digest = hashlib.md5(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % HASH_DIMENSIONS] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def vectors(texts):
    """One list of floats per text, or None when the provider fails (noted once, retried after RETRY_AFTER s)."""
    global _down_until
    model, base, key = settings()
    if model == "hash":
        return [hashed(t) for t in texts]
    out = []
    try:
        if not key:
            raise llm.LLMError("EMBED_API_KEY (or LLM_API_KEY with LLM_API=openai) is not set")
        for i in range(0, len(texts), BATCH):
            part = texts[i:i + BATCH]
            reply = llm.post(f"{base}/embeddings", {"model": model, "input": part}, {"Authorization": f"Bearer {key}"}, 30)
            data = sorted(reply.get("data") or [], key=lambda d: d.get("index", 0))
            if len(data) != len(part):
                raise llm.LLMError(f"embeddings reply has {len(data)} vectors for {len(part)} texts: {str(reply)[:200]}")
            out += [d["embedding"] for d in data]
    except (llm.LLMError, KeyError, TypeError) as e:
        _down_until = time.time() + RETRY_AFTER
        print(f"embed: {e}; semantic recall off for {RETRY_AFTER} s", file=sys.stderr, flush=True)
        return None
    return out


def literal(values):
    return f"vector($v, {len(values)}, FLOAT32)"


def ensure_index(mind, dimensions):
    mind.execute(
        f"CREATE VECTOR INDEX {INDEX} IF NOT EXISTS FOR (m:Memory) ON (m.emb) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {dimensions}, `vector.similarity_function`: 'cosine'}}}}"
    )


def similar(mind, cue, top=TOP, repaired=False):
    """{memory id: cosine similarity, 0 to 1 (negatives count as 0)} for the memories of this mind closest to the cue, {} when off or failing."""
    cue = (cue or "").strip()
    if not cue or not enabled():
        return {}
    model = settings()[0]
    missing = mind.execute(
        "MATCH (m:Memory) WHERE m.emb IS NULL OR m.emb_model <> $model RETURN elementId(m) AS id, m.text AS text ORDER BY m.at DESC LIMIT $n",
        {"model": model, "n": BACKFILL},
    ).data()
    found = vectors([cue] + [m["text"] or "" for m in missing])
    if not found:
        return {}
    query, stored = found[0], found[1:]
    try:
        ensure_index(mind, len(query))
        for m, v in zip(missing, stored):
            mind.execute(f"MATCH (m:Memory) WHERE elementId(m) = $id SET m.emb = {literal(v)}, m.emb_model = $model", {"id": m["id"], "v": v, "model": model})
        rows = mind.execute(
            f"MATCH (m:Memory) SEARCH m IN (VECTOR INDEX {INDEX} FOR {literal(query)} LIMIT $k) SCORE AS s "
            "WHERE m.emb_model = $model RETURN elementId(m) AS id, s",
            {"v": query, "k": top, "model": model},
        ).data()
    except Exception as e:
        if "DimensionalityMismatch" in str(e) and not repaired:
            # the index was built for another model's vector size: drop it, forget the old vectors, embed again once
            mind.execute(f"DROP INDEX {INDEX} IF EXISTS")
            mind.execute("MATCH (m:Memory) REMOVE m.emb, m.emb_model")
            return similar(mind, cue, top, repaired=True)
        print(f"embed: vector search failed ({str(e)[:160]}); using the graph score alone", file=sys.stderr, flush=True)
        return {}
    # Relate scores cosine as (1 + cos) / 2, so unrelated text sits at 0.5; turn it back into the cosine
    return {r["id"]: max(0.0, 2 * float(r["s"]) - 1) for r in rows}


def main():
    from engine import npcs, store
    if len(sys.argv) < 4:
        raise SystemExit('usage: python -m engine.embed <game> <npc> "what is on its mind" [concerned ids...]')
    game, npc, cue, concerned = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
    if settings() is None:
        raise SystemExit("EMBED_MODEL is not set (try EMBED_MODEL=hash for the offline stand-in)")
    store.open_game(game)
    try:
        about, recent = npcs.rank(npcs.mind_of(game, npc), concerned, npcs.MEMORIES, cue=cue, explain=True)
        for m in about:
            print(f"{m['score']:.2f} = {m['parts']}  {m['text'][:110]}")
        print("-- newest others")
        for m in recent:
            print(f"     {m['text'][:110]}")
    finally:
        store.close_game(game)


if __name__ == "__main__":
    main()
