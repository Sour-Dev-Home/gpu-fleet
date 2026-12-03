"""`fleet-review demo` (ADR 0047): a made-up data folder for screenshots and the browser check.

A 60 fps ffmpeg test pattern stands in for the footage; scenes, the card and the corrections are invented so that
every queue reason and status shows. Nothing here comes from the game.
"""

import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from .sources import canonical_sha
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
    # d1-s004 is low confidence; d1-s006 is not reviewed; d1-s001 is a movie, described by hand.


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
    written = [MARKER, "demo.mp4", "d1", "d1/borders.json", "d1-s002", "d1-s002/card-draft.json", "review",
               "review/corrections.db"]  # fmt: skip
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
        _seed(store, {s["scene"]: canonical_sha(s) for s in SCENES})
    finally:
        store.close()
    return data
