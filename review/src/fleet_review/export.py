"""The effective state as files the pipeline reads (spec section 1). The pipeline never opens the database."""

import json
import os
import tempfile
from pathlib import Path

from . import choices, listen, pass2review, pass2rules
from .leftovers import stretches
from .sources import SourceError, load_card_draft, load_scenes
from .state import card_state, scene_views
from .store import Store


def _write_atomic(target: Path, text: str) -> None:
    """Write beside the target, then swap it in, so a reader never sees a half-written file."""
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    os.close(fd)
    tmp = Path(name)
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


CARD_DROP = ("shots", "estimated")  # code fields the mod does not read (spec section 5)
NOT_REVIEWED = "pass 2 not reviewed"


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
        out = {k: v for k, v in e.items() if k not in CARD_DROP}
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


def _scene_card_for(data: Path, name: str, store: Store) -> dict | str:
    """The card for one scene, or the reason there is none. A corrupt file is a reason, never a traceback."""
    try:
        loaded = pass2review.load_v2(data / name)
        if loaded is None:
            return NOT_REVIEWED  # no v2 file (v1 drafts are never reshaped)
        doc, sha = loaded
        cfg = listen.load_config(data)
        refs = pass2review.reference_scenes(data)
        got = [pass2review.effective_on(store, name, t, sha)[0] for t in (pass2review.TEXTS, pass2review.IMPORTANCE_T)]  # fmt: skip
        texts, importance = (c.value if c is not None else None for c in got)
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


def export(data: Path, store: Store) -> list[Path]:
    scenes = load_scenes(data, store)
    views = scene_views(scenes, store)
    written: list[Path] = []
    for chapter in sorted({s.chapter for s in scenes}):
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
        _write_atomic(out, json.dumps(doc, indent=1))
        written.append(out)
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
    for name in views:
        card = _scene_card_for(data, name, store)
        if isinstance(card, dict):
            out = data / name / "scene-card.json"
            _write_atomic(out, json.dumps(card, indent=1, ensure_ascii=False))
            written.append(out)
        elif card != NOT_REVIEWED:
            print(f"{name}: scene card refused: {card}")
    return written
