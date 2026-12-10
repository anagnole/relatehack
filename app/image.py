import argparse
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from app import settings
from engine import llm, store

DEFAULT_MODEL = "fal-ai/flux/schnell"
MODELS = [
    {"id": "fal-ai/flux/schnell", "name": "FLUX schnell", "price": 0.003, "seconds": 3, "note": "painterly, but drops some details of the people"},
    {"id": "fal-ai/flux-2/klein/4b", "name": "FLUX.2 Klein 4B", "price": 0.005, "seconds": 3, "note": "quick, follows the prompt"},
    {"id": "fal-ai/z-image/turbo", "name": "Z-Image Turbo", "price": 0.005, "seconds": 4, "note": "follows the people closely, more photographic"},
    {"id": "fal-ai/flux-2/flash", "name": "FLUX.2 Flash", "price": 0.005, "seconds": 5, "note": "follows the people, painterly"},
    {"id": "fal-ai/krea-2/turbo", "name": "Krea 2 Turbo", "price": 0.008, "seconds": 4, "note": "the best of the set"},
]
RUN_URL = "https://fal.run/"
PRICING_URL = "https://api.fal.ai/v1/models/pricing?endpoint_id="
TIMEOUT_SECONDS = 120
SHAPE = {"image_size": {"width": 1536, "height": 512}, "aspect_ratio": "3:1", "num_images": 1, "output_format": "jpeg"}
STILLS = {
    "portrait": {"image_size": {"width": 768, "height": 768}, "aspect_ratio": "1:1", "num_images": 1, "output_format": "jpeg"},
    "cover": {"image_size": {"width": 1344, "height": 672}, "aspect_ratio": "2:1", "num_images": 1, "output_format": "jpeg"},
}
FULL = {"scene": (3072, 1024), "portrait": (1024, 1024), "cover": (2048, 1024)}
EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
FILE = re.compile(r"(\d+(_[a-z0-9_.-]+)?|portrait|cover|map)\.(jpg|png|webp)")

workers = ThreadPoolExecutor(max_workers=4)
lock = threading.Lock()
running = {}
stills = {}
prices = {}


class ImageError(Exception):
    pass


def model_id(chosen=True, game_id=None):
    llm.load_env()
    return (chosen and settings.load(settings.owner(game_id))["image_model"]) or os.environ.get("IMAGE_MODEL") or DEFAULT_MODEL


def enabled(game_id=None):
    return settings.load(settings.owner(game_id))["pictures"]


def key():
    llm.load_env()
    value = os.environ.get("FAL_KEY")
    if not value:
        raise ImageError("FAL_KEY is not set in .env")
    return value


