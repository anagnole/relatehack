"""The game's web server: python -m app.server [port], then open http://127.0.0.1:8000"""
import hashlib
import inspect
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import image, settings
from engine import generate, narrator, store, trace

WEB = Path(__file__).resolve().parent / "web"
BUNDLED = Path(__file__).resolve().parent.parent / "saves"
GAME_ID = re.compile(r"[a-z0-9_-]+")
TOKEN = re.compile(r"[0-9a-f]{32}")
PUBLIC = os.environ.get("PUBLIC") == "1"
TEMPLATES = tuple(t.strip() for t in os.environ.get("TEMPLATES", "sample,gull_cove,saint_brannoc_abbey,flame_of_olympus").split(",") if t.strip())
LIMITS = {"turns": int(os.environ.get("DAILY_TURNS") or 150), "builds": int(os.environ.get("DAILY_BUILDS") or 3)}
REACHED = {
    "turns": "That is all {limit} turns this demo gives each player in a day. Come back tomorrow, or run the game yourself from github.com/anagnole/relatehack.",
    "builds": "That is all {limit} new worlds this demo builds for each player in a day. Your worlds are still here to play, or come back tomorrow.",
}
WORLD = "MATCH (w:World) RETURN w.name AS name, w.description AS description, w.setting AS setting, w.intro AS intro, w.minute AS minute"
WORLD_CARD = ("MATCH (w:World) OPTIONAL MATCH (p:Place) WITH w, count(p) AS places "
              "RETURN w.name AS name, w.description AS description, w.setting AS setting, w.art_style AS art_style, w.minute AS minute, places")
STAGES = 6
NPC_NAMES ="MATCH (c:Character) WHERE c.id IN $ids RETURN c.id AS id, c.name AS name ORDER BY name"

workers = {}
workers_lock = threading.Lock()
usage_lock = threading.Lock()
builds = {}
builds_lock = threading.Lock()


class Limit(Exception):
    pass


def on(game_id, fn, *args):
    with workers_lock:
        if game_id not in workers:
            workers[game_id] = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"game-{game_id}"[:40])
        worker = workers[game_id]
    return worker.submit(fn, *args).result()


def prefix(player):
    return f"{player}-" if player else ""


def visible(game_id, player, shared=False):
    return not PUBLIC or game_id.startswith(prefix(player)) or (shared and game_id in TEMPLATES)


def check(game_id, player="", shared=False):
    if not GAME_ID.fullmatch(game_id or "") or not (store.SAVES / game_id / "world.rl").exists() or not visible(game_id, player, shared):
        raise FileNotFoundError(f"no game {game_id!r}")
    return game_id


def spend(player, kind):
    if not PUBLIC or LIMITS[kind] <= 0:
        return
    path = store.SAVES / "players" / player / "usage.json"
    today = time.strftime("%Y-%m-%d", time.gmtime())
    with usage_lock:
        try:
            used = json.loads(path.read_text())
        except (OSError, ValueError):
            used = {}
        if used.get("day") != today:
            used = {"day": today}
        if used.get(kind, 0) >= LIMITS[kind]:
            raise Limit(REACHED[kind].format(limit=LIMITS[kind]))
        used[kind] = used.get(kind, 0) + 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(used))


def reading(game_id, read):
    """Read a game after its meanwhile has finished, read-only, so the files stay unchanged."""
    narrator.wait(game_id)
    npcs = store.open_game(game_id, read_only=True)
    try:
        return read(npcs)
    finally:
        store.close_game(game_id)


def card(game_id):
    return reading(game_id, lambda npcs: store.plain(store.store(game_id).execute(WORLD_CARD).data()[0]))


