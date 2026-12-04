"""`fleet-review demo` (ADR 0047): a made-up data folder for screenshots and the browser check.

A 60 fps ffmpeg test pattern stands in for the footage; scenes, the card, the corrections, a segmenter run and a script
table are invented so that every queue reason, status and chapter-view row shows. Nothing here comes from the game.
"""

import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from .sources import border_sha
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


SCENES = [
    _scene("d1-s001", "movie", 0.0, 12.0),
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
        "-vf",
        "eq=saturation=0.45:brightness=-0.04",  # calmer than raw colour bars, beside the warm palette
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        str(out),
    ]


def _seed(store: Store, sha: dict[str, str]) -> None:
    """Corrections in an order that yields each queue reason (ranks in state.build_queue)."""

    def add(scene, target, kind, value, **kw):
        store.add(
            scene,
            f"border.{target}",
            kind,
            value,
            producer="demo",
            **{"based_on": sha[scene], **kw},
        )

    add("d1-s002", "start", "confirm", 12.0)  # confirmed
    add("d1-s002", "end", "confirm", 34.0)
    add("d1-s003", "start", "confirm", 34.0)
    add(
        "d1-s003", "end", "set", 61.5, reason="the shot holds after the cut"
    )  # older of an overlap: conflict
    add("d1-s004", "start", "set", 59.25, reason="starts on the door opening")  # the newer one
    add("d1-s005", "start", "set", 81.0, based_on=OLD_SHA)  # made against old borders: stale
    add("d1-s008", "start", "set", 151.2, reason="skip the fade-in")  # the latest scene: its
    add("d1-s008", "end", "confirm", 172.0)  # neighbour d1-s007 is queued as "neighbour changed"
    # d1-s004 is low confidence; d1-s006 is not reviewed; d1-s001 is a movie, reviewed like any scene.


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
            }
            for sc, o, t, _, _, script, _ in LINES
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
    written = [MARKER, "demo.mp4", "d1", "d1/borders.json", "d1/lines.json", "d1/heard.json", "d1/report.json",
               "d1-s002", "d1-s002/card-draft.json", "review", "review/corrections.db", "table",
               "table/script-table.jsonl", "table/evt-timeline.jsonl"]  # fmt: skip
    # resolving follows symlinks and junctions alike (os.path.isjunction needs 3.12): a written path must stay put
    if linked := [p for p in written if (data / p).resolve() != data.joinpath(*p.split("/"))]:
        raise DemoError(
            f"{data} has links where the demo writes ({', '.join(linked)}); delete the folder"
        )
    data.mkdir(parents=True, exist_ok=True)
    (data / MARKER).write_text("made by fleet-review demo; safe to delete\n", encoding="utf-8")
    src = data / "demo.mp4"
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
    except PermissionError as e:
        raise DemoError(f"{db} is in use; stop the running demo first") from e
    store = Store(db)
    try:
        _seed(store, {s["scene"]: border_sha(s) for s in SCENES})
    finally:
        store.close()
    return data
