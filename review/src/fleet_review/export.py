"""The effective state as files the pipeline reads (spec section 1). The pipeline never opens the database."""

import csv
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from . import bible, choices, files, listen, pass2review, pass2rules
from .leftovers import stretches
from .sources import SourceError, drops, load_card_draft, load_scenes, places, write_moved
from .state import card_state, confirmed, scene_views
from .store import Store


def _write_atomic(target: Path, text: str) -> None:
    """Write beside the target, then swap it in, so a reader never sees a half-written file."""
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    os.close(fd)
    tmp = Path(name)
    try:
        tmp.write_text(text, encoding="utf-8")
        files.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


CARD_DROP = (
    "shots",
    "estimated",
    "merged_from",
)  # code fields the mod does not read (spec section 5; ADR 0114)
CUE_DROP = (
    "gap",
    "room",
    "fits_chars",
)  # a movie cue's old gap fields, which a pausing movie no longer limits by (ADR 0115)
NOT_REVIEWED = "pass 2 not reviewed"
CHANGED_SINCE_REVIEW = "changed since its review: save it on its Pass 2 page"  # ADR 0147
MOVED_SINCE = "it was described at its old place: describe it again"  # ADR 0153
MOD = "scene-cards"  # <chapter>/scene-cards/<event>/scene-card.json: the folder the mod reads (ADR 0113)
_EVENT = re.compile(r"[a-z0-9_]+")


def scene_card(
    doc: dict,
    texts: dict | None,
    importance: dict | None,
    verdicts: dict | None,
    cfg: dict | None = None,
    need_confirmed: bool = False,
) -> dict | str:
    """The mod's export from reviewed state only: texts reviewed on this pass2.json; every box/silent importance set
    (the confirmed value wins; need_confirmed demands a current confirmation); no entry marked wrong; the result
    passes pass 2's own checks with draft=False."""
    if texts is None:
        return NOT_REVIEWED
    if verdicts and "wrong" in verdicts["entries"].values():
        return "an entry is marked wrong"
    if need_confirmed and importance is None and pass2review.takes_importance(doc):
        return "importance not confirmed"
    by = {e["id"]: e for e in texts["entries"]}
    confirmed = {i: x["confirmed"] for i, x in (importance or {"entries": {}})["entries"].items()}
    entries = []
    for e in doc["entries"]:
        t = by.get(e["id"])
        if t is None:
            return "the reviewed texts do not cover every entry"
        drop = (
            CARD_DROP + CUE_DROP if doc["kind"] == "movie" and e["type"] == "silent" else CARD_DROP
        )
        out = {k: v for k, v in e.items() if k not in drop}
        out["brief"], out["full"] = t["brief"], t["full"]
        if e["type"] in pass2rules.PROPOSES:
            out["importance"] = confirmed.get(e["id"], t.get("importance"))
        entries.append(out)
    answer = {"entries": [{k: x[k] for k in ("id", "brief", "full")}
                          | ({"importance": x["importance"]} if x["type"] in pass2rules.PROPOSES else {})
                          for x in entries]}  # fmt: skip
    skeleton = [
        {
            k: v
            for k, v in x.items()
            if k not in ("brief", "full")
            and not (k == "importance" and x["type"] in pass2rules.PROPOSES)
        }
        for x in entries
    ]
    found = pass2rules.validate_answer(answer, doc["kind"], skeleton, pass2rules.Checks(**doc["checks"]),
                                       cfg or pass2rules.defaults())  # fmt: skip
    if found:
        return f"fails pass 2's checks: {sorted({p['code'] for p in found})}"
    card = {
        "schema": "scene-card-v2",
        "scene": doc["scene"],
        "kind": doc["kind"],
        "entries": entries,
    }
    if "firstLineAt" in doc:
        card["firstLineAt"] = doc["firstLineAt"]
    return card


def seen_blocks(data: Path, store: Store, scenes: list) -> dict[str, str]:
    """ADR 0116: {scene: the reason it cannot be exported} for a scene whose cast has an open on-screen suggestion.
    Speaker names, the scene and a cast-card link only; an unreadable bible file holds its scenes too."""
    return {
        sc: f"{' '.join(bible.open_lines(sc, items))} {bible.open_url(ch, items)}"
        for sc, (ch, items) in bible.open_in(data, store, scenes).items()
    }


