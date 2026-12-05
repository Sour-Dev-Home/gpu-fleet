# Segmenter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `fleet-segment` command that writes chapter 1's scene borders (`borders.json`) from the longplay's voice,
the EVT timing and the picture, for fleet-review to confirm.

**Architecture:** A new package `segmenter/` (module `fleet_segment`) with one file per stage: `table` (script-table
export), `transcribe` (cached faster-whisper chunks), `align` (one order-keeping DP over the chapter), `edges` (ffmpeg
`blackdetect` + `scdet` in windows), `borders` (the rule, confidence, ids), `calibrate` (fps and voice delay),
`plot` (SVG), `pipeline` (wiring, files) and `cli`. Every stage takes its outside world (ffmpeg, the model, the
clock-free file system) as an argument, so tests run on invented data without footage.

**Tech Stack:** Python ≥ 3.11, stdlib only at the core; `faster-whisper` + `numpy` as the optional `transcribe`
extra; ffmpeg/ffprobe on PATH at run time; pytest; uv.

**Spec:** `docs/superpowers/specs/2026-12-03-segmenter-design.md` (ADR 0048). Read it first.

## Global Constraints
- Package dir `segmenter/`, import name `fleet_segment`, console script `fleet-segment`, `requires-python = ">=3.11"`,
  license `GPL-3.0-or-later` (as `review/pyproject.toml`).
- Core dependencies: none. `faster-whisper` and `numpy` only in `[project.optional-dependencies] transcribe`.
- Outputs: `<data>/<chapter>/borders.json` (contract in `docs/superpowers/specs/2026-12-03-review-app-design.md`,
  section "The `borders.json` contract", plus the optional `explain` object), `<data>/<chapter>/lines.json`,
  `<data>/<chapter>/calibration.json`, cache `<data>/transcript/`. All written atomically (temp file + `os.replace`).
- `producer` is `segmenter@<short commit>`; every time is rounded to 3 decimals; output is deterministic (same inputs
  → byte-identical files), because fleet-review hashes each scene entry to detect staleness.
- **No text from the game anywhere outside `<data>`:** `lines.json` and the SVG hold no line text; the CLI prints
  counts and seconds only; tests use invented lines.
- Constants (spec): `CHUNK = 600.0` s; alignment floor `FLOOR = 0.4`, good `GOOD = 0.6`; start snap ±1 s; end window
  = last word → last word + EVT tail + 4 s; movie windows 3 s; calibration fallback when the worst residual > 0.5 s.
- Errors the user can fix → `SegmentError` with one sentence; the CLI prints `fleet-segment: <sentence>` and exits 2.
- Narrow tests while iterating (`uv run --project segmenter pytest segmenter/tests/test_x.py -q`); `scripts/check.sh`
  once at the end. Commits: conventional subjects, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Never write personal names, emails, domains or absolute paths into a user profile into the repo.

## Rulings (where the spec is silent)
- `calibrate` takes `--source` too: it must transcribe and align before it can fit.
- Chapter `chN` ↔ events with prefix `eNN_` (`ch1` → `e01_`).
- Aligned lines: every movie line (spoken in the movie's audio) and EVT lines with a `voice`; unvoiced EVT text is
  not heard, so it is not aligned. `Line.order` is the table's `order` (the mod's line anchor, ADR 0027 in the mod).
