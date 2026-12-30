"""`fleet-review demo` (ADR 0047): a made-up data folder for screenshots and the browser check.

A 60 fps ffmpeg test pattern stands in for the footage; scenes, the card, the corrections, a segmenter run and a script
table are invented so that every queue reason, status and chapter-view row shows. Nothing here comes from the game.
"""

import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

from . import names, pass2rules
from .sources import border_sha, story_scenes
from .store import Store

MARKER = ".fleet-review-demo"
SECONDS = 180
OLD_SHA = (
    "0" * 64
)  # "the machine borders this correction was made against" — no longer current: stale


class DemoError(Exception):
    pass


def _scene(name, kind, start, end, cuts=(), events=(), confidence="high", reasons=()):
    return {
        "scene": name,
        "event": f"demo_{name[-3:]}",
        "kind": kind,
        "start": start,
        "end": end,
        "confidence": confidence,
        "reasons": list(reasons),
        "cuts": list(cuts),
        "events": [{"t": t, "code": code} for t, code in events],
    }


DEMO_CONFIG = {"cue_min_chars": 0}  # ADR 0114: no cue of the demo's movie merges into another

SCENES = [
    _scene("d1-s001", "movie", 0.0, 12.0, cuts=(4.0, 8.5)),
    _scene("d1-s002", "evt", 12.0, 34.0, cuts=(18.0, 26.5), events=((34.0, "Wp__"),)),
    _scene("d1-s003", "evt", 34.0, 58.0, cuts=(41.0, 50.25)),
    _scene(
        "d1-s004",
        "evt",
        58.0,
        80.0,
        cuts=(66.0,),
        confidence="low",
        reasons=("two cuts within 1 s", "no game event at the end"),
    ),
    _scene("d1-s005", "evt", 80.0, 104.0, cuts=(91.5,), events=((104.0, "Fade"),)),
    _scene("d1-s006", "evt", 104.0, 128.0, cuts=(112.0, 119.75)),
    _scene("d1-s007", "evt", 128.0, 150.0, cuts=(139.0,)),
    _scene("d1-s008", "evt", 150.0, 172.0, cuts=(160.0,), events=((172.0, "Wp__"),)),
]

CARD = {
    "time_of_day": "dusk-dawn",
    "setting": "A test-pattern city: colour bars for streets, a turning wheel over the square.",
    "lighting": "Flat studio light with a warm cast from the left.",
    "recurring_people": [
        {"appearance": "A tall figure in a long grey coat, carrying a lantern."},
        {"appearance": "A small courier with a red scarf and a satchel."},
    ],
    "recurring_objects": ["the lantern", "a brass pocket watch"],
}