def _scene_card_for(
    data: Path, name: str, store: Store, blocked: dict[str, str] | None = None
) -> dict | str:
    """The card for one scene, or the reason there is none. A corrupt file is a reason, never a traceback.
    `blocked` (`seen_blocks`): scenes whose on-screen answers are open (ADR 0116)."""
    try:
        loaded = pass2review.load_v2(data / name)
        if loaded is None:
            return NOT_REVIEWED  # no v2 file (v1 drafts are never reshaped)
        if blocked and name in blocked:
            return blocked[name]
        doc, sha = loaded
        cfg = listen.load_config(data)
        refs = pass2review.reference_scenes(data)
        got = [pass2review.effective_on(store, name, t, sha) for t in (pass2review.TEXTS, pass2review.IMPORTANCE_T)]  # fmt: skip
        texts, importance = (c.value if c is not None else None for c, _ in got)
        if texts is None and any(stale for _, stale in got):
            return CHANGED_SINCE_REVIEW
        words = pass2review.effective_wording(store, name, doc, sha)
        verdicts = {"entries": pass2review.verdicts_on(store, name, sha, words)}
        # the same rule as the queue's "importance unconfirmed": a reference scene, or a model not yet trusted
        trusted = pass2rules.is_hand(
            doc
        ) or (  # ADR 0100: a person set a hand-made file's importance
            pass2review.agreement_by_model(store, refs)
            .get((doc["model"], doc["prompt_version"]), pass2review.agreement([]))
            .trusted
        )
        need = name in refs or not trusted
        return scene_card(doc, texts, importance, verdicts, cfg, need_confirmed=need)
    except (pass2review.Unreadable, SourceError) as e:
        return str(e)
    except (KeyError, TypeError, ValueError, AttributeError):
        return "pass2.json or its corrections are malformed"


def mod_card(card: dict, event: str) -> dict:
    """The card as the mod reads it (its ADR 0027): named after the game's message file, and a movie's described
    moments are `cue` entries, the one type it plays at a time."""
    entries = [
        {**e, "type": "cue"} if card["kind"] == "movie" and e["type"] == "silent" else e
        for e in card["entries"]
    ]
    return {**card, "scene": event, "entries": entries}


NOT_CHECKED = "cues not checked"  # fleet-pass2 check, ADR 0146
CHECK = "cue-check.json"  # <scene>/: what that check found (fleet_worker.pass2.cuecheck writes it)
EXPORTED = "cue-exported.json"  # <scene>/: the last exported card's texts, for the check to say what a new one dropped


def _cue_hash(e: dict, shots: list[int]) -> str:
    """One cue as it was checked: its id, time, short text and own shots. The same in fleet_worker.pass2.cuecheck."""
    said = json.dumps([e["id"], e["at"], e["brief"], shots], ensure_ascii=False)
    return hashlib.sha256(said.encode("utf-8")).hexdigest()


def _cues_hash(hashes: list[str]) -> str:
    return hashlib.sha256(json.dumps(hashes).encode("utf-8")).hexdigest()


def _footage_hash(folder: Path, start: float) -> str:
    """The scene's start and every piece of its manifest. The same in fleet_worker.pass2.cuecheck."""
    with (folder / "manifest.tsv").open(encoding="utf-8", newline="") as f:
        rows = sorted(
            [int(r["shot"]), int(r["piece"]), r["start"], r["length"], r["sha256"]]
            for r in csv.DictReader(f, delimiter="\t")
        )
    return hashlib.sha256(json.dumps([f"{start:.3f}", rows]).encode("utf-8")).hexdigest()


def _cues(card: dict) -> list[dict]:
    """A movie card's cues, as the review has them (silent) or as the mod does (cue)."""
    return [e for e in card["entries"] if e.get("type") in ("silent", "cue")]


NOT_SETTLED = (
    "borders not settled: confirm them on the chapter page"  # no check can run on such a scene
)


