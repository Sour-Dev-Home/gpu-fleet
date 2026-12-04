"""The effective state as files the pipeline reads (spec section 1). The pipeline never opens the database."""

import json
import os
import tempfile
from pathlib import Path

from . import choices
from .sources import load_card_draft, load_scenes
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


def export(data: Path, store: Store) -> list[Path]:
    scenes = load_scenes(data)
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
    return written