# Invented lines (from no game), for the chapter view (ADR 0051):
# (scene, table order, t, end, score, script line, what the "transcriber" heard). Below 0.6 (fleet_segment.align.GOOD)
# a dot is hollow: orders 4, 7, 9 and 17; order 14 sits exactly on 0.6 and is filled.
LINES = [
    ("d1-s001", 1, 3.0, 6.2, 0.91, "The lamps go out one street at a time.", "the lamps go out one street at a time"),
    ("d1-s001", 2, 7.5, 10.0, 0.84, "Keep walking, and do not look back.", "keep walking and do not look back"),
    ("d1-s002", 3, 14.0, 17.5, 0.88, "Morning came late to the square.", "morning came late to the square"),
    ("d1-s002", 4, 21.0, 24.0, 0.47, "Someone left the clock tower open.", "someone left the lock tower over"),
    ("d1-s002", 5, 28.0, 31.5, 0.93, "Bring the map; we leave at noon.", "bring the map we leave at noon"),
    ("d1-s003", 6, 37.0, 40.0, 0.79, "The bridge will not hold two carts.", "the bridge will not hold two carts"),
    ("d1-s003", 7, 45.0, 48.5, 0.55, "Ask the ferryman for his price.", "ask the ferry man for a price"),
    ("d1-s004", 8, 61.0, 64.0, 0.71, "These walls remember the flood.", "these walls remember the flood"),
    ("d1-s004", 9, 70.0, 73.0, 0.42, "Quiet now, the guard is turning.", "quiet now regard is turning"),
    ("d1-s005", 10, 83.0, 86.5, 0.9, "Count the steps down to the cellar.", "count the steps down to the cellar"),
    ("d1-s005", 11, 95.0, 98.0, 0.86, "Every lantern here burns blue.", "every lantern here burns blue"),
    ("d1-s006", 12, 107.0, 110.0, 0.82, "The courier is two days late.", "the courier is two days late"),
    ("d1-s006", 13, 118.0, 121.5, 0.77, "Then we wait one more night.", "then we wait one more night"),
    ("d1-s007", 14, 131.0, 134.0, 0.6, "Nobody signs the ledger anymore.", "nobody signs the letter anymore"),
    ("d1-s007", 15, 142.0, 145.0, 0.89, "Write your name in the margin.", "write your name in the margin"),
    ("d1-s008", 16, 154.0, 157.5, 0.94, "The wheel turns over the square.", "the wheel turns over the square"),
    ("d1-s008", 17, 164.0, 167.0, 0.58, "Listen, the bells again.", "listen the bells again"),
]  # fmt: skip
# The acceptance check at the run, in frames moved from the confirmed borders: d1-s003's end is the one outside ±2.
VS_CONFIRMED = [
    {"scene": "d1-s002", "start_frames": 0, "end_frames": 1},
    {"scene": "d1-s003", "start_frames": -1, "end_frames": 4},
    {"scene": "d1-s005", "start_frames": 2, "end_frames": -2},
    {"scene": "d1-s008", "start_frames": -1, "end_frames": 0},
]
FPS = 60  # the demo video's rate, for the table's frame numbers
VIDEO = "demo-tones.mp4"  # renamed with the tone track, so a demo folder's older silent video is not reused
SPEAKERS = ("Ilse", "Bram")  # invented names


def speaker(order: int) -> str:
    """Odd table orders speak as Ilse, even as Bram."""
    return SPEAKERS[(order + 1) % 2]


# An unvoiced line of d1-s002: lines.json lists heard lines only, so it has no time and the room lists it as unplaced.
UNPLACED = ("d1-s002", 6, "Leave the lantern by the door.")

# Invented lines of an uncaptured chapter 2 (e02_* events: no demo scene holds them, so the room, the chapter view and
# the bible never see them). They give the names page three kinds of row: Wren (said as a name, undecided), Pell
# (said, undecided) and the Ferryman (only ever said in lowercase, so proposed as a role).
NAMES_ROWS = [
    ("e02_0010", 1, "Wren", "Thank you, Pell."),
    ("e02_0010", 2, "Pell", "Ask Wren about the lamps."),
    ("e02_0020", 1, "Pell", "Halloway. Wren Halloway."),
    ("e02_0020", 2, "Ferryman", "Row on."),
    ("e02_0030", 1, "Pell", "Ask the ferryman."),
]

# The demo's <chapter>/names.json, in pass 2's shape: the room says only names from here, never the table's.
NAMES = {
    "chapter": "d1",
    "speakers": [
        {
            "speaker": "Ilse",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s001", "order": 1},
        },
        {
            "speaker": "Bram",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s001", "order": 2},
        },
        {
            "speaker": "Cass",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s003", "order": 6},
        },
    ],
}