- A "fade" is what `blackdetect` reports; the EVT `Fd__` command is not used (one less input; nothing measured needs it).
- `events` in `borders.json` is written as `[]` (EVT times after the first text box cannot be mapped to video time).
- Scene ids: an event already named in `borders.confirmed.json` or `borders.json` keeps its id; an entry with an empty
  `event` (the manifest import's ch1-s001) maps to the **earliest** event whose first aligned line lies inside its
  borders, and the report notes any other events inside; new events get the next free `chN-sNNN` in story order.
- Anchor = the scene's first match with score ≥ `GOOD` and an EVT frame; without one, the start uses approach B.
- With one calibration sample both frame rates fit exactly; the tie goes to the smaller |delay| and the report says
  that one sample cannot test the frame rate. Fallback also when |delay| > 1.0 s (implausible).
- The video's duration (ffprobe) caps transcription along with `--max-hours` (default 6).

## Review Focus
1. A confirmed entry with an empty `event` whose borders contain two events → mapped to the earliest, the other
   reported; no crash, no duplicate id (Task 5, `test_map_blank_*`).
2. Two neighbouring scenes whose snapped borders overlap → the later one is `low` with "overlaps the previous scene by
   N s" (Task 5, `test_mark_overlaps`).
3. An EVT scene with no voiced lines, or a scene whose lines all fail to align → "not found by voice", placed between
   its neighbours, still `0 <= start < end` (Task 5, `test_not_found_*`).
4. A run killed mid-chunk leaves a corrupt cache file → the chunk is transcribed again, not a crash (Task 2,
   `test_corrupt_cache_is_redone`).
5. The video ends before the chapter's last scene is heard → transcription stops at the video's duration and the
   report says which scenes were not found (Task 8, `test_stops_at_video_end`).

---

### Task 1: Package scaffold and the script table

**Files:**
- Create: `segmenter/pyproject.toml`, `segmenter/README.md`, `segmenter/src/fleet_segment/__init__.py`,
  `segmenter/src/fleet_segment/table.py`, `segmenter/tests/conftest.py`, `segmenter/tests/test_table.py`
- Create (generated): `segmenter/uv.lock`

**Interfaces:**
- Produces: `SegmentError(Exception)`; `Line(event: str, order: int, text: str, frame: int | None)`;
  `Scene(event: str, kind: str, lines: tuple[Line, ...], last_frame: int | None)`;
  `chapter_prefix(chapter: str) -> str`; `load_chapter(table: Path, chapter: str) -> list[Scene]`;
  `write_atomic(path: Path, text: str) -> None`. Test fixture `make_table(tmp_path) -> Path` in conftest.

- [ ] **Step 1: Scaffold**

`segmenter/pyproject.toml`:
```toml
[project]
name = "fleet-segment"
version = "0.0.1"
description = "Scene borders for the Metaphor description pipeline from voice, EVT timing and the picture (ADR 0048)"
readme = "README.md"
license = "GPL-3.0-or-later"
requires-python = ">=3.11"
dependencies = []

[project.optional-dependencies]
transcribe = []

[project.scripts]
fleet-segment = "fleet_segment.cli:main"

[dependency-groups]
dev = ["pytest>=8"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"
```
Then fill the extra with uv so it resolves current versions:
`cd segmenter && uv add --optional transcribe faster-whisper numpy && uv lock`

`segmenter/README.md`: one paragraph: what it does, `uv sync --extra transcribe`, the two commands, and "all outputs
stay in the footage folder". `segmenter/src/fleet_segment/__init__.py`: a one-line docstring.

- [ ] **Step 2: Write the failing tests**

`segmenter/tests/conftest.py`:
```python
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
```

`segmenter/tests/test_table.py`:
```python
import pytest

from fleet_segment.table import SegmentError, chapter_prefix, load_chapter, write_atomic


def test_chapter_prefix():
    assert chapter_prefix("ch1") == "e01_"
    assert chapter_prefix("ch12") == "e12_"
    with pytest.raises(SegmentError, match="ch1"):
        chapter_prefix("one")


def test_loads_chapter_scenes_in_table_order(make_table):
    scenes = load_chapter(make_table(), "ch1")
    assert [s.event for s in scenes] == ["e01_001_001", "e01_004_001"]
    assert [s.kind for s in scenes] == ["movie", "evt"]


def test_movie_lines_all_kept_evt_lines_only_voiced(make_table):
    movie, evt = load_chapter(make_table(), "ch1")
    assert [line.order for line in movie.lines] == [1, 2]
    assert [line.order for line in evt.lines] == [
        1,
        3,
    ]  # order 2 has no voice: not heard, not aligned
    assert [line.frame for line in evt.lines] == [60, 90]
    assert movie.lines[0].frame is None


def test_last_frame_is_the_end_of_the_last_evt_command(make_table):
    movie, evt = load_chapter(make_table(), "ch1")
    assert evt.last_frame == 150
    assert movie.last_frame is None


def test_missing_file_names_it(tmp_path):
    (tmp_path / "t").mkdir()
    with pytest.raises(SegmentError, match="script-table.jsonl"):
        load_chapter(tmp_path / "t", "ch1")


def test_bad_json_line_names_the_line(make_table):
    d = make_table()
    (d / "script-table.jsonl").write_text('{"scene": "e01_001_001"}\nnot json\n', encoding="utf-8")
    with pytest.raises(SegmentError, match="line 2"):
        load_chapter(d, "ch1")


def test_no_scenes_for_the_chapter(make_table):
    with pytest.raises(SegmentError, match="ch3"):
        load_chapter(make_table(), "ch3")


def test_write_atomic_leaves_no_temp_file(tmp_path):
    out = tmp_path / "a" / "x.json"
    write_atomic(out, "{}")
    assert out.read_text(encoding="utf-8") == "{}"
    assert [p.name for p in out.parent.iterdir()] == ["x.json"]
```

- [ ] **Step 3: Run to verify they fail**

Run: `uv run --project segmenter pytest segmenter/tests/test_table.py -q`
Expected: FAIL (`ModuleNotFoundError: fleet_segment.table`).

- [ ] **Step 4: Implement**

`segmenter/src/fleet_segment/table.py`:
```python
"""The chapter's scenes and lines from the mod's script-table export (spec: Inputs and outputs)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


class SegmentError(Exception):
    """A problem the user can fix, in one sentence; the CLI exits 2."""


@dataclass(frozen=True)
class Line:
    event: str
    order: int  # the table's order: the mod's line anchor
    text: str
    frame: int | None  # EVT start frame; None for movie lines


@dataclass(frozen=True)
class Scene:
    event: str
    kind: str  # "evt" or "movie"
    lines: tuple[Line, ...]  # only lines that can be heard
    last_frame: int | None  # end of the last EVT command


def chapter_prefix(chapter: str) -> str:
    m = re.fullmatch(r"ch(\d+)", chapter)
    if not m:
        raise SegmentError(f"the chapter must look like ch1, not {chapter!r}")
    return f"e{int(m.group(1)):02d}_"


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        raise SegmentError(f"{path.name} is missing from the table folder")
    rows = []
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                rows.append(json.loads(raw))
            except json.JSONDecodeError as e:
                raise SegmentError(f"{path.name} line {n} is not JSON") from e
    return rows


def load_chapter(table: Path, chapter: str) -> list[Scene]:
    prefix = chapter_prefix(chapter)
    rows = _jsonl(table / "script-table.jsonl")
    timeline = _jsonl(table / "evt-timeline.jsonl")
    last: dict[str, int] = {}
    for r in timeline:
        try:
            scene, end = r["scene"], int(r["startFrame"]) + int(r["duration"])
        except (KeyError, TypeError, ValueError) as e:
            raise SegmentError(f"evt-timeline.jsonl has a bad row: {e}") from e
        if scene.startswith(prefix):
            last[scene] = max(last.get(scene, 0), end)
    order: list[str] = []
    kinds: dict[str, str] = {}
    lines: dict[str, list[Line]] = {}
    for r in rows:
        try:
            scene, source, text, n = r["scene"], r["source"], r["text"], int(r["order"])
        except (KeyError, TypeError, ValueError) as e:
            raise SegmentError(f"script-table.jsonl has a bad row: {e}") from e
        if not scene.startswith(prefix):
            continue
        if source not in ("evt", "movie"):
            raise SegmentError(
                f"script-table.jsonl: {scene} has source {source!r}, not evt or movie"
            )
        if scene not in kinds:
            order.append(scene)
            kinds[scene] = source
            lines[scene] = []
        if source == "evt" and not r.get("voice"):
            continue
        frame = r.get("startFrame")
        lines[scene].append(Line(scene, n, str(text), int(frame) if frame is not None else None))
    if not order:
        raise SegmentError(f"the script table has no scenes for {chapter}")
    return [
        Scene(
            s,
            kinds[s],
            tuple(sorted(lines[s], key=lambda x: x.order)),
            last.get(s) if kinds[s] == "evt" else None,
        )
        for s in order
    ]
```

- [ ] **Step 5: Run to verify they pass**, then mutation-check one rule:
`uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/table.py 'if source == "evt" and not r.get("voice"):' 'if False:' --pkg segmenter`
Expected: `CAUGHT`.

- [ ] **Step 6: Commit** `feat(segmenter): package scaffold and chapter loading from the script table`

---

### Task 2: Cached transcription

**Files:**
- Create: `segmenter/src/fleet_segment/transcribe.py`, `segmenter/tests/test_transcribe.py`

**Interfaces:**
- Consumes: `SegmentError`, `write_atomic` (Task 1).
- Produces: `CHUNK = 600.0`; `Segment(start: float, end: float, text: str)` (seconds from the video's start; `start`
  is the first word's start); `Transcriber = Callable[[Path, float, float], list[Segment]]`;
  `cache_key(source_sha256: str, model: str) -> str`;
  `cached_chunk(cache: Path, key: str, start: float, transcriber: Transcriber, source: Path) -> list[Segment]`;
  `whisper(model_name: str) -> Transcriber` (loads the model on first call).

- [ ] **Step 1: Write the failing tests** — `segmenter/tests/test_transcribe.py`:
```python
import sys

import pytest

from fleet_segment.table import SegmentError
from fleet_segment.transcribe import CHUNK, Segment, cache_key, cached_chunk, whisper


def counting(calls):
    def fake(source, start, length):
        calls.append((start, length))
        return [Segment(start + 1.0, start + 2.5, "invented words")]

    return fake


def test_second_call_reads_the_cache(tmp_path):
    calls = []
    key = cache_key("ab" * 32, "small")
    a = cached_chunk(tmp_path, key, 600.0, counting(calls), tmp_path / "v.mkv")
    b = cached_chunk(tmp_path, key, 600.0, counting(calls), tmp_path / "v.mkv")
    assert a == b == [Segment(601.0, 602.5, "invented words")]
    assert calls == [(600.0, CHUNK)]


def test_model_is_part_of_the_key(tmp_path):
    calls = []
    for model in ("small", "large-v3"):
        cached_chunk(
            tmp_path, cache_key("ab" * 32, model), 0.0, counting(calls), tmp_path / "v.mkv"
        )
    assert len(calls) == 2


def test_corrupt_cache_is_redone(tmp_path):
    calls = []
    key = cache_key("ab" * 32, "small")
    cached_chunk(tmp_path, key, 0.0, counting(calls), tmp_path / "v.mkv")
    (only,) = list(tmp_path.glob("*.json"))
    only.write_text('[{"start": 1', encoding="utf-8")  # a run killed mid-write
    again = cached_chunk(tmp_path, key, 0.0, counting(calls), tmp_path / "v.mkv")
    assert again == [Segment(1.0, 2.5, "invented words")]
    assert len(calls) == 2


def test_whisper_without_the_extra_says_how_to_install(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import now raises ImportError
    run = whisper("small")
    with pytest.raises(SegmentError, match="--extra transcribe"):
        run(tmp_path / "v.mkv", 0.0, CHUNK)
```

- [ ] **Step 2: Run to verify they fail** (`uv run --project segmenter pytest segmenter/tests/test_transcribe.py -q`).

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/transcribe.py`:
```python
"""Speech to text in 10-minute chunks, cached in the footage folder (derived text: it never leaves it)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .table import SegmentError, write_atomic

CHUNK = 600.0


@dataclass(frozen=True)
class Segment:
    start: float  # first word's start, seconds from the start of the video
    end: float  # last word's end
    text: str


Transcriber = Callable[[Path, float, float], list[Segment]]


def cache_key(source_sha256: str, model: str) -> str:
    return f"{source_sha256[:16]}-{model}"


def cached_chunk(
    cache: Path, key: str, start: float, transcriber: Transcriber, source: Path
) -> list[Segment]:
    path = cache / f"{key}-{int(start):07d}.json"
    if path.is_file():
        try:
            return [Segment(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
        except (json.JSONDecodeError, TypeError):
            pass  # a damaged chunk is transcribed again below
    segments = transcriber(source, start, CHUNK)
    write_atomic(path, json.dumps([asdict(s) for s in segments]))
    return segments


def whisper(model_name: str) -> Transcriber:
    model = None

    def run(source: Path, start: float, length: float) -> list[Segment]:
        nonlocal model
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise SegmentError(
                "transcribing needs the optional extra: uv sync --extra transcribe"
            ) from e
        if model is None:
            model = WhisperModel(model_name, device="cpu", compute_type="int8")
        argv = [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{length:.3f}",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "-",
        ]
        p = subprocess.run(argv, capture_output=True)
        if p.returncode != 0:
            raise SegmentError(f"ffmpeg could not read the audio of {source.name} at {start:.0f} s")
        audio = np.frombuffer(p.stdout, np.int16).astype(np.float32) / 32768.0
        segments, _ = model.transcribe(
            audio, language="en", beam_size=1, vad_filter=True, word_timestamps=True
        )
        out = []
        for s in segments:
            words = s.words or []
            t0 = words[0].start if words else s.start
            t1 = words[-1].end if words else s.end
            out.append(Segment(round(start + t0, 3), round(start + t1, 3), s.text.strip()))
        return out

    return run
```
Note the test message says `--extra transcribe`; the error text contains `uv sync --extra transcribe`, which matches.

- [ ] **Step 4: Run to verify they pass.** Mutation: replace `pass  # a damaged chunk is transcribed again below`
  with `raise` → expect `CAUGHT`.
- [ ] **Step 5: Commit** `feat(segmenter): cached speech-to-text chunks`

---

### Task 3: One order-keeping alignment per chapter

**Files:**
- Create: `segmenter/src/fleet_segment/align.py`, `segmenter/tests/test_align.py`

**Interfaces:**
- Consumes: `Line` (Task 1), `Segment` (Task 2).
- Produces: `FLOOR = 0.4`, `GOOD = 0.6`, `MAX_SPAN = 3`; `norm(text: str) -> str`;
  `Match(line: Line, start: float, end: float, score: float)`;
  `align(lines: list[Line], segments: list[Segment]) -> list[Match]` (matches in line order; unmatched lines absent).

- [ ] **Step 1: Write the failing tests** — `segmenter/tests/test_align.py`:
```python
from fleet_segment.align import GOOD, align, norm
from fleet_segment.table import Line
from fleet_segment.transcribe import Segment


def L(event, order, text):
    return Line(event, order, text, None)


def S(t, text, length=2.0):
    return Segment(t, t + length, text)


def test_norm():
    assert norm("  Hold — the GATE, until dawn!! ") == "hold the gate until dawn"


def test_lines_in_order_get_their_times():
    lines = [L("a", 1, "Hold the gate until dawn."), L("a", 2, "The river is rising fast.")]
    segs = [S(10, "hold the gate until dawn"), S(14, "the river is rising fast")]
    got = align(lines, segs)
    assert [(m.line.order, m.start) for m in got] == [(1, 10), (2, 14)]
    assert all(m.score >= GOOD for m in got)


def test_chatter_between_lines_is_skipped():
    lines = [L("a", 1, "Hold the gate until dawn."), L("a", 2, "The river is rising fast.")]
    segs = [
        S(5, "ok"),
        S(10, "hold the gate until dawn"),
        S(12, "music"),
        S(14, "the river is rising fast"),
    ]
    assert [m.start for m in align(lines, segs)] == [10, 14]


def test_a_missing_line_is_left_out():
    lines = [
        L("a", 1, "Hold the gate until dawn."),
        L("a", 2, "Never heard at all."),
        L("a", 3, "The river is rising fast."),
    ]
    segs = [S(10, "hold the gate until dawn"), S(14, "the river is rising fast")]
    assert [m.line.order for m in align(lines, segs)] == [1, 3]


def test_a_line_split_across_segments():
    lines = [L("a", 1, "Hold the gate until dawn, and do not open it for anyone.")]
    segs = [S(10, "hold the gate until dawn", 2.0), S(12.5, "and do not open it for anyone", 2.5)]
    (m,) = align(lines, segs)
    assert (m.start, m.end) == (10, 15.0)


def test_a_repeated_line_goes_to_its_own_scene():
    lines = [
        L("a", 1, "Stay close to me."),
        L("a", 2, "The bridge is out."),
        L("b", 1, "Stay close to me."),
    ]
    segs = [S(10, "stay close to me"), S(13, "the bridge is out"), S(100, "stay close to me")]
    got = align(lines, segs)
    assert [(m.line.event, m.start) for m in got] == [("a", 10), ("a", 13), ("b", 100)]


def test_order_beats_a_better_earlier_match():
    lines = [L("a", 1, "The lantern is lit."), L("a", 2, "Nobody answers the bell.")]
    segs = [
        S(5, "nobody answers the bell"),
        S(10, "the lantern is lit"),
        S(20, "nobody answers the bell"),
    ]
    assert [m.start for m in align(lines, segs)] == [10, 20]
```

- [ ] **Step 2: Run to verify they fail.**

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/align.py`:
```python
"""Place the chapter's lines on the transcript: one dynamic-programming pass that keeps story order (spec: align)."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .table import Line
from .transcribe import Segment

FLOOR = 0.4  # below this a pairing is no match
GOOD = 0.6  # a line counts as aligned at or above this
MAX_SPAN = 3  # a line may span up to 3 transcript segments


@dataclass(frozen=True)
class Match:
    line: Line
    start: float
    end: float
    score: float


def norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9' ]+", " ", text.lower())
    return " ".join(text.split())


def _score(a: str, b: str) -> float:
    m = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if m.real_quick_ratio() < FLOOR or m.quick_ratio() < FLOOR:
        return 0.0
    return m.ratio()


def align(lines: list[Line], segments: list[Segment]) -> list[Match]:
    n, m = len(lines), len(segments)
    want = [norm(x.text) for x in lines]
    heard = [norm(s.text) for s in segments]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [
        [0] * (m + 1) for _ in range(n + 1)
    ]  # 0 skip line, -1 skip segment, w > 0: line took w segments
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(m + 1):
            b, s, sc = best[i - 1][j], 0, 0.0
            if j and best[i][j - 1] > b:
                b, s = best[i][j - 1], -1
            for w in range(1, min(MAX_SPAN, j) + 1):
                r = _score(want[i - 1], " ".join(heard[j - w : j]))
                if r >= FLOOR and best[i - 1][j - w] + r > b:
                    b, s, sc = best[i - 1][j - w] + r, w, r
            best[i][j], step[i][j], score[i][j] = b, s, sc
    out: list[Match] = []
    i, j = n, m
    while i > 0:
        s = step[i][j]
        if s == 0:
            i -= 1
        elif s == -1:
            j -= 1
        else:
            out.append(
                Match(
                    lines[i - 1], segments[j - s].start, segments[j - 1].end, round(score[i][j], 3)
                )
            )
            i, j = i - 1, j - s
    out.reverse()
    return out
```

- [ ] **Step 4: Run to verify they pass.** Mutations (each expect `CAUGHT`):
  `if r >= FLOOR and` → `if r >= 0 and`; `range(1, min(MAX_SPAN, j) + 1)` → `range(1, min(1, j) + 1)`.
- [ ] **Step 5: Commit** `feat(segmenter): order-keeping alignment of a chapter's lines`

---

### Task 4: Edges from the picture

**Files:**
- Create: `segmenter/src/fleet_segment/edges.py`, `segmenter/tests/test_edges.py`

**Interfaces:**
- Consumes: `SegmentError` (Task 1).
- Produces: `Edges(blacks: tuple[tuple[float, float], ...], cuts: tuple[float, ...])` (video seconds);
  `parse(stderr: str, offset: float) -> Edges`; `detect(video: Path, lo: float, hi: float, run=subprocess.run) -> Edges`;
  `duration(video: Path, run=subprocess.run) -> float`.

- [ ] **Step 1: Write the failing tests** — `segmenter/tests/test_edges.py`:
```python
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from fleet_segment.edges import Edges, detect, duration, parse
from fleet_segment.table import SegmentError

STDERR = """[blackdetect @ 0000] black_start:0 black_end:1.0333 black_duration:1.0333
[Parsed_metadata_2 @ 0000] frame:60 pts:60 pts_time:2
[Parsed_metadata_2 @ 0000] lavfi.scd.time=2
[Parsed_metadata_2 @ 0000] lavfi.scd.time=2
[blackdetect @ 0000] black_start:3.9 black_end:4.5 black_duration:0.6
"""


def test_parse_adds_the_window_offset_and_dedupes_cuts():
    assert parse(STDERR, 100.0) == Edges(((100.0, 101.033), (103.9, 104.5)), (102.0,))


def test_detect_runs_one_window_and_offsets_times():
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stderr=STDERR)

    e = detect("v.mkv", 100.0, 110.0, run=run)
    assert e.cuts == (102.0,)
    argv = calls[0]
    assert argv[argv.index("-ss") + 1] == "100.000" and argv[argv.index("-t") + 1] == "10.000"


def test_detect_empty_window_runs_nothing():
    assert detect("v.mkv", 5.0, 5.0, run=lambda *a, **k: pytest.fail("ran ffmpeg")) == Edges((), ())


def test_detect_failure_is_a_segment_error():
    with pytest.raises(SegmentError, match="ffmpeg"):
        detect("v.mkv", 0.0, 1.0, run=lambda *a, **k: SimpleNamespace(returncode=1, stderr="boom"))


def test_duration_reads_ffprobe():
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout="183.25\n", stderr="")  # noqa: E731
    assert duration("v.mkv", run=run) == 183.25


FPS = 30


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not on PATH")
    out = tmp_path_factory.mktemp("clip") / "clip.mp4"
    # 0-1 s black | 1-3 s test pattern (hard cut in) | 3-5 s bars, fading out 4.5-5 s | 5-6 s black
    graph = "[1]null[a];[2]fade=t=out:st=1.5:d=0.5[b];[0][a][b][3]concat=n=4:v=1:a=0,format=yuv420p"
    src = [
        f"color=c=black:s=320x180:r={FPS}:d=1",
        f"testsrc2=s=320x180:r={FPS}:d=2",
        f"smptebars=s=320x180:r={FPS}:d=2",
        f"color=c=black:s=320x180:r={FPS}:d=1",
    ]
    argv = ["ffmpeg", "-v", "error", "-y"]
    for s in src:
        argv += ["-f", "lavfi", "-i", s]
    argv += ["-filter_complex", graph, "-c:v", "libx264", "-g", "1", str(out)]
    subprocess.run(argv, check=True)
    return out


def test_real_clip_edges_within_one_frame(clip):
    e = detect(clip, 0.0, 6.0)
    assert any(abs(end - 1.0) <= 1 / FPS for _, end in e.blacks)
    assert any(abs(c - 3.0) <= 1 / FPS for c in e.cuts)
    assert any(4.5 <= start <= 5.0 + 1 / FPS for start, _ in e.blacks)


def test_real_clip_window_excludes_outside_edges(clip):
    e = detect(clip, 2.0, 4.0)
    assert e.blacks == ()
    assert any(abs(c - 3.0) <= 1 / FPS for c in e.cuts)
```

- [ ] **Step 2: Run to verify they fail.**

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/edges.py`:
```python
"""Fades, black frames and hard cuts from ffmpeg, only in windows around predicted borders (spec: edges)."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .table import SegmentError

_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_CUT = re.compile(r"lavfi\.scd\.time[=:]\s*([\d.]+)")
FILTERS = "blackdetect=d=0.03:pix_th=0.10,scdet=threshold=10,metadata=mode=print:key=lavfi.scd.time"


@dataclass(frozen=True)
class Edges:
    blacks: tuple[tuple[float, float], ...]  # (black_start, black_end)
    cuts: tuple[float, ...]


def parse(stderr: str, offset: float) -> Edges:
    blacks = tuple(
        (round(offset + float(a), 3), round(offset + float(b), 3))
        for a, b in _BLACK.findall(stderr)
    )
    cuts = tuple(sorted({round(offset + float(t), 3) for t in _CUT.findall(stderr)}))
    return Edges(blacks, cuts)


def detect(video: Path, lo: float, hi: float, run=subprocess.run) -> Edges:
    lo = max(0.0, lo)
    if hi <= lo:
        return Edges((), ())
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-ss",
        f"{lo:.3f}",
        "-t",
        f"{hi - lo:.3f}",
        "-i",
        str(video),
        "-an",
        "-vf",
        FILTERS,
        "-f",
        "null",
        "-",
    ]
    p = run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise SegmentError(f"ffmpeg could not read {Path(video).name} at {lo:.1f}-{hi:.1f} s")
    return parse(p.stderr, lo)


def duration(video: Path, run=subprocess.run) -> float:
    argv = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=nw=1:nk=1",
        str(video),
    ]
    p = run(argv, capture_output=True, text=True)
    try:
        return float(p.stdout.strip())
    except ValueError as e:
        raise SegmentError(f"ffprobe could not read the length of {Path(video).name}") from e
```
If `test_real_clip_*` fails because this ffmpeg prints scdet lines differently, adjust `_CUT` and the `STDERR`
sample to the real format (keep both tests in step); do not loosen the 1-frame tolerance.

- [ ] **Step 4: Run to verify they pass** (the two real-clip tests run locally; CI may skip them).
  Mutation: `round(offset + float(b), 3)` → `round(float(b), 3)` → expect `CAUGHT`.
- [ ] **Step 5: Commit** `feat(segmenter): fades and cuts from ffmpeg in windows`

---

### Task 5: The border rule, confidence and scene ids

**Files:**
- Create: `segmenter/src/fleet_segment/borders.py`, `segmenter/tests/test_borders.py`

**Interfaces:**
- Consumes: `Scene`, `Line` (Task 1); `Match`, `GOOD` (Task 3); `Edges` (Task 4).
- Produces: `Calibration(fps: float, delay: float, fallback: bool)`; `EdgesFn = Callable[[float, float], Edges]`;
  `place(scene: Scene, matches: list[Match], cal: Calibration, edges: EdgesFn) -> dict | None` (None when no
  match); `place_missing(scene: Scene, prev_end: float | None, next_start: float | None) -> dict`;
  `mark_overlaps(entries: list[dict]) -> None` (story order, in place);
  `assign_ids(chapter: str, events: list[str], known: dict[str, str]) -> dict[str, str]`;
  `map_blank(blank: list[dict], first_times: dict[str, float], known: dict[str, str]) -> list[str]` (adds to
  `known`, returns notes). Entry dict keys: `event, kind, start, end, confidence, reasons, cuts, events, explain`.

- [ ] **Step 1: Write the failing tests** — `segmenter/tests/test_borders.py`:
```python
from fleet_segment.align import Match
from fleet_segment.borders import (
    Calibration,
    assign_ids,
    map_blank,
    mark_overlaps,
    place,
    place_missing,
)
from fleet_segment.edges import Edges
from fleet_segment.table import Line, Scene

CAL = Calibration(fps=30.0, delay=0.1, fallback=False)


def edges(blacks=(), cuts=()):
    def fn(lo, hi):
        return Edges(
            tuple(b for b in blacks if lo <= b[0] <= hi or lo <= b[1] <= hi),
            tuple(c for c in cuts if lo <= c <= hi),
        )

    return fn


def evt_scene(n=2):
    lines = (Line("e", 1, "x", 60), Line("e", 3, "y", 90), Line("e", 5, "z", 100))[:n]
    return Scene("e", "evt", lines, 150)


def matches(scene, score=0.9):
    # first line heard at 12.1 s, last line ends at 20.0 s
    times = [(12.1, 14.0), (18.0, 20.0), (21.0, 22.0)]
    return [Match(line, a, b, score) for line, (a, b) in zip(scene.lines, times)]


def test_start_is_predicted_then_snapped_and_end_takes_the_fade():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(blacks=[(23.0, 24.0)], cuts=[9.95]))
    # predicted = 12.1 - 60/30 - 0.1 = 10.0; snapped to the cut at 9.95
    assert e["start"] == 9.95
    assert e["end"] == 23.0  # tail = (150-90)/30 = 2 s; window 20.0..26.0; the fade starts at 23.0
    assert e["confidence"] == "high"
    assert "start = first line − 2.10 s (EVT), snapped -0.05 s to a cut" in e["reasons"]
    assert e["explain"]["start"] == {
        "anchor": 12.1,
        "offset": -2.0,
        "delay": 0.1,
        "predicted": 10.0,
        "snapped": 9.95,
        "edge": "cut",
    }
    assert e["explain"]["end"] == {"from": 20.0, "to": 26.0, "edge": "fade", "at": 23.0}


def test_end_prefers_a_fade_over_an_earlier_cut():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(blacks=[(24.0, 25.0)], cuts=[9.95, 22.5]))
    assert e["end"] == 24.0


def test_no_fade_takes_the_first_cut_after_the_tail_and_is_low():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(cuts=[9.95, 21.0, 22.5]))
    assert e["end"] == 22.5  # 21.0 is before the tail ends at 22.0
    assert e["confidence"] == "low"
    assert "end: no fade within 6 s; took the cut at +0.50 s" in e["reasons"]


def test_no_edge_at_all():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges())
    assert (e["start"], e["end"]) == (10.0, 22.0)
    assert e["confidence"] == "low"
    assert "start: no fade or cut within 1 s of the EVT prediction" in e["reasons"]
    assert "end: no fade or cut after the last line" in e["reasons"]


def test_few_lines_aligned_is_low():
    s = evt_scene(3)
    ms = matches(s)
    ms[1] = Match(ms[1].line, ms[1].start, ms[1].end, 0.45)
    ms[2] = Match(ms[2].line, ms[2].start, ms[2].end, 0.45)
    e = place(s, ms, CAL, edges(blacks=[(25.0, 26.0)], cuts=[9.95]))
    assert e["confidence"] == "low"
    assert "only 1 of 3 lines aligned well" in e["reasons"]


def test_failed_calibration_takes_the_last_edge_before_the_first_line():
    s = evt_scene()
    e = place(
        s, matches(s), Calibration(30.0, 0.0, True), edges(blacks=[(23.0, 24.0)], cuts=[5.0, 11.0])
    )
    assert e["start"] == 11.0
    assert e["confidence"] == "low"
    assert "calibration failed: start from the picture only" in e["reasons"]


def test_movie_borders_from_edges_around_its_lines():
    s = Scene("m", "movie", (Line("m", 1, "x", None), Line("m", 2, "y", None)), None)
    ms = [Match(s.lines[0], 50.0, 52.0, 0.9), Match(s.lines[1], 60.0, 62.0, 0.9)]
    e = place(s, ms, CAL, edges(blacks=[(46.0, 48.5), (63.0, 64.0)], cuts=[40.0]))
    assert (e["start"], e["end"]) == (48.5, 63.0)
    assert e["confidence"] == "high"


def test_no_match_returns_none():
    assert place(evt_scene(), [], CAL, edges()) is None


def test_not_found_between_neighbours():
    e = place_missing(evt_scene(), 50.0, 80.0)
    assert (e["start"], e["end"], e["confidence"]) == (50.0, 80.0, "low")
    assert e["reasons"] == ["not found by voice: placed between its neighbours"]


def test_not_found_at_the_chapter_edges_keeps_start_before_end():
    assert (
        place_missing(evt_scene(), 50.0, None)["start"],
        place_missing(evt_scene(), 50.0, None)["end"],
    ) == (50.0, 51.0)
    e = place_missing(evt_scene(), None, None)
    assert 0 <= e["start"] < e["end"]
    e = place_missing(evt_scene(), 80.0, 70.0)  # neighbours overlap
    assert e["start"] < e["end"]


def test_cuts_inside_the_scene_are_listed():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(blacks=[(23.0, 24.0)], cuts=[9.95, 15.0, 30.0]))
    assert e["cuts"] == [15.0]
    assert e["events"] == []


def test_mark_overlaps():
    a = {"start": 10.0, "end": 30.0, "confidence": "high", "reasons": []}
    b = {"start": 29.0, "end": 40.0, "confidence": "high", "reasons": []}
    mark_overlaps([a, b])
    assert a["confidence"] == "high"
    assert b["confidence"] == "low"
    assert "overlaps the previous scene by 1.00 s" in b["reasons"]


def test_assign_ids_keeps_known_and_numbers_new_in_story_order():
    ids = assign_ids("ch1", ["e1", "e2", "e3", "e4"], {"e3": "ch1-s002", "e1": "ch1-s001"})
    assert ids == {"e1": "ch1-s001", "e2": "ch1-s003", "e3": "ch1-s002", "e4": "ch1-s004"}


def test_map_blank_takes_the_earliest_event_inside_and_reports_the_rest():
    known = {}
    notes = map_blank(
        [{"scene": "ch1-s001", "start": 273.0, "end": 436.0}],
        {"e4": 290.0, "e5": 400.0, "e7": 800.0},
        known,
    )
    assert known == {"e4": "ch1-s001"}
    assert notes == ["ch1-s001: also contains e5; mapped to e4"]


def test_map_blank_with_nothing_inside():
    known = {}
    notes = map_blank([{"scene": "ch1-s009", "start": 1.0, "end": 2.0}], {"e4": 290.0}, known)
    assert known == {}
    assert notes == ["ch1-s009: no aligned scene inside its borders; not carried over"]
```

- [ ] **Step 2: Run to verify they fail.**

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/borders.py`:
```python
"""Approach A's border rule (spec: The border rule): voice anchors, EVT offsets, snapped to the picture."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .align import GOOD, Match
from .edges import Edges
from .table import Scene

START_SNAP = 1.0
END_EXTRA = 4.0
MOVIE_WINDOW = 3.0
FALLBACK_WINDOW = 10.0
ALIGNED_SHARE = 0.6

EdgesFn = Callable[[float, float], Edges]


@dataclass(frozen=True)
class Calibration:
    fps: float
    delay: float
    fallback: bool  # True: starts come from the picture only (approach B), every EVT scene is low


def _r(x: float) -> float:
    return round(x, 3)


def _entry(
    scene: Scene, start: float, end: float, high: bool, reasons: list[str], cuts, explain: dict
) -> dict:
    return {
        "event": scene.event,
        "kind": scene.kind,
        "start": _r(start),
        "end": _r(end),
        "confidence": "high" if high else "low",
        "reasons": reasons,
        "cuts": [_r(c) for c in cuts if start < c < end],
        "events": [],
        "explain": explain,
    }


def _last_edge_before(t: float, window: float, edges: EdgesFn) -> tuple[float, str] | None:
    e = edges(t - window, t)
    cands = [(b, "fade") for _, b in e.blacks if b <= t] + [(c, "cut") for c in e.cuts if c <= t]
    return max(cands) if cands else None


def place(scene: Scene, matches: list[Match], cal: Calibration, edges: EdgesFn) -> dict | None:
    if not matches:
        return None
    reasons: list[str] = []
    explain: dict = {}
    first, last = matches[0], matches[-1]
    anchor = next((m for m in matches if m.score >= GOOD and m.line.frame is not None), None)
    evt = scene.kind == "evt"

    if evt and anchor is not None and not cal.fallback:
        offset = anchor.line.frame / cal.fps
        predicted = anchor.start - offset - cal.delay
        e = edges(predicted - START_SNAP, predicted + START_SNAP)
        cands = [(b, "fade") for _, b in e.blacks] + [(c, "cut") for c in e.cuts]
        if cands:
            start, kind = min(cands, key=lambda c: (abs(c[0] - predicted), c[0]))
            reasons.append(
                f"start = first line − {offset + cal.delay:.2f} s (EVT), snapped {start - predicted:+.2f} s to a {kind}"
            )
            start_ok = True
        else:
            start, kind, start_ok = predicted, "none", False
            reasons.append("start: no fade or cut within 1 s of the EVT prediction")
        explain["start"] = {
            "anchor": _r(anchor.start),
            "offset": _r(-offset),
            "delay": _r(cal.delay),
            "predicted": _r(predicted),
            "snapped": _r(start),
            "edge": kind,
        }
    else:
        if evt and cal.fallback:
            reasons.append("calibration failed: start from the picture only")
        elif evt:
            reasons.append("start: no line aligned well enough to anchor the EVT offset")
        window = MOVIE_WINDOW if not evt else FALLBACK_WINDOW
        hit = _last_edge_before(first.start, window, edges)
        if hit:
            start, kind = hit
            start_ok = not evt
            reasons.append(
                f"start: the last {kind} before the first line ({start - first.start:+.2f} s)"
            )
        else:
            start, kind, start_ok = first.start, "none", False
            reasons.append(f"start: no fade or cut within {window:.0f} s before the first line")
        explain["start"] = {"anchor": _r(first.start), "snapped": _r(start), "edge": kind}

    tail = 0.0
    if evt and scene.last_frame is not None and last.line.frame is not None:
        tail = max(0.0, (scene.last_frame - last.line.frame) / cal.fps)
    lo, tail_end = last.end, last.end + tail
    hi = tail_end + (END_EXTRA if evt else MOVIE_WINDOW)
    e = edges(lo, hi)
    fades = sorted(b for b, _ in e.blacks if lo <= b <= hi)
    if fades:
        end, end_kind = fades[0], "fade"
    else:
        cuts = sorted(c for c in e.cuts if tail_end <= c <= hi)
        if cuts:
            end, end_kind = cuts[0], "cut"
            reasons.append(
                f"end: no fade within {hi - lo:.0f} s; took the cut at {end - tail_end:+.2f} s"
            )
        else:
            end, end_kind = tail_end, "none"
            reasons.append("end: no fade or cut after the last line")
    explain["end"] = {"from": _r(lo), "to": _r(hi), "edge": end_kind, "at": _r(end)}

    if end <= start:
        end = start + 1.0
        start_ok = False
        reasons.append("end was before start; set to start + 1 s")

    good = sum(1 for m in matches if m.score >= GOOD)
    share_ok = good / len(scene.lines) >= ALIGNED_SHARE if scene.lines else False
    if not share_ok:
        reasons.append(f"only {good} of {len(scene.lines)} lines aligned well")
    high = share_ok and start_ok and end_kind == "fade"
    cuts = edges(start, end).cuts
    return _entry(scene, start, end, high, reasons, cuts, explain)


def place_missing(scene: Scene, prev_end: float | None, next_start: float | None) -> dict:
    start = prev_end if prev_end is not None else 0.0
    end = next_start if next_start is not None and next_start > start else start + 1.0
    return _entry(
        scene, start, end, False, ["not found by voice: placed between its neighbours"], [], {}
    )


def mark_overlaps(entries: list[dict]) -> None:
    for prev, cur in zip(entries, entries[1:]):
        gap = prev["end"] - cur["start"]
        if gap > 0:
            cur["confidence"] = "low"
            cur["reasons"].append(f"overlaps the previous scene by {gap:.2f} s")


def assign_ids(chapter: str, events: list[str], known: dict[str, str]) -> dict[str, str]:
    ids = dict(known)
    pattern = re.compile(rf"{re.escape(chapter)}-s(\d{{3}})")
    n = max((int(m.group(1)) for v in ids.values() if (m := pattern.fullmatch(v))), default=0)
    for ev in events:
        if ev not in ids:
            n += 1
            ids[ev] = f"{chapter}-s{n:03d}"
    return ids


def map_blank(blank: list[dict], first_times: dict[str, float], known: dict[str, str]) -> list[str]:
    notes = []
    for b in blank:
        if b["scene"] in known.values():
            continue
        inside = sorted(
            (t, ev)
            for ev, t in first_times.items()
            if b["start"] <= t <= b["end"] and ev not in known
        )
        if not inside:
            notes.append(f"{b['scene']}: no aligned scene inside its borders; not carried over")
            continue
        known[inside[0][1]] = b["scene"]
        if len(inside) > 1:
            notes.append(
                f"{b['scene']}: also contains {', '.join(ev for _, ev in inside[1:])}; mapped to {inside[0][1]}"
            )
    return notes
```

- [ ] **Step 4: Run to verify they pass.** Mutations (each expect `CAUGHT`):
  `predicted = anchor.start - offset - cal.delay` → `predicted = anchor.start - offset`;
  `fades = sorted(` → `fades = [] and sorted(`; `high = share_ok and start_ok and end_kind == "fade"` →
  `high = share_ok and start_ok`; `if gap > 0:` → `if gap > 5:`.
- [ ] **Step 5: Commit** `feat(segmenter): the border rule, confidence and stable scene ids`

---

### Task 6: Calibration

**Files:**
- Create: `segmenter/src/fleet_segment/calibrate.py`, `segmenter/tests/test_calibrate.py`

**Interfaces:**
- Consumes: `Calibration` (Task 5), `Match`, `GOOD` (Task 3), `SegmentError` (Task 1).
- Produces: `FPS_CHOICES = (30.0, 60.0)`; `Sample(scene: str, anchor: float, frame: int, start: float)`;
  `fit(samples: list[Sample]) -> tuple[Calibration, dict[str, float], list[str]]` (calibration, residual per scene in
  seconds, notes); `samples_from(confirmed: list[dict], events_by_scene: dict[str, str], matches_by_event:
  dict[str, list[Match]]) -> list[Sample]`.

- [ ] **Step 1: Write the failing tests** — `segmenter/tests/test_calibrate.py`:
```python
import pytest

from fleet_segment.align import Match
from fleet_segment.calibrate import Sample, fit, samples_from
from fleet_segment.table import Line, SegmentError


def synth(fps, delay, frames, starts):
    return [
        Sample(f"s{i}", start + f / fps + delay, f, start)
        for i, (f, start) in enumerate(zip(frames, starts))
    ]


@pytest.mark.parametrize("fps", [30.0, 60.0])
def test_recovers_fps_and_delay(fps):
    cal, res, notes = fit(synth(fps, 0.2, [60, 150], [100.0, 500.0]))
    assert (cal.fps, cal.delay, cal.fallback) == (fps, 0.2, False)
    assert all(abs(v) < 0.001 for v in res.values())
    assert notes == []


def test_one_sample_picks_the_smaller_delay_and_says_so():
    cal, _, notes = fit(synth(30.0, 0.1, [75], [779.0]))
    assert cal.fps == 30.0 and cal.delay == 0.1
    assert notes == [
        "one sample cannot test the frame rate; chose the one with the smaller voice delay"
    ]


def test_large_residual_falls_back():
    samples = [Sample("a", 102.0, 60, 100.0), Sample("b", 503.5, 60, 500.0)]
    cal, res, _ = fit(samples)
    assert cal.fallback is True
    assert max(abs(v) for v in res.values()) > 0.5


def test_implausible_delay_falls_back():
    cal, _, _ = fit(synth(30.0, 3.0, [60, 150], [100.0, 500.0]))
    assert cal.fallback is True


def test_no_samples():
    with pytest.raises(SegmentError, match="confirm"):
        fit([])


def test_samples_use_the_first_well_aligned_line_with_a_frame():
    line1, line2 = Line("e7", 1, "x", 75), Line("e7", 2, "y", 120)
    ms = {"e7": [Match(line1, 781.0, 783.0, 0.5), Match(line2, 785.0, 786.0, 0.9)]}
    confirmed = [
        {"scene": "ch1-s002", "event": "e7", "start": 779.333, "end": 841.584},
        {"scene": "ch1-s001", "event": "", "start": 273.0, "end": 436.0},
    ]
    got = samples_from(confirmed, {"ch1-s002": "e7"}, ms)
    assert got == [Sample("ch1-s002", 785.0, 120, 779.333)]
```

- [ ] **Step 2: Run to verify they fail.**

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/calibrate.py`:
```python
"""Fit the EVT frame rate and the voice delay on the borders the maintainer confirmed (spec: Calibration)."""

from __future__ import annotations

from dataclasses import dataclass

from .align import GOOD, Match
from .borders import Calibration
from .table import SegmentError

FPS_CHOICES = (30.0, 60.0)
MAX_RESIDUAL = 0.5
MAX_DELAY = 1.0


@dataclass(frozen=True)
class Sample:
    scene: str
    anchor: float  # voice onset of the first well-aligned line with an EVT frame
    frame: int  # that line's EVT start frame
    start: float  # the confirmed start


def fit(samples: list[Sample]) -> tuple[Calibration, dict[str, float], list[str]]:
    if not samples:
        raise SegmentError(
            "no confirmed EVT scene has a well-aligned voiced line: confirm one in fleet-review first"
        )
    options = []
    for fps in FPS_CHOICES:
        delay = sum(s.anchor - s.frame / fps - s.start for s in samples) / len(samples)
        res = {s.scene: s.anchor - s.frame / fps - delay - s.start for s in samples}
        worst = max(abs(v) for v in res.values())
        options.append((round(worst, 2), abs(delay), fps, delay, res))
    worst, _, fps, delay, res = min(options)
    notes = []
    if len(samples) < 2:
        notes.append(
            "one sample cannot test the frame rate; chose the one with the smaller voice delay"
        )
    fallback = worst > MAX_RESIDUAL or abs(delay) > MAX_DELAY
    return (
        Calibration(fps, round(delay, 3), fallback),
        {k: round(v, 3) for k, v in res.items()},
        notes,
    )


def samples_from(
    confirmed: list[dict], events_by_scene: dict[str, str], matches_by_event: dict[str, list[Match]]
) -> list[Sample]:
    out = []
    for c in confirmed:
        event = c.get("event") or events_by_scene.get(c["scene"], "")
        anchor = next(
            (
                m
                for m in matches_by_event.get(event, [])
                if m.score >= GOOD and m.line.frame is not None
            ),
            None,
        )
        if anchor is not None:
            out.append(Sample(c["scene"], anchor.start, anchor.line.frame, float(c["start"])))
    return out
```

- [ ] **Step 4: Run to verify they pass.** Mutation: `fallback = worst > MAX_RESIDUAL or abs(delay) > MAX_DELAY` →
  `fallback = worst > MAX_RESIDUAL` → expect `CAUGHT`.
- [ ] **Step 5: Commit** `feat(segmenter): calibrate the EVT frame rate and voice delay`

---

### Task 7: The alignment plot

**Files:**
- Create: `segmenter/src/fleet_segment/plot.py`, `segmenter/tests/test_plot.py`

**Interfaces:**
- Consumes: `Match`, `GOOD` (Task 3).
- Produces: `svg(scenes: list[dict], matches: list[Match]) -> str` (`scenes` are borders.json entries with `scene`,
  `start`, `end`).

- [ ] **Step 1: Write the failing test** — `segmenter/tests/test_plot.py`:
```python
import xml.etree.ElementTree as ET

from fleet_segment.align import Match
from fleet_segment.plot import svg
from fleet_segment.table import Line

NS = "{http://www.w3.org/2000/svg}"


def test_one_dot_per_line_bands_per_scene_and_no_line_text():
    lines = [Line("e", i, f"SECRET LINE {i}", 10 * i) for i in range(1, 4)]
    ms = [
        Match(line, 100.0 + 5 * i, 102.0 + 5 * i, 0.9 if i < 3 else 0.5)
        for i, line in enumerate(lines, 1)
    ]
    scenes = [{"scene": "ch1-s001", "start": 98.0, "end": 120.0}]
    out = svg(scenes, ms)
    root = ET.fromstring(out)
    assert len(root.findall(f".//{NS}circle")) == 3
    assert len(root.findall(f".//{NS}rect[@class='scene']")) == 1
    assert "SECRET" not in out
    assert "ch1-s001" in out


def test_empty_input_is_still_a_valid_svg():
    ET.fromstring(svg([], []))
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/plot.py`:
```python
"""A dot plot of the alignment: story order against video time. No line text, so it can leave the PC."""

from __future__ import annotations

from html import escape

from .align import GOOD, Match

W, H, PAD = 1200, 600, 40


def svg(scenes: list[dict], matches: list[Match]) -> str:
    times = [s["start"] for s in scenes] + [s["end"] for s in scenes] + [m.start for m in matches]
    t0, t1 = (min(times) - 5, max(times) + 5) if times else (0.0, 1.0)
    n = max(len(matches), 1)

    def x(t: float) -> float:
        return PAD + (t - t0) / (t1 - t0) * (W - 2 * PAD)

    def y(i: int) -> float:
        return H - PAD - i / n * (H - 2 * PAD)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="sans-serif" font-size="11">',
        "<style>.scene{fill:#f2794a;opacity:.12}.border{stroke:#b83a14}.good{fill:#1f1b16}.weak{fill:#a59d8f}</style>",
        f'<rect width="{W}" height="{H}" fill="#fbf8f1"/>',
    ]
    for s in scenes:
        a, b = x(s["start"]), x(s["end"])
        parts.append(
            f'<rect class="scene" x="{a:.1f}" y="{PAD}" width="{max(b - a, 1):.1f}" height="{H - 2 * PAD}"/>'
        )
        parts.append(f'<line class="border" x1="{a:.1f}" x2="{a:.1f}" y1="{PAD}" y2="{H - PAD}"/>')
        parts.append(f'<line class="border" x1="{b:.1f}" x2="{b:.1f}" y1="{PAD}" y2="{H - PAD}"/>')
        parts.append(f'<text x="{a + 3:.1f}" y="{PAD - 6}">{escape(s["scene"])}</text>')
    for i, m in enumerate(matches, 1):
        cls = "good" if m.score >= GOOD else "weak"
        parts.append(f'<circle class="{cls}" cx="{x(m.start):.1f}" cy="{y(i):.1f}" r="3"/>')
    parts.append(
        f'<text x="{PAD}" y="{H - 12}">{t0:.0f} s</text><text x="{W - PAD}" y="{H - 12}" text-anchor="end">{t1:.0f} s</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)
```

- [ ] **Step 4: Run to verify it passes.**
- [ ] **Step 5: Commit** `feat(segmenter): alignment dot plot (no text)`

---

### Task 8: Pipeline and CLI

**Files:**
- Create: `segmenter/src/fleet_segment/pipeline.py`, `segmenter/src/fleet_segment/cli.py`,
  `segmenter/tests/test_pipeline.py`, `segmenter/tests/test_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `Job(data: Path, chapter: str, source: Path, table: Path, start_at: float = 0.0, max_hours: float = 6.0,
  model: str = "small")`; `Tools(transcriber, edges, duration, sha256, producer: str)` where `edges(video, lo, hi) ->
  Edges`, `duration(video) -> float`, `sha256(path) -> str`; `calibrate(job, tools) -> dict`;
  `run(job, tools, plot: bool = False) -> dict`; `main(argv: list[str] | None = None) -> int`.

- [ ] **Step 1: Write the failing tests** — `segmenter/tests/test_pipeline.py`:
```python
import json

import pytest

from fleet_segment.edges import Edges
from fleet_segment.pipeline import Job, Tools, calibrate, run
from fleet_segment.table import SegmentError
from fleet_segment.transcribe import Segment

# Chapter: movie e01_001_001 (2 lines) heard at 100-110 s; evt e01_004_001 (2 voiced lines) at 700-720 s.
HEARD = {
    0.0: [
        Segment(100.0, 103.0, "the lantern is lit"),
        Segment(106.0, 110.0, "nobody answers the bell"),
    ],
    600.0: [
        Segment(700.0, 703.0, "hold the gate until dawn"),
        Segment(711.0, 714.0, "the river is rising fast"),
    ],
}


def make_tools(calls, length=3600.0, heard=HEARD):
    def transcriber(source, start, chunk):
        calls.append(start)
        return heard.get(start, [])

    def edges(video, lo, hi):
        blacks = [(95.0, 98.0), (111.0, 113.0), (720.0, 722.0)]
        cuts = [697.95]
        return Edges(
            tuple(b for b in blacks if lo <= b[0] <= hi or lo <= b[1] <= hi),
            tuple(c for c in cuts if lo <= c <= hi),
        )

    return Tools(transcriber, edges, lambda v: length, lambda p: "ab" * 32, "segmenter@test")


@pytest.fixture
def job(tmp_path, make_table):
    (tmp_path / "data" / "ch1").mkdir(parents=True)
    (tmp_path / "data" / "v.mkv").write_bytes(b"x")
    return Job(tmp_path / "data", "ch1", tmp_path / "data" / "v.mkv", make_table())


def write_calibration(job, fps=30.0, delay=0.0, fallback=False):
    (job.data / "ch1" / "calibration.json").write_text(
        json.dumps({"fps": fps, "delay": delay, "fallback": fallback})
    )


def test_run_writes_the_contract_and_no_text(job):
    write_calibration(job)
    report = run(job, make_tools([]), plot=True)
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    assert (
        doc["chapter"] == "ch1" and doc["producer"] == "segmenter@test" and doc["source"] == "v.mkv"
    )
    assert doc["source_sha256"] == "ab" * 32
    assert [s["event"] for s in doc["scenes"]] == ["e01_001_001", "e01_004_001"]
    assert [s["scene"] for s in doc["scenes"]] == ["ch1-s001", "ch1-s002"]
    for s in doc["scenes"]:
        assert 0 <= s["start"] < s["end"]
        assert set(s) >= {
            "scene",
            "event",
            "kind",
            "start",
            "end",
            "confidence",
            "reasons",
            "cuts",
            "events",
        }
    evt = doc["scenes"][1]
    assert evt["start"] == 697.95  # 700 - 60/30 = 698.0, snapped to the cut
    lines = (job.data / "ch1" / "lines.json").read_text(encoding="utf-8")
    svg = (job.data / "ch1" / "alignment.svg").read_text(encoding="utf-8")
    for text in ("lantern", "gate", "river"):
        assert text not in lines and text not in svg
    assert report["scenes"] == 2 and report["not_found"] == []


def test_rerun_is_byte_identical(job):
    write_calibration(job)
    run(job, make_tools([]))
    first = (job.data / "ch1" / "borders.json").read_bytes()
    run(job, make_tools([]))
    assert (job.data / "ch1" / "borders.json").read_bytes() == first


def test_transcribes_until_the_last_scene_plus_one_chunk(job):
    write_calibration(job)
    calls = []
    run(job, make_tools(calls))
    assert calls == [0.0, 600.0, 1200.0]


def test_stops_at_video_end(job):
    write_calibration(job)
    calls = []
    report = run(job, make_tools(calls, length=650.0, heard={0.0: HEARD[0.0]}))
    assert calls == [0.0, 600.0]
    assert report["not_found"] == ["e01_004_001"]


def test_existing_ids_are_kept(job):
    write_calibration(job)
    (job.data / "ch1" / "borders.confirmed.json").write_text(
        json.dumps(
            {
                "chapter": "ch1",
                "scenes": [
                    {"scene": "ch1-s007", "event": "e01_004_001", "start": 697.0, "end": 720.0}
                ],
            }
        )
    )
    run(job, make_tools([]))
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    assert [s["scene"] for s in doc["scenes"]] == ["ch1-s008", "ch1-s007"]


def test_run_without_calibration_refuses(job):
    with pytest.raises(SegmentError, match="calibrate"):
        run(job, make_tools([]))


def test_calibrate_writes_calibration(job):
    (job.data / "ch1" / "borders.confirmed.json").write_text(
        json.dumps(
            {
                "chapter": "ch1",
                "scenes": [
                    {"scene": "ch1-s002", "event": "e01_004_001", "start": 697.95, "end": 720.0}
                ],
            }
        )
    )
    report = calibrate(job, make_tools([]))
    cal = json.loads((job.data / "ch1" / "calibration.json").read_text(encoding="utf-8"))
    assert cal["fps"] == 30.0 and abs(cal["delay"] - 0.05) < 0.001 and cal["fallback"] is False
    assert report["samples"] == 1


def test_calibrate_without_confirmed_borders_refuses(job):
    with pytest.raises(SegmentError, match="borders.confirmed.json"):
        calibrate(job, make_tools([]))
```

`segmenter/tests/test_cli.py`:
```python
from fleet_segment import cli


def test_bad_input_exits_2_with_one_sentence(tmp_path, capsys):
    code = cli.main(
        [
            "run",
            "--data",
            str(tmp_path),
            "--chapter",
            "ch1",
            "--source",
            str(tmp_path / "missing.mkv"),
            "--table",
            str(tmp_path),
        ]
    )
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("fleet-segment: ") and err.count("\n") == 1


def test_bad_chapter_exits_2(tmp_path, capsys):
    (tmp_path / "v.mkv").write_bytes(b"x")
    code = cli.main(
        [
            "calibrate",
            "--data",
            str(tmp_path),
            "--chapter",
            "one",
            "--source",
            str(tmp_path / "v.mkv"),
            "--table",
            str(tmp_path),
        ]
    )
    assert code == 2
```

- [ ] **Step 2: Run to verify they fail.**

- [ ] **Step 3: Implement** `segmenter/src/fleet_segment/pipeline.py`:
```python
"""Wiring: transcribe, align, place, write (spec: Commands, Reruns and fleet-review)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .align import GOOD, Match, align
from .borders import Calibration, assign_ids, map_blank, mark_overlaps, place, place_missing
from .calibrate import fit, samples_from
from .edges import Edges
from .plot import svg
from .table import Scene, SegmentError, load_chapter, write_atomic
from .transcribe import CHUNK, Segment, Transcriber, cache_key, cached_chunk


@dataclass(frozen=True)
class Job:
    data: Path
    chapter: str
    source: Path
    table: Path
    start_at: float = 0.0
    max_hours: float = 6.0
    model: str = "small"


@dataclass(frozen=True)
class Tools:
    transcriber: Transcriber
    edges: Callable[[Path, float, float], Edges]
    duration: Callable[[Path], float]
    sha256: Callable[[Path], str]
    producer: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SegmentError(f"{path.name} is not valid JSON") from e


def _dump(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False) + "\n"


def _hear(job: Job, tools: Tools, scenes: list[Scene], sha: str) -> tuple[list[Match], float]:
    if not job.source.is_file():
        raise SegmentError(f"the video {job.source.name} does not exist")
    lines = [line for s in scenes for line in s.lines]
    target = next((s.event for s in reversed(scenes) if s.lines), None)
    end = min(job.start_at + job.max_hours * 3600, tools.duration(job.source))
    key = cache_key(sha, job.model)
    segments: list[Segment] = []
    t, stop_after = job.start_at, None
    while t < end and (stop_after is None or t < stop_after):
        segments += cached_chunk(job.data / "transcript", key, t, tools.transcriber, job.source)
        t += CHUNK
        if (
            stop_after is None
            and target
            and any(m.line.event == target and m.score >= GOOD for m in align(lines, segments))
        ):
            stop_after = t + CHUNK
    return align(lines, segments), (t - job.start_at) / 60


def _by_event(matches: list[Match]) -> dict[str, list[Match]]:
    out: dict[str, list[Match]] = {}
    for m in matches:
        out.setdefault(m.line.event, []).append(m)
    return out


def _known(chapter_dir: Path) -> tuple[dict[str, str], list[dict]]:
    known: dict[str, str] = {}
    blank: list[dict] = []
    for name in ("borders.confirmed.json", "borders.json"):
        doc = _read_json(chapter_dir / name)
        for s in (doc or {}).get("scenes", []):
            if s.get("event"):
                known.setdefault(s["event"], s["scene"])
            elif s["scene"] not in [b["scene"] for b in blank]:
                blank.append(
                    {"scene": s["scene"], "start": float(s["start"]), "end": float(s["end"])}
                )
    return known, blank


def calibrate(job: Job, tools: Tools) -> dict:
    chapter_dir = job.data / job.chapter
    confirmed = _read_json(chapter_dir / "borders.confirmed.json")
    if not confirmed or not confirmed.get("scenes"):
        raise SegmentError(
            f"no {job.chapter}/borders.confirmed.json: confirm scenes and run fleet-review export first"
        )
    scenes = load_chapter(job.table, job.chapter)
    sha = tools.sha256(job.source) if job.source.is_file() else ""
    matches, minutes = _hear(job, tools, scenes, sha)
    by_event = _by_event(matches)
    known: dict[str, str] = {}
    notes = map_blank(
        [s for s in confirmed["scenes"] if not s.get("event")],
        {ev: ms[0].start for ev, ms in by_event.items()},
        known,
    )
    events_by_scene = {sid: ev for ev, sid in known.items()}
    cal, residuals, fit_notes = fit(samples_from(confirmed["scenes"], events_by_scene, by_event))
    write_atomic(
        chapter_dir / "calibration.json",
        _dump(
            {"fps": cal.fps, "delay": cal.delay, "fallback": cal.fallback, "residuals": residuals}
        ),
    )
    return {
        "samples": len(residuals),
        "fps": cal.fps,
        "delay_s": cal.delay,
        "fallback": cal.fallback,
        "residual_ms": {k: round(v * 1000) for k, v in residuals.items()},
        "minutes_transcribed": round(minutes, 1),
        "notes": notes + fit_notes,
    }


def run(job: Job, tools: Tools, plot: bool = False) -> dict:
    chapter_dir = job.data / job.chapter
    raw = _read_json(chapter_dir / "calibration.json")
    if raw is None:
        raise SegmentError(f"no {job.chapter}/calibration.json: run fleet-segment calibrate first")
    cal = Calibration(float(raw["fps"]), float(raw["delay"]), bool(raw["fallback"]))
    scenes = load_chapter(job.table, job.chapter)
    sha = tools.sha256(job.source) if job.source.is_file() else ""
    matches, minutes = _hear(job, tools, scenes, sha)
    by_event = _by_event(matches)
    known, blank = _known(chapter_dir)
    notes = map_blank(blank, {ev: ms[0].start for ev, ms in by_event.items()}, known)
    ids = assign_ids(job.chapter, [s.event for s in scenes], known)

    def edges(lo: float, hi: float) -> Edges:
        return tools.edges(job.source, lo, hi)

    placed: list[dict | None] = [place(s, by_event.get(s.event, []), cal, edges) for s in scenes]
    for i, s in enumerate(scenes):
        if placed[i] is None:
            prev_end = next((p["end"] for p in reversed(placed[:i]) if p is not None), None)
            next_start = next((p["start"] for p in placed[i + 1 :] if p is not None), None)
            placed[i] = place_missing(s, prev_end, next_start)
    entries = [{"scene": ids[s.event], **p} for s, p in zip(scenes, placed)]
    mark_overlaps(entries)
    doc = {
        "chapter": job.chapter,
        "source": job.source.name,
        "source_sha256": sha,
        "producer": tools.producer,
        "scenes": entries,
    }
    write_atomic(chapter_dir / "borders.json", _dump(doc))
    write_atomic(
        chapter_dir / "lines.json",
        _dump(
            {
                "chapter": job.chapter,
                "lines": [
                    {
                        "scene": ids[m.line.event],
                        "event": m.line.event,
                        "order": m.line.order,
                        "t": m.start,
                        "end": m.end,
                        "score": m.score,
                    }
                    for m in matches
                ],
            }
        ),
    )
    if plot:
        write_atomic(chapter_dir / "alignment.svg", svg(entries, matches))
    not_found = [
        s.event for s, e in zip(scenes, entries) if "not found by voice" in " ".join(e["reasons"])
    ]
    return {
        "scenes": len(entries),
        "high": sum(e["confidence"] == "high" for e in entries),
        "low": sum(e["confidence"] == "low" for e in entries),
        "lines_aligned": sum(m.score >= GOOD for m in matches),
        "lines": sum(len(s.lines) for s in scenes),
        "minutes_transcribed": round(minutes, 1),
        "not_found": not_found,
        "notes": notes,
    }
```
`not_found` holds event ids (codes, not text), which the CLI may print.

`segmenter/src/fleet_segment/cli.py`:
```python
"""fleet-segment calibrate | run. Prints counts and seconds only, never words from the game."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from .edges import detect, duration
from .pipeline import Job, Tools, calibrate, run, sha256_file
from .table import SegmentError
from .transcribe import whisper


def _producer() -> str:
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=True,
        )
        return f"segmenter@{p.stdout.strip()}"
    except (OSError, subprocess.CalledProcessError):
        return "segmenter@unknown"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fleet-segment")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("calibrate", "run"):
        p = sub.add_parser(name)
        p.add_argument("--data", type=Path, required=True)
        p.add_argument("--chapter", required=True)
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--table", type=Path, required=True)
        p.add_argument("--from", dest="start_at", type=float, default=0.0)
        p.add_argument("--max-hours", type=float, default=6.0)
        p.add_argument("--model", default="small")
        if name == "run":
            p.add_argument("--plot", action="store_true")
    a = ap.parse_args(argv)
    job = Job(a.data, a.chapter, a.source, a.table, a.start_at, a.max_hours, a.model)
    tools = Tools(whisper(a.model), detect, duration, sha256_file, _producer())
    t0 = time.monotonic()
    try:
        report = calibrate(job, tools) if a.cmd == "calibrate" else run(job, tools, plot=a.plot)
    except SegmentError as e:
        print(f"fleet-segment: {e}", file=sys.stderr)
        return 2
    report["runtime_s"] = round(time.monotonic() - t0, 1)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```
`test_bad_input_exits_2_*`: the table folder has no `script-table.jsonl`, so `load_chapter` raises first in `run`
only after the calibration check; the missing calibration raises → exit 2, one line. Both paths give one sentence.

- [ ] **Step 4: Run all segmenter tests** (`uv run --project segmenter pytest segmenter -q`). Mutations (expect
  `CAUGHT`): `stop_after = t + CHUNK` → `stop_after = t`; `known.setdefault(s["event"], s["scene"])` → `pass`.
- [ ] **Step 5: Commit** `feat(segmenter): calibrate and run commands`

---

### Task 9: Docs, CI audit, full check

**Files:**
- Modify: `docs/runbook.md` (new section "Segmenter: scene borders for a chapter", after the review app's section),
  `.github/workflows/ci.yml` (pip-audit loop: `for pkg in broker killswitch review segmenter worker`, and the step
  name), `segmenter/README.md`, `docs/adr/0048-…` (no status change).

- [ ] **Step 1: Runbook section** (When / Steps / Check), commands with placeholders only:
  1. In fleet-review: confirm borders, then `fleet-review export --data <footage folder>`.
  2. `uv sync --project segmenter --extra transcribe`
  3. `uv run --project segmenter fleet-segment calibrate --data <footage folder> --chapter ch1 --source <footage folder>\<video> --table <mod repo>\out\script-table`
  4. `uv run --project segmenter fleet-segment run ... --plot`, then review the queue in fleet-review.
  Note: the first run marks earlier confirmations stale once (fleet-review hashes each whole scene entry, and the
  entry changes from the manifest import's to the segmenter's); re-confirm them. Calibrate **before** the first run,
  because stale scenes leave `borders.confirmed.json`.
- [ ] **Step 2: CI** — edit the pip-audit loop and step name. Run the `infra-reviewer` agent in the foreground on
  the diff (CLAUDE.md rule for `.github/`) and fix what it finds.
- [ ] **Step 3: Full check** — `bash scripts/check.sh`; quote its summary line in the hand-back.
- [ ] **Step 4: Commit** `docs(segmenter): runbook and CI audit of the new lockfile`

---

### Task 10: Acceptance on the maintainer's PC (numbers only)

Not run by a subagent: the controller runs it with the maintainer, on the real footage folder.

- [ ] `fleet-review export` (borders.confirmed.json current), then `fleet-segment calibrate` → record fps, delay,
  residuals in ms, minutes transcribed, runtime.
- [ ] `fleet-segment run --plot` → record scenes placed, high/low, lines aligned, runtime; check ch1-s001 and ch1-s002
  against their confirmed borders (target ±2 frames = ±0.033 s at 60 fps); open `alignment.svg`.
- [ ] Maintainer reviews chapter 1 in fleet-review → the review score (confirmed as is / nudged and by how much /
  moved a lot).
- [ ] Learning-log entry with the numbers and the trade-offs that held or failed; update the spec's status; ADR 0048
  stays Proposed until the maintainer accepts it.
