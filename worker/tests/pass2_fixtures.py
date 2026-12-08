"""A tiny invented chapter for pass 2 tests: one evt scene, two placed lines, one unplaced choice line."""

import json
from pathlib import Path

OBS = {"setting": "a square", "people": [{"appearance": "a courier in a red scarf", "position": "left",
       "doing": "waiting"}], "actions": ["waits"], "on_screen_text": [], "camera": "wide", "confidence": "high"}  # fmt: skip


def write(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def make_chapter(
    data: Path,
    table: Path,
    *,
    bible: bool = True,
    names: bool = True,
    kind_field: bool = True,
    leftover: bool = False,
) -> None:
    ch = data / "ch1"
    scene = {"scene": "ch1-s002", "event": "demo_002", "start": 100.0, "end": 115.0}
    if kind_field:
        scene["kind"] = "evt"
    scenes = [scene]
    if (
        leftover
    ):  # ADR 0090: a confirmed leftover is a scene with no event, written before s002 in time
        scenes.insert(
            0, {"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 90.0, "end": 100.0}
        )
    write(ch / "borders.confirmed.json", {"chapter": "ch1", "scenes": scenes})
    write(
        ch / "lines.json",
        {
            "lines": [
                {
                    "scene": "ch1-s002",
                    "event": "demo_002",
                    "order": 3,
                    "t": 102.0,
                    "end": 104.0,
                    "score": 0.9,
                },
                {
                    "scene": "ch1-s002",
                    "event": "demo_002",
                    "order": 4,
                    "t": 111.0,
                    "end": 113.0,
                    "score": 0.9,
                },
            ]
        },
    )
    if names:
        write(
            ch / "names.json",
            {
                "chapter": "ch1",
                "speakers": [
                    {
                        "speaker": "Ilse",
                        "box": "???",
                        "forms": [],
                        "shown_from": {"scene": "ch1-s002", "order": 4},
                    },
                    {
                        "speaker": "Bram",
                        "box": "Bram",
                        "forms": [],
                        "shown_from": {"scene": "ch1-s002", "order": 3},
                    },
                ],
            },
        )
    if bible:
        write(
            ch / "bible.json",
            {
                "schema": "bible-v1",
                "chapter": "ch1",
                "entities": [
                    {
                        "id": "char-01",
                        "kind": "character",
                        "label": "the courier",
                        "full": "A courier in a red scarf.",
                        "speaker": "Ilse",
                        "first": {"scene": "ch1-s002", "shot": 2},
                        "appearances": [{"scene": "ch1-s002", "shots": [2, 3]}],
                    }
                ],
            },
        )
    sd = data / "ch1-s002"
    rows = [(1, 100.0, 2.0), (2, 102.0, 2.0), (3, 104.0, 2.5), (4, 106.5, 2.5), (5, 109.0, 2.0)]
    manifest = "shot\tpiece\tstart\tlength\tfile\tsha256\n" + "".join(
        f"{s:03d}\t1\t{t:.3f}\t{n:.3f}\tshots/{s:064x}.mp4\t{s:064x}\n" for s, t, n in rows
    )
    sd.mkdir(parents=True, exist_ok=True)
    (sd / "manifest.tsv").write_text(manifest, encoding="utf-8")
    for s, _, _ in rows:
        write(sd / "pass1" / f"{s:03d}-1.json", {"prompt_version": "pass1-v2", "observation": OBS})
    table.mkdir(parents=True, exist_ok=True)
    (table / "script-table.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"scene": "demo_002", "source": "evt", "order": 3, "text": "Morning came late to the square.", "voice": True,
         "speakerName": "Ilse", "speakerId": "7", "label": "a"},
        {"scene": "demo_002", "source": "evt", "order": 4, "text": "Someone left the clock tower open.",
         "voice": True, "speakerName": "Bram", "speakerId": "M0008_001", "label": "b"},
        {"scene": "demo_002", "source": "evt", "order": 5, "text": "Wait.", "voice": "", "speakerName": "Ilse",
         "speakerId": "7", "label": "c", "choice": True},
    ]) + "\n", encoding="utf-8")  # fmt: skip