# Invented hand drafts for the listening room (ADR 0054): the movie's line 1 brief overruns its 1.3 s gap on purpose.
DRAFTS = {
    "d1-s001": {
        "summary": {
            "brief": "A test-pattern street at dusk; lamps dim one by one.",
            "full": "Dusk over a street of colour bars. Lamps along it dim one by one while a wheel turns slowly "
            "above the rooftops.",
        },
        "lines": {
            1: {
                "brief": "Colour bars slide left as the wheel slows and a lantern swings past the gate.",
                "full": "The colour bars slide left, the wheel above the street slows, and a lantern swings past "
                "the open gate.",
            },
            2: {"brief": "The wheel stops.", "full": "The wheel stops, and the street goes still under the last lamp."},
        },
    },
    "d1-s002": {
        "summary": {
            "brief": "Morning in a square of colour bars; a courier waits by the clock.",
            "full": "A square of soft colour bars in early light. A courier with a red scarf waits by the clock "
            "tower, a satchel at their feet.",
        },
        "lines": {
            3: {"brief": "The courier sets a satchel down.",
                "full": "The courier sets a satchel on the cobbles and looks up at the clock."},
            4: {"brief": "Bars of colour fill the clock face.",
                "full": "The clock face fills with bars of colour, and its hands stop at noon."},
        },
    },
}  # fmt: skip
# An invented pass 2 output for d1-s002, so the panel shows the draft and pass 2 side by side.
MACHINE = {
    "d1-s002": {
        "summary": {
            "brief": "A courier waits in a square of colour bars.",
            "full": "A courier in a red scarf waits in a square of colour bars while the tower's face flickers.",
        },
        "lines": {
            3: {"brief": "A satchel is set down.", "full": "A satchel is set down on the cobbles beside the courier."},
            4: {"brief": "The clock face shows colour bars.",
                "full": "The clock face shows colour bars and its hands stand still."},
        },
    },
}  # fmt: skip
FAILED_SCENE = (
    "d1-s001"  # the movie: the scene editor's demo starts from its failed answer (ADR 0100)
)
FAILED_TEXTS = {  # invented; the card names Cass before the game shows her, the recap is empty
    "card": (
        "Cass watches the harbour.",
        "Cass watches the harbour from the sea wall as the boats come in.",
    ),
    "silent:1": ("A gull lands on the rail.", "A gull lands on the harbour rail."),
    "silent:2": ("The bell sways in the wind.", "The harbour bell sways in the wind."),
    "recap": ("", ""),
}
# An invented pass2-v2 hand draft for d1-s003, beside the v1 drafts above (v1 coverage stays): its typed entries by
# id, the texts and the importance the room plays them by (the detail box only cues at verbosity essential and F reads
# it; the essential silent entry and the orientation play by themselves). The skeleton (ids, anchors, shots) is built from the scene by pass 2's own rules.
V2_SCENE = "d1-s003"
V2_TEXTS = {
    "orientation": {"brief": "A stone bridge over a slow river of colour bars.",
                    "full": "A narrow stone bridge crosses a slow river of colour bars, with a ferry moored below "
                    "and a lantern hung on its rail."},
    "box:demo_003:6": {"brief": "A cart wheel wobbles on the planks.", "importance": "detail",
                       "full": "A cart wheel wobbles on the planks, and the whole bridge hums under it."},
    "silent:1": {"brief": "The ferry drifts out under the bridge.", "importance": "essential",
                 "full": "The ferry drifts out under the bridge while a flock of bright birds crosses the water."},
}  # fmt: skip
MACHINE_META = {
    "producer": "fleet-pass2",
    "key": "0" * 64,
    "model": "demo-model",
    "model_digest": "sha256:" + "0" * 64,
    "prompt_version": "pass2-v1",
}


def _tones() -> str:
    """A 330 Hz tone over every invented line's voice span: the demo's stand-in for voices."""
    spans = "+".join(f"between(t,{t:.3f},{end:.3f})" for _, _, t, end, *_ in LINES)
    return f"volume='if({spans},0.25,0)':eval=frame"


def _video_argv(out: Path) -> list[str]:
    return [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=960x540:rate=60:duration={SECONDS}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=330:sample_rate=48000:duration={SECONDS}",
        "-vf",
        "eq=saturation=0.45:brightness=-0.04",  # calmer than raw colour bars, beside the warm palette
        "-af",
        _tones(),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(out),
    ]


