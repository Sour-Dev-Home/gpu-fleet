"""What the scene editor shows beside each entry (ADR 0100): the scene's shots with pass 1's notes, its dialogue
lines with who the box shows, and each speaker's stand-in from the story bible. Read per request. Derived text and
dialogue: served to the local page only, never logged."""

import csv
import json
from pathlib import Path

from . import bible, listen, pass2rules
from .dedupe import dedupe
from .sources import SourceError
from .store import Store


def _person(p) -> str | None:
    if not isinstance(p, dict) or not isinstance(p.get("appearance"), str):
        return None
    doing = p.get("doing")
    return f"{p['appearance']} ({doing})" if isinstance(doing, str) and doing else p["appearance"]


def _piece(path: Path) -> int:
    tail = path.stem.split("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _notes(scene_dir: Path, shot: int) -> dict:
    """A shot's pass 1 notes, its pieces merged in order; empty when pass 1 has not run or a file is unreadable."""
    setting: list[str] = []
    people: list[str] = []
    actions: list[str] = []
    for path in sorted((scene_dir / "pass1").glob(f"{shot:03d}-*.json"), key=_piece):
        try:
            obs = json.loads(path.read_text(encoding="utf-8"))["observation"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not isinstance(obs, dict):
            continue
        if isinstance(obs.get("setting"), str) and obs["setting"] and obs["setting"] not in setting:
            setting.append(obs["setting"])
        people += [x for p in obs.get("people") or [] if (x := _person(p))]
        actions += [a for a in obs.get("actions") or [] if isinstance(a, str)]
    # old results may hold a repetition loop (ADR 0135): each distinct item once
    return {"setting": " / ".join(setting), "people": dedupe(people), "actions": dedupe(actions),
            "description": _description(scene_dir, shot)}  # fmt: skip


def _description(scene_dir: Path, shot: int) -> str:
    """The shot's prose (ADR 0104): its describe/<shot>-<piece>.json texts in piece order. Only describe-v1
    files count, as in pass 2's bundle, and only those made from the manifest row's clip (input_sha256 equals its
    sha256, so a re-cut drops a stale one); a missing or broken file adds nothing."""
    try:
        with (scene_dir / "manifest.tsv").open(encoding="utf-8", newline="") as f:
            shas = {
                (int(r["shot"]), int(r["piece"])): r["sha256"]
                for r in csv.DictReader(f, delimiter="\t")
            }
    except (OSError, ValueError, KeyError, TypeError, csv.Error):
        return ""
    texts: list[str] = []
    for path in sorted((scene_dir / "describe").glob(f"{shot:03d}-*.json"), key=_piece):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if (
                doc["version"] == "describe-v1"
                and doc["input_sha256"] == shas.get((shot, _piece(path)))
                and isinstance(doc["text"], str)
                and doc["text"]
            ):
                texts.append(doc["text"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return "\n".join(texts)


def shot_notes(ctx: listen.Context) -> list[dict]:
    try:
        shots = listen.read_shots(ctx.scene_dir) or []
    except (
        SourceError,
        OSError,
    ):  # a bad manifest: the notes are decoration, the editor still opens
        return []
    start, end = ctx.view.start.value, ctx.view.end.value
    out = []
    for i, s in enumerate(shots):
        nxt = shots[i + 1]["start"] if i + 1 < len(shots) else end
        out.append({"shot": s["shot"], "t": round(s["start"] - start, 3), "end": round(nxt - start, 3),
                    **_notes(ctx.scene_dir, s["shot"])})  # fmt: skip
    return out


def line_notes(ctx: listen.Context) -> list[dict]:
    s = ctx.view.borders
    placed, _ = listen.scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    text = {(r["scene"], r["order"]): r.get("text") for r in ctx.rows or []}
    start = ctx.view.start.value
    out = []
    for x in placed:
        t = text.get((x["event"], x["order"]))
        out.append({"key": pass2rules.key_of(x["event"], x["order"]), "who": x.get("speaker"),
                    "text": t if isinstance(t, str) else None, "t": round(x["t"] - start, 3),
                    "end": round(x["end"] - start, 3)})  # fmt: skip
    return out


def stand_ins(folder: Path, chapter: str, store: Store, order: list[str]) -> dict:
    """{casefolded speaker name: {name, stand_in (the card's label, None when empty), href}}; {} without a bible."""
    try:
        state = bible.bible_state(folder, chapter, store, order)
    except (bible.BibleFileError, SourceError, OSError, KeyError, TypeError, AttributeError):
        # KeyError/TypeError/AttributeError: a card without an id or not an object (bible_state indexes the draft's
        # cards unguarded); the stand-ins are decoration, so none is shown
        return {}
    if state is None:
        return {}
    out: dict[str, dict] = {}
    for e in state.entities:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            continue
        label = e["label"].strip() if isinstance(e.get("label"), str) else ""
        for name in [e.get("speaker"), *(e.get("also_speakers") or [])]:
            if isinstance(name, str) and name:
                out.setdefault(name.casefold(), {"name": name, "stand_in": label or None,
                                                 "href": f"/chapter/{chapter}/bible#c={e['id']}"})  # fmt: skip
    return out


def context_of(ctx: listen.Context, folder: Path, store: Store) -> dict:
    ch = ctx.view.borders.chapter
    return {"shots": shot_notes(ctx), "lines": line_notes(ctx),
            "stand_ins": stand_ins(folder, ch, store, ctx.order), "bible": f"/chapter/{ch}/bible"}  # fmt: skip
