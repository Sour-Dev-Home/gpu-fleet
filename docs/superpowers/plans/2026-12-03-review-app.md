# Review App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A localhost corrections tool (`review/` package) with an append-only SQLite log, a ranked queue, and the
borders and scene card panels, so every human decision in the description pipeline is recorded and reusable.

**Architecture:** FastAPI app bound to 127.0.0.1 behind a per-start token. Pure modules underneath: `store` (the
append-only log), `sources` (pipeline files in, with hashes), `state` (effective values, neighbours, conflicts, the
queue), `media` (ffmpeg previews, cached), `export` (files the pipeline reads). Pages are server-rendered strings plus
one vanilla-JS file.

**Tech Stack:** Python 3.11+, FastAPI, uvicorn, sqlite3 (stdlib), ffmpeg (on PATH at runtime), pytest + httpx
TestClient, uv, hatchling.

**Spec:** `docs/superpowers/specs/2026-12-03-review-app-design.md` (ADR 0046).

## Global Constraints
- `requires-python = ">=3.11"`; CI tests on 3.11 (`scripts/check.sh`). Use `datetime.UTC`, `Path.is_relative_to`.
- Dependencies: `fastapi>=0.165.0`, `uvicorn>=0.54.0`; dev group: `httpx>=0.28.1`, `pytest>=8`. Commit `uv.lock`
  (`uv lock` in `review/`); check.sh runs `uv sync --locked`.
- ruff, line length 100 (repo `ruff.toml`); pre-commit runs ruff and ruff format.
- No footage, game text, derived text or absolute user paths in the repo. Test fixtures are synthetic ("ch1-s002",
  made-up seconds, a few bytes standing in for a video). The pre-commit private-info hook enforces paths.
- The server binds `127.0.0.1` only. Token: `secrets.token_urlsafe(32)`, compared with `hmac.compare_digest` on bytes.
- The database is `<data>/review/corrections.db`; the cache is `<data>/review/cache/`. The pipeline never opens the
  database; it reads what `fleet-review export` writes.
- Conventional commit subjects; every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Run tests from `review/`: `uv run pytest -q -p no:cacheprovider tests/<file> ` while iterating; the full
  `bash scripts/check.sh` once, in the last task.

## Rulings on the spec (made while planning)
- **Save records a decision for both borders.** The spec says Save records a `set` for each moved border. The
  maintainer saw both, so an unmoved border is recorded as `confirm` with its displayed value; otherwise a saved
  scene would stay in the queue for the border nobody touched.
- **The browser smoke test is a maintainer-run check (Task 9), not a CI test.** One test would add Playwright and a
  Chromium download to CI. The JS is thin (sliders call the tested JSON API); the acceptance step has the maintainer
  drag a slider and the test reads the resulting correction from the database.
- **Card keyframes are cut by the app.** The worker never stores frames, so a card draft lists `frame_times`
  (seconds in the source) and the panel asks `/media/<scene>/frame?t=` for each.
- **Manifests become `borders.json` by an import command** (`fleet-review import-manifests`), so the app reads one
  format; `--confirmed` records the maintainer's earlier by-eye confirmations.

## Review Focus
1. A malformed or half-written `borders.json` (edited while the app runs): expect a clear error naming the file,
   not a stack trace. Test: Task 2 (`test_bad_borders_file_names_the_file`), Task 7 (`test_bad_borders_is_a_500_with_the_file`).
2. The source video missing from `--data` (moved disk, renamed file): expect 404 "source video not found", not an
   ffmpeg crash. Test: Task 7 (`test_missing_source_is_404`).
3. Slider values with long float tails (`41.58333333`): expect values stored rounded to milliseconds. Test: Task 7
   (`test_border_values_are_rounded_to_ms`).
4. Reverting an older correction while a newer one exists: expect the newer to stay in effect. Test: Task 1
   (`test_revert_of_an_older_correction_keeps_the_newer`).
5. A preview request far outside the scene (a crafted URL): expect it clamped to the ±50 s window, never an
   arbitrary cut of a 22-hour file. Test: Task 7 (`test_preview_window_is_clamped`).

---

### Task 1: Package skeleton and the append-only store

**Files:**
- Create: `review/pyproject.toml`, `review/README.md`, `review/src/fleet_review/__init__.py`,
  `review/src/fleet_review/store.py`, `review/tests/test_store.py`

**Interfaces:**
- Produces: `Store(path: Path)`; `Store.add(scene: str, target: str, kind: str, value: Any, *, based_on: str |
  None = None, producer: str | None = None, reason: str | None = None) -> Correction`; `Store.revert(correction_id:
  int, reason: str | None = None) -> Correction`; `Store.get(id: int) -> Correction | None`; `Store.history(scene:
  str | None = None) -> list[Correction]`; `Store.latest() -> Correction | None`; `Store.effective(scene: str,
  target: str) -> Correction | None`. `Correction` is a frozen dataclass with fields `id, made_at, scene, target,
  kind, value, based_on, producer, reason, supersedes` (`value` decoded from JSON). `KINDS = ("set", "confirm",
  "revert")`.

- [ ] **Step 1: Create the package files**

`review/pyproject.toml`:
```toml
[project]
name = "fleet-review"
version = "0.0.1"
description = "Local review app: corrections to the Metaphor description pipeline, recorded append-only (ADR 0046)"
readme = "README.md"
license = "GPL-3.0-or-later"
requires-python = ">=3.11"
dependencies = [
    "fastapi>=0.165.0",
    "uvicorn>=0.54.0",
]

[project.scripts]
fleet-review = "fleet_review.cli:main"

[dependency-groups]
dev = [
    "httpx>=0.28.1",
    "pytest>=8",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"
```

`review/README.md`:
```markdown
# fleet-review

A local web app for correcting the description pipeline's guesses (scene borders, scene cards; later pass 1 and
pass 2). Every decision is one row in an append-only SQLite log on the data disk (ADR 0046). Runs on 127.0.0.1 only.

    uv run --project review fleet-review serve --data <footage folder>

See docs/runbook.md, "Reviewing scenes".
```

`review/src/fleet_review/__init__.py`:
```python
"""fleet-review: the local corrections app (ADR 0046)."""
```

- [ ] **Step 2: Write the failing tests**

`review/tests/test_store.py`:
```python
import sqlite3

import pytest

from fleet_review.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "review" / "corrections.db")


def test_add_and_effective(store):
    c = store.add("ch1-s002", "border.end", "set", 41.583, based_on="abc", producer="manifest")
    assert c.id == 1 and c.value == 41.583 and c.kind == "set" and c.made_at.endswith("+00:00")
    assert store.effective("ch1-s002", "border.end") == c
    assert store.effective("ch1-s002", "border.start") is None


def test_latest_correction_wins(store):
    store.add("s", "border.end", "set", 1.0)
    second = store.add("s", "border.end", "confirm", 2.0)
    assert store.effective("s", "border.end") == second


def test_update_and_delete_are_refused(store, tmp_path):
    store.add("s", "border.end", "set", 1.0)
    db = sqlite3.connect(tmp_path / "review" / "corrections.db")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE correction SET value = '2'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM correction")


def test_unknown_kind_is_refused(store):
    with pytest.raises(ValueError):
        store.add("s", "border.end", "edit", 1.0)


def test_revert_restores_the_previous_value(store):
    first = store.add("s", "border.end", "set", 1.0)
    second = store.add("s", "border.end", "set", 2.0)
    r = store.revert(second.id, reason="slipped")
    assert r.kind == "revert" and r.supersedes == second.id and r.target == "border.end"
    assert store.effective("s", "border.end") == first
    store.revert(first.id)
    assert store.effective("s", "border.end") is None


def test_revert_of_an_older_correction_keeps_the_newer(store):
    first = store.add("s", "border.end", "set", 1.0)
    second = store.add("s", "border.end", "set", 2.0)
    store.revert(first.id)
    assert store.effective("s", "border.end") == second


def test_a_revert_cannot_be_reverted_or_repeated(store):
    c = store.add("s", "border.end", "set", 1.0)
    r = store.revert(c.id)
    with pytest.raises(ValueError):
        store.revert(r.id)
    with pytest.raises(ValueError):
        store.revert(c.id)
    with pytest.raises(KeyError):
        store.revert(999)


def test_history_and_latest_survive_a_reopen(store, tmp_path):
    store.add("a", "border.end", "set", 1.0)
    store.add("b", "card", "confirm", {"setting": "x"})
    again = Store(tmp_path / "review" / "corrections.db")
    assert [c.scene for c in again.history()] == ["a", "b"]
    assert [c.scene for c in again.history("b")] == ["b"]
    assert again.latest().value == {"setting": "x"}
```

- [ ] **Step 3: Run them to verify they fail**

Run: `cd review && uv lock && uv run pytest -q -p no:cacheprovider tests/test_store.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.store'`.

- [ ] **Step 4: Implement the store**