def _seed(store: Store, sha: dict[str, str]) -> None:
    """Corrections in an order that yields each queue reason (kinds in state.build_queue)."""

    def add(scene, target, kind, value, **kw):
        store.add(
            scene,
            f"border.{target}",
            kind,
            value,
            producer="demo",
            **{"based_on": sha[scene], **kw},
        )

    _seed_agreement(
        store
    )  # first: the queue's "neighbour changed" follows the latest border correction
    add("d1-s002", "start", "confirm", 12.0)  # confirmed
    add("d1-s002", "end", "confirm", 34.0)
    add("d1-s003", "start", "confirm", 34.0)
    add(
        "d1-s003", "end", "set", 61.5, reason="the shot holds after the cut"
    )  # older of an overlap: conflict
    add("d1-s004", "start", "set", 59.25, reason="starts on the door opening")  # the newer one
    add("d1-s005", "start", "set", 81.0, based_on=OLD_SHA)  # made against old borders: stale
    # d1-s007 starts after the walk: 128-136 s is in no scene, a leftover with one spoken line (ADR 0090)
    add("d1-s007", "start", "set", 136.0, reason="starts after the walk")
    add("d1-s008", "start", "set", 151.2, reason="skip the fade-in")  # the latest scene: its
    add("d1-s008", "end", "confirm", 172.0)  # neighbour d1-s007 is queued as "neighbour changed"
    # d1-s004 is low confidence; d1-s006 is not reviewed; d1-s001 is a movie, reviewed like any scene.


AGREEMENT_SCENE = (
    "d1-s001"  # the demo's one reference scene: it has no pass2.json, so no pass 2 queue item
)


def _seed_agreement(store: Store) -> None:
    """Invented importance confirmations on the reference scene, for the queue's Model agreement table (UI review
    I-2): one model and prompt that earned trust, one that has not. Neither is the model of a demo pass2.json, so no
    scene's queue reason changes."""

    def entries(n: int, missed: int) -> dict:
        # half confirmed essential, half detail; the model agrees except on `missed` of the essential ones
        out = {}
        for i in range(n):
            confirmed = "essential" if i < n // 2 else "detail"
            out[f"demo:{i}"] = {
                "model": "detail" if i < missed else confirmed,
                "confirmed": confirmed,
            }
        return out

    # pass2-v0: 60 entries, all agreed (trusted, ADR 0067's bar); pass2-v1: 12 entries, 2 essentials missed (not yet)
    for prompt, n, missed in (("pass2-v0", 60, 0), ("pass2-v1", 12, 2)):
        value = {"model": "demo-model-old", "prompt_version": prompt, "entries": entries(n, missed)}
        store.add(AGREEMENT_SCENE, "pass2.importance", "set", value, producer="demo")


def _write_run(data: Path, sha: str) -> None:
    """A made-up segmenter run (lines.json without text; heard.json and report.json with borders.json's video hash)
    and a two-file script table in data/table, the folder `fleet-review demo` serves with --table."""
    events = {s["scene"]: s["event"] for s in SCENES}
    kinds = {s["scene"]: s["kind"] for s in SCENES}
    starts = {s["scene"]: s["start"] for s in SCENES}

    def dump(path: Path, obj) -> None:
        path.write_text(json.dumps(obj, indent=1) + "\n", encoding="utf-8")

    def jsonl(path: Path, rows: list[dict]) -> None:
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    dump(
        data / "d1" / "lines.json",
        {
            "chapter": "d1",
            "lines": [
                {"scene": sc, "event": events[sc], "order": o, "t": t, "end": e, "score": score}
                for sc, o, t, e, score, _, _ in LINES
            ],
        },
    )
    dump(
        data / "d1" / "heard.json",
        {
            "chapter": "d1",
            "source_sha256": sha,
            "heard": {f"{events[x[0]]}:{x[1]}": x[6] for x in LINES},  # keyed by event and order
        },
    )
    dump(
        data / "d1" / "report.json",
        {
            "chapter": "d1",
            "source_sha256": sha,
            "scenes": len(SCENES),
            "high": sum(s["confidence"] == "high" for s in SCENES),
            "low": sum(s["confidence"] == "low" for s in SCENES),
            "lines_aligned": sum(x[4] >= 0.6 for x in LINES),
            "lines": len(LINES),
            "minutes_transcribed": 3.0,
            "minutes_cached": 0.0,
            "not_found": [],
            "vs_confirmed": VS_CONFIRMED,
            "notes": [],
            "runtime_s": 4.2,
        },
    )
    table = data / "table"
    table.mkdir(exist_ok=True)
    jsonl(
        table / "script-table.jsonl",
        [
            {
                "scene": events[sc],
                "source": kinds[sc],
                "order": o,
                "text": script,
                "voice": True if kinds[sc] == "evt" else None,
                "startFrame": round((t - starts[sc]) * FPS) if kinds[sc] == "evt" else None,
                "label": speaker(o).lower(),
                "speakerName": speaker(o),
            }
            for sc, o, t, _, _, script, _ in LINES
        ]
        + [
            {
                "scene": events[UNPLACED[0]],
                "source": "evt",
                "order": UNPLACED[1],
                "text": UNPLACED[2],
                "voice": False,
                "startFrame": None,
                "label": speaker(UNPLACED[1]).lower(),
                "speakerName": speaker(UNPLACED[1]),
            }
        ]
        + [
            {
                "scene": ev,
                "source": "evt",
                "order": o,
                "text": text,
                "voice": True,
                "startFrame": 0,
                "label": who.lower(),
                "speakerName": who,
            }
            for ev, o, who, text in NAMES_ROWS
        ],
    )
    jsonl(
        table / "evt-timeline.jsonl",
        [
            {
                "scene": s["event"],
                "code": "Msg_",
                "startFrame": 0,
                "duration": round((s["end"] - s["start"]) * FPS),
            }
            for s in SCENES
            if s["kind"] == "evt"
        ],
    )


