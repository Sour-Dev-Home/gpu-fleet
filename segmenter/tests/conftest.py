import hashlib
import json
from pathlib import Path

import pytest

# Invented lines only: no game text may enter the repo.
ROWS = [
    {
        "scene": "e01_001_001",
        "order": 1,
        "source": "movie",
        "startFrame": None,
        "text": "The lantern is lit.",
        "voice": None,
    },
    {
        "scene": "e01_001_001",
        "order": 2,
        "source": "movie",
        "startFrame": None,
        "text": "Nobody answers the bell.",
        "voice": None,
    },
    {
        "scene": "e01_004_001",
        "order": 1,
        "source": "evt",
        "startFrame": 60,
        "text": "Hold the gate until dawn.",
        "voice": "v1",
    },
    {
        "scene": "e01_004_001",
        "order": 2,
        "source": "evt",
        "startFrame": 70,
        "text": "(a quiet nod)",
        "voice": None,
    },
    {
        "scene": "e01_004_001",
        "order": 3,
        "source": "evt",
        "startFrame": 90,
        "text": "The river is rising fast.",
        "voice": "v2",
    },
    {
        "scene": "e02_001_001",
        "order": 1,
        "source": "evt",
        "startFrame": 10,
        "text": "Another chapter.",
        "voice": "v3",
    },
]
TIMELINE = [
    {"scene": "e01_004_001", "code": "Msg_", "startFrame": 60, "duration": 30},
    {"scene": "e01_004_001", "code": "Fd__", "startFrame": 140, "duration": 10},
    {"scene": "e02_001_001", "code": "Msg_", "startFrame": 0, "duration": 999},
]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


@pytest.fixture
def make_table(tmp_path):
    def make(rows=ROWS, timeline=TIMELINE) -> Path:
        d = tmp_path / "table"
        d.mkdir(exist_ok=True)
        write_jsonl(d / "script-table.jsonl", rows)
        write_jsonl(d / "evt-timeline.jsonl", timeline)
        return d

    return make


CONFIRMED = [{"scene": "ch1-s001", "event": "e01_004_001", "start": 10.0, "end": 45.5}]
PLACED = [
    {"scene": "ch1-s001", "start": 12.0, "end": 40.0},
    {"scene": "ch1-s002", "start": 50.0, "end": 60.0},
]


def write_chapter(data: Path, confirmed=CONFIRMED, placed=PLACED, source="v.mkv") -> None:
    """Invented borders: borders.json (with the video) and borders.confirmed.json for ch1."""
    (data / "v.mkv").write_bytes(b"not a real video")
    ch = data / "ch1"
    ch.mkdir(parents=True, exist_ok=True)
    doc = {"chapter": "ch1", "scenes": placed, **({"source": source} if source else {})}
    (ch / "borders.json").write_text(json.dumps(doc), encoding="utf-8")
    (ch / "borders.confirmed.json").write_text(
        json.dumps({"chapter": "ch1", "scenes": confirmed}), encoding="utf-8"
    )


def fake_cut(calls: list):
    """A cut that writes invented bytes named by their hash, as cut_clip does with real ffmpeg."""

    def cut(video, start, length, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        body = f"clip {start:.3f} {length:.3f}".encode()
        sha = hashlib.sha256(body).hexdigest()
        (out_dir / f"{sha}.mp4").write_bytes(body)
        calls.append(("cut", start, length))
        return sha

    return cut