def games(player=""):
    """Every save with its world's name. A save with turns played, or copied by the app, is a game in progress:
    'from' names the world it belongs to (the copy's source, else the unplayed world with the same name)."""
    found = []
    for path in sorted(p for p in store.SAVES.iterdir() if (p / "world.rl").exists() and not (p / "building").exists()):
        game_id = path.name
        if not visible(game_id, player, shared=True):
            continue
        try:
            world = on(game_id, card, game_id)
        except Exception as e:
            print(f"skipping saves/{game_id}: {e}", file=sys.stderr)
            continue
        source = (path / "from").read_text().strip() if (path / "from").exists() else None
        log = narrator.turns_file(game_id)
        found.append({"id": game_id, **world, "time": narrator.now(world["minute"]), "from": source, "turns": len(image.turns(game_id)),
                      "people": len(list((path / "npcs").glob("*.rl"))), "played_at": log.stat().st_mtime if log.exists() else None,
                      "scene": image.latest(game_id)})
    fresh = {g["name"]: g["id"] for g in found if not g["from"] and not g["turns"]}
    for g in found:
        if not g["from"] and g["turns"]:
            g["from"] = fresh.get(g["name"])
    mine = lists()
    gone = set(family(mine["hidden"], {g["id"]: g["from"] for g in found}))
    found = [g for g in found if g["id"] not in gone]
    for g in found:
        g["deletable"] = not PUBLIC or (g["id"] not in TEMPLATES and g["id"].startswith(prefix(player)))
        g["kept"] = g["id"] in TEMPLATES
        g["movable"] = not PUBLIC
        g["top"] = mine["top"].index(g["id"]) if g["id"] in mine["top"] else None
        if not g["from"] and not g["turns"]:
            g["cover"] = image.cover(g["id"], image.cover_prompt(g["name"], g.get("description") or g.get("setting") or "", g.get("art_style") or ""))
        g.pop("art_style", None)
    return found


LISTS = threading.Lock()


def lists(change=None):
    path = store.SAVES / "worlds.json"
    with LISTS:
        data = json.loads(path.read_text()) if path.exists() else {}
        data = {"hidden": list(data.get("hidden", [])), "top": list(data.get("top", []))}
        if change:
            change(data)
            path.write_text(json.dumps(data, indent=1) + "\n")
        return data


def lift(game_id):
    if PUBLIC or not (store.SAVES / game_id / "world.rl").exists():
        raise FileNotFoundError(f"no world {game_id} to move")
    return lists(lambda data: data.update(top=[game_id] + [other for other in data["top"] if other != game_id]))


def family(roots, parents):
    members = list(roots)
    while more := sorted(child for child, parent in parents.items() if parent in members and child not in members):
        members += more
    return members


def remove(game_id, player=""):
    listing = games(player)
    world = next((g for g in listing if g["id"] == game_id), None)
    if not world or not world["deletable"]:
        raise FileNotFoundError(f"no world {game_id} to delete")
    parents = {g["id"]: g["from"] for g in listing} | {path.parent.name: path.read_text().strip() for path in store.SAVES.glob("*/from")}
    members = family({game_id}, parents)
    if any((store.SAVES / m / "building").exists() for m in members):
        raise ValueError("that world is still being built")
    if world["kept"] and not PUBLIC:
        lists(lambda data: data.update(hidden=data["hidden"] + [game_id] * (game_id not in data["hidden"])))
        return {"hidden": game_id, "games": members[1:]}
    for member in members:
        on(member, free, member)
    trash = store.SAVES / ".trash" / time.strftime("%Y-%m-%d_%H%M%S")
    for member in members:
        on(member, bury, member, trash)
    return {"trashed": members, "to": str(trash.relative_to(store.SAVES.parent))}


def free(game_id):
    narrator.wait(game_id)
    try:
        store.open_game(game_id, read_only=True)
    except Exception as e:
        raise ValueError(f"{game_id} is open somewhere else right now, so it was left alone ({e})") from e
    finally:
        store.close_game(game_id)


def bury(game_id, trash):
    narrator.wait(game_id)
    trash.mkdir(parents=True, exist_ok=True)
    shutil.move(str(store.SAVES / game_id), str(trash / game_id))