def _shot_rows(s: dict) -> list[dict]:
    bounds = [s["start"], *s["cuts"], s["end"]]
    return [
        {"shot": n, "piece": 1, "start": a, "length": round(b - a, 3)}
        for n, (a, b) in enumerate(pairwise(bounds), 1)
    ]


def _manifest(rows: list[dict]) -> str:
    sha = "0" * 64  # the demo cuts no clips: its shots exist in the manifest only
    head = "shot\tpiece\tstart\tlength\tfile\tsha256\n"
    return head + "".join(
        f"{r['shot']:03d}\t{r['piece']}\t{r['start']:.3f}\t{r['length']:.3f}\tshots/{sha}.mp4\t{sha}\n"
        for r in rows
    )


def _v2_draft(s: dict, rows: list[dict], cfg: dict) -> dict:
    """The pass2-v2 hand draft of scene s: pass 2's skeleton for its shots and lines, with V2_TEXTS laid on it."""
    lines = pass2rules.occurrences([
        {"event": s["event"], "order": o, "t": t, "end": e, "score": score, "label": speaker(o).lower()}
        for sc, o, t, e, score, _, _ in LINES
        if sc == s["scene"]
    ])  # fmt: skip
    sk = pass2rules.build_skeleton(s["kind"], s["start"], s["end"], lines, [], pass2rules.merge_shots(rows), cfg,
                                   cfg["fallback_cps"])  # fmt: skip
    entries = [{**e, "brief": "", "full": "", **V2_TEXTS[e["id"]]} for e in sk["entries"]]
    doc = {"schema": "pass2-v2", "scene": s["scene"], "kind": s["kind"], "producer": "hand",
           "snap_t": cfg["snap_t"], "flags": sk["flags"], "entries": entries}  # fmt: skip
    if sk["firstLineAt"] is not None:
        doc["firstLineAt"] = sk["firstLineAt"]
    return doc


