"""The listening room's data (ADR 0054): the player model, a scene's lines and entries, hand drafts, pass 2
corrections, the speech rate and the tuned T.

player-model.json is a second copy of the mod's rules; each value cites the mod ADR, issue or file it comes from, so
drift is visible. Undecided values are the page's switches, their value the default.
"""

import json
from functools import cache
from importlib import resources

MODEL_KEYS = {"value", "decided", "source", "label", "choices"}


class ModelError(ValueError):
    """player-model.json is missing something the page needs; the message names the entry."""


def check_model(doc: dict) -> None:
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(entries, dict) or not entries:
        raise ModelError("player-model.json has no entries")
    for name, e in entries.items():
        if not isinstance(e, dict):
            raise ModelError(f"{name}: not an object")
        extra = set(e) - MODEL_KEYS
        if extra:
            raise ModelError(f"{name}: unknown fields {sorted(extra)}")
        if not isinstance(e.get("source"), str) or not e["source"].strip():
            raise ModelError(f"{name}: no source")
        if not isinstance(e.get("label"), str) or not e["label"].strip():
            raise ModelError(f"{name}: no label")
        if not isinstance(e.get("decided"), bool):
            raise ModelError(f"{name}: decided must be true or false")
        value = e.get("value")
        if value is None or not isinstance(value, bool | int | float | str):
            raise ModelError(f"{name}: needs a value (the default)")
        if isinstance(value, str):
            choices = e.get("choices")
            if not isinstance(choices, list) or value not in choices:
                raise ModelError(f"{name}: a text value needs choices that include it")
        elif "choices" in e:
            raise ModelError(f"{name}: choices are for text values only")


@cache
def player_model() -> dict:
    raw = resources.files("fleet_review").joinpath("player-model.json").read_text(encoding="utf-8")
    doc = json.loads(raw)
    check_model(doc)
    return doc