def copy_game(source, player=""):
    narrator.wait(source)
    base = prefix(player) + source.removeprefix(prefix(player))
    n = 1
    while (store.SAVES / f"{base}_{n}").exists():
        n += 1
    shutil.copytree(store.SAVES / source, store.SAVES / f"{base}_{n}")
    (store.SAVES / f"{base}_{n}" / "from").write_text(source)
    return {"game": f"{base}_{n}"}


def state(game_id):
    def read(npcs):
        here = narrator.surroundings(game_id)
        db = store.store(game_id)
        names = store.plain(db.execute(NPC_NAMES, {"ids": npcs}).data())
        world = store.plain(db.execute(WORLD).data()[0])
        looks = here["player"].get("looks") or here["player"].get("description")
        face = image.portrait(game_id, image.portrait_prompt(here.get("art_style") or "", looks) if looks else None)
        return {"world": world["name"], "time": narrator.now(here["minute"]), **here, "npcs": names, "portrait": face, "intro": {**intro(world, here["player"]), "cover": image.cover(game_id).get("file") or (inherit(game_id, "images/cover.jpg") and "cover.jpg")}}

    return reading(game_id, read)


def intro(world, player):
    written = [part.strip() for part in re.split(r"\n\s*\n", str(world.get("intro") or "")) if part.strip()]
    if written:
        return {"pages": written, "written": True}
    name, role = player.get("name") or "a stranger", (player.get("role") or "").strip().rstrip(".")
    who = f"You are {name}" + (f", {role[0].lower() + role[1:]}" if role else "") + "."
    about = (player.get("description") or "").strip()
    pages = [f"{who} {about}".strip(), (world.get("description") or world.get("setting") or "").strip(), (player.get("reason") or "").strip()]
    return {"pages": [page for page in pages if page], "written": False}


def graph(game_id, target):
    if target.startswith("npc:") and not settings.load(settings.owner(game_id))["minds"]:
        raise LookupError("characters' minds are hidden in Settings")
    try:
        return reading(game_id, lambda npcs: store.graph(game_id, target))
    except FileNotFoundError:
        raise FileNotFoundError(f"no {target!r} in game {game_id!r}") from None


def trace_of(game_id, npc, memory):
    """How an NPC came to know something: the chain of tellers behind one of its memories (engine/trace.py)."""
    if not settings.load(settings.owner(game_id))["minds"]:
        raise LookupError("characters' minds are hidden in Settings")
    if not npc or not memory:
        raise ValueError("trace needs npc and memory")
    return reading(game_id, lambda npcs: trace.trace(game_id, npc, memory))


def story(game_id):
    path = narrator.turns_file(game_id)
    lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return lines if minds_shown(game_id) else [unminded(line) for line in lines]


def minds_shown(game_id):
    return settings.load(settings.owner(game_id))["minds"]


def unminded(line):
    line = {key: value for key, value in line.items() if key != "vision"}
    if line.get("reactions"):
        line["reactions"] = [{key: value for key, value in r.items() if key not in ("why", "why_line")} for r in line["reactions"]]
    return line


WAYS = "MATCH (a:Place)-[r:LEADS_TO]->(b:Place) WHERE r.way IS NOT NULL RETURN a.id AS a, b.id AS b, r.way AS way"


def map_data(game_id):
    if not hasattr(store, "map_data"):
        raise LookupError("this engine has no map yet")

    def read(npcs):
        data = store.map_data(game_id)
        ways = {frozenset((w["a"], w["b"])): w["way"] for w in store.store(game_id).execute(WAYS).data()}
        for route in data["routes"]:
            route.setdefault("way", ways.get(frozenset((route["source"], route["target"]))))
        return data

    data = reading(game_id, read)
    art = inherit(game_id, "map.json")
    if art:
        drawn = json.loads(art.read_text())
        if image.FILE.fullmatch(str(drawn.get("image"))) and inherit(game_id, f"images/{drawn['image']}"):
            data["art"] = drawn
    return data