def _bible_draft() -> dict:
    """An invented speaker-first bible (ADR 0072) for d1, so the bible page's add/remove can be driven in a browser:
    Ilse is picked in d1-s001 shot 1 with shot 2 offered; Bram is picked nowhere, with d1-s002 shot 1 offered; Cass
    waits for a click; char-04 has no speaker and no candidates, placed in d1-s003 shots 1 and 2; char-05 likewise,
    placed in all nine shots of d1-s001..d1-s003."""

    def ent(n, speaker, label, full, picked, cands):  # fmt: skip
        apps = [{"scene": s, "shots": [k]} for s, k in picked]
        first = {"scene": (picked or cands)[0][0], "shot": (picked or cands)[0][1]}
        return {"id": f"char-0{n}", "kind": "character", "label": label, "full": full, "speaker": speaker,
                "first": first, "appearances": apps, "seen": bool(apps),
                "candidates": [{"scene": s, "shot": k, "line": f"demo_00{n}:{k}"} for s, k in cands]}  # fmt: skip

    return {"schema": "bible-v1", "method": "speaker-first", "chapter": "d1", "inputs_sha256": "0" * 64,
            "model": "demo:1", "model_digest": "0" * 64, "reference": None, "skipped": [],
            "entities": [
                # ADR 0097: the event data's guesses where Ilse is on screen without speaking
                {**ent(1, "Ilse", "the courier", "A courier in a red scarf.", [("d1-s001", 1)],
                       [("d1-s001", 1), ("d1-s001", 2)]),
                 "seen_suggestions": [{"scene": "d1-s002", "shots": [1, 2], "level": "likely"},
                                      {"scene": "d1-s003", "shots": [3], "level": "possible"}]},
                ent(2, "Bram", "the tall guard", "A tall guard in grey mail.", [], [("d1-s002", 1)]),
                # ADR 0080: code could not locate Cass, so the card is blank and waits for a click
                {**ent(3, "Cass", "", "", [], [("d1-s003", 1), ("d1-s003", 2)]), "seen": True,
                 "appearances": [{"scene": "d1-s003", "shots": [1, 2]}], "needs_place": True},
                # like a split-off half: no speaker and no candidates, so add/remove works on its placed shots and a
                # removed one stays on the page with "add" (final re-review N1)
                # not "the ferryman": the table's Ferryman (ch2, a proposed role) is undecided, so d1's view guards
                # that name too (ADR 0085, re-review N1) and a card label holding it would be refused
                {**ent(4, None, "the boatman", "A boatman leaning on a long pole.", [("d1-s003", 1)], []),
                 "appearances": [{"scene": "d1-s003", "shots": [1, 2]}]},
                # ADR 0092: in every shot of d1-s001..d1-s003, so its card has 9 frames, 8 shown and "Show 1 more"
                {**ent(5, None, "the lamplighter", "A lamplighter with a hooked brass rod.", [("d1-s001", 1)], []),
                 "appearances": [{"scene": s, "shots": [1, 2, 3]} for s in ("d1-s001", "d1-s002", "d1-s003")]},
            ]}  # fmt: skip


def _failed_answer(s: dict, rows: list[dict], lines: list[dict], cfg: dict) -> dict:
    """An invented pass2.failed.json for the movie, in fleet_worker.pass2.run's shape (ADR 0100)."""
    sk = pass2rules.build_skeleton(s["kind"], s["start"], s["end"], lines, [], pass2rules.merge_shots(rows), cfg,
                                   cfg["fallback_cps"])  # fmt: skip
    entries = []
    for e in sk["entries"]:
        brief, full = FAILED_TEXTS[e["id"]]
        entries.append(
            {**e, "brief": brief, "full": full}
            | ({"importance": "detail"} if e["type"] == "silent" else {})
        )
    return {"schema": "pass2-failed-v1", "scene": s["scene"], "kind": s["kind"], "key": "0" * 64,
            "prompt_version": "pass2-v4", "model": "demo-model", "entries": entries,
            "problems": [{"id": "card", "code": "name"}, {"id": "recap", "code": "empty"}]}  # fmt: skip