def unchecked(data: Path, chapter: str, scene: str, card: dict) -> str | None:
    """Why this movie card may not go to the mod (ADR 0146): no check of exactly these cues and their shots on this
    footage, or a cue that failed it and the maintainer has not accepted. None when it may."""
    cues = _cues(card)
    if not cues:
        return None
    try:
        got = json.loads((data / scene / CHECK).read_text(encoding="utf-8"))
        confirmed = json.loads((data / chapter / "borders.confirmed.json").read_text("utf-8"))
        start = next(s["start"] for s in confirmed["scenes"] if s["scene"] == scene)
        doc = json.loads((data / scene / "pass2.json").read_bytes())
        shots = {e["id"]: e.get("shots") or [] for e in doc["entries"]}
        hashes = [_cue_hash(e, shots.get(e["id"], [])) for e in cues]
        if got["cues_sha256"] != _cues_hash(hashes) or got["footage_sha256"] != _footage_hash(
            data / scene, start
        ):
            return NOT_CHECKED
        verdicts = {r["sha256"]: r["verdict"] for r in got["cues"]}
        accepted = set(got.get("accepted", []))
        open_ = [(e["id"], verdicts.get(h)) for e, h in zip(cues, hashes, strict=True)
                 if verdicts.get(h) != "pass" and h not in accepted]  # fmt: skip
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        StopIteration,
        RecursionError,
    ):
        return NOT_CHECKED
    if failed := [i for i, verdict in open_ if verdict == "fail"]:
        return f"cue check failed: {', '.join(failed)}"
    return f"{NOT_CHECKED}: {', '.join(i for i, _ in open_)}" if open_ else None


def _keep_texts(data: Path, scene: str, card: dict) -> None:
    texts = [{k: e.get(k) for k in ("id", "at", "brief", "full")} for e in _cues(card)]
    _write_atomic(data / scene / EXPORTED, json.dumps({"cues": texts}, indent=1, ensure_ascii=False))  # fmt: skip