def inherit(game_id, name):
    path = store.SAVES / game_id / name
    if path.exists():
        return path
    origin = store.SAVES / game_id / "from"
    source = store.SAVES / origin.read_text().strip() / name if origin.exists() else None
    if not source or not source.is_file():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, path)
    return path


def read_settings(player=""):
    return {**settings.load(player), "models": image.MODELS, "default_model": image.model_id(chosen=False)}


def save_settings(body, player=""):
    settings.save(body, player)
    return read_settings(player)


def start_build(body, player=""):
    setting, situation = ((body.get(k) or "").strip() or None for k in ("setting", "situation"))
    if len(setting or "") > 1000 or len(situation or "") > 1000:
        raise ValueError("the world and the situation are 1000 characters at most")
    size = body.get("size") or "small"
    if size not in generate.SIZES:
        raise ValueError(f"size must be one of {', '.join(generate.SIZES)}")
    npcs = int(body.get("npcs") or 4)
    if not 1 <= npcs <= 12:
        raise ValueError("a world has 1 to 12 characters")
    accepts = inspect.signature(generate.new_game).parameters
    if "situation" not in accepts and (situation or not setting):
        raise ValueError("this generator needs a world description; random worlds and situations are not in yet")
    spend(player, "builds")
    job = secrets.token_hex(8)
    with builds_lock:
        builds[job] = {"job": job, "stage": "Starting", "done": 0, "total": STAGES + (0 if setting else 1), "started": time.time(),
                       "size": size, "npcs": npcs, "game": None, "error": None, "player": player}
    threading.Thread(target=build, args=(job, setting, situation, size, npcs, accepts, player), daemon=True).start()
    return building(job, player)


def claim(game_id, player):
    if not player:
        return game_id
    name, n = f"{player}-{game_id}", 2
    while (store.SAVES / name).exists():
        name, n = f"{player}-{game_id}_{n}", n + 1
    (store.SAVES / game_id).rename(store.SAVES / name)
    return name


def build(job, setting, situation, size, npcs, accepts, player=""):
    def progress(stage, done, total):
        with builds_lock:
            builds[job].update(stage=stage, done=done, total=total)

    options = {"setting": setting, "size": size, "npc_count": npcs}
    if "situation" in accepts:
        options |= {"situation": situation, "progress": progress}
    try:
        game_id = claim(generate.new_game(**options), player)
        with builds_lock:
            builds[job].update(game=game_id, stage="Ready", done=builds[job]["total"])
    except Exception as e:
        traceback.print_exc()
        with builds_lock:
            builds[job]["error"] = str(e) or type(e).__name__


def building(job, player=""):
    with builds_lock:
        if job not in builds or builds[job]["player"] != player:
            raise LookupError(f"no world being built as {job!r}")
        found = {key: value for key, value in builds[job].items() if key != "player"}
    return {**found, "seconds": round(time.time() - found["started"])}


def turn(game_id, prompt, player=""):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 1000:
        raise ValueError("prompt must be 1 to 1000 characters")
    spend(player, "turns")
    accepts = inspect.signature(narrator.play_turn).parameters
    chosen = {key: value for key, value in settings.load(settings.owner(game_id)).items() if key in ("difficulty", "language", "length") and key in accepts}
    result = narrator.play_turn(game_id, prompt.strip(), **chosen)
    number = len(image.turns(game_id))
    image.start(game_id, number, result["image_prompt"])
    result = {**result, "turn": number}
    return result if minds_shown(game_id) else unminded(result)