`review/src/fleet_review/store.py`:
```python
"""The corrections log: one append-only SQLite table (ADR 0046, spec section 1).

Machine outputs are never changed. A person's decision is one row: `set` (a new value), `confirm` (the value seen
is right) or `revert` (undo one earlier row). The effective value of a (scene, target) is its latest row that no
revert undid. Triggers refuse UPDATE and DELETE (PostgreSQL would REVOKE them from the app's role instead).
"""

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

KINDS = ("set", "confirm", "revert")

SCHEMA = """
CREATE TABLE IF NOT EXISTS correction (
  id         INTEGER PRIMARY KEY,
  made_at    TEXT NOT NULL,
  scene      TEXT NOT NULL,
  target     TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('set', 'confirm', 'revert')),
  value      TEXT NOT NULL,
  based_on   TEXT,
  producer   TEXT,
  reason     TEXT,
  supersedes INTEGER REFERENCES correction(id),
  CHECK ((kind = 'revert') = (supersedes IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS correction_scene_target ON correction (scene, target, id);
CREATE TRIGGER IF NOT EXISTS correction_no_update BEFORE UPDATE ON correction
BEGIN SELECT RAISE(ABORT, 'corrections are append-only'); END;
CREATE TRIGGER IF NOT EXISTS correction_no_delete BEFORE DELETE ON correction
BEGIN SELECT RAISE(ABORT, 'corrections are append-only'); END;
"""

COLUMNS = "id, made_at, scene, target, kind, value, based_on, producer, reason, supersedes"


@dataclass(frozen=True)
class Correction:
    id: int
    made_at: str
    scene: str
    target: str
    kind: str
    value: Any
    based_on: str | None
    producer: str | None
    reason: str | None
    supersedes: int | None


def _row(r: tuple) -> Correction:
    return Correction(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), *r[6:])


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: autocommit; each INSERT is its own transaction. check_same_thread=False with a
        # lock: FastAPI runs sync endpoints on a thread pool.
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    def add(
        self,
        scene: str,
        target: str,
        kind: str,
        value: Any,
        *,
        based_on: str | None = None,
        producer: str | None = None,
        reason: str | None = None,
        supersedes: int | None = None,
    ) -> Correction:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")
        made_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO correction (made_at, scene, target, kind, value, based_on, producer, reason,"
                " supersedes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    made_at,
                    scene,
                    target,
                    kind,
                    json.dumps(value),
                    based_on,
                    producer,
                    reason,
                    supersedes,
                ),
            )
            new_id = cur.lastrowid
        return self.get(new_id)

    def revert(self, correction_id: int, reason: str | None = None) -> Correction:
        c = self.get(correction_id)
        if c is None:
            raise KeyError(correction_id)
        if c.kind == "revert":
            raise ValueError("a revert cannot be reverted; make a new correction instead")
        if any(x.kind == "revert" and x.supersedes == c.id for x in self.history(c.scene)):
            raise ValueError(f"correction {c.id} is already reverted")
        return self.add(c.scene, c.target, "revert", None, reason=reason, supersedes=c.id)

    def get(self, correction_id: int) -> Correction | None:
        with self._lock:
            r = self._db.execute(
                f"SELECT {COLUMNS} FROM correction WHERE id = ?", (correction_id,)
            ).fetchone()
        return _row(r) if r else None

    def history(self, scene: str | None = None) -> list[Correction]:
        sql = f"SELECT {COLUMNS} FROM correction"
        args: tuple = ()
        if scene is not None:
            sql += " WHERE scene = ?"
            args = (scene,)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY id", args).fetchall()
        return [_row(r) for r in rows]

    def latest(self) -> Correction | None:
        with self._lock:
            r = self._db.execute(
                f"SELECT {COLUMNS} FROM correction ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return _row(r) if r else None

    def effective(self, scene: str, target: str) -> Correction | None:
        rows = [c for c in self.history(scene) if c.target == target]
        undone = {c.supersedes for c in rows if c.kind == "revert"}
        live = [c for c in rows if c.kind != "revert" and c.id not in undone]
        return live[-1] if live else None
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_store.py`
Expected: 8 passed.

- [ ] **Step 6: Commit**

```bash
git add review/pyproject.toml review/uv.lock review/README.md review/src review/tests/test_store.py
git commit -m "feat(review): append-only corrections store (ADR 0046)"
```

---

### Task 2: Sources: `borders.json`, card drafts, and the manifest import

**Files:**
- Create: `review/src/fleet_review/sources.py`, `review/tests/conftest.py`, `review/tests/test_sources.py`

**Interfaces:**
- Consumes: `Store.add` (Task 1).
- Produces: `canonical_sha(obj: Any) -> str`; `SceneBorders` frozen dataclass (`chapter, scene, event, kind, start,
  end, confidence, reasons: tuple[str, ...], cuts: tuple[float, ...], events: tuple[dict, ...], sha256, producer,
  source, source_sha256`); `load_scenes(data: Path) -> list[SceneBorders]` (every `<data>/*/borders.json`, sorted by
  chapter then start; raises `SourceError` naming the file); `CardDraft` frozen dataclass (`scene, card: dict,
  frame_times: tuple[float, ...], producer, sha256`); `load_card_draft(data: Path, scene: str) -> CardDraft | None`;
  `validate_card(card: Any) -> dict` (raises `ValueError`; relabels people A, B, C); `TIMES_OF_DAY`;
  `import_manifests(data: Path, chapter: str, source: str, store: Store | None) -> Path`; `SourceError(Exception)`.
  Test fixtures in `conftest.py`: `TOKEN`, `PORT`, `BASE`, `SCENES`, `write_borders(data, scenes, chapter="ch1")`,
  and fixtures `data`, `store`.

- [ ] **Step 1: Write the shared fixtures**

`review/tests/conftest.py`:
```python
"""Synthetic fixtures only: made-up scene ids and seconds, a few bytes standing in for the video."""

import hashlib
import json
from pathlib import Path

import pytest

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
```

- [ ] **Step 2: Write the failing tests**

`review/tests/test_sources.py`:
```python
import json

import pytest
from conftest import SCENES, write_borders

from fleet_review.sources import (
    SourceError,
    canonical_sha,
    import_manifests,
    load_card_draft,
    load_scenes,
    validate_card,
)

CARD = {
    "time_of_day": "day",
    "setting": "a stone courtyard",
    "lighting": "bright sun, hard shadows",
    "recurring_people": [
        {"label": "Z", "appearance": "tall person, red coat"},
        {"appearance": "small winged figure"},
    ],
    "recurring_objects": ["a wooden cart"],
}


def test_load_scenes_sorted_with_hashes(data):
    scenes = load_scenes(data)
    assert [s.scene for s in scenes] == ["ch1-s001", "ch1-s002", "ch1-s003"]
    s = scenes[1]
    assert (s.chapter, s.kind, s.start, s.end, s.cuts) == ("ch1", "evt", 10.0, 30.0, (15.0, 20.0))
    assert s.sha256 == canonical_sha(SCENES[1]) and s.producer == "test" and s.source == "src.mkv"


def test_bad_borders_file_names_the_file(data):
    (data / "ch1" / "borders.json").write_text('{"chapter": "ch1", "scenes": [', encoding="utf-8")
    with pytest.raises(SourceError, match="borders.json"):
        load_scenes(data)


def test_a_scene_must_start_before_it_ends(data):
    write_borders(data, [dict(SCENES[1], start=30.0, end=10.0)])
    with pytest.raises(SourceError, match="ch1-s002"):
        load_scenes(data)


def test_validate_card_relabels_people_and_checks_fields():
    card = validate_card(CARD)
    assert [p["label"] for p in card["recurring_people"]] == ["A", "B"]
    with pytest.raises(ValueError, match="time_of_day"):
        validate_card(dict(CARD, time_of_day="noonish"))
    with pytest.raises(ValueError, match="setting"):
        validate_card(dict(CARD, setting=""))
    with pytest.raises(ValueError, match="unexpected"):
        validate_card(dict(CARD, name="someone"))


def test_card_draft(data):
    assert load_card_draft(data, "ch1-s002") is None
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "card-draft.json").write_text(
        json.dumps({"producer": "card-v1/m", "frame_times": [12.0, 20.5], "card": CARD}),
        encoding="utf-8",
    )
    d = load_card_draft(data, "ch1-s002")
    assert d.frame_times == (12.0, 20.5) and d.producer == "card-v1/m"
    assert d.card["recurring_people"][0]["label"] == "A"
    assert d.sha256 == canonical_sha(d.card)


def test_import_manifests(tmp_path, store):
    (tmp_path / "src.mkv").write_bytes(b"video")
    for scene, rows, extra in [
        ("ch1-s001", [("001", "273.000", "3.300"), ("089", "435.500", "0.500")], ""),
        (
            "ch1-s002",
            [("001", "779.333", "9.384"), ("008", "839.400", "2.183")],
            "event e01_007_001 (in-engine)",
        ),
    ]:
        d = tmp_path / scene
        d.mkdir()
        lines = ["shot\tstart\tlength\tsha256\tfile"] + [f"{a}\t{b}\t{c}\tx\ty" for a, b, c in rows]
        (d / "manifest.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if extra:
            (d / "source.txt").write_text(extra, encoding="utf-8")
    out = import_manifests(tmp_path, "ch1", "src.mkv", store)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert out == tmp_path / "ch1" / "borders.json" and doc["producer"] == "manifest"
    s1, s2 = doc["scenes"]
    assert (s1["start"], s1["end"], s1["event"], s1["kind"]) == (273.0, 436.0, "", "evt")
    assert (s2["start"], s2["end"], s2["event"], s2["cuts"]) == (
        779.333,
        841.583,
        "e01_007_001",
        [839.4],
    )
    scenes = load_scenes(tmp_path)
    conf = store.effective("ch1-s002", "border.end")
    assert conf.kind == "confirm" and conf.value == 841.583 and conf.based_on == scenes[1].sha256
    assert len(store.history()) == 4


def test_import_without_store_records_nothing(tmp_path, store):
    (tmp_path / "src.mkv").write_bytes(b"video")
    d = tmp_path / "ch1-s001"
    d.mkdir()
    (d / "manifest.tsv").write_text("shot\tstart\tlength\n001\t1.000\t2.000\n", encoding="utf-8")
    import_manifests(tmp_path, "ch1", "src.mkv", None)
    assert store.history() == []
```

- [ ] **Step 3: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_sources.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.sources'`.

- [ ] **Step 4: Implement the sources**