def _read(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def _compared(data: Path, scene: str, card: dict) -> bool:
    """False: the check has yet to say what this card dropped, so the texts kept of the last one must stay. The check
    records that as pending; a card with no cue needs no check to go out, so for one it must have looked."""
    got = _read(data / scene / CHECK)
    if got.get("dropped") == "pending":
        return False
    if _cues(card) or not _read(data / scene / EXPORTED).get("cues"):
        return True
    return got.get("cues_sha256") == _cues_hash([])


def _keep_old_texts(data: Path, scene: str, path: Path) -> None:
    """A card in the mod's folder from before texts were kept: keep them before it is removed."""
    if (data / scene / EXPORTED).exists() or not (data / scene).is_dir():
        return
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("kind") == "movie":
            _keep_texts(data, scene, old)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # no card there, or not one


def mod_cards(
    data: Path,
    cards: dict[str, dict | str],
    borders: dict[str, tuple[str, str, str]],
    unsettled: frozenset[str] = frozenset(),
) -> tuple[dict[str, tuple[Path, dict]], dict[str, str]]:
    """({scene: (its file for the mod, the card)}, {scene: why there is none}). `borders`: {scene: (chapter, event, kind)}, every chapter's.
    `unsettled`: scenes whose borders are not confirmed, stale or in conflict (state.confirmed).
    Two scenes of one event would overwrite each other, so neither is written, even while only one has a card."""
    owners: dict[str, list[str]] = {}
    for scene, (_, event, _) in borders.items():
        owners.setdefault((event or "").lower(), []).append(scene)
    good, bad = {}, {}
    for scene, card in cards.items():
        if not isinstance(card, dict):
            continue
        chapter, event, kind = borders[scene]
        if not _EVENT.fullmatch(event or ""):
            bad[scene] = "no game event name"
        elif len(owners[event]) > 1:
            bad[scene] = f"{event} is also the event of " + ", ".join(
                s for s in owners[event] if s != scene
            )
        elif card["kind"] != kind:
            bad[scene] = f"its texts are for a {card['kind']} scene, the scene is {kind}"
        elif card["kind"] == "movie" and scene in unsettled and _cues(card):
            bad[scene] = NOT_SETTLED
        elif card["kind"] == "movie" and (why := unchecked(data, chapter, scene, card)):
            bad[scene] = why
        else:
            good[scene] = (data / chapter / MOD / event / "scene-card.json", mod_card(card, event))
    return good, bad


def outdated(data: Path, good: dict[str, tuple[Path, dict]], chapter: str = "*") -> list[Path]:
    """Cards in the mod's folders that no scene has now: the mod would play them all the same."""
    keep = {path for path, _ in good.values()}
    return sorted(p for p in data.glob(f"{chapter}/{MOD}/*/scene-card.json") if p not in keep)


def export(data: Path, store: Store) -> list[Path]:
    every = load_scenes(data, store, keep_dropped=True)
    scenes = [s for s in every if not s.dropped]
    views = scene_views(scenes, store)
    gone = drops(store)
    written: list[Path] = []
    for s in every:
        # ADR 0150: its exported scene card goes with it, its mod card below. card.json stays: only Pass 2 of this
        # scene reads it, and without a current draft Bring back could not write it again
        if s.dropped:
            (data / s.scene / "scene-card.json").unlink(missing_ok=True)
    # every chapter, one with all its scenes dropped too: its confirmed file must say so
    for chapter in sorted({s.chapter for s in every}):
        done = [
            v
            for v in views.values()
            if v.borders.chapter == chapter and v.reviewed and not v.stale and v.conflict is None
        ]
        out = data / chapter / "borders.confirmed.json"
        doc = {
            "chapter": chapter,
            "scenes": [
                {
                    "scene": v.borders.scene,
                    "event": v.borders.event,
                    "kind": v.borders.kind,
                    "start": v.start.value,
                    "end": v.end.value,
                }
                for v in sorted(done, key=lambda v: v.start.value)
            ],
        }
        skipped = sorted(
            (s for s in stretches(store) if s.as_ == "skip" and s.chapter == chapter),
            key=lambda s: s.start,
        )
        if skipped:
            doc["skipped"] = [{"id": s.id, "start": s.start, "end": s.end} for s in skipped]
        dropped = sorted(
            (d for d in gone.values() if d.chapter == chapter and d.scene not in views),
            key=lambda d: d.start,
        )
        if dropped:
            doc["dropped"] = [{"id": d.scene, "start": d.start, "end": d.end} for d in dropped]
        _write_atomic(out, json.dumps(doc, indent=1))
        written.append(out)
        if (data / chapter).is_dir():  # ADR 0153: pass 2 reads the moved line times from here
            write_moved(data / chapter, store)
        marked = choices.write_choices(data / chapter, chapter, choices.marks(store, chapter))
        if marked is not None:
            written.append(marked)
    for name, v in views.items():
        d = load_card_draft(data, name)
        if d is None:
            continue
        cs = card_state(v, d, store)
        if cs.reviewed and not cs.blocked and v.conflict is None:
            out = data / name / "card.json"
            _write_atomic(out, json.dumps(cs.card, indent=1, ensure_ascii=False))
            written.append(out)
    blocked = seen_blocks(data, store, scenes)
    cards = {name: _scene_card_for(data, name, store, blocked) for name in views}
    for p in places(store):  # ADR 0153: a card made of the footage at the old place never goes out
        path = data / p.scene / "pass2.json"
        at_old_place = (
            p.scene in cards
            and p.described
            and path.is_file()
            and hashlib.sha256(path.read_bytes()).hexdigest() == p.described
        )
        if at_old_place:
            cards[p.scene] = MOVED_SINCE
    for name, card in cards.items():
        if isinstance(card, dict):
            out = data / name / "scene-card.json"
            _write_atomic(out, json.dumps(card, indent=1, ensure_ascii=False))
            written.append(out)
        elif card == CHANGED_SINCE_REVIEW:
            print(f"{name}: {card}")
        elif card != NOT_REVIEWED:
            print(f"{name}: scene card refused: {card}")
    unsettled = frozenset(n for n, v in views.items() if not confirmed(v))
    good, bad = mod_cards(data, cards, {n: (v.borders.chapter, v.borders.event, v.borders.kind) for n, v in views.items()}, unsettled)  # fmt: skip
    for name, (out, card) in good.items():
        out.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(out, json.dumps(card, indent=1, ensure_ascii=False))
        written.append(out)
        if card["kind"] == "movie" and (data / name).is_dir():
            if _compared(data, name, card):
                _keep_texts(data, name, card)
            else:
                # the check cannot see a scene whose borders are not settled
                how = "settle its borders first" if name in unsettled else "run fleet-pass2 check"
                print(f"{name}: what its card dropped is not compared yet: {how}")
    for b in every:  # before the outdated cards are removed, a dropped scene's too
        if b.scene not in good and b.kind == "movie" and _EVENT.fullmatch(b.event or ""):
            _keep_old_texts(data, b.scene, data / b.chapter / MOD / b.event / "scene-card.json")
    for name, why in bad.items():
        print(f"{name}: no card for the mod: {why}")
    for old in outdated(data, good):
        old.unlink()
        try:
            old.parent.rmdir()
        except OSError:
            pass  # something else is in it: not ours to remove
        print(f"removed an outdated card for the mod: {old.parent.relative_to(data).as_posix()}")
    waiting = sum(c == NOT_REVIEWED and views[n].borders.kind != "leftover" for n, c in cards.items())  # fmt: skip
    if waiting:
        print(f"{waiting} scene(s) not reviewed yet, so no card for the mod")
    return written