def route(method, parts, query, body, player=""):
    """Map a request to a call; returns (game whose thread runs it, or None, function, args)."""
    if method == "GET" and parts == ["games"]:
        return None, games, (player,)
    if method == "POST" and parts == ["games"]:
        source = check(body.get("from"), player, shared=True)
        return source, copy_game, (source, player)
    if parts == ["settings"]:
        return (None, read_settings, (player,)) if method == "GET" else (None, save_settings, (body, player))
    if method == "POST" and parts == ["worlds"]:
        return None, start_build, (body, player)
    if method == "GET" and len(parts) == 2 and parts[0] == "worlds":
        return None, building, (parts[1], player)
    if len(parts) == 3 and parts[0] == "games" and method == "POST" and parts[2] == "delete":
        return None, remove, (parts[1], player)
    if len(parts) == 3 and parts[0] == "games" and method == "POST" and parts[2] == "top":
        return None, lift, (parts[1],)
    if len(parts) == 3 and parts[0] == "games" and method == "GET" and parts[2] == "cover":
        return None, image.cover, (check(parts[1], player, shared=True),)
    if len(parts) == 3 and parts[0] == "games":
        game_id, what = check(parts[1], player), parts[2]
        if method == "GET" and what == "state":
            return game_id, state, (game_id,)
        if method == "GET" and what == "graph":
            return game_id, graph, (game_id, query.get("target", ["world"])[0])
        if method == "GET" and what == "trace":
            return game_id, trace_of, (game_id, query.get("npc", [""])[0], query.get("memory", [""])[0])
        if method == "GET" and what == "story":
            return game_id, story, (game_id,)
        if method == "POST" and what == "turn":
            return game_id, turn, (game_id, body.get("prompt"), player)
        if method == "GET" and what == "image":
            return None, image.scene, (game_id,)
        if method == "GET" and what == "portrait":
            return None, image.portrait, (game_id,)
        if method == "GET" and what == "map":
            return game_id, map_data, (game_id,)
    if method == "GET" and len(parts) == 4 and parts[0] == "games" and parts[2] == "images":
        return None, image.image_path, (check(parts[1], player, shared=True), parts[3])
    raise LookupError(f"no route {method} /api/{'/'.join(parts)}")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def player(self):
        self.new_token = None
        if not PUBLIC:
            return ""
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:
            pass
        token = cookie["player"].value if "player" in cookie else ""
        if not TOKEN.fullmatch(token):
            token = self.new_token = secrets.token_hex(16)
        return "u" + hashlib.sha256(token.encode()).hexdigest()[:12]

    def handle_request(self, method):
        url = urlparse(self.path)
        player = self.player()
        if not url.path.startswith("/api/"):
            return self.static(url.path) if method == "GET" else self.send(405, {"error": "method not allowed"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or "{}") if method == "POST" else {}
            game_id, fn, args = route(method, url.path[5:].strip("/").split("/"), parse_qs(url.query), body, player)
            result = on(game_id, fn, *args) if game_id else fn(*args)
            if isinstance(result, Path):
                return self.send(200, result.read_bytes(), mimetypes.guess_type(result.name)[0] or "application/octet-stream")
            self.send(200, result)
        except Limit as e:
            self.send(429, {"error": str(e), "limit": True})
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
        if getattr(self, "new_token", None):
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            self.send_header("Set-Cookie", f"player={self.new_token}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax{secure}")
        self.end_headers()
        self.wfile.write(body)


def prepare():
    if os.environ.get("SAVES_DIR"):
        store.SAVES = Path(os.environ["SAVES_DIR"]).resolve()
    store.SAVES.mkdir(parents=True, exist_ok=True)
    for template in TEMPLATES if store.SAVES != BUNDLED else ():
        if (BUNDLED / template / "world.rl").exists() and not (store.SAVES / template / "world.rl").exists():
            shutil.copytree(BUNDLED / template, store.SAVES / template, dirs_exist_ok=True)
            print(f"copied the world {template} to {store.SAVES}")


def main():
    prepare()
    host = os.environ.get("HOST") or "127.0.0.1"
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT") or 8000)
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"http://{host}:{port}, saves in {store.SAVES}" + (f", public: players apart, {LIMITS['turns']} turns and {LIMITS['builds']} worlds a day each" if PUBLIC else ""), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
