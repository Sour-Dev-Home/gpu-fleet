"""Who is on screen in a movie scene (ADR 0112): movies have no event file, so ADR 0097 could suggest nobody there. One
Claude call per movie scene matches the cast's looks with the shot descriptions. Only suggestions: the reviewer answers
each on the cast page. No names and no game line are sent."""

import hashlib
import json
from pathlib import Path

from ..loop import JobFailed
from . import claude_writer, evt
from .bundle import Chapter, Skip, drop_script_sentences, scene_shots
from .llm import content_of
from .rules import script_runs

VERSION = "seen-v1"
TRIES = 2


def cast_of(folder: Path, draft: dict, sha: str) -> list[dict]:
    """The characters with a look to match: the reviewed cast when it was confirmed from this draft, else the draft."""
    try:
        doc = json.loads((folder / "bible.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    ours = isinstance(doc, dict) and doc.get("draft_sha256") == sha
    entities = doc.get("entities") if ours else None
    rows = entities if isinstance(entities, list) else draft["entities"]
    return [e for e in rows if isinstance(e, dict) and e.get("kind") == "character" and e.get("full")]  # fmt: skip


def payload(ch: Chapter, data: Path, s: dict, people: list[dict], n: int) -> dict | Skip:
    """What one scene's call reads. n: a sentence with this many words in a row of the script is dropped."""
    shots = scene_shots(data, s["scene"], s["start"])
    if isinstance(shots, Skip):
        return shots
    runs = script_runs([r["text"] for r in ch.rows if isinstance(r.get("text"), str)], n)
    said = [{"shot": x["shot"], "description": drop_script_sentences(x["description"], runs, n)}
            for x in shots if x["description"]]  # fmt: skip
    if not said:
        return Skip(s["scene"], "no shot descriptions: run Describe shots")
    looks = [{"id": e["id"], "label": e.get("label") or "", "looks": e["full"]} for e in people]
    return {"people": looks, "shots": said}


def matched(answer: object, sent: dict) -> dict[str, dict]:
    """The answer by person, with only the people and shots that were sent."""
    ids = {p["id"] for p in sent["people"]}
    shots = {x["shot"] for x in sent["shots"]}
    out: dict[str, dict] = {}
    rows = answer.get("people") if isinstance(answer, dict) else None
    for p in rows if isinstance(rows, list) else []:
        if not isinstance(p, dict) or p.get("id") not in ids or not isinstance(p.get("shots"), list):  # fmt: skip
            continue
        mine = {x for x in p["shots"] if isinstance(x, int) and not isinstance(x, bool)} & shots
        if not mine:
            continue
        cur = out.setdefault(p["id"], {"shots": [], "level": evt.POSSIBLE})
        cur["shots"] = sorted({*cur["shots"], *mine})
        if p.get("sure") is True:
            cur["level"] = evt.LIKELY
    return out


def _ask(sent: dict) -> dict:
    for left in reversed(range(TRIES)):
        try:
            reply = claude_writer.ask(VERSION, sent)
            if reply.answer is not None:
                return reply.answer
            raise JobFailed("model_error", "no answer of the schema's shape", True)
        except JobFailed as e:
            if not left or not e.retryable:
                raise
    raise AssertionError("unreachable")


def suggest(
    ch: Chapter, data: Path, people: list[dict], before: dict[str, dict], n: int
) -> tuple[dict[str, dict], list[str]]:
    """({movie scene: {key, people}}, "<scene>: <why>" for each one left out). A scene whose call would be the same as
    last time is not asked again; one that fails keeps what it had, and is asked again next time."""
    out, left = {}, []
    stop = False
    for s in ch.scenes:
        scene = s["scene"]
        if s.get("kind") != "movie" or not people:
            continue
        old = before.get(scene)
        sent = payload(ch, data, s, people, n)
        if isinstance(sent, Skip):
            left.append(f"{scene}: skipped: {sent.reason}")
            continue
        key = hashlib.sha256(content_of(VERSION, sent).encode()).hexdigest()
        if old is not None:
            out[scene] = old
            if old["key"] == key:
                continue
        if stop:
            left.append(f"{scene}: failed: Claude's usage limit")
            continue
        try:
            out[scene] = {"key": key, "people": matched(_ask(sent), sent)}
        except claude_writer.Limit:
            stop = True
            left.append(f"{scene}: failed: Claude's usage limit")
        except JobFailed as e:
            left.append(f"{scene}: failed: {e.reason}")
    return out, left


def saved(path: Path, sha: str) -> dict[str, dict]:
    """The movie answers bible.seen.json holds for this draft; another draft's ids may be other people."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get("draft_sha256") != sha:
        return {}
    movies = doc.get("movies")
    return movies if isinstance(movies, dict) else {}


def joined(
    suggestions: dict[str, list[dict]], movies: dict[str, dict], order: list[str]
) -> dict[str, list[dict]]:
    """The event data's suggestions and the movies' in one, each person's scenes in chapter order."""
    out = {k: list(v) for k, v in suggestions.items()}
    for scene, m in movies.items():
        for id_, p in m["people"].items():
            out.setdefault(id_, []).append({"scene": scene, **p})
    place = {s: i for i, s in enumerate(order)}
    return {k: sorted((s for s in v if s["scene"] in place), key=lambda s: place[s["scene"]])
            for k, v in out.items()}  # fmt: skip