def call(url, body=None, timeout=TIMEOUT_SECONDS):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Authorization": f"Key {key()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise ImageError(f"fal answered {e.code}: {e.read().decode(errors='replace')[:300]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise ImageError(f"fal did not answer: {e}") from None


def price(model):
    if model not in prices:
        try:
            found = call(PRICING_URL + model, timeout=20)["prices"]
            prices[model] = found[0] if found else None
        except (ImageError, KeyError, IndexError):
            return None
    return prices[model]


def cost(model, image, result):
    unit = price(model)
    if not unit:
        return None
    if unit["unit"] == "megapixels":
        return round(unit["unit_price"] * math.ceil((image.get("width") or 1536) * (image.get("height") or 512) / 1e6), 5)
    if unit["unit"] == "compute seconds":
        return round(unit["unit_price"] * ((result.get("timings") or {}).get("inference") or 1), 5)
    return unit["unit_price"]


def sized(kind):
    shape = STILLS.get(kind, SHAPE)
    llm.load_env()
    if os.environ.get("IMAGE_FULL") != "1":
        return shape
    width, height = FULL[kind]
    return {**shape, "image_size": {"width": width, "height": height}}


def generate(prompt, model, kind="scene"):
    shape = sized(kind)
    started = time.time()
    result = call(RUN_URL + model, {"prompt": prompt, **shape})
    images = result.get("images") or ([result["image"]] if result.get("image") else [])
    if not images or not images[0].get("url"):
        raise ImageError(f"fal sent no image: {json.dumps(result)[:300]}")
    if any(result.get("has_nsfw_concepts") or []):
        raise ImageError("fal's safety checker blanked the image")
    try:
        with urllib.request.urlopen(images[0]["url"], timeout=TIMEOUT_SECONDS) as response:
            data, kind = response.read(), response.headers.get_content_type()
    except (urllib.error.URLError, TimeoutError) as e:
        raise ImageError(f"could not download the image: {e}") from None
    extension = EXTENSIONS.get(kind) or EXTENSIONS.get(images[0].get("content_type")) or "jpg"
    return data, extension, round(time.time() - started, 1), cost(model, images[0], result), images[0]


def folder(game_id):
    return store.SAVES / game_id / "images"


def log_file(game_id):
    return store.SAVES / game_id / "images.jsonl"


def lines(path):
    found = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            found.append(json.loads(line))
        except ValueError:
            pass
    return found


def turns(game_id):
    return [t for t in lines(store.SAVES / game_id / "turns.jsonl") if t.get("kind") != "meanwhile"]


def model_slug(model):
    return re.sub(r"[^a-z0-9.-]+", "_", model.lower()).strip("_")


def render(game_id, turn, prompt, model=None, named=False):
    model = model or model_id(game_id=game_id)
    record = {"turn": turn, "model": model, "source": "compare" if named else "game"}
    try:
        data, extension, seconds, estimate, image = generate(prompt, model)
        name = f"{turn}_{model_slug(model)}.{extension}" if named else f"{turn}.{extension}"
        folder(game_id).mkdir(exist_ok=True)
        (folder(game_id) / name).write_bytes(data)
        record |= {"file": name, "seconds": seconds, "cost": estimate, "width": image.get("width"), "height": image.get("height")}
    except Exception as e:
        record |= {"error": str(e) if isinstance(e, ImageError) else f"{type(e).__name__}: {e}"}
    return log(game_id, record)


def log(game_id, record):
    record["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with lock, log_file(game_id).open("a") as f:
        f.write(json.dumps(record) + "\n")
    return record


def portrait_prompt(art_style, looks):
    face = ", ".join(part.strip() for part in looks.split(",")[:5])
    return f"Head-and-shoulders portrait, face turned to the viewer, eyes visible, plain dark background, no text. {face}. {art_style}"


def cover_prompt(name, about, art_style):
    return f"Wide establishing view of {name}, a place with no one in the foreground, no text or lettering. {about} {art_style}"


def still_file(game_id, kind):
    return next((path for path in folder(game_id).glob(f"{kind}.*") if FILE.fullmatch(path.name)), None)


def paint(game_id, kind, prompt):
    model = model_id(game_id=game_id)
    record = {"turn": 0, "model": model, "source": kind}
    try:
        data, extension, seconds, estimate, image = generate(prompt, model, kind)
        folder(game_id).mkdir(exist_ok=True)
        (folder(game_id) / f"{kind}.{extension}").write_bytes(data)
        record |= {"file": f"{kind}.{extension}", "seconds": seconds, "cost": estimate, "width": image.get("width"), "height": image.get("height")}
    except Exception as e:
        record |= {"error": str(e) if isinstance(e, ImageError) else f"{type(e).__name__}: {e}"}
    with lock:
        stills[game_id, kind] = "failed" if "error" in record else "ready"
    return log(game_id, record)


def still(game_id, kind, prompt=None):
    path = still_file(game_id, kind)
    if path:
        return {"status": "ready", "file": path.name}
    with lock:
        first = bool(prompt) and (game_id, kind) not in stills and enabled(game_id)
        if first:
            stills[game_id, kind] = "pending"
        status = stills.get((game_id, kind), "none")
    if first:
        workers.submit(paint, game_id, kind, prompt)
    return {"status": status, "file": None}


def portrait(game_id, prompt=None):
    return still(game_id, "portrait", prompt)


def cover(game_id, prompt=None):
    return still(game_id, "cover", prompt)


def latest(game_id):
    ready = [r for r in records(game_id) if r.get("source") == "game" and r.get("file") and (folder(game_id) / r["file"]).exists()]
    return max(ready, key=lambda r: r["turn"])["file"] if ready else None


def records(game_id):
    return lines(log_file(game_id))


def start(game_id, turn, prompt):
    if not enabled(game_id):
        return
    with lock:
        if running.get(game_id) == turn:
            return
        running[game_id] = turn

    def work():
        try:
            render(game_id, turn, prompt)
        finally:
            with lock:
                if running.get(game_id) == turn:
                    del running[game_id]

    workers.submit(work)


def scene(game_id):
    played = turns(game_id)
    latest = len(played)
    done = [r for r in records(game_id) if r.get("source") == "game" and r.get("turn", 0) <= latest]
    ready = [r for r in done if r.get("file") and (folder(game_id) / r["file"]).exists()]
    this = [r for r in done if r["turn"] == latest]
    if latest and not this and played[-1].get("image_prompt"):
        start(game_id, latest, played[-1]["image_prompt"])
    with lock:
        pending = bool(latest) and running.get(game_id) == latest
    if ready and ready[-1]["turn"] == latest:
        return {"turn": latest, "status": "ready", "file": ready[-1]["file"]}
    if pending:
        return {"turn": latest, "status": "pending", "file": ready[-1]["file"] if ready else None}
    return {"turn": latest, "status": "failed" if this else "none", "file": None, "error": this[-1].get("error") if this else None}


def image_path(game_id, name):
    path = folder(game_id) / name
    if not FILE.fullmatch(name) or not path.is_file():
        raise FileNotFoundError(f"no image {name!r} in game {game_id!r}")
    return path


def main():
    parser = argparse.ArgumentParser(prog="python -m app.image", description="Render a played turn's image again, with any fal model, into saves/<game>/images/.")
    parser.add_argument("game")
    parser.add_argument("turn", nargs="?", type=int, help="turn number, from 1; the latest when left out")
    parser.add_argument("--model", help=f"fal model id; IMAGE_MODEL from .env or {DEFAULT_MODEL} when left out")
    args = parser.parse_args()
    played = turns(args.game)
    if not played:
        sys.exit(f"no turns played in saves/{args.game}")
    turn = args.turn or len(played)
    if not 1 <= turn <= len(played):
        sys.exit(f"saves/{args.game} has turns 1 to {len(played)}")
    prompt = played[turn - 1].get("image_prompt")
    if not prompt:
        sys.exit(f"turn {turn} has no image_prompt")
    model = args.model or model_id(game_id=args.game)
    print(f"turn {turn} with {model}: {prompt[:160]}…")
    record = render(args.game, turn, prompt, model, named=True)
    if record.get("error"):
        sys.exit(f"failed: {record['error']}")
    cents = f"${record['cost']:.4f}" if record.get("cost") is not None else "unknown cost"
    print(f"{folder(args.game) / record['file']}  {record['width']}x{record['height']}, {record['seconds']} s, about {cents}")


if __name__ == "__main__":
    main()
