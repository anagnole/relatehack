import json
import re

from engine import store

PLAYER = re.compile(r"u[0-9a-f]{12}")
CHOICES = {"difficulty": ("easy", "normal", "hard"), "length": ("short", "normal", "rich")}
DEFAULTS = {"difficulty": "normal", "language": "English", "length": "normal", "pictures": True, "image_model": None, "minds": True}
MODEL_ID = re.compile(r"[a-z0-9-]+(/[a-z0-9._-]+)+")


def check(key, value):
    if key in CHOICES:
        if value not in CHOICES[key]:
            raise ValueError(f"{key} must be one of {', '.join(CHOICES[key])}")
        return value
    if key == "language":
        if not isinstance(value, str) or len(value.strip()) > 40:
            raise ValueError("language is a name of at most 40 characters")
        return value.strip() or "English"
    if key in ("pictures", "minds"):
        if not isinstance(value, bool):
            raise ValueError(f"{key} is true or false")
        return value
    if key == "image_model":
        if value is not None and not (isinstance(value, str) and MODEL_ID.fullmatch(value)):
            raise ValueError("image_model is a fal model id such as fal-ai/flux/schnell")
        return value
    raise ValueError(f"no setting {key!r}")


def owner(game_id):
    head, dash, _ = (game_id or "").partition("-")
    return head if dash and PLAYER.fullmatch(head) else ""


def path(player=""):
    return store.SAVES / "players" / player / "settings.json" if player else store.SAVES / "settings.json"


def load(player=""):
    try:
        saved = json.loads(path(player).read_text())
    except (OSError, ValueError):
        saved = {}
    chosen = dict(DEFAULTS)
    for key, value in saved.items() if isinstance(saved, dict) else ():
        try:
            chosen[key] = check(key, value)
        except ValueError:
            pass
    return chosen


def save(changes, player=""):
    if not isinstance(changes, dict) or not changes:
        raise ValueError("send the settings to change, e.g. {\"difficulty\": \"hard\"}")
    chosen = load(player)
    for key, value in changes.items():
        chosen[key] = check(key, value)
    path(player).parent.mkdir(parents=True, exist_ok=True)
    path(player).write_text(json.dumps(chosen, indent=1, ensure_ascii=False) + "\n")
    return chosen
