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
