"""The effective state as files the pipeline reads (spec section 1). The pipeline never opens the database."""

import json
from pathlib import Path

from .sources import load_card_draft, load_scenes
from .state import card_state, scene_views
from .store import Store


def export(data: Path, store: Store) -> list[Path]:
    scenes = load_scenes(data)
    views = scene_views(scenes, store)
    written: list[Path] = []
    for chapter in sorted({s.chapter for s in scenes}):
        done = [
            v
            for v in views.values()
            if v.borders.chapter == chapter
            and v.reviewed
            and not v.stale
            and v.borders.kind == "evt"
        ]
        out = data / chapter / "borders.confirmed.json"
        doc = {
            "chapter": chapter,
            "scenes": [
                {
                    "scene": v.borders.scene,
                    "event": v.borders.event,
                    "start": v.start.value,
                    "end": v.end.value,
                }
                for v in sorted(done, key=lambda v: v.start.value)
            ],
        }
        out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        written.append(out)
    for name, v in views.items():
        d = load_card_draft(data, name)
        if d is None:
            continue
        cs = card_state(v, d, store)
        if cs.reviewed and not cs.blocked:
            out = data / name / "card.json"
            out.write_text(json.dumps(cs.card, indent=1, ensure_ascii=False), encoding="utf-8")
            written.append(out)
    return written