`review/src/fleet_review/sources.py`:
```python
"""Pipeline outputs the app reads, each with the sha256 a correction is based on (spec section 2, adapters).

- `<data>/<chapter>/borders.json`: the segmenter's (or the manifest import's) scene borders; spec "borders.json
  contract". A scene's hash covers its own entry only, so re-running one scene does not make its neighbours stale.
- `<data>/<scene>/card-draft.json`: a card job's draft, `{"producer", "frame_times", "card"}`.
"""

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .store import Store

TIMES_OF_DAY = ("day", "night", "dusk-dawn", "indoors", "unclear")
CARD_KEYS = {"time_of_day", "setting", "lighting", "recurring_people", "recurring_objects"}


class SourceError(Exception):
    """A pipeline file the app cannot use; the message names the file."""


def canonical_sha(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SceneBorders:
    chapter: str
    scene: str
    event: str
    kind: str
    start: float
    end: float
    confidence: str
    reasons: tuple[str, ...]
    cuts: tuple[float, ...]
    events: tuple[dict, ...]
    sha256: str
    producer: str
    source: str
    source_sha256: str


def _scene(path: Path, doc: dict, raw: dict) -> SceneBorders:
    try:
        s = SceneBorders(
            chapter=doc["chapter"],
            scene=raw["scene"],
            event=raw.get("event", ""),
            kind=raw["kind"],
            start=float(raw["start"]),
            end=float(raw["end"]),
            confidence=raw.get("confidence", "high"),
            reasons=tuple(raw.get("reasons", [])),
            cuts=tuple(float(x) for x in raw.get("cuts", [])),
            events=tuple(raw.get("events", [])),
            sha256=canonical_sha(raw),
            producer=doc["producer"],
            source=doc["source"],
            source_sha256=doc["source_sha256"],
        )
    except (KeyError, TypeError, ValueError) as e:
        raise SourceError(f"{path}: bad scene entry {raw.get('scene', '?')}: {e}") from e
    if s.kind not in ("evt", "movie"):
        raise SourceError(f"{path}: {s.scene}: kind must be evt or movie")
    if not 0 <= s.start < s.end:
        raise SourceError(f"{path}: {s.scene}: start must be before end")
    return s


def load_scenes(data: Path) -> list[SceneBorders]:
    out: list[SceneBorders] = []
    for path in sorted(data.glob("*/borders.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            scenes = doc["scenes"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise SourceError(f"{path}: cannot read: {e}") from e
        out += [_scene(path, doc, raw) for raw in scenes]
    return sorted(out, key=lambda s: (s.chapter, s.start))


def validate_card(card: Any) -> dict:
    if not isinstance(card, dict):
        raise ValueError("a card is a JSON object")
    extra = set(card) - CARD_KEYS
    if extra:
        raise ValueError(f"unexpected card fields: {sorted(extra)}")
    if card.get("time_of_day") not in TIMES_OF_DAY:
        raise ValueError(f"time_of_day must be one of {TIMES_OF_DAY}")
    for key in ("setting", "lighting"):
        if not isinstance(card.get(key), str) or not card[key].strip():
            raise ValueError(f"{key} must be non-empty text")
    people = card.get("recurring_people", [])
    objects = card.get("recurring_objects", [])
    if not isinstance(people, list) or len(people) > 26:
        raise ValueError("recurring_people must be a list of at most 26")
    if not isinstance(objects, list) or not all(isinstance(o, str) and o.strip() for o in objects):
        raise ValueError("recurring_objects must be a list of non-empty text")
    labelled = []
    for i, p in enumerate(people):  # labels belong to code, not to the model or the form
        if (
            not isinstance(p, dict)
            or not isinstance(p.get("appearance"), str)
            or not p["appearance"].strip()
        ):
            raise ValueError("each recurring person needs an appearance")
        labelled.append({"label": chr(ord("A") + i), "appearance": p["appearance"].strip()})
    return {
        "time_of_day": card["time_of_day"],
        "setting": card["setting"].strip(),
        "lighting": card["lighting"].strip(),
        "recurring_people": labelled,
        "recurring_objects": [o.strip() for o in objects],
    }


@dataclass(frozen=True)
class CardDraft:
    scene: str
    card: dict
    frame_times: tuple[float, ...]
    producer: str
    sha256: str


def load_card_draft(data: Path, scene: str) -> CardDraft | None:
    path = data / scene / "card-draft.json"
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        card = validate_card(doc["card"])
        times = tuple(float(t) for t in doc.get("frame_times", []))
        producer = doc["producer"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SourceError(f"{path}: {e}") from e
    return CardDraft(scene, card, times, producer, canonical_sha(card))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def import_manifests(data: Path, chapter: str, source: str, store: Store | None) -> Path:
    """Write <data>/<chapter>/borders.json from cut-scene manifests; with a store, record each border as confirmed
    (the maintainer confirmed these by eye before the app existed)."""
    scenes = []
    for manifest in sorted(data.glob(f"{chapter}-s[0-9][0-9][0-9]/manifest.tsv")):
        with manifest.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        starts = [float(r["start"]) for r in rows]
        ends = [float(r["start"]) + float(r["length"]) for r in rows]
        note = manifest.parent / "source.txt"
        m = re.search(r"event (\S+)", note.read_text(encoding="utf-8")) if note.exists() else None
        scenes.append(
            {
                "scene": manifest.parent.name,
                "event": m.group(1) if m else "",
                "kind": "evt",
                "start": round(min(starts), 3),
                "end": round(max(ends), 3),
                "confidence": "high",
                "reasons": [],
                "cuts": [round(s, 3) for s in sorted(starts)[1:]],
                "events": [],
            }
        )
    doc = {
        "chapter": chapter,
        "source": source,
        "source_sha256": _sha256_file(data / source),
        "producer": "manifest",
        "scenes": scenes,
    }
    out = data / chapter / "borders.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    if store is not None:
        for s in scenes:
            for target in ("start", "end"):
                store.add(
                    s["scene"],
                    f"border.{target}",
                    "confirm",
                    s[target],
                    based_on=canonical_sha(s),
                    producer="manifest",
                    reason="confirmed by eye before the review app",
                )
    return out
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_sources.py`
Expected: 7 passed.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/sources.py review/tests/conftest.py review/tests/test_sources.py
git commit -m "feat(review): read borders.json and card drafts; import cut manifests"
```

---

### Task 3: State: effective borders, neighbours, conflicts, and the queue

**Files:**
- Create: `review/src/fleet_review/state.py`, `review/tests/test_state.py`

**Interfaces:**
- Consumes: `Store.effective`, `Store.latest`, `Store.add` (Task 1); `SceneBorders`, `CardDraft` (Task 2).
- Produces: `Border` (`value: float, origin: str` = `"machine" | "proposed" | "corrected"`, `correction:
  Correction | None, stale: bool`); `SceneView` (`borders: SceneBorders, start: Border, end: Border, reviewed:
  bool, stale: bool, conflict: str | None, prev: str | None, next: str | None`); `scene_views(scenes:
  list[SceneBorders], store: Store) -> dict[str, SceneView]`; `CardState` (`draft: CardDraft, card: dict,
  correction: Correction | None, stale: bool, reviewed: bool, blocked: bool`); `card_state(view: SceneView, draft:
  CardDraft, store: Store) -> CardState`; `QueueItem` (`scene, panel, rank: int, reason: str`); `build_queue(scenes,
  store, drafts: dict[str, CardDraft]) -> list[QueueItem]`. `EPS = 0.0005`.

- [ ] **Step 1: Write the failing tests**

`review/tests/test_state.py`:
```python
from fleet_review.sources import CardDraft, canonical_sha, load_scenes
from fleet_review.state import build_queue, card_state, scene_views

CARD = {
    "time_of_day": "day",
    "setting": "s",
    "lighting": "l",
    "recurring_people": [],
    "recurring_objects": [],
}


def draft(scene="ch1-s002"):
    return CardDraft(scene, CARD, (12.0,), "card-v1/m", canonical_sha(CARD))


def confirm_both(store, scenes, name):
    s = next(x for x in scenes if x.scene == name)
    store.add(name, "border.start", "confirm", s.start, based_on=s.sha256)
    store.add(name, "border.end", "confirm", s.end, based_on=s.sha256)