def _write_pass2(data: Path) -> None:
    """names.json, shots, a hand draft per room scene and an invented pass2.json for d1-s002, joined by pass 2's own
    rules; a pass2-v2 typed draft for V2_SCENE; an invented speaker-first bible draft."""
    cfg = {**pass2rules.defaults(), **DEMO_CONFIG}
    (data / "d1" / "names.json").write_text(json.dumps(NAMES, indent=1) + "\n", encoding="utf-8")
    (data / "d1" / "bible.draft.json").write_text(
        json.dumps(_bible_draft(), indent=1) + "\n", encoding="utf-8"
    )
    for s in SCENES:
        if s["scene"] == V2_SCENE:
            folder = data / s["scene"]
            folder.mkdir(exist_ok=True)
            rows = _shot_rows(s)
            (folder / "manifest.tsv").write_text(_manifest(rows), encoding="utf-8")
            doc = _v2_draft(s, rows, cfg)
            (folder / "pass2-draft.json").write_text(
                json.dumps(doc, indent=1) + "\n", encoding="utf-8"
            )
            # the invented model's pass2-v2 output: the hand draft's entries under a model's name, so the room has a
            # pass 2 column and its texts can be marked reviewed (ADR 0083)
            machine = {k: v for k, v in doc.items() if k not in ("producer", "snap_t")}
            machine.update(
                key="0" * 64, model="demo-model", model_digest="sha256:" + "0" * 64,
                prompt_version="pass2-v2", names_sha256="0" * 64, bible_sha256="0" * 64,
                checks={"guarded": [], "shown": {}, "script": [], "literals": [], "marks": []},
            )  # fmt: skip
            (folder / "pass2.json").write_text(
                json.dumps(machine, indent=1) + "\n", encoding="utf-8"
            )
        if s["scene"] not in DRAFTS:
            continue
        folder = data / s["scene"]
        folder.mkdir(exist_ok=True)
        rows = _shot_rows(s)
        (folder / "manifest.tsv").write_text(_manifest(rows), encoding="utf-8")
        lines = pass2rules.occurrences([
            {"event": s["event"], "order": o, "t": t, "end": e, "score": score,
             "label": speaker(o).lower()}
            for sc, o, t, e, score, _, _ in LINES
            if sc == s["scene"]
        ])  # fmt: skip
        j = pass2rules.join(
            s["kind"], s["start"], s["end"], lines, pass2rules.merge_shots(rows), cfg
        )
        hand = {"producer": "hand", "snap_t": cfg["snap_t"]}
        made = [("pass2-draft.json", DRAFTS[s["scene"]], hand)]
        if s["scene"] in MACHINE:
            made.append(("pass2.json", MACHINE[s["scene"]], MACHINE_META))
        for name, texts, meta in made:
            doc_lines = [{**g, **texts["lines"][g["order"]]} for g in j["lines"]]
            flags = list(j["flags"])
            if s["kind"] == "movie":
                flags += pass2rules.gap_flags(doc_lines, cfg["fallback_cps"], cfg["gap_margin"])
            doc = {"scene": s["scene"], "kind": s["kind"], **meta, "flags": flags,
                   "summary": texts["summary"], "lines": doc_lines}  # fmt: skip
            if "firstLineAt" in j:
                doc["firstLineAt"] = j["firstLineAt"]
            (folder / name).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        if s["scene"] == FAILED_SCENE:
            (folder / "pass2.failed.json").write_text(
                json.dumps(_failed_answer(s, rows, lines, cfg), indent=1) + "\n", encoding="utf-8"
            )


def _is_link(p: Path) -> bool:
    isjunction = getattr(os.path, "isjunction", None)  # Python 3.12+
    return p.is_symlink() or bool(isjunction and isjunction(p))


