"""Who is on screen in a movie scene (ADR 0112): movies have no event file, so ADR 0097 could suggest nobody there. One
Claude call per movie scene matches the cast's looks with the shot descriptions. Only suggestions: the reviewer answers
each on the cast page. No names and no game line are sent."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from ..loop import JobFailed
from . import claude_writer, evt
from .bundle import Chapter, Skip, drop_script_sentences, scene_shots
from .rules import script_runs

VERSION = "seen-v1"
TRIES = 2
TIMEOUT = 240  # the slowest of chapter 1's four took 11 s; the cast waits for this step


def cast_of(folder: Path, draft: dict, sha: str) -> list[dict]:
    """The characters with a look to match: the reviewed cast when it was confirmed from this draft, else the draft."""
    try:
        doc = json.loads((folder / "bible.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        doc = None
    ours = isinstance(doc, dict) and doc.get("draft_sha256") == sha
    entities = doc.get("entities") if ours else None
    rows = entities if isinstance(entities, list) else draft["entities"]
    return [e for e in rows if isinstance(e, dict) and isinstance(e.get("id"), str)
            and e.get("kind") == "character" and e.get("full")]  # fmt: skip


def described(ch: Chapter, data: Path, s: dict, n: int) -> tuple[list[dict], int] | Skip:
    """(one scene's shots as the call reads them, how many have no description). n: a sentence with this many words in
    a row of the script is dropped, also when a line break splits it."""
    shots = scene_shots(data, s["scene"], s["start"])
    if isinstance(shots, Skip):
        return shots
    runs = script_runs([r["text"] for r in ch.rows if isinstance(r.get("text"), str)], n)
    said = [{"shot": x["shot"], "description": drop_script_sentences(" ".join(x["description"].split()), runs, n)}
            for x in shots if x["description"]]  # fmt: skip
    if not said:
        return Skip(s["scene"], "no shot descriptions: run Describe shots")
    return said, len(shots) - len(said)


def matched(answer: object, sent: dict) -> dict[str, dict]:
    """The answer by person, with only the people and shots that were sent."""
    ids = {p["id"] for p in sent["people"]}
    shots = {x["shot"] for x in sent["shots"]}
    out: dict[str, dict] = {}
    rows = answer.get("people") if isinstance(answer, dict) else None
    for p in rows if isinstance(rows, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) or p["id"] not in ids or not isinstance(p.get("shots"), list):  # fmt: skip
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
            reply = claude_writer.ask(VERSION, sent, timeout=TIMEOUT)
            if reply.answer is not None:
                return reply.answer
            raise JobFailed("model_error", "no answer of the schema's shape", True)
        except OSError:
            raise JobFailed("model_error", "claude could not start", False) from None
        except JobFailed as e:
            if not left or not e.retryable or e.reason == "timeout":
                raise
    raise AssertionError("unreachable")


def _hash(x: object) -> str:
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def suggest(
    ch: Chapter,
    data: Path,
    people: list[dict],
    before: dict[str, dict],
    n: int,
    save: Callable[[dict[str, dict]], None] = lambda movies: None,
) -> tuple[dict[str, dict], list[str]]:
    """({movie scene: {shots, looks, people}}, "<scene>: <why>" for each one left out). `shots` and each person's
    `looks` are hashes of what was asked about. Only people whose look is new are asked about, so the others keep their
    shots, and with them the reviewer's answers; new descriptions ask about everyone. A scene that fails keeps what it
    had and is asked again next time. `save` runs after each answer, so a stop loses none."""
    out, left = dict(before), []
    stop = ""
    looks = {e["id"]: _hash(e["full"]) for e in people}
    for s in ch.scenes:
        scene = s["scene"]
        if s.get("kind") != "movie":
            continue
        if not people:
            left.append(f"{scene}: skipped: no character has a look to match")
            continue
        got = described(ch, data, s, n)
        if isinstance(got, Skip):
            left.append(f"{scene}: skipped: {got.reason}")
            continue
        shots, missing = got
        if missing:
            left.append(f"{scene}: skipped: {missing} of its shots, which have no description")
        key = _hash([VERSION, shots])
        old = before.get(scene)
        if missing and old is not None and old["shots"] != key:
            continue  # less is known than when it was answered
        if old is None or old["shots"] != key:
            old = {"shots": key, "looks": {}, "people": {}}
        new = [e for e in people if old["looks"].get(e["id"]) != looks[e["id"]]]
        if new and stop:
            left.append(f"{scene}: failed: {stop}")
            continue
        found = {}
        if new:
            sent = {"people": [{"id": e["id"], "label": e.get("label") or "", "looks": e["full"]} for e in new],
                    "shots": shots}  # fmt: skip
            try:
                found = matched(_ask(sent), sent)
            except claude_writer.Limit:
                stop = "Claude's usage limit"
            except JobFailed as e:
                if e.reason == "timeout":
                    stop = "Claude did not answer in time"
                else:
                    left.append(f"{scene}: failed: {e.reason}")
                    continue
            if stop:
                left.append(f"{scene}: failed: {stop}")
                continue
        asked = {e["id"] for e in new}
        kept = {i: p for i, p in old["people"].items() if i not in asked}
        out[scene] = {"shots": key, "looks": old["looks"] | {i: looks[i] for i in asked}, "people": kept | found}  # fmt: skip
        save(out)
    return out, left


def _person(p: object) -> dict | None:
    """One person's shots and level from the file, nothing else; None when they are not sound."""
    if not isinstance(p, dict) or p.get("level") not in (evt.LIKELY, evt.POSSIBLE):
        return None
    shots = p.get("shots")
    if (
        not isinstance(shots, list)
        or not shots
        or not all(type(x) is int and x >= 1 for x in shots)
    ):
        return None
    return {"shots": shots, "level": p["level"]}


def saved(path: Path, sha: str) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    """(the movie answers, every suggestion) bible.seen.json holds for this draft; another draft's ids may be other
    people. The file is not trusted: a damaged part counts as absent."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}, {}
    if not isinstance(doc, dict) or doc.get("draft_sha256") != sha:
        return {}, {}
    movies = {}
    for scene, m in (doc["movies"] if isinstance(doc.get("movies"), dict) else {}).items():
        if (scene.isascii() and isinstance(m, dict) and isinstance(m.get("shots"), str) and m["shots"].isascii()
                and isinstance(m.get("looks"), dict)
                and isinstance(m.get("people"), dict)):  # fmt: skip
            people = {i: q for i, p in m["people"].items() if i.isascii() and (q := _person(p))}
            looks = {i: h for i, h in m["looks"].items() if i.isascii() and isinstance(h, str) and h.isascii()
                     and (i in people or i not in m["people"])}  # fmt: skip
            movies[scene] = {"shots": m["shots"], "looks": looks, "people": people}
    every = {}
    for i, rows in (doc["suggestions"] if isinstance(doc.get("suggestions"), dict) else {}).items():
        good = [{"scene": r["scene"], **q} for r in (rows if isinstance(rows, list) else [])
                if (q := _person(r)) and isinstance(r.get("scene"), str) and r["scene"].isascii()]  # fmt: skip
        if good and i.isascii():
            every[i] = good
    return movies, every


def joined(
    suggestions: dict[str, list[dict]], movies: dict[str, dict], order: list[str]
) -> dict[str, list[dict]]:
    """The event data's suggestions and the movies' in one, each person's scenes in chapter order."""
    out = {k: list(v) for k, v in suggestions.items()}
    for scene, m in movies.items():
        for id_, p in m["people"].items():
            out.setdefault(id_, []).append({"scene": scene, **p})
    place = {s: i for i, s in enumerate(order)}
    rows = {k: sorted((s for s in v if s["scene"] in place), key=lambda s: place[s["scene"]])
            for k, v in out.items()}  # fmt: skip
    return {k: v for k, v in rows.items() if v}