def test_machine_values_and_neighbours(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    assert (v.start.value, v.start.origin, v.end.origin) == (10.0, "machine", "machine")
    assert (v.prev, v.next, v.reviewed, v.conflict) == ("ch1-s001", "ch1-s003", False, None)


def test_a_moved_end_pushes_the_next_proposed_start(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    views = scene_views(scenes, store)
    assert (views["ch1-s002"].end.value, views["ch1-s002"].end.origin) == (32.2, "corrected")
    assert (views["ch1-s003"].start.value, views["ch1-s003"].start.origin) == (32.2, "proposed")


def test_a_confirmed_neighbour_that_now_overlaps_is_a_conflict(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s003")
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    views = scene_views(scenes, store)
    assert views["ch1-s003"].start.value == 30.0  # never moved silently
    assert "ch1-s002" in views["ch1-s003"].conflict
    q = build_queue(scenes, store, {})
    assert (q[0].scene, q[0].rank) == ("ch1-s003", 1) and q[0].reason.startswith("conflict")


def test_a_correction_on_changed_machine_output_is_stale_and_not_applied(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on="an older segmenter run")
    v = scene_views(scenes, store)["ch1-s002"]
    assert v.end.stale and v.end.value == 30.0 and v.stale and not v.reviewed


def test_queue_order_and_reasons(data, store):
    scenes = load_scenes(data)
    q = build_queue(scenes, store, {})
    assert [(i.scene, i.rank) for i in q] == [
        ("ch1-s003", 4),
        ("ch1-s002", 5),
    ]  # the movie is never queued
    assert "2 predicted cuts unmatched" in q[0].reason and q[1].reason == "not reviewed"


def test_a_neighbour_of_the_latest_correction_ranks_second(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    q = build_queue(scenes, store, {})
    assert (q[0].scene, q[0].rank) == ("ch1-s003", 2)
    assert q[0].reason == "neighbour changed: ch1-s002 border.end moved +2.2 s"


def test_a_stale_item_ranks_third(data, store):
    # The latest correction is s002's own, so s002 is not "a neighbour of the latest correction": stale applies.
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="an older segmenter run")
    q = {i.scene: i for i in build_queue(load_scenes(data), store, {})}
    assert (q["ch1-s002"].rank, q["ch1-s002"].reason.split(":")[0]) == (3, "stale")


def test_a_neighbour_outranks_stale(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="an older segmenter run")
    store.add(
        "ch1-s003", "border.end", "confirm", 50.0, based_on=scenes[2].sha256
    )  # latest: s002's neighbour
    q = {i.scene: i for i in build_queue(scenes, store, {})}
    assert q["ch1-s002"].rank == 2


def test_reviewed_scenes_leave_the_queue(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    confirm_both(store, scenes, "ch1-s003")
    assert build_queue(scenes, store, {}) == []


def test_a_card_waits_for_its_borders(data, store):
    scenes = load_scenes(data)
    drafts = {"ch1-s002": draft()}
    assert all(i.panel == "borders" for i in build_queue(scenes, store, drafts))
    confirm_both(store, scenes, "ch1-s002")
    cards = [i for i in build_queue(scenes, store, drafts) if i.panel == "card"]
    assert [(i.scene, i.rank, i.reason) for i in cards] == [("ch1-s002", 5, "card not reviewed")]


def test_card_state_stale_and_reviewed(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    view = scene_views(scenes, store)["ch1-s002"]
    edited = dict(CARD, setting="corrected")
    store.add("ch1-s002", "card", "set", edited, based_on=draft().sha256)
    cs = card_state(view, draft(), store)
    assert cs.card == edited and cs.reviewed and not cs.stale and not cs.blocked
    store.add("ch1-s002", "card", "set", edited, based_on="an older draft")
    cs = card_state(view, draft(), store)
    assert cs.stale and cs.card == CARD and not cs.reviewed
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_state.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.state'`.

- [ ] **Step 3: Implement the state**

`review/src/fleet_review/state.py`:
```python
"""What the maintainer sees: machine values with corrections applied, neighbours re-derived, and the queue
(spec section 3).

Pass 1: each border is its non-stale correction, else the machine value. Pass 2: an uncorrected border yields to
its neighbour's pass-1 border (B starts no earlier than A ends), shown as "proposed". A corrected border is never
moved; if it now overlaps a neighbour, the scene is a conflict. Stale = the correction's based_on is not the
machine output's current hash: shown, queued, never applied.
"""

from dataclasses import dataclass

from .sources import CardDraft, SceneBorders
from .store import Correction, Store

EPS = 0.0005


@dataclass(frozen=True)
class Border:
    value: float
    origin: str  # machine | proposed | corrected
    correction: Correction | None
    stale: bool


@dataclass(frozen=True)
class SceneView:
    borders: SceneBorders
    start: Border
    end: Border
    reviewed: bool
    stale: bool
    conflict: str | None
    prev: str | None
    next: str | None


def _pass1(s: SceneBorders, store: Store, target: str) -> Border:
    machine = s.start if target == "start" else s.end
    c = store.effective(s.scene, f"border.{target}")
    if c is None:
        return Border(machine, "machine", None, False)
    if c.based_on is not None and c.based_on != s.sha256:
        return Border(machine, "machine", c, True)
    return Border(float(c.value), "corrected", c, False)


def scene_views(scenes: list[SceneBorders], store: Store) -> dict[str, SceneView]:
    first = {s.scene: (_pass1(s, store, "start"), _pass1(s, store, "end")) for s in scenes}
    views: dict[str, SceneView] = {}
    for i, s in enumerate(scenes):
        prev = scenes[i - 1] if i > 0 and scenes[i - 1].chapter == s.chapter else None
        nxt = scenes[i + 1] if i + 1 < len(scenes) and scenes[i + 1].chapter == s.chapter else None
        start, end = first[s.scene]
        conflicts = []
        if prev is not None:
            prev_end = first[prev.scene][1].value
            if start.origin == "corrected" and prev_end > start.value + EPS:
                conflicts.append(
                    f"{prev.scene} now ends at {prev_end:.3f} s, after this start {start.value:.3f} s"
                )
            elif start.origin == "machine" and prev_end > start.value + EPS:
                start = Border(prev_end, "proposed", start.correction, start.stale)
        if nxt is not None:
            next_start = first[nxt.scene][0].value
            if end.origin == "corrected" and next_start < end.value - EPS:
                conflicts.append(
                    f"{nxt.scene} now starts at {next_start:.3f} s, before this end {end.value:.3f} s"
                )
            elif end.origin == "machine" and next_start < end.value - EPS:
                end = Border(next_start, "proposed", end.correction, end.stale)
        stale = start.stale or end.stale
        views[s.scene] = SceneView(
            borders=s,
            start=start,
            end=end,
            reviewed=start.origin == "corrected" and end.origin == "corrected",
            stale=stale,
            conflict="; ".join(conflicts) or None,
            prev=prev.scene if prev else None,
            next=nxt.scene if nxt else None,
        )
    return views


@dataclass(frozen=True)
class CardState:
    draft: CardDraft
    card: dict
    correction: Correction | None
    stale: bool
    reviewed: bool
    blocked: bool


def card_state(view: SceneView, draft: CardDraft, store: Store) -> CardState:
    c = store.effective(view.borders.scene, "card")
    stale = c is not None and c.based_on is not None and c.based_on != draft.sha256
    applied = c is not None and not stale
    return CardState(
        draft=draft,
        card=c.value if applied else draft.card,
        correction=c,
        stale=stale,
        reviewed=applied,
        blocked=not view.reviewed or view.stale,
    )


@dataclass(frozen=True)
class QueueItem:
    scene: str
    panel: str  # borders | card
    rank: int  # 1 conflict, 2 neighbour, 3 stale, 4 low confidence, 5 not reviewed
    reason: str


def _moved(c: Correction, views: dict[str, SceneView]) -> str:
    view = views.get(c.scene)
    if view is None or c.kind == "revert" or not c.target.startswith("border."):
        return f"{c.target} {c.kind}"
    machine = view.borders.start if c.target == "border.start" else view.borders.end
    delta = float(c.value) - machine
    return f"{c.target} confirmed" if abs(delta) < EPS else f"{c.target} moved {delta:+.1f} s"


def build_queue(
    scenes: list[SceneBorders], store: Store, drafts: dict[str, CardDraft]
) -> list[QueueItem]:
    views = scene_views(scenes, store)
    last = store.latest()
    near: set[str] = set()
    if last is not None and last.scene in views:
        near = {n for n in (views[last.scene].prev, views[last.scene].next) if n}
    order = {s.scene: i for i, s in enumerate(scenes)}
    items: list[QueueItem] = []
    for name, v in views.items():
        if v.borders.kind != "evt":
            continue  # movies bound in-engine scenes; they are described by hand, not cut here
        if v.conflict:
            items.append(QueueItem(name, "borders", 1, f"conflict: {v.conflict}"))
        elif v.reviewed and not v.stale:
            pass
        elif name in near:
            items.append(
                QueueItem(
                    name, "borders", 2, f"neighbour changed: {last.scene} {_moved(last, views)}"
                )
            )
        elif v.stale:
            items.append(
                QueueItem(
                    name, "borders", 3, "stale: the machine borders changed since your correction"
                )
            )
        elif v.borders.confidence != "high":
            why = "; ".join(v.borders.reasons) or v.borders.confidence
            items.append(QueueItem(name, "borders", 4, f"low confidence: {why}"))
        else:
            items.append(QueueItem(name, "borders", 5, "not reviewed"))
        d = drafts.get(name)
        if d is not None:
            cs = card_state(v, d, store)
            if cs.blocked or cs.reviewed:
                continue
            if cs.stale:
                items.append(
                    QueueItem(
                        name, "card", 3, "stale: the card draft changed since your correction"
                    )
                )
            else:
                items.append(QueueItem(name, "card", 5, "card not reviewed"))
    return sorted(items, key=lambda i: (i.rank, order[i.scene], i.panel != "borders"))
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_state.py`
Expected: 11 passed.

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/state.py review/tests/test_state.py
git commit -m "feat(review): effective borders, neighbour proposals, conflicts and the ranked queue"
```

---

### Task 4: Security: the token, Host and Origin checks, the bind and path guards

**Files:**
- Create: `review/src/fleet_review/security.py`, `review/tests/test_security.py`

**Interfaces:**
- Produces: `COOKIE = "review_token"`; `check_bind(host: str) -> None` (ValueError unless `"127.0.0.1"`);
  `inside(root: Path, path: Path) -> Path` (resolved path, PermissionError if outside); `install_guard(app: FastAPI,
  token: str, port: int) -> None` (adds the middleware).

- [ ] **Step 1: Write the failing tests**

`review/tests/test_security.py`:
```python
import pytest
from conftest import BASE, PORT, TOKEN
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fleet_review.security import COOKIE, check_bind, inside, install_guard


@pytest.fixture
def app():
    a = FastAPI()

    @a.get("/")
    def home():
        return {"ok": True}

    @a.get("/thing")
    def thing():
        return {"ok": True}

    @a.post("/thing")
    def write():
        return {"ok": True}

    install_guard(a, TOKEN, PORT)
    return a


def logged_in(app):
    c = TestClient(app, base_url=BASE)
    r = c.get(f"/?t={TOKEN}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    return c


def test_no_token_is_refused(app):
    assert TestClient(app, base_url=BASE).get("/thing").status_code == 403


def test_wrong_token_is_refused(app):
    c = TestClient(app, base_url=BASE)
    assert c.get("/?t=wrong", follow_redirects=False).status_code == 403
    c.cookies.set(COOKIE, "wrong")
    assert c.get("/thing").status_code == 403


def test_the_cookie_opens_everything(app):
    c = logged_in(app)
    assert c.get("/thing").status_code == 200
    assert c.post("/thing").status_code == 200


def test_the_query_token_works_only_on_get_home(app):
    c = TestClient(app, base_url=BASE)
    assert c.get(f"/thing?t={TOKEN}").status_code == 403
    assert c.post(f"/thing?t={TOKEN}").status_code == 403


def test_a_foreign_host_is_refused(app):
    c = logged_in(app)
    assert c.get("/thing", headers={"host": "evil.example:8765"}).status_code == 403
    assert c.get("/thing", headers={"host": f"localhost:{PORT}"}).status_code == 200


def test_a_cross_origin_write_is_refused(app):
    c = logged_in(app)
    assert c.post("/thing", headers={"origin": "https://evil.example"}).status_code == 403
    assert c.post("/thing", headers={"origin": BASE}).status_code == 200


def test_only_loopback_binds():
    check_bind("127.0.0.1")
    for host in ("0.0.0.0", "::", "192.168.1.5", "localhost"):
        with pytest.raises(ValueError):
            check_bind(host)


def test_paths_must_stay_inside_the_data_folder(tmp_path):
    (tmp_path / "a").mkdir()
    assert inside(tmp_path, tmp_path / "a" / "x.mp4") == (tmp_path / "a" / "x.mp4").resolve()
    with pytest.raises(PermissionError):
        inside(tmp_path / "a", tmp_path / "a" / ".." / "secret.txt")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_security.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.security'`.

- [ ] **Step 3: Implement the guard**

`review/src/fleet_review/security.py`:
```python
"""The app's security (spec section 2). Binding to 127.0.0.1 stops other machines, not other websites in the
maintainer's browser: those can send requests to localhost (CSRF), and DNS rebinding can make an attacker's page
same-origin. So: a random token per start, then an HttpOnly SameSite=Strict cookie; Host must be this app; an
Origin, when sent, must be this app; files are resolved inside --data only.
"""

import hmac
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse

COOKIE = "review_token"


def check_bind(host: str) -> None:
    if host != "127.0.0.1":
        raise ValueError("fleet-review binds 127.0.0.1 only")


def inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise PermissionError(f"{path} is outside {root}")
    return resolved


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def install_guard(app: FastAPI, token: str, port: int) -> None:
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return PlainTextResponse("wrong Host header", status_code=403)  # DNS rebinding
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return PlainTextResponse("cross-origin request refused", status_code=403)  # CSRF
        if request.method == "GET" and request.url.path == "/" and "t" in request.query_params:
            if not _same(request.query_params["t"], token):
                return PlainTextResponse("wrong token", status_code=403)
            response = RedirectResponse(
                "/", status_code=303
            )  # drops the token from the address bar
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/")
            return response
        if not _same(request.cookies.get(COOKIE, ""), token):
            return PlainTextResponse("open the address fleet-review printed", status_code=403)
        return await call_next(request)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_security.py`
Expected: 8 passed.

- [ ] **Step 5: Mutation check (each rule's test must fail without it)**

Run once per rule, restoring the file after each: comment out the Host check, the Origin check, the `"t" in
query_params` GET-and-`/` condition (replace with `"t" in request.query_params`), and `check_bind`'s body.
Expected: each mutant makes at least one test in `test_security.py` fail. Note the results in the commit body.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/security.py review/tests/test_security.py
git commit -m "feat(review): localhost token, Host and Origin checks, bind and path guards"
```

---

### Task 5: Media: cached previews and keyframes

**Files:**
- Create: `review/src/fleet_review/media.py`, `review/tests/test_media.py`

**Interfaces:**
- Produces: `Media(data: Path, run: Callable[[list[str]], None] | None = None)`; `Media.preview(source: Path,
  source_sha: str, start: float, end: float) -> Path`; `Media.frame(source: Path, source_sha: str, t: float) ->
  Path`; `MAX_PREVIEW_SECONDS = 600`. `run` receives the ffmpeg argv; its last element is the output path. The
  default runs ffmpeg with `subprocess.run(argv, check=True, capture_output=True, timeout=900)`.

- [ ] **Step 1: Write the failing tests**

`review/tests/test_media.py`:
```python
import shutil
import subprocess

import pytest

from fleet_review.media import Media


def fake(calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(b"x" * 100)

    return run


def test_preview_is_cut_once_and_cached(tmp_path):
    calls = []
    m = Media(tmp_path, run=fake(calls))
    a = m.preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    b = m.preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    assert a == b and a.parent == tmp_path / "review" / "cache" and a.suffix == ".mp4"
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("-ss") + 1] == "10.000" and argv[argv.index("-t") + 1] == "10.500"
    assert (
        m.preview(tmp_path / "src.mkv", "abc", 10.0, 21.0) != a
    )  # a different window is a different file


def test_bad_windows_are_refused(tmp_path):
    m = Media(tmp_path, run=fake([]))
    for start, end in [(-1.0, 5.0), (5.0, 5.0), (0.0, 601.0)]:
        with pytest.raises(ValueError):
            m.preview(tmp_path / "src.mkv", "abc", start, end)


def test_a_failed_cut_leaves_no_cache_file(tmp_path):
    def broken(argv):
        with open(argv[-1], "wb") as f:
            f.write(b"half")
        raise subprocess.CalledProcessError(1, argv)

    m = Media(tmp_path, run=broken)
    with pytest.raises(subprocess.CalledProcessError):
        m.preview(tmp_path / "src.mkv", "abc", 1.0, 2.0)
    assert list((tmp_path / "review" / "cache").glob("*.mp4")) == []


def test_frame_is_a_cached_jpeg(tmp_path):
    calls = []
    m = Media(tmp_path, run=fake(calls))
    p = m.frame(tmp_path / "src.mkv", "abc", 12.25)
    assert (
        p.suffix == ".jpg" and m.frame(tmp_path / "src.mkv", "abc", 12.25) == p and len(calls) == 1
    )


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg on PATH")
def test_real_ffmpeg_cut(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=160x120:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=4",
            "-shortest",
            str(src),
        ],
        check=True,
    )
    out = Media(tmp_path).preview(src, "abc", 1.0, 3.0)
    assert out.stat().st_size > 1000
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_media.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.media'`.

- [ ] **Step 3: Implement media**

`review/src/fleet_review/media.py`:
```python
"""Previews and keyframes cut with ffmpeg, cached under <data>/review/cache by (source hash, window). A cut is
written to a unique temp name and renamed, so a failed or concurrent cut never leaves a half file in the cache."""

import hashlib
import subprocess
import uuid
from collections.abc import Callable
from pathlib import Path

MAX_PREVIEW_SECONDS = 600


def _ffmpeg(argv: list[str]) -> None:
    subprocess.run(argv, check=True, capture_output=True, timeout=900)


class Media:
    def __init__(self, data: Path, run: Callable[[list[str]], None] | None = None):
        self.cache = data / "review" / "cache"
        self._run = run or _ffmpeg

    def _cached(self, key: str, suffix: str, argv_without_out: list[str]) -> Path:
        self.cache.mkdir(parents=True, exist_ok=True)
        out = self.cache / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}{suffix}"
        if out.exists():
            return out
        tmp = self.cache / f"tmp-{uuid.uuid4().hex}{suffix}"
        try:
            self._run([*argv_without_out, str(tmp)])
            tmp.replace(out)
        finally:
            tmp.unlink(missing_ok=True)
        return out

    def preview(self, source: Path, source_sha: str, start: float, end: float) -> Path:
        if not (0 <= start < end and end - start <= MAX_PREVIEW_SECONDS):
            raise ValueError(f"bad preview window {start}-{end}")
        return self._cached(
            f"preview|{source_sha}|{start:.3f}|{end:.3f}",
            ".mp4",
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{start:.3f}",
                "-i",
                str(source),
                "-t",
                f"{end - start:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
            ],
        )

    def frame(self, source: Path, source_sha: str, t: float) -> Path:
        if t < 0:
            raise ValueError(f"bad frame time {t}")
        return self._cached(
            f"frame|{source_sha}|{t:.3f}",
            ".jpg",
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{t:.3f}",
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-vf",
                "scale=480:-2",
                "-q:v",
                "4",
            ],
        )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_media.py -rs`
Expected: 5 passed where ffmpeg is installed (the maintainer's PC); 4 passed and 1 skipped "needs ffmpeg on PATH"
elsewhere. Report which.

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/media.py review/tests/test_media.py
git commit -m "feat(review): cached ffmpeg previews and keyframes"
```

---

### Task 6: Pages and the browser script

**Files:**
- Create: `review/src/fleet_review/pages.py`, `review/src/fleet_review/static/review.js`, `review/tests/test_pages.py`

**Interfaces:**
- Consumes: `SceneView`, `CardState`, `QueueItem` (Task 3); `Correction` (Task 1).
- Produces: `queue_page(items: list[QueueItem]) -> str`; `scene_page(view: SceneView, card: CardState | None, widen:
  bool) -> str`; `history_page(scene: str, corrections: list[Correction]) -> str`; `WINDOW = 30.0`, `WIDE = 50.0`;
  `window(view: SceneView, widen: bool) -> tuple[float, float]`. All text from data goes through `html.escape`.

- [ ] **Step 1: Write the failing tests**

`review/tests/test_pages.py`:
```python
from fleet_review.pages import history_page, queue_page, scene_page, window
from fleet_review.sources import load_scenes
from fleet_review.state import QueueItem, scene_views


def test_queue_page_lists_items_with_reasons():
    html = queue_page([QueueItem("ch1-s003", "borders", 4, "low confidence: <odd>")])
    assert "href='/scene/ch1-s003#borders'" in html and "low confidence: &lt;odd&gt;" in html
    assert "href='/next'" in html
    assert "Nothing to review" in queue_page([])


def test_window_is_30_s_or_50_s_and_never_negative(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    assert window(v, False) == (0.0, 60.0)
    assert window(v, True) == (0.0, 80.0)


def test_scene_page_carries_the_slider_data(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(v, None, False)
    for needle in [
        "data-scene='ch1-s002'",
        "data-start='10.000'",
        "data-end='30.000'",
        "data-from='0.000'",
        "data-to='60.000'",
        "15.0",
        "Wp__",
        "/static/review.js",
        "Looks right",
        "Save",
        "Skip",
    ]:
        assert needle in html, needle


def test_history_page_escapes_and_offers_revert(store):
    c = store.add("ch1-s002", "border.end", "set", 41.5, reason="<b>early</b>")
    html = history_page("ch1-s002", [c])
    assert "&lt;b&gt;early&lt;/b&gt;" in html and f"data-revert='{c.id}'" in html
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_pages.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.pages'`.

- [ ] **Step 3: Implement the pages**

`review/src/fleet_review/pages.py`:
```python
"""Server-rendered HTML (spec section 3). Every value from a file or the database goes through esc()."""

import json
from html import escape as esc

from .state import CardState, QueueItem, SceneView
from .store import Correction

WINDOW = 30.0
WIDE = 50.0
TIMES = ("day", "night", "dusk-dawn", "indoors", "unclear")

STYLE = """<style>
body{font-family:system-ui,sans-serif;max-width:1100px;margin:1rem auto;padding:0 1rem}
video{width:100%;background:#000} .row{display:flex;gap:.5rem;align-items:center;margin:.4rem 0}
input[type=range]{flex:1} .ticks{position:relative;height:10px} .tick{position:absolute;width:2px;height:10px;
background:#888} .tick.evt{background:#c60} .reason{color:#555} textarea{width:100%} .card img{height:90px}
</style>"""


def _page(title: str, body: str) -> str:
    return (
        f"<!doctype html><html><head><meta charset=utf-8><title>{esc(title)}</title>{STYLE}</head>"
        f"<body><p><a href='/'>Queue</a> · <a href='/next'>Next</a></p>{body}"
        f"<script src='/static/review.js'></script></body></html>"
    )


def queue_page(items: list[QueueItem]) -> str:
    if not items:
        return _page("Review queue", "<h1>Nothing to review</h1>")
    rows = "".join(
        f"<li><a href='/scene/{esc(i.scene)}#{esc(i.panel)}'>{esc(i.scene)} · {esc(i.panel)}</a> "
        f"<span class=reason>{esc(i.reason)}</span></li>"
        for i in items
    )
    return _page(
        "Review queue",
        f"<h1>Review queue ({len(items)})</h1><ol>{rows}</ol><p><a href='/next'>Next</a></p>",
    )


def window(view: SceneView, widen: bool) -> tuple[float, float]:
    pad = WIDE if widen else WINDOW
    return max(0.0, view.start.value - pad), view.end.value + pad


def scene_page(view: SceneView, card: CardState | None, widen: bool) -> str:
    s = view.borders
    lo, hi = window(view, widen)
    ticks = [{"t": t, "kind": "cut"} for t in s.cuts] + [
        {"t": e["t"], "kind": e.get("code", "evt")} for e in s.events if "t" in e
    ]
    notes = []
    if view.conflict:
        notes.append(f"<p><b>Conflict:</b> {esc(view.conflict)}</p>")
    if view.stale:
        notes.append("<p><b>Stale:</b> the machine borders changed since your last correction.</p>")
    borders = (
        f"<section id=borders data-scene='{esc(s.scene)}' data-start='{view.start.value:.3f}' "
        f"data-end='{view.end.value:.3f}' data-from='{lo:.3f}' data-to='{hi:.3f}' "
        f"data-ticks='{esc(json.dumps(ticks))}'>"
        f"<h2>Borders · {esc(s.scene)} ({esc(s.event)})</h2>{''.join(notes)}"
        f"<p class=reason>start: {esc(view.start.origin)} · end: {esc(view.end.origin)} · "
        f"confidence {esc(s.confidence)}</p>"
        f"<video id=video controls preload=auto "
        f"src='/media/{esc(s.scene)}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        f"<div class=ticks id=ticks></div>"
        f"<div class=row>Start <input type=range id=start> <span id=start-label></span>"
        f"<button data-play=start>Play around start</button></div>"
        f"<div class=row>End <input type=range id=end> <span id=end-label></span>"
        f"<button data-play=end>Play around end</button></div>"
        f"<div class=row><label><input type=checkbox id=snap checked> Snap to ticks</label>"
        f"<a href='/scene/{esc(s.scene)}?widen=1'>Widen to ±{WIDE:.0f} s</a></div>"
        f"<div class=row><button id=confirm>Looks right</button><button id=save>Save</button>"
        f"<a href='/next'>Skip</a> <span id=status></span></div></section>"
    )
    return _page(
        s.scene,
        borders
        + (_card(s.scene, card) if card else "")
        + f"<p><a href='/history/{esc(s.scene)}'>History</a></p>",
    )


def _card(scene: str, cs: CardState) -> str:
    if cs.blocked:
        return "<section id=card><h2>Scene card</h2><p>Confirm the borders first.</p></section>"
    c = cs.card
    frames = "".join(
        f"<img src='/media/{esc(scene)}/frame?t={t:.3f}' alt='frame at {t:.1f} s'>"
        for t in cs.draft.frame_times
    )
    times = "".join(
        f"<option{' selected' if t == c['time_of_day'] else ''}>{t}</option>" for t in TIMES
    )
    people = "".join(
        f"<div class=row><b>{esc(p['label'])}</b><textarea class=person rows=2>"
        f"{esc(p['appearance'])}</textarea></div>"
        for p in c["recurring_people"]
    )
    objects = esc("\n".join(c["recurring_objects"]))
    stale = "<p><b>Stale:</b> the draft changed since your correction.</p>" if cs.stale else ""
    return (
        f"<section id=card class=card data-scene='{esc(scene)}'><h2>Scene card</h2>{stale}"
        f"<div>{frames}</div><label>Time of day <select id=time_of_day>{times}</select></label>"
        f"<label>Setting<textarea id=setting rows=2>{esc(c['setting'])}</textarea></label>"
        f"<label>Lighting<textarea id=lighting rows=2>{esc(c['lighting'])}</textarea></label>"
        f"<h3>Recurring people</h3><div id=people>{people}</div>"
        f"<button id=add-person>Add a person</button>"
        f"<label>Recurring objects (one per line)<textarea id=objects rows=3>{objects}</textarea></label>"
        f"<div class=row><button id=card-accept>Accept as is</button><button id=card-save>Save</button>"
        f"<span id=card-status></span></div></section>"
    )


def history_page(scene: str, corrections: list[Correction]) -> str:
    rows = "".join(
        f"<tr><td>{c.id}</td><td>{esc(c.made_at)}</td><td>{esc(c.target)}</td><td>{esc(c.kind)}</td>"
        f"<td>{esc(json.dumps(c.value))[:200]}</td><td>{esc(c.reason or '')}</td><td>"
        + ("" if c.kind == "revert" else f"<button data-revert='{c.id}'>Revert</button>")
        + "</td></tr>"
        for c in corrections
    )
    return _page(
        f"History {scene}",
        f"<h1>History · {esc(scene)}</h1><table><tr><th>#</th><th>when</th><th>target</th>"
        f"<th>kind</th><th>value</th><th>reason</th><th></th></tr>{rows}</table>",
    )
```

`review/src/fleet_review/static/review.js`:
```javascript
// fleet-review's browser side: sliders over the preview, frame steps, and calls to the JSON API.
// Writes are same-origin POSTs; the HttpOnly cookie carries the token (security.py).
"use strict";
const FRAME = 1 / 30;

async function post(url, body) {
  const r = await fetch(url, {method: "POST", headers: {"content-type": "application/json"},
                              body: JSON.stringify(body || {})});
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

function borders() {
  const sec = document.getElementById("borders");
  if (!sec) return;
  const from = +sec.dataset.from, to = +sec.dataset.to, ticks = JSON.parse(sec.dataset.ticks);
  const video = document.getElementById("video");
  const sliders = {start: document.getElementById("start"), end: document.getElementById("end")};
  let active = "start";
  for (const [name, el] of Object.entries(sliders)) {
    Object.assign(el, {min: from, max: to, step: 0.001, value: sec.dataset[name]});
    el.addEventListener("input", () => {
      if (document.getElementById("snap").checked) {
        const near = ticks.map(t => t.t).concat([+sec.dataset[name]])
          .reduce((a, b) => Math.abs(b - el.value) < Math.abs(a - el.value) ? b : a);
        if (Math.abs(near - el.value) < (to - from) / 200) el.value = near;
      }
      active = name; show(); video.currentTime = el.value - from;
    });
  }
  const box = document.getElementById("ticks");
  for (const t of ticks) {
    const d = document.createElement("div");
    d.className = "tick" + (t.kind === "cut" ? "" : " evt");
    d.title = t.kind + " " + t.t.toFixed(3) + " s";
    d.style.left = (100 * (t.t - from) / (to - from)) + "%";
    box.appendChild(d);
  }
  function show() {
    for (const n of ["start", "end"])
      document.getElementById(n + "-label").textContent = (+sliders[n].value).toFixed(3) + " s";
  }
  document.querySelectorAll("[data-play]").forEach(b => b.addEventListener("click", () => {
    const at = +sliders[b.dataset.play].value - from;
    video.currentTime = Math.max(0, at - 3); video.play();
    setTimeout(() => video.pause(), 6000);
  }));
  document.addEventListener("keydown", e => {
    if (e.target.tagName === "TEXTAREA" || (e.key !== "," && e.key !== ".")) return;
    const el = sliders[active];
    el.value = (+el.value + (e.key === "." ? FRAME : -FRAME)).toFixed(3);
    show(); video.pause(); video.currentTime = el.value - from;
  });
  const status = document.getElementById("status");
  const send = action => post(`/api/scene/${sec.dataset.scene}/borders`,
                              {action, start: +sliders.start.value, end: +sliders.end.value})
    .then(r => { status.textContent = "saved"; if (r.next) location.href = r.next; })
    .catch(e => { status.textContent = e.message; });
  document.getElementById("confirm").addEventListener("click", () => send("confirm"));
  document.getElementById("save").addEventListener("click", () => send("save"));
  show();
}

function card() {
  const sec = document.getElementById("card");
  if (!sec || !document.getElementById("setting")) return;
  const status = document.getElementById("card-status");
  const value = () => ({
    time_of_day: document.getElementById("time_of_day").value,
    setting: document.getElementById("setting").value,
    lighting: document.getElementById("lighting").value,
    recurring_people: [...document.querySelectorAll(".person")]
      .map(t => ({appearance: t.value})).filter(p => p.appearance.trim()),
    recurring_objects: document.getElementById("objects").value.split("\n").filter(s => s.trim()),
  });
  const send = action => post(`/api/scene/${sec.dataset.scene}/card`, {action, card: value()})
    .then(r => { status.textContent = "saved"; if (r.next) location.href = r.next; })
    .catch(e => { status.textContent = e.message; });
  document.getElementById("add-person").addEventListener("click", () => {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = "<b>new</b><textarea class=person rows=2></textarea>";
    document.getElementById("people").appendChild(row);
  });
  document.getElementById("card-accept").addEventListener("click", () => send("accept"));
  document.getElementById("card-save").addEventListener("click", () => send("save"));
}

function history() {
  document.querySelectorAll("[data-revert]").forEach(b => b.addEventListener("click", () =>
    post(`/api/correction/${b.dataset.revert}/revert`).then(() => location.reload())
      .catch(e => alert(e.message))));
}

borders(); card(); history();
```

No `pyproject.toml` change: hatchling packages every file under `src/fleet_review/`, `static/review.js`
included. Step 4 checks the wheel.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_pages.py`
Expected: 4 passed. Then `uv build --wheel -o /tmp/review-wheel && python -m zipfile -l /tmp/review-wheel/*.whl |
grep review.js`: expect one line (the script is packaged).

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/static/review.js review/tests/test_pages.py
git commit -m "feat(review): queue, scene and history pages with the slider script"
```

---

### Task 7: The app: routes, the JSON API and media serving

**Files:**
- Create: `review/src/fleet_review/app.py`, `review/tests/test_app.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `create_app(data: Path, token: str, port: int, *, store: Store | None = None, media: Media | None =
  None) -> FastAPI`. Routes: `GET /`, `GET /next`, `GET /scene/{scene}` (`?widen=1`), `GET /history/{scene}`,
  `GET /media/{scene}/preview?from=&to=`, `GET /media/{scene}/frame?t=`, `GET /static/review.js`, `GET
  /api/queue`, `POST /api/scene/{scene}/borders` (`{"action": "confirm" | "save", "start": float, "end": float}`
  → `{"recorded": [ids], "next": url | null}`), `POST /api/scene/{scene}/card` (`{"action": "accept" | "save",
  "card": {...}}`), `POST /api/correction/{id}/revert`.

- [ ] **Step 1: Write the failing tests**

`review/tests/test_app.py`:
```python
import json

import pytest
from conftest import BASE, TOKEN, PORT
from fastapi.testclient import TestClient

from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import load_scenes

CARD = {
    "time_of_day": "day",
    "setting": "s",
    "lighting": "l",
    "recurring_people": [{"appearance": "tall"}],
    "recurring_objects": ["cart"],
}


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


def test_queue_and_next(client):
    assert [i["scene"] for i in client.get("/api/queue").json()] == ["ch1-s003", "ch1-s002"]
    r = client.get("/next", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/scene/ch1-s003#borders"
    assert "ch1-s003" in client.get("/").text


def test_save_records_set_for_moved_and_confirm_for_unmoved(client, store, data):
    r = client.post(
        "/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 32.2}
    )
    assert r.status_code == 200 and len(r.json()["recorded"]) == 2
    sha = load_scenes(data)[1].sha256
    start, end = (
        store.effective("ch1-s002", "border.start"),
        store.effective("ch1-s002", "border.end"),
    )
    assert (start.kind, start.value, start.based_on) == ("confirm", 10.0, sha)
    assert (end.kind, end.value, end.producer) == ("set", 32.2, "test")
    assert r.json()["next"] == "/scene/ch1-s003#borders"  # the neighbour comes next


def test_border_values_are_rounded_to_ms(client, store):
    client.post(
        "/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 31.58333333}
    )
    assert store.effective("ch1-s002", "border.end").value == 31.583


def test_confirm_records_the_displayed_values(client, store):
    client.post("/api/scene/ch1-s002/borders", json={"action": "confirm", "start": 1, "end": 2})
    assert store.effective("ch1-s002", "border.end").value == 30.0


def test_bad_border_requests(client):
    for body in [
        {"action": "save", "start": 30.0, "end": 10.0},
        {"action": "save", "start": -100.0, "end": 20.0},
        {"action": "nope", "start": 10.0, "end": 20.0},
    ]:
        assert client.post("/api/scene/ch1-s002/borders", json=body).status_code == 400
    assert (
        client.post("/api/scene/ch1-s001/borders", json={"action": "confirm"}).status_code == 400
    )  # a movie
    assert client.post("/api/scene/nope/borders", json={"action": "confirm"}).status_code == 404


def test_card_flow(client, store, data):
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "card-draft.json").write_text(
        json.dumps({"producer": "card-v1/m", "frame_times": [12.0], "card": CARD}), encoding="utf-8"
    )
    assert (
        client.post("/api/scene/ch1-s002/card", json={"action": "accept"}).status_code == 409
    )  # borders first
    client.post("/api/scene/ch1-s002/borders", json={"action": "confirm"})
    page = client.get("/scene/ch1-s002").text
    assert "Accept as is" in page and "/media/ch1-s002/frame?t=12.000" in page
    r = client.post(
        "/api/scene/ch1-s002/card", json={"action": "save", "card": dict(CARD, setting="fixed")}
    )
    assert r.status_code == 200
    c = store.effective("ch1-s002", "card")
    assert (
        c.kind == "set"
        and c.value["setting"] == "fixed"
        and c.value["recurring_people"][0]["label"] == "A"
    )
    bad = client.post(
        "/api/scene/ch1-s002/card", json={"action": "save", "card": dict(CARD, time_of_day="?")}
    )
    assert bad.status_code == 400


def test_revert_via_api(client, store):
    client.post("/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 32.2})
    cid = store.effective("ch1-s002", "border.end").id
    assert client.post(f"/api/correction/{cid}/revert").status_code == 200
    assert store.effective("ch1-s002", "border.end") is None
    assert client.post(f"/api/correction/{cid}/revert").status_code == 400
    assert f"data-revert" in client.get("/history/ch1-s002").text


def test_preview_serves_ranges(client, calls):
    r = client.get("/media/ch1-s002/preview?from=0&to=60", headers={"range": "bytes=0-99"})
    assert (
        r.status_code == 206 and len(r.content) == 100 and r.headers["content-type"] == "video/mp4"
    )
    client.get("/media/ch1-s002/preview?from=0&to=60")
    assert len(calls) == 1


def test_preview_window_is_clamped(client, calls):
    client.get("/media/ch1-s002/preview?from=0&to=80000")
    argv = calls[-1]
    assert argv[argv.index("-t") + 1] == "80.000"  # 10 - 50 clamps to 0; 30 + 50 = 80


def test_missing_source_is_404(client, data):
    (data / "src.mkv").unlink()
    r = client.get("/media/ch1-s002/preview?from=0&to=60")
    assert r.status_code == 404 and "source video not found" in r.text


def test_bad_borders_is_a_500_with_the_file(client, data):
    (data / "ch1" / "borders.json").write_text("{", encoding="utf-8")
    r = client.get("/")
    assert r.status_code == 500 and "borders.json" in r.text


def test_script_is_served(client):
    r = client.get("/static/review.js")
    assert r.status_code == 200 and "function borders" in r.text
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_app.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.app'`.

- [ ] **Step 3: Implement the app**

`review/src/fleet_review/app.py`:
```python
"""The FastAPI app (spec sections 2 and 3). Files are re-read on each request: they are small, and the pipeline may
rewrite them while the app runs."""

from importlib import resources
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from . import pages
from .media import Media
from .security import inside, install_guard
from .sources import SourceError, load_card_draft, load_scenes, validate_card
from .state import EPS, build_queue, card_state, scene_views
from .store import Store


def create_app(
    data: Path, token: str, port: int, *, store: Store | None = None, media: Media | None = None
) -> FastAPI:
    data = data.resolve()
    store = store or Store(data / "review" / "corrections.db")
    media = media or Media(data)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    install_guard(app, token, port)

    @app.exception_handler(SourceError)
    async def source_error(_: Request, e: SourceError):
        return PlainTextResponse(f"pipeline file problem: {e}", status_code=500)

    def drafts(scenes) -> dict:
        return {s.scene: d for s in scenes if (d := load_card_draft(data, s.scene)) is not None}

    def state():
        scenes = load_scenes(data)
        return scenes, scene_views(scenes, store), drafts(scenes)

    def view_of(scene: str):
        scenes, views, ds = state()
        if scene not in views:
            raise HTTPException(404, f"no scene {scene}")
        return scenes, views[scene], ds

    def next_url(scenes, ds) -> str | None:
        q = build_queue(scenes, store, ds)
        return f"/scene/{q[0].scene}#{q[0].panel}" if q else None

    @app.get("/", response_class=HTMLResponse)
    def home():
        scenes, _, ds = state()
        return pages.queue_page(build_queue(scenes, store, ds))

    @app.get("/api/queue")
    def api_queue():
        scenes, _, ds = state()
        return [i.__dict__ for i in build_queue(scenes, store, ds)]

    @app.get("/next")
    def next_item():
        scenes, _, ds = state()
        return RedirectResponse(next_url(scenes, ds) or "/", status_code=303)

    @app.get("/scene/{scene}", response_class=HTMLResponse)
    def scene_page(scene: str, widen: int = 0):
        _, view, ds = view_of(scene)
        d = ds.get(scene)
        return pages.scene_page(view, card_state(view, d, store) if d else None, bool(widen))

    @app.get("/history/{scene}", response_class=HTMLResponse)
    def history(scene: str):
        return pages.history_page(scene, store.history(scene))

    def source_of(view) -> Path:
        try:
            path = inside(data, data / view.borders.source)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if not path.exists():
            raise HTTPException(404, f"source video not found: {view.borders.source}")
        return path

    @app.get("/media/{scene}/preview")
    def preview(scene: str, request: Request):
        _, view, _ = view_of(scene)
        lo, hi = pages.window(view, widen=True)
        try:
            start = max(lo, float(request.query_params.get("from", lo)))
            end = min(hi, float(request.query_params.get("to", hi)))
        except ValueError as e:
            raise HTTPException(400, "from and to are seconds") from e
        path = source_of(view)
        try:
            out = media.preview(path, view.borders.source_sha256, start, end)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return FileResponse(out, media_type="video/mp4")

    @app.get("/media/{scene}/frame")
    def frame(scene: str, t: float):
        _, view, _ = view_of(scene)
        out = media.frame(source_of(view), view.borders.source_sha256, t)
        return FileResponse(out, media_type="image/jpeg")

    @app.get("/static/review.js")
    def script():
        js = (
            resources.files("fleet_review")
            .joinpath("static", "review.js")
            .read_text(encoding="utf-8")
        )
        return Response(js, media_type="text/javascript")

    @app.post("/api/scene/{scene}/borders")
    def save_borders(scene: str, body: dict = Body(...)):
        scenes, view, ds = view_of(scene)
        s = view.borders
        if s.kind != "evt":
            raise HTTPException(400, "movies are not cut here")
        action = body.get("action")
        if action == "confirm":
            values = {"start": view.start.value, "end": view.end.value}
        elif action == "save":
            try:
                values = {k: round(float(body[k]), 3) for k in ("start", "end")}
            except (KeyError, TypeError, ValueError) as e:
                raise HTTPException(400, "save needs start and end in seconds") from e
            lo, hi = pages.window(view, widen=True)
            if not lo - EPS <= values["start"] < values["end"] <= hi + EPS:
                raise HTTPException(400, "start must be before end, inside the ±50 s window")
        else:
            raise HTTPException(400, "action must be confirm or save")
        recorded = []
        for k in ("start", "end"):
            shown = view.start.value if k == "start" else view.end.value
            kind = "confirm" if abs(values[k] - shown) < EPS else "set"
            c = store.add(
                scene,
                f"border.{k}",
                kind,
                values[k],
                based_on=s.sha256,
                producer=s.producer,
                reason=body.get("reason"),
            )
            recorded.append(c.id)
        return {"recorded": recorded, "next": next_url(scenes, ds)}

    @app.post("/api/scene/{scene}/card")
    def save_card(scene: str, body: dict = Body(...)):
        scenes, view, ds = view_of(scene)
        d = ds.get(scene)
        if d is None:
            raise HTTPException(404, "no card draft for this scene")
        cs = card_state(view, d, store)
        if cs.blocked:
            raise HTTPException(409, "confirm the scene's borders first")
        action = body.get("action")
        if action == "accept":
            kind, value = "confirm", cs.card
        elif action == "save":
            try:
                value = validate_card(body.get("card"))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            kind = "confirm" if value == cs.card else "set"
        else:
            raise HTTPException(400, "action must be accept or save")
        c = store.add(
            scene,
            "card",
            kind,
            value,
            based_on=d.sha256,
            producer=d.producer,
            reason=body.get("reason"),
        )
        return {"recorded": [c.id], "next": next_url(scenes, ds)}

    @app.post("/api/correction/{correction_id}/revert")
    def revert(correction_id: int):
        try:
            c = store.revert(correction_id)
        except KeyError as e:
            raise HTTPException(404, "no such correction") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return JSONResponse({"recorded": [c.id]})

    return app
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_app.py`
Expected: 12 passed. If `test_preview_serves_ranges` gets 200 instead of 206, the installed Starlette predates
range support in `FileResponse`: raise the `fastapi` floor in `pyproject.toml` to a release whose Starlette
supports ranges, `uv lock`, and re-run (do not hand-roll range parsing).

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/app.py review/tests/test_app.py
git commit -m "feat(review): routes, the corrections API and range-served previews"
```

---

### Task 8: The CLI and export

**Files:**
- Create: `review/src/fleet_review/export.py`, `review/src/fleet_review/cli.py`, `review/tests/test_cli.py`

**Interfaces:**
- Consumes: `Store`, `load_scenes`, `load_card_draft`, `import_manifests`, `scene_views`, `card_state`,
  `create_app`, `check_bind`.
- Produces: `export(data: Path, store: Store) -> list[Path]` (writes `<data>/<chapter>/borders.confirmed.json` and
  `<data>/<scene>/card.json` for reviewed, non-stale items; returns the paths); `main(argv: list[str] | None = None)
  -> int` with subcommands `serve --data D [--port N] [--no-browser]`, `import-manifests --data D --chapter C
  --source FILE [--confirmed]`, `export --data D`.

- [ ] **Step 1: Write the failing tests**

`review/tests/test_cli.py`:
```python
import json

from fleet_review import cli
from fleet_review.export import export
from fleet_review.sources import canonical_sha, load_scenes

CARD = {
    "time_of_day": "day",
    "setting": "s",
    "lighting": "l",
    "recurring_people": [],
    "recurring_objects": [],
}


def test_export_writes_only_reviewed_items(data, store):
    scenes = load_scenes(data)
    for target, value in (("start", 10.0), ("end", 30.0)):
        store.add("ch1-s002", f"border.{target}", "confirm", value, based_on=scenes[1].sha256)
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "card-draft.json").write_text(
        json.dumps({"producer": "p", "frame_times": [], "card": CARD}), encoding="utf-8"
    )
    store.add("ch1-s002", "card", "set", dict(CARD, setting="fixed"), based_on=canonical_sha(CARD))
    paths = export(data, store)
    borders = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    assert borders == {
        "chapter": "ch1",
        "scenes": [{"scene": "ch1-s002", "event": "e01_007_001", "start": 10.0, "end": 30.0}],
    }
    card = json.loads((data / "ch1-s002" / "card.json").read_text(encoding="utf-8"))
    assert card["setting"] == "fixed" and len(paths) == 2


def test_cli_import_and_export(tmp_path, capsys):
    (tmp_path / "src.mkv").write_bytes(b"v")
    d = tmp_path / "ch1-s002"
    d.mkdir()
    (d / "manifest.tsv").write_text("shot\tstart\tlength\n001\t779.333\t62.250\n", encoding="utf-8")
    assert (
        cli.main(
            [
                "import-manifests",
                "--data",
                str(tmp_path),
                "--chapter",
                "ch1",
                "--source",
                "src.mkv",
                "--confirmed",
            ]
        )
        == 0
    )
    assert cli.main(["export", "--data", str(tmp_path)]) == 0
    out = json.loads((tmp_path / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    assert out["scenes"][0]["end"] == 841.583
    assert "1 scene" in capsys.readouterr().out


def test_serve_refuses_a_missing_data_folder(tmp_path, capsys):
    assert cli.main(["serve", "--data", str(tmp_path / "nope"), "--no-browser"]) == 2
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_cli.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'fleet_review.export'`.

- [ ] **Step 3: Implement export and the CLI**

`review/src/fleet_review/export.py`:
```python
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
```

`review/src/fleet_review/cli.py`:
```python
"""fleet-review serve | import-manifests | export (ADR 0046)."""

import argparse
import secrets
import socket
import sys
import webbrowser
from pathlib import Path

from .export import export
from .security import check_bind
from .sources import import_manifests
from .store import Store

HOST = "127.0.0.1"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fleet-review")
    sub = p.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="run the review app on 127.0.0.1")
    serve.add_argument("--data", type=Path, required=True)
    serve.add_argument("--port", type=int, default=0)
    serve.add_argument("--no-browser", action="store_true")
    imp = sub.add_parser("import-manifests", help="borders.json from cut-scene manifests")
    imp.add_argument("--data", type=Path, required=True)
    imp.add_argument("--chapter", required=True)
    imp.add_argument("--source", required=True, help="the source video's file name inside --data")
    imp.add_argument(
        "--confirmed", action="store_true", help="record each border as confirmed by eye"
    )
    exp = sub.add_parser("export", help="write the effective state for the pipeline")
    exp.add_argument("--data", type=Path, required=True)
    a = p.parse_args(argv)

    if not a.data.is_dir():
        print(f"no data folder: {a.data}", file=sys.stderr)
        return 2
    store = Store(a.data / "review" / "corrections.db")
    if a.cmd == "import-manifests":
        out = import_manifests(a.data, a.chapter, a.source, store if a.confirmed else None)
        print(f"wrote {out}")
        return 0
    if a.cmd == "export":
        paths = export(a.data, store)
        print(f"wrote {len(paths)} file(s)")
        for path in paths:
            print(f"  {path}")
        scenes = sum(1 for path in paths if path.name == "borders.confirmed.json")
        print(f"{scenes} scene file(s)" if scenes != 1 else "1 scene file")
        return 0

    import uvicorn

    from .app import create_app

    check_bind(HOST)
    port = a.port or _free_port()
    token = secrets.token_urlsafe(32)
    url = f"http://{HOST}:{port}/?t={token}"
    print(f"fleet-review: {url}\n(Ctrl+C stops it; the address works only for this run)")
    if not a.no_browser:
        webbrowser.open(url)
    uvicorn.run(
        create_app(a.data, token, port, store=store), host=HOST, port=port, log_level="warning"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

Note: `test_cli_import_and_export` asserts `"1 scene"` in the output: the export prints `1 scene file` when one
chapter file is written.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest -q -p no:cacheprovider tests/test_cli.py`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/export.py review/src/fleet_review/cli.py review/tests/test_cli.py
git commit -m "feat(review): serve, import-manifests and export commands"
```

---

### Task 9: CI, docs, the full check and acceptance on real data

**Files:**
- Modify: `.github/workflows/ci.yml` (the pip-audit loop: `for pkg in broker killswitch worker` → add `review`)
- Modify: `docs/runbook.md` (new section "Reviewing scenes")
- Modify: `docs/learning-log.md` (an entry for the review app)

**Interfaces:**
- Consumes: the `fleet-review` CLI (Task 8).

- [ ] **Step 1: Add the package to pip-audit**

In `.github/workflows/ci.yml`, change `for pkg in broker killswitch worker; do` to
`for pkg in broker killswitch review worker; do` and the step name's list to "broker, killswitch, review and worker".
This is a `.github` change: run the `infra-reviewer` agent in the foreground on the diff and fix what it finds.

- [ ] **Step 2: Write the runbook section**

Append to `docs/runbook.md`:
```markdown
## Reviewing scenes (fleet-review, ADR 0046)
**When:** after a segmenter run or a card job, or to fix a border. All data stays in the footage folder.
1. Start: `uv run --project review fleet-review serve --data <footage folder>`. It opens the browser at a
   one-run address (`http://127.0.0.1:<port>/?t=...`); another tab or a restart needs the new address.
2. **Next** opens the most urgent item; its reason is shown in the queue (conflict, neighbour changed, stale, low
   confidence, not reviewed). Borders: drag the sliders (snap to the tick marks of shot cuts and game events),
   `,` and `.` step one frame, "Play around start/end" plays 3 s either side. **Looks right** confirms both;
   **Save** records what moved. Card: fix the fields, **Accept as is** or **Save**.
3. Every decision is a row in `<footage folder>\review\corrections.db`; **History** shows them and can revert one.
   Nothing is ever deleted.
4. For the pipeline: `uv run --project review fleet-review export --data <footage folder>` writes
   `<chapter>\borders.confirmed.json` and `<scene>\card.json`.
5. First use on a chapter cut before the segmenter existed: `fleet-review import-manifests --data <footage folder>
   --chapter ch1 --source <longplay file> --confirmed`.
```

- [ ] **Step 3: Run the full check**

Run: `set -o pipefail; bash scripts/check.sh 2>&1 | tail -8`
Expected: `pre-commit: ok` and a line `review: N passed` with no failures, plus the existing packages unchanged.

- [ ] **Step 4: Acceptance on real data (the maintainer, with the implementer watching the database)**

1. `uv run --project review fleet-review import-manifests --data D:\fleet-footage --chapter ch1 --source
   FawnTjwGHBM.mkv --confirmed`. Expect `wrote ...\ch1\borders.json`; the database holds 4 `confirm` rows.
2. `uv run --project review fleet-review serve --data D:\fleet-footage`. Expect the queue page: "Nothing to
   review" (both scenes confirmed).
3. The maintainer opens `/scene/ch1-s001`, drags the end slider, presses **Save**, then restarts the app.
   Expect after restart: the slider position kept, the queue still empty (ch1-s002 is confirmed and does not overlap, so it stays out of the queue, spec section 3), and History lists the `set` row.
4. The maintainer reverts that correction in **History**. Expect the queue empty again.
5. `uv run --project review fleet-review export --data D:\fleet-footage`. Expect `ch1\borders.confirmed.json` with ch1-s001 273.0-436.0
   and ch1-s002 779.333-841.583.
6. Browser smoke (replaces a CI browser test, see Rulings): the preview plays, seeking is instant, the sliders
   move the video, `,`/`.` step a frame.

- [ ] **Step 5: Learning log and commit**

Append to `docs/learning-log.md` an entry "Review app: corrections as an append-only log (2026-12-03)" with what was
built, the security lesson (localhost needs a token: CSRF and DNS rebinding), the SQLite → PostgreSQL mapping
(triggers vs `REVOKE`), and the numbers from acceptance (time to review a scene, test count).

```bash
git add .github/workflows/ci.yml docs/runbook.md docs/learning-log.md
git commit -m "ci,docs: audit the review package; runbook and learning log for the review app"
```
