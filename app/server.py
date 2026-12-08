"""The game's web server: python -m app.server [port], then open http://127.0.0.1:8000"""
import json
import mimetypes
import re
import shutil
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import image
from engine import narrator, store

WEB = Path(__file__).resolve().parent / "web"
GAME_ID = re.compile(r"[a-z0-9_-]+")
WORLD = "MATCH (w:World) RETURN w.name AS name, w.description AS description, w.minute AS minute"
NPC_NAMES ="MATCH (c:Character) WHERE c.id IN $ids RETURN c.id AS id, c.name AS name ORDER BY name"

# Relate connections only work on the thread that opened them, so every engine call runs on this one thread.
engine = ThreadPoolExecutor(max_workers=1)
OFF_ENGINE = {image.scene, image.image_path, image.portrait}


def check(game_id):
    if not GAME_ID.fullmatch(game_id or "") or not (store.SAVES / game_id / "world.rl").exists():
        raise FileNotFoundError(f"no game {game_id!r}")
    return game_id


def reading(game_id, read):
    """Read a game after its meanwhile has finished, read-only, so the files stay unchanged."""
    narrator.wait(game_id)
    npcs = store.open_game(game_id, read_only=True)
    try:
        return read(npcs)
    finally:
        store.close_game(game_id)


def games():
    """Every save with its world's name. A save with turns played, or copied by the app, is a game in progress:
    'from' names the world it belongs to (the copy's source, else the unplayed world with the same name)."""
    found = []
    for path in sorted(p for p in store.SAVES.iterdir() if (p / "world.rl").exists()):
        game_id = path.name
        try:
            world = reading(game_id, lambda npcs: store.plain(store.store(game_id).execute(WORLD).data()[0]))
        except Exception as e:
            print(f"skipping saves/{game_id}: {e}", file=sys.stderr)
            continue
        source = (path / "from").read_text().strip() if (path / "from").exists() else None
        found.append({"id": game_id, **world, "time": narrator.now(world["minute"]), "from": source, "turns": len(image.turns(game_id))})
    fresh = {g["name"]: g["id"] for g in found if not g["from"] and not g["turns"]}
    for g in found:
        if not g["from"] and g["turns"]:
            g["from"] = fresh.get(g["name"])
    return found


def copy_game(source):
    narrator.wait(source)
    n = 1
    while (store.SAVES / f"{source}_{n}").exists():
        n += 1
    shutil.copytree(store.SAVES / source, store.SAVES / f"{source}_{n}")
    (store.SAVES / f"{source}_{n}" / "from").write_text(source)
    return {"game": f"{source}_{n}"}


def state(game_id):
    def read(npcs):
        here = narrator.surroundings(game_id)
        db = store.store(game_id)
        names = store.plain(db.execute(NPC_NAMES, {"ids": npcs}).data())
        world = db.execute(WORLD).data()[0]["name"]
        looks = here["player"].get("looks") or here["player"].get("description")
        face = image.portrait(game_id, image.portrait_prompt(here.get("art_style") or "", looks) if looks else None)
        return {"world": world, "time": narrator.now(here["minute"]), **here, "npcs": names, "portrait": face}

    return reading(game_id, read)


def graph(game_id, target):
    try:
        return reading(game_id, lambda npcs: store.graph(game_id, target))
    except FileNotFoundError:
        raise FileNotFoundError(f"no {target!r} in game {game_id!r}") from None


def story(game_id):
    path = narrator.turns_file(game_id)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def turn(game_id, prompt):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 1000:
        raise ValueError("prompt must be 1 to 1000 characters")
    result = narrator.play_turn(game_id, prompt.strip())
    number = len(image.turns(game_id))
    image.start(game_id, number, result["image_prompt"])
    return {**result, "turn": number}


def route(method, parts, query, body):
    """Map a request to an engine call; returns (function, args)."""
    if method == "GET" and parts == ["games"]:
        return games, ()
    if method == "POST" and parts == ["games"]:
        return copy_game, (check(body.get("from")),)
    if len(parts) == 3 and parts[0] == "games":
        game_id, what = check(parts[1]), parts[2]
        if method == "GET" and what == "state":
            return state, (game_id,)
        if method == "GET" and what == "graph":
            return graph, (game_id, query.get("target", ["world"])[0])
        if method == "GET" and what == "story":
            return story, (game_id,)
        if method == "POST" and what == "turn":
            return turn, (game_id, body.get("prompt"))
        if method == "GET" and what == "image":
            return image.scene, (game_id,)
        if method == "GET" and what == "portrait":
            return image.portrait, (game_id,)
    if method == "GET" and len(parts) == 4 and parts[0] == "games" and parts[2] == "images":
        return image.image_path, (check(parts[1]), parts[3])
    raise LookupError(f"no route {method} /api/{'/'.join(parts)}")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method):
        url = urlparse(self.path)
        if not url.path.startswith("/api/"):
            return self.static(url.path) if method == "GET" else self.send(405, {"error": "method not allowed"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or "{}") if method == "POST" else {}
            fn, args = route(method, url.path[5:].strip("/").split("/"), parse_qs(url.query), body)
            result = fn(*args) if fn in OFF_ENGINE else engine.submit(fn, *args).result()
            if isinstance(result, Path):
                return self.send(200, result.read_bytes(), mimetypes.guess_type(result.name)[0] or "application/octet-stream")
            self.send(200, result)
        except (FileNotFoundError, LookupError) as e:
            self.send(404, {"error": str(e)})
        except (ValueError, AttributeError) as e:
            self.send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self.send(500, {"error": f"{type(e).__name__}: {e}"})

    def static(self, path):
        file = (WEB / (path.lstrip("/") or "index.html")).resolve()
        if not file.is_file() or WEB not in file.parents:
            return self.send(404, {"error": "not found"})
        self.send(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] or "application/octet-stream")

    def send(self, status, data, content_type="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.shutdown()


if __name__ == "__main__":
    main()
