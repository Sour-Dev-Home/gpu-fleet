"""Synthetic fixtures only: made-up scene ids and seconds, a few bytes standing in for the video."""

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.store import Store

TOKEN = "test-token-0123456789abcdef"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"

SCENES = [
    {
        "scene": "ch1-s001",
        "event": "e01_006_001",
        "kind": "movie",
        "start": 0.0,
        "end": 10.0,
        "confidence": "high",
        "reasons": [],
        "cuts": [],
        "events": [],
    },
    {
        "scene": "ch1-s002",
        "event": "e01_007_001",
        "kind": "evt",
        "start": 10.0,
        "end": 30.0,
        "confidence": "high",
        "reasons": [],
        "cuts": [15.0, 20.0],
        "events": [{"t": 30.0, "code": "Wp__"}],
    },
    {
        "scene": "ch1-s003",
        "event": "e01_008_001",
        "kind": "evt",
        "start": 30.0,
        "end": 50.0,
        "confidence": "low",
        "reasons": ["2 predicted cuts unmatched"],
        "cuts": [40.0],
        "events": [],
    },
]


def write_borders(data: Path, scenes: list[dict], chapter: str = "ch1") -> None:
    (data / chapter).mkdir(parents=True, exist_ok=True)
    src = data / "src.mkv"
    if not src.exists():
        src.write_bytes(b"stand-in for a video")
    doc = {
        "chapter": chapter,
        "source": "src.mkv",
        "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
        "producer": "test",
        "scenes": scenes,
    }
    (data / chapter / "borders.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def data(tmp_path):
    write_borders(tmp_path, SCENES)
    return tmp_path


@pytest.fixture
def store(data):
    return Store(data / "review" / "corrections.db")


@pytest.fixture
def calls():
    return []


@pytest.fixture
def client(data, store, calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(bytes(range(256)) * 8)

    c = TestClient(
        create_app(data, TOKEN, PORT, store=store, media=Media(data, run=run)),
        base_url=BASE,
        raise_server_exceptions=False,
    )
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c