def build(data: Path, run: Callable[[list[str]], None] | None = None) -> Path:
    """Create (or reset) a demo folder. Refuses any non-empty folder that is not already a demo, a file, and
    any link (symlink or Windows junction) on a path it writes: in a shared temp folder someone else could plant
    the marker and a link, and the demo would write into the link's target."""
    if _is_link(data):
        raise DemoError(f"{data} is a link; pick a plain folder")
    data = data.resolve()
    if data.exists() and not data.is_dir():
        raise DemoError(f"{data} is a file, not a folder")
    if data.exists() and any(data.iterdir()) and not (data / MARKER).exists():
        raise DemoError(f"{data} has files and is not a demo folder; pick an empty or new one")
    written = [MARKER, VIDEO, "d1", "d1/borders.json", "d1/lines.json", "d1/heard.json", "d1/report.json",
               "d1/names.json", "d1/bible.draft.json", "d1/missed.json", "d1/lines.moved.json", "d1-s001", "d1-s001/manifest.tsv", "d1-s001/pass2-draft.json",
               "d1-s001/pass2.failed.json", "d1-s002", "d1-s002/card-draft.json", "d1-s002/manifest.tsv", "d1-s002/pass2-draft.json",
               "d1-s002/pass2.json", "d1-s003", "d1-s003/manifest.tsv", "d1-s003/pass2-draft.json", "d1-s003/pass2.json", "review", "review/corrections.db", "review/pass2-config.json",
               "review/speech-rate.json", "review/speech-rate.prev.json", "review/reference-scenes.json", "table", "table/script-table.jsonl",
               "table/evt-timeline.jsonl", "names", "names/names.json"]  # fmt: skip
    # resolving follows symlinks and junctions alike (os.path.isjunction needs 3.12): a written path must stay put
    if linked := [p for p in written if (data / p).resolve() != data.joinpath(*p.split("/"))]:
        raise DemoError(
            f"{data} has links where the demo writes ({', '.join(linked)}); delete the folder"
        )
    data.mkdir(parents=True, exist_ok=True)
    (data / MARKER).write_text("made by fleet-review demo; safe to delete\n", encoding="utf-8")
    src = data / VIDEO
    if not src.exists():
        (run or (lambda argv: subprocess.run(argv, check=True, capture_output=True, timeout=600)))(
            _video_argv(src)
        )
    (data / "d1").mkdir(exist_ok=True)
    doc = {
        "chapter": "d1",
        "source": src.name,
        "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
        "producer": "fleet-review demo",
        "scenes": SCENES,
    }
    (data / "d1" / "borders.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    _write_run(data, doc["source_sha256"])
    _write_pass2(data)
    (data / "review").mkdir(exist_ok=True)
    (
        data / "review" / "reference-scenes.json"
    ).write_text(  # the agreement fixture's scene (_seed_agreement)
        json.dumps({"scenes": [AGREEMENT_SCENE]}), encoding="utf-8"
    )
    (data / "d1-s002").mkdir(exist_ok=True)
    (data / "d1-s002" / "card-draft.json").write_text(
        json.dumps(
            {"producer": "fleet-review demo", "frame_times": [16.0, 24.0, 31.0], "card": CARD}
        ),
        encoding="utf-8",
    )
    db = data / "review" / "corrections.db"
    try:
        db.unlink(missing_ok=True)  # a demo starts from a fresh log every time
        names.record_path(data).unlink(
            missing_ok=True
        )  # and from the log's names record, not the last run's
        for tuned in (
            "pass2-config.json",
            "speech-rate.json",
            "speech-rate.prev.json",
        ):  # a demo starts from the provisional numbers
            (data / "review" / tuned).unlink(missing_ok=True)
        for state in (
            "bible.places.json",
            "bible.placed.json",
            "missed.json",  # a browser check's own (ADR 0153)
            "lines.moved.json",
        ):  # the last run's clicks and answers (ADR 0080)
            (data / "d1" / state).unlink(missing_ok=True)
        # ADR 0114: the movie's two short gaps stay two cues here (the editor pages and checks walk through them)
        (data / "review" / "pass2-config.json").write_text(
            json.dumps(DEMO_CONFIG) + "\n", encoding="utf-8"
        )
    except PermissionError as e:
        raise DemoError(f"{db} is in use; stop the running demo first") from e
    store = Store(db)
    try:
        # the page's record, from d1's names.json (the queue's "neighbour changed" reads the newest border row,
        # so the order no longer matters; review M1)
        names.migrate_chapter(data, store, "d1", data / "table")
        # then the views as the page computes them: the table's speakers with no record row are guarded in d1 too
        # (ADR 0085, re-review N1), so the demo does not open on an "out of date" file
        names.mirror(data, store, data / "table", story_scenes(data, store))
        _seed(store, {s["scene"]: border_sha(s) for s in SCENES})
    finally:
        store.close()
    return data
