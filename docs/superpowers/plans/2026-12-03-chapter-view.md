# Chapter View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One fleet-review page per chapter (`/chapter/{chapter}`) that shows every scene in its queue state, the
segmenter run's acceptance deltas against a ±2-frame band, and every matched line on one shared, drag-zoomable time
axis; clicking a line shows its script line, what was heard, its score and a frame.

**Architecture:** The segmenter writes two more files per run (`heard.json`, `report.json`). fleet-review gets a
small data module (`chapter.py`) that reads a chapter's optional run files and builds a text-free JSON payload, two
API routes (the chapter, one line), a server-rendered page shell, and `static/chapter.js`, which draws three SVG rows
by hand from the payload and fetches text one line at a time. The demo gains an invented run and table so the
browser check and the captures exercise everything.

**Tech Stack:** Python ≥ 3.11, FastAPI (review), stdlib only (segmenter), plain browser JavaScript and SVG (no
library), pytest, uv; Node 22+ with headless Microsoft Edge over CDP for `browser-check.mjs` and `capture.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-03-chapter-view-design.md` (binding) and
`docs/adr/0051-chapter-view-and-script-table-contract.md` (Accepted). Read both before Task 1.

## Global Constraints

- Routes, verbatim: `GET /chapter/{chapter}` (HTML; 404 unknown chapter), `GET /api/chapter/{chapter}` (JSON, no
  text), `GET /api/chapter/{chapter}/line/{event}/{order}` (`{event, order, scene, t, score, script, heard}`; 404 when
  no `lines.json` entry has that event and order). `{order}` is an int; `{event}` is a string matched against
  `lines.json` entries by lookup only, never joined onto a path. The scene page accepts `?at=<seconds>`, clamped into its window.
- Chapter payload keys, verbatim: `{chapter, duration, scenes: [{scene, kind, start, end, state, reason, confidence,
  cuts, events}], lines: [{scene, event, order, t, end, score}], acceptance: [...] or null, notes: [..]}`. Acceptance rows are
  `{scene, start_frames, end_frames}` plus `start_out`, `end_out` (see "Deviations" below).
- Segmenter files in `<data>/<chapter>/`, verbatim: `heard.json` = `{chapter, source_sha256, heard: {"<event>:<order>": text}}`,
  `report.json` = `{chapter, source_sha256, ...the printed report}`; both written with `table.write_atomic`.
  `lines.json` and `borders.json` are unchanged; `lines.json` stays text-free.
- Thresholds, verbatim: the acceptance band is ±2 frames (`fleet_review.chapter.BAND = 2`; outside means `abs(frames) > 2`);
  a dot is filled when `score >= 0.6` (`fleet_segment.align.GOOD`; `chapter.js` copies it as `const GOOD = 0.6;` and a
  test pins the two equal).
- `serve` gains optional `--table <dir>`; only `script-table.jsonl` is read, only when a line is requested. Without it the
  panel's script row reads exactly: `start fleet-review with --table to see the script line`.
- Notes, verbatim: `no segmenter run yet` (no `lines.json`); `heard.json is from a run on another video; ignored` and
  `report.json is from a run on another video; ignored` (hash differs from `borders.json`'s `source_sha256`).
- Acceptance row title, verbatim: `At the run (frames moved from your confirmed borders)`. Panel link text:
  `Open scene at this moment` (`/scene/{scene}?at=t`). Frame: `/media/{scene}/frame?t=`. Zoom reset button:
  `Whole chapter`. Drag-to-zoom only; no wheel zoom.
- No game text in the repo, the chapter payload, `lines.json`, the demo or any capture. Tests and the demo use invented
  lines only. JavaScript sets every string with `textContent`; `chapter.js` contains no `innerHTML`.
- UI wording is game-neutral ("game event", never "EVT").
- Styles go in `review.css` using existing tokens only (`--conflict --neighbour --stale --low --done --muted
  --rule-soft --ink --ink-soft --paper --accent`, spacing/type steps). No new fonts, no network URLs.
- `chapter.js` is added to `pages.assets()` (the static allow-list) and loaded with `asset_url`.
- Python 3.11 syntax (no PEP 701 nested same-quote f-strings), ruff line length 100, no new dependencies.
- The token guard (`security.install_guard` middleware) covers every new route; add no exemptions.
- `{chapter}` is looked up in a dict built from folders that have a `borders.json`; it is never joined onto a path.
- Commits: conventional subject; body ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never
  commit absolute paths or personal info. Per task: run the narrow tests, then
  `pre-commit run --files <the task's files>`; the full `scripts/check.sh` runs once, in Task 6.

### Deviations from the spec (decided while planning; Task 6 records them in the spec)

1. Acceptance rows carry `start_out` / `end_out` booleans computed on the server, so the ±2 band test is a Python
   function that pytest and `scripts/mutate.py` can check (mutate.py runs pytest only). The JS colours from them.
2. `report.json` is written by the CLI after it adds `runtime_s`, so the file and stdout are byte-identical; `run()`
   now also returns `chapter` and `source_sha256`, which therefore appear on stdout too (no text).
3. fleet-review finds a line's script text by the `lines.json` entry's `event` plus `order`, not by the segmenter's
   `eNN_` chapter prefix (the demo chapter `d1` has no such prefix).
4. A line is keyed by its game event and order (`heard.json` keys `"<event>:<order>"`, the line route
   `/line/{event}/{order}`, the payload's `lines` carry `event`), because order may repeat across scenes (the
   segmenter's `conftest.py` ROWS reuses an order in two scenes).

## Review Focus

1. **Text leaking into the payload or captures:** script or heard text must never appear in `/api/chapter/{chapter}`,
   in `lines.json` or in the page HTML; only the line route returns it. Tests: Task 2
   `test_chapter_payload_has_the_contract_shape_and_no_text`, Task 3
   `test_demo_has_a_chapter_run_with_invented_text_kept_out_of_the_payload`, Task 5
   `test_chapter_js_sets_text_safely_and_shares_the_thresholds`.
2. **Hash mismatch:** a `heard.json`/`report.json` from a run on another video is ignored (heard `null`, acceptance
   `null`) and the page says so; `lines.json` is still used. Test: Task 2
   `test_files_from_a_run_on_another_video_are_ignored`.
3. **Missing optional files / no table:** no `lines.json`, `heard.json`, `report.json` or `--table` shows the strip
   with a note, `acceptance: null`, `script: null`; never a 500. Tests: Task 2
   `test_a_chapter_without_a_run_shows_the_strip_with_a_note`, `test_line_without_table_has_no_script`,
   `test_line_missing_from_the_table_has_no_script`.
4. **A chapter id that is not a loaded chapter (path traversal):** `ch9`, `review`, a folder with run files but no
   `borders.json`, `..` encoded: 404 on all three chapter routes, and no file outside a chapter folder is opened. Tests:
   Task 2 `test_only_loaded_chapters_are_served`, Task 4 `test_chapter_page_is_404_for_an_unknown_chapter`.
5. **An event+order not in `lines.json`:** 404 (and 422 for a non-integer order), even when the table has that
   event and order. Tests: Task 2 `test_an_event_and_order_not_in_lines_json_is_404`, `test_an_order_must_be_a_number`,
   `test_lines_sharing_an_order_in_different_events_each_get_their_own_text`.
6. **Empty chapter / zero lines:** `lines.json` with `[]` gives an empty plot and a working page (duration from the
   scenes); the JS never divides by a zero span (`Math.max(duration, 1)`, `hi === lo` guard). Test: Task 2
   `test_zero_lines_is_an_empty_plot_not_an_error`. (A `borders.json` with no scenes is not a chapter `load_scenes`
   found, so it is a 404 by the spec's rule.)

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `segmenter/src/fleet_segment/align.py` | modify | `Match.heard`: the joined text of the spanned segments |
| `segmenter/src/fleet_segment/pipeline.py` | modify | write `heard.json`; report gains `chapter`, `source_sha256` |
| `segmenter/src/fleet_segment/cli.py` | modify | write `report.json` = stdout |
| `review/src/fleet_review/chapter.py` | create | chapter folders, run files, payload, one line's text |
| `review/src/fleet_review/app.py` | modify | `table=` param; chapter routes; queue chapters; `?at=` |
| `review/src/fleet_review/cli.py` | modify | `serve --table`; demo serves its table |
| `review/src/fleet_review/pages.py` | modify | `chapter_page`, queue chapter links, `scene_page(at=)`, extra scripts, `chapter.js` asset |
| `review/src/fleet_review/demo.py` | modify | invented run files and table |
| `review/src/fleet_review/static/chapter.js` | create | the three rows, zoom, panel, keyboard |
| `review/src/fleet_review/static/review.js` | modify | seek to `data-at` |
| `review/src/fleet_review/static/review.css` | modify | chapter view styles |
| `review/tools/cdp.mjs`, `browser-check.mjs`, `capture.mjs` | modify | keys, checks, two captures |
| `review/tests/test_chapter.py` | create | API, page route, state mapping, hash, 404s |
| `review/tests/test_pages.py`, `test_cli.py`, `test_demo.py` | modify | page HTML, CLI wiring, demo run |
| `segmenter/tests/test_align.py`, `test_pipeline.py`, `test_cli.py` | modify | heard, heard.json, report.json |
| `docs/script-table.md` | create | the per-game table contract |
| `docs/runbook.md`, the spec | modify | operations; record the deviations |

Test commands (run from the worktree root):
- Review: `uv run --project review pytest review/tests/<file> -q`
- Segmenter: `uv run --project segmenter pytest segmenter/tests/<file> -q`
- Mutation: `uv run --no-project scripts/mutate.py <FILE> '<FROM>' '<TO>'` (expects `CAUGHT`)
- Browser: `node review/tools/browser-check.mjs` (needs uv, ffmpeg, Node 22+, Edge; prints `ALL PASS (n)`)

---

### Task 1: Segmenter writes `heard.json` and `report.json`

Recommended model: standard.

**Files:**
- Modify: `segmenter/src/fleet_segment/align.py:18-23` (Match), `:85-89` (construction)
- Modify: `segmenter/src/fleet_segment/pipeline.py:265-316` (after `lines.json`; the returned dict)
- Modify: `segmenter/src/fleet_segment/cli.py:13-14` (imports), `:64-66` (output)
- Test: `segmenter/tests/test_align.py`, `segmenter/tests/test_pipeline.py`, `segmenter/tests/test_cli.py`

**Interfaces:**
- Consumes: `fleet_segment.table.write_atomic(path: Path, text: str) -> None`; `pipeline._dump(obj) -> str`.
- Produces: `Match(line, start, end, score, heard: str = "")`; `run(job, tools, plot=False) -> dict` whose dict starts
  with `"chapter": str, "source_sha256": str` then the existing keys; files `<data>/<chapter>/heard.json` and
  `<data>/<chapter>/report.json` (Task 2 reads both; Task 3's demo writes the same shapes).

- [ ] **Step 1: Write the failing tests**

Append to `segmenter/tests/test_align.py`:

```python
def test_a_match_keeps_the_heard_text_of_the_segments_it_spans():
    # heard.json (ADR 0051): the transcript's own words for the 1-3 segments a line took, joined
    lines = [L("a", 1, "Hold the gate until dawn.")]
    segs = [S(10, " Hold the gate,"), S(12, "until dawn. ")]
    (m,) = align(lines, segs)
    assert (m.start, m.end, m.heard) == (10, 14, "Hold the gate, until dawn.")
```

In the same file, the reference implementation `_reference_align` builds `Match(...)` at lines 113-115; make it carry
the heard text too, so `test_fast_path_matches_the_reference_on_a_synthetic_chapter` keeps comparing equal objects:

```python
            out.append(
                Match(
                    lines[i - 1],
                    segments[j - s].start,
                    segments[j - 1].end,
                    round(score[i][j], 3),
                    " ".join(seg.text.strip() for seg in segments[j - s : j]),
                )
            )
```

Append to `segmenter/tests/test_pipeline.py`:

```python
def test_run_writes_heard_text_beside_a_text_free_lines_file(job):
    # A line is keyed by its game event and order ("<event>:<order>"): the shared fixture reuses order 1 in two scenes.
    write_calibration(job)
    report = run(job, make_tools([]))
    heard = json.loads((job.data / "ch1" / "heard.json").read_text(encoding="utf-8"))
    lines = json.loads((job.data / "ch1" / "lines.json").read_text(encoding="utf-8"))["lines"]
    keys = {f"{l['event']}:{l['order']}" for l in lines}
    assert (heard["chapter"], heard["source_sha256"]) == ("ch1", "ab" * 32)
    assert set(heard["heard"]) == keys and len(keys) == 4
    assert sorted(heard["heard"].values()) == [
        "hold the gate until dawn",
        "nobody answers the bell",
        "the lantern is lit",
        "the river is rising fast",
    ]
    text = (job.data / "ch1" / "lines.json").read_text(encoding="utf-8")
    assert "lantern" not in text and "heard" not in text
    assert (report["chapter"], report["source_sha256"]) == ("ch1", "ab" * 32)
```

In `segmenter/tests/test_cli.py`, add `import hashlib` and `import json` at the top, move the setup of
`test_success_prints_counts_and_no_game_text` into a helper, and add the report test:

```python
def _successful_run(tmp_path, make_table, monkeypatch) -> list[str]:
    (tmp_path / "v.mkv").write_bytes(b"x")
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "calibration.json").write_text('{"fps": 30, "delay": 0, "fallback": false}')
    table = make_table()
    heard = [Segment(10.0, 13.0, "the lantern is lit"), Segment(15.0, 18.0, "SECRET words here")]
    monkeypatch.setattr(
        cli, "whisper", lambda model: lambda src, start, chunk: heard if start == 0 else []
    )
    monkeypatch.setattr(cli, "detect", lambda v, lo, hi: Edges((), ()))
    monkeypatch.setattr(cli, "duration", lambda v: 1300.0)
    a = argv(tmp_path, "run", "ch1", "v.mkv")
    a[a.index("--table") + 1] = str(table)
    return a


def test_success_prints_counts_and_no_game_text(tmp_path, capsys, make_table, monkeypatch):
    assert cli.main(_successful_run(tmp_path, make_table, monkeypatch)) == 0
    out = capsys.readouterr().out
    assert '"scenes": 2' in out and "SECRET" not in out and "lantern" not in out


def test_run_writes_report_json_identical_to_stdout(tmp_path, capsys, make_table, monkeypatch):
    assert cli.main(_successful_run(tmp_path, make_table, monkeypatch)) == 0
    out = capsys.readouterr().out
    text = (tmp_path / "ch1" / "report.json").read_text(encoding="utf-8")
    assert text == out
    report = json.loads(text)
    assert report["chapter"] == "ch1"
    assert report["source_sha256"] == hashlib.sha256(b"x").hexdigest()
    assert {"vs_confirmed", "runtime_s", "lines_aligned", "not_found"} <= set(report)
    assert "SECRET" not in text and "lantern" not in text
```

(Replace the old body of `test_success_prints_counts_and_no_game_text` with the version above.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project segmenter pytest segmenter/tests/test_align.py segmenter/tests/test_pipeline.py segmenter/tests/test_cli.py -q`
Expected: FAIL: `TypeError: Match.__init__() takes 5 positional arguments but 6 were given` (reference),
`AttributeError: 'Match' object has no attribute 'heard'`, `FileNotFoundError ... heard.json`, `... report.json`.

- [ ] **Step 3: Implement**

`segmenter/src/fleet_segment/align.py`, the dataclass:

```python
@dataclass(frozen=True)
class Match:
    line: Line
    start: float
    end: float
    score: float
    heard: str = (
        ""  # the transcript text of the 1-3 segments the match spans (derived text: stays local)
    )
```

and the construction inside `align()` (replace the `out.append(Match(...))` block):

```python
            out.append(
                Match(
                    lines[i - 1],
                    segments[j - s].start,
                    segments[j - 1].end,
                    round(score[i][j], 3),
                    " ".join(seg.text.strip() for seg in segments[j - s : j]),
                )
            )
```

`segmenter/src/fleet_segment/pipeline.py`, directly after the `write_atomic(chapter_dir / "lines.json", ...)` call:

```python
    # What the transcriber heard per matched line (ADR 0051): derived text, so its own file beside the text-free
    # lines.json; the hash lets fleet-review ignore a heard.json left from a run on another video.
    write_atomic(
        chapter_dir / "heard.json",
        _dump(
            {
                "chapter": job.chapter,
                "source_sha256": sha,
                "heard": {f"{m.line.event}:{m.line.order}": m.heard for m in matches},
            }
        ),
    )
```

and the returned dict of `run()` gains two leading keys (keep every existing key and its order after them):

```python
    return {
        "chapter": job.chapter,
        "source_sha256": sha,
        "scenes": len(entries),
        "high": sum(e["confidence"] == "high" for e in entries),
        "low": sum(e["confidence"] == "low" for e in entries),
        "lines_aligned": sum(m.score >= GOOD for m in matches),
        "lines": sum(len(s.lines) for s in scenes),
        "minutes_transcribed": round(minutes, 1),
        "minutes_cached": round(cached, 1),
        "not_found": not_found,
        "vs_confirmed": vs_confirmed,
        "notes": notes,
    }
```

`segmenter/src/fleet_segment/cli.py`: import `write_atomic`:

```python
from .table import SegmentError, chapter_prefix, write_atomic
```

and replace the last three lines of `main()` (`report["runtime_s"] = ...`, `print(...)`, `return 0`) with:

```python
    report["runtime_s"] = round(time.monotonic() - t0, 1)
    text = json.dumps(report, indent=1) + "\n"
    if a.cmd == "run":
        # fleet-review's chapter view reads the same dict (ADR 0051): counts, ids and frames, no game text
        write_atomic(a.data / a.chapter / "report.json", text)
    sys.stdout.write(text)
    return 0
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project segmenter pytest segmenter/tests -q`
Expected: all pass (the earlier count plus the 3 new tests).

- [ ] **Step 5: Mutation checks**

```bash
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/align.py 'seg.text.strip() for seg in segments[j - s : j]' 'seg.text.strip() for seg in segments[j - 1 : j]'
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/pipeline.py '{f"{m.line.event}:{m.line.order}": m.heard for m in matches}' '{f"{m.line.event}:{m.line.order}": "" for m in matches}'
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/cli.py 'write_atomic(a.data / a.chapter / "report.json", text)' 'write_atomic(a.data / a.chapter / "report.json", text.upper())'
```

Expected: `CAUGHT` for each. (If a FROM string is not unique, mutate.py refuses; widen it with surrounding text.)

- [ ] **Step 6: Lint and commit**

```bash
pre-commit run --files segmenter/src/fleet_segment/align.py segmenter/src/fleet_segment/pipeline.py segmenter/src/fleet_segment/cli.py segmenter/tests/test_align.py segmenter/tests/test_pipeline.py segmenter/tests/test_cli.py
git add segmenter/src/fleet_segment/align.py segmenter/src/fleet_segment/pipeline.py segmenter/src/fleet_segment/cli.py segmenter/tests/test_align.py segmenter/tests/test_pipeline.py segmenter/tests/test_cli.py
git commit -F - <<'EOF'
feat(segmenter): write heard.json and report.json for the chapter view (ADR 0051)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 2: fleet-review chapter data, the two API routes and `serve --table`

Recommended model: most capable (owns most of the Review Focus).

**Files:**
- Create: `review/src/fleet_review/chapter.py`
- Modify: `review/src/fleet_review/app.py:17-31` (imports, signature), add routes before `return app`
- Modify: `review/src/fleet_review/cli.py:30-33` (serve args), `:58-60` (check), `:86-88` (create_app call)
- Test: `review/tests/test_chapter.py` (create), `review/tests/test_cli.py`

**Interfaces:**
- Consumes: `sources.load_scenes(data) -> list[SceneBorders]` (fields `chapter, scene, kind, start, end, confidence,
  cuts, events, source_sha256`), `state.scene_views(scenes, store) -> dict[str, SceneView]` (`.borders`, `.start.value`,
  `.end.value`), `state.build_queue(scenes, store, drafts) -> list[QueueItem]` (`scene, panel, rank, reason`),
  `pages.BADGES: dict[int, str]`, `pages.status_of(view) -> tuple[str, str]`, `sources.SourceError` (app turns it into
  a 500 naming the file).
- Produces (later tasks use these exact names):
  - `chapter.BAND: int = 2`
  - `chapter.chapter_dirs(data: Path, scenes: list[SceneBorders]) -> dict[str, Path]`
  - `chapter.Run` (frozen dataclass: `folder: Path, lines: list[dict] | None, heard: dict[str, str] | None,
    report: dict | None, notes: list[str]`)
  - `chapter.load_run(folder: Path, source_sha256: str) -> Run`
  - `chapter.scene_state(view: SceneView, borders_items: dict[str, QueueItem]) -> tuple[str, str]`
  - `chapter.acceptance(run: Run) -> list[dict] | None`
  - `chapter.chapter_payload(chapter: str, views: list[SceneView], borders_items: dict[str, QueueItem], run: Run) -> dict`
  - `chapter.script_line(table: Path, event: str, order: int) -> str | None`
  - `chapter.line_detail(run: Run, event: str, order: int, table: Path | None) -> dict | None`
  - `app.create_app(data, token, port, *, store=None, media=None, table: Path | None = None)`
  - Test helpers in `review/tests/test_chapter.py`: `LINES`, `write_run(data, *, lines=..., heard=..., vs=..., sha=None)`,
    `write_table(path) -> Path`, fixture `make_client(table=None) -> TestClient` (Task 4 appends tests here).

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_chapter.py`:

```python
"""The chapter view (ADR 0051). Invented lines only; "SECRET" marks text that must never reach the chapter payload."""

import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review.app import create_app
from fleet_review.chapter import BAND
from fleet_review.media import Media
from fleet_review.sources import load_scenes

LINES = [
    {
        "scene": "ch1-s002",
        "event": "e01_007_001",
        "order": 7,
        "t": 12.0,
        "end": 14.5,
        "score": 0.91,
    },
    {
        "scene": "ch1-s002",
        "event": "e01_007_001",
        "order": 8,
        "t": 20.0,
        "end": 22.0,
        "score": 0.52,
    },
    {"scene": "ch1-s003", "event": "e01_008_001", "order": 9, "t": 41.0, "end": 44.0, "score": 0.6},
]
HEARD = {
    "e01_007_001:7": "SECRET heard seven",
    "e01_007_001:8": "SECRET heard eight",
    "e01_008_001:9": "SECRET heard nine",
}
VS = [
    {"scene": "ch1-s002", "start_frames": 2, "end_frames": -2},
    {"scene": "ch1-s003", "start_frames": 3, "end_frames": 0},
]


def write_run(data, *, lines=LINES, heard=HEARD, vs=VS, sha=None):
    sha = sha or load_scenes(data)[0].source_sha256
    d = data / "ch1"
    (d / "lines.json").write_text(json.dumps({"chapter": "ch1", "lines": lines}), encoding="utf-8")
    (d / "heard.json").write_text(
        json.dumps({"chapter": "ch1", "source_sha256": sha, "heard": heard}), encoding="utf-8"
    )
    (d / "report.json").write_text(
        json.dumps({"chapter": "ch1", "source_sha256": sha, "scenes": 3, "vs_confirmed": vs}),
        encoding="utf-8",
    )


def write_table(path):
    path.mkdir()
    rows = [
        {"scene": "e01_007_001", "source": "evt", "order": 7, "text": "SECRET script seven",
         "voice": True, "startFrame": 10},
        # the same order in another scene comes first: the lookup must match the scene too
        {"scene": "e01_999_001", "source": "evt", "order": 8, "text": "SECRET wrong scene",
         "voice": True, "startFrame": 0},
        {"scene": "e01_007_001", "source": "evt", "order": 8, "text": "SECRET script eight",
         "voice": True, "startFrame": 40},
    ]  # fmt: skip
    (path / "script-table.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n\n", encoding="utf-8"
    )
    (path / "evt-timeline.jsonl").write_text("", encoding="utf-8")
    return path


@pytest.fixture
def make_client(data, store):
    def make(table=None):
        def run(argv):
            with open(argv[-1], "wb") as f:
                f.write(b"stand-in jpeg")

        c = TestClient(
            create_app(data, TOKEN, PORT, store=store, media=Media(data, run=run), table=table),
            base_url=BASE,
            raise_server_exceptions=False,
        )
        assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
        return c

    return make


def test_chapter_payload_has_the_contract_shape_and_no_text(make_client, data):
    write_run(data)
    r = make_client(write_table(data / "table")).get("/api/chapter/ch1")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"chapter", "duration", "scenes", "lines", "acceptance", "notes"}
    assert body["chapter"] == "ch1" and body["duration"] == 50.0 and body["notes"] == []
    assert [s["scene"] for s in body["scenes"]] == ["ch1-s001", "ch1-s002", "ch1-s003"]
    assert set(body["scenes"][1]) == {
        "scene", "kind", "start", "end", "state", "reason", "confidence", "cuts", "events",
    }  # fmt: skip
    assert body["scenes"][1]["cuts"] == [15.0, 20.0]
    assert body["scenes"][1]["events"] == [{"t": 30.0, "code": "Wp__"}]
    assert [set(x) for x in body["lines"]] == [{"scene", "event", "order", "t", "end", "score"}] * 3
    assert "SECRET" not in r.text


def test_strip_states_follow_the_queue_untouched(make_client):
    scenes = {s["scene"]: s for s in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert (scenes["ch1-s001"]["state"], scenes["ch1-s001"]["reason"]) == (
        "muted",
        "described by hand",
    )
    assert (scenes["ch1-s002"]["state"], scenes["ch1-s002"]["reason"]) == ("new", "not reviewed")
    assert (scenes["ch1-s003"]["state"], scenes["ch1-s003"]["reason"]) == (
        "low",
        "low confidence: 2 predicted cuts unmatched",
    )


def test_strip_states_confirmed_and_neighbour(make_client, data, store):
    sha = load_scenes(data)[1].sha256
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha)
    store.add("ch1-s002", "border.end", "set", 29.0, based_on=sha)
    scenes = {s["scene"]: s for s in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert (scenes["ch1-s002"]["state"], scenes["ch1-s002"]["reason"]) == ("done", "confirmed")
    assert scenes["ch1-s002"]["end"] == 29.0  # the effective border, not the machine's 30.0
    assert scenes["ch1-s003"]["state"] == "neighbour"
    assert scenes["ch1-s003"]["reason"].startswith("neighbour changed: ch1-s002")


def test_strip_states_conflict(make_client, data, store):
    s = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 35.0, based_on=s[1].sha256)
    store.add("ch1-s003", "border.start", "set", 32.0, based_on=s[2].sha256)
    scenes = {x["scene"]: x for x in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert scenes["ch1-s002"]["state"] == "conflict"
    assert scenes["ch1-s002"]["reason"].startswith("conflict: ch1-s003 now starts at 32.000 s")


def test_strip_states_stale(make_client, store):
    store.add(
        "ch1-s003", "border.start", "set", 31.0, based_on="0" * 64
    )  # made against old borders
    scenes = {x["scene"]: x for x in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert scenes["ch1-s003"]["state"] == "stale"


def test_duration_is_the_largest_scene_or_line_end(make_client, data):
    write_run(data, lines=[*LINES, {**LINES[2], "order": 10, "t": 52.0, "end": 55.5}])
    assert make_client().get("/api/chapter/ch1").json()["duration"] == 55.5


@pytest.mark.parametrize(
    ("start", "end", "start_out", "end_out"),
    [(2, -2, False, False), (3, 0, True, False), (0, -3, False, True)],
)
def test_acceptance_marks_frames_outside_the_band(
    make_client, data, start, end, start_out, end_out
):
    assert BAND == 2  # ADR 0051: ±2 frames
    write_run(data, vs=[{"scene": "ch1-s002", "start_frames": start, "end_frames": end}])
    (row,) = make_client().get("/api/chapter/ch1").json()["acceptance"]
    assert row == {
        "scene": "ch1-s002",
        "start_frames": start,
        "end_frames": end,
        "start_out": start_out,
        "end_out": end_out,
    }


def test_a_chapter_without_a_run_shows_the_strip_with_a_note(make_client):
    c = make_client()
    body = c.get("/api/chapter/ch1").json()
    assert len(body["scenes"]) == 3
    assert body["lines"] == [] and body["acceptance"] is None
    assert body["notes"] == ["no segmenter run yet"]
    assert c.get("/api/chapter/ch1/line/e01_007_001/7").status_code == 404


def test_zero_lines_is_an_empty_plot_not_an_error(make_client, data):
    write_run(data, lines=[])
    c = make_client()
    body = c.get("/api/chapter/ch1").json()
    assert body["lines"] == [] and body["notes"] == [] and body["duration"] == 50.0
    assert c.get("/api/chapter/ch1/line/e01_007_001/7").status_code == 404


def test_files_from_a_run_on_another_video_are_ignored(make_client, data):
    write_run(data, sha="f" * 64)
    c = make_client()
    body = c.get("/api/chapter/ch1").json()
    assert body["acceptance"] is None
    assert body["notes"] == [
        "heard.json is from a run on another video; ignored",
        "report.json is from a run on another video; ignored",
    ]
    assert len(body["lines"]) == 3  # lines.json has no hash: trusted with borders.json (same run)
    assert c.get("/api/chapter/ch1/line/e01_007_001/7").json()["heard"] is None


def test_line_detail_has_script_and_heard_text(make_client, data):
    write_run(data)
    r = make_client(write_table(data / "table")).get("/api/chapter/ch1/line/e01_007_001/8")
    assert r.json() == {
        "event": "e01_007_001",
        "order": 8,
        "scene": "ch1-s002",
        "t": 20.0,
        "score": 0.52,
        "script": "SECRET script eight",
        "heard": "SECRET heard eight",
    }


def test_line_without_table_has_no_script(make_client, data):
    write_run(data)
    body = make_client().get("/api/chapter/ch1/line/e01_007_001/7").json()
    assert body["script"] is None and body["heard"] == "SECRET heard seven"


def test_line_missing_from_the_table_has_no_script(make_client, data):
    write_run(data)
    body = (
        make_client(write_table(data / "table")).get("/api/chapter/ch1/line/e01_008_001/9").json()
    )
    assert body["script"] is None and body["heard"] == "SECRET heard nine"


@pytest.mark.parametrize(
    "path",
    [
        "/api/chapter/ch1/line/e01_007_001/99",
        "/api/chapter/ch1/line/e01_007_001/-1",
        "/api/chapter/ch1/line/e01_008_001/7",  # order 7 exists, but in another event
        "/api/chapter/ch1/line/e01_999_001/8",  # the table has this event and order; lines.json does not
        "/api/chapter/ch1/line/..%2F..%2Fx/7",
    ],
)
def test_an_event_and_order_not_in_lines_json_is_404(make_client, data, path):
    write_run(data)
    assert make_client(write_table(data / "table")).get(path).status_code == 404


def test_an_order_must_be_a_number(make_client, data):
    write_run(data)
    assert make_client().get("/api/chapter/ch1/line/e01_007_001/seven").status_code == 422


def test_lines_sharing_an_order_in_different_events_each_get_their_own_text(make_client, data):
    # the script table's order may repeat across scenes: a line is its event plus its order
    lines = [
        {"scene": "ch1-s002", "event": "e01_007_001", "order": 1, "t": 12.0, "end": 13.0, "score": 0.9},
        {"scene": "ch1-s003", "event": "e01_008_001", "order": 1, "t": 41.0, "end": 42.0, "score": 0.8},
    ]  # fmt: skip
    write_run(
        data,
        lines=lines,
        heard={"e01_007_001:1": "SECRET heard first", "e01_008_001:1": "SECRET heard second"},
    )
    table = data / "table2"
    table.mkdir()
    rows = [
        {"scene": "e01_007_001", "source": "evt", "order": 1, "text": "SECRET script first",
         "voice": True, "startFrame": 10},
        {"scene": "e01_008_001", "source": "evt", "order": 1, "text": "SECRET script second",
         "voice": True, "startFrame": 10},
    ]  # fmt: skip
    (table / "script-table.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    (table / "evt-timeline.jsonl").write_text("", encoding="utf-8")
    c = make_client(table)
    first = c.get("/api/chapter/ch1/line/e01_007_001/1").json()
    second = c.get("/api/chapter/ch1/line/e01_008_001/1").json()
    assert (first["script"], first["heard"], first["scene"]) == (
        "SECRET script first", "SECRET heard first", "ch1-s002",
    )  # fmt: skip
    assert (second["script"], second["heard"], second["scene"]) == (
        "SECRET script second", "SECRET heard second", "ch1-s003",
    )  # fmt: skip


@pytest.mark.parametrize("chapter", ["ch9", "review", "stray", "%2e%2e", "ch1-s002"])
def test_only_loaded_chapters_are_served(make_client, data, chapter):
    # "review" holds corrections.db; "stray" has run files but no borders.json: neither is a chapter
    (data / "stray").mkdir()
    (data / "stray" / "lines.json").write_text(json.dumps({"lines": LINES}), encoding="utf-8")
    c = make_client()
    for path in (f"/api/chapter/{chapter}", f"/api/chapter/{chapter}/line/e01_007_001/7"):
        assert c.get(path).status_code == 404, path


def test_chapter_routes_need_the_token(data, store):
    write_run(data)
    c = TestClient(create_app(data, TOKEN, PORT, store=store), base_url=BASE)
    for path in ("/api/chapter/ch1", "/api/chapter/ch1/line/e01_007_001/7"):
        assert c.get(path).status_code == 403, path


def test_a_malformed_lines_file_is_a_500_naming_it(make_client, data):
    (data / "ch1" / "lines.json").write_text("[1", encoding="utf-8")
    r = make_client().get("/api/chapter/ch1")
    assert r.status_code == 500 and "lines.json" in r.text
```

Append to `review/tests/test_cli.py`:

```python
def test_serve_passes_the_table_folder_to_the_app(data, tmp_path, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module

    seen: dict = {}
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    table = tmp_path / "table"
    table.mkdir()
    assert cli.main(["serve", "--data", str(data), "--no-browser", "--table", str(table)]) == 0
    assert seen["table"] == table
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen["table"] is None


def test_serve_refuses_a_missing_table_folder(data, tmp_path, capsys):
    code = cli.main(["serve", "--data", str(data), "--no-browser", "--table", str(tmp_path / "no")])
    assert code == 2 and "no table folder" in capsys.readouterr().err
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project review pytest review/tests/test_chapter.py review/tests/test_cli.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'fleet_review.chapter'`; after Step 3's module only,
404s and `TypeError: create_app() got an unexpected keyword argument 'table'`.

- [ ] **Step 3: Write `review/src/fleet_review/chapter.py`**

```python
"""The chapter view's data (ADR 0051): every scene in its queue state, a segmenter run's lines and acceptance deltas,
and one line's script and heard text on request.

The chapter payload carries no text from the game. Script lines (from the --table folder) and heard text (heard.json,
derived text) are served one line per request, only on the maintainer's machine. The run files are optional;
heard.json and report.json count only when their source_sha256 is borders.json's (lines.json has no hash: the same
run writes it with borders.json).
"""

import json
from dataclasses import dataclass
from pathlib import Path

from .pages import BADGES, status_of
from .sources import SceneBorders, SourceError
from .state import QueueItem, SceneView

BAND = 2  # frames either way: the acceptance check's tolerance (ADR 0051)


def chapter_dirs(data: Path, scenes: list[SceneBorders]) -> dict[str, Path]:
    """Chapter id -> folder, for folders holding a borders.json whose scenes load_scenes found. A request's chapter
    is looked up here, never joined onto a path, so no request reaches a file outside these folders."""
    found = {s.chapter for s in scenes}
    return {
        p.parent.name: p.parent
        for p in sorted(data.glob("*/borders.json"))
        if p.parent.name in found
    }


def _read(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise SourceError(f"{path}: cannot read: {e}") from e
    if not isinstance(doc, dict):
        raise SourceError(f"{path}: not a JSON object")
    return doc


def _lines(path: Path, doc: dict) -> list[dict]:
    raw = doc.get("lines")
    if not isinstance(raw, list):
        raise SourceError(f"{path}: no list of lines")
    out = []
    for x in raw:
        try:
            out.append(
                {
                    "scene": str(x["scene"]),
                    "event": str(x.get("event", "")),
                    "order": int(x["order"]),
                    "t": float(x["t"]),
                    "end": float(x["end"]),
                    "score": float(x["score"]),
                }
            )
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise SourceError(f"{path}: bad line entry: {e}") from e
    return out


@dataclass(frozen=True)
class Run:
    """One chapter's segmenter output, as far as fleet-review may use it."""

    folder: Path
    lines: list[dict] | None  # None: no lines.json
    heard: dict[str, str] | None  # None: no heard.json, or one from a run on another video
    report: dict | None  # None: no report.json, or one from a run on another video
    notes: list[str]


def load_run(folder: Path, source_sha256: str) -> Run:
    notes: list[str] = []
    doc = _read(folder / "lines.json")
    lines = _lines(folder / "lines.json", doc) if doc is not None else None
    if lines is None:
        notes.append("no segmenter run yet")

    def same_video(name: str) -> dict | None:
        found = _read(folder / name)
        if found is None:
            return None
        if found.get("source_sha256") != source_sha256:
            notes.append(f"{name} is from a run on another video; ignored")
            return None
        return found

    heard_doc = same_video("heard.json")
    report = same_video("report.json")
    heard = None
    if heard_doc is not None:
        heard = heard_doc.get("heard")
        if not isinstance(heard, dict) or not all(isinstance(v, str) for v in heard.values()):
            raise SourceError(f"{folder / 'heard.json'}: heard is not an object of texts")
    return Run(folder, lines, heard, report, notes)


def scene_state(view: SceneView, borders_items: dict[str, QueueItem]) -> tuple[str, str]:
    """(state, reason) as the queue shows it: a queued scene takes its queue badge and reason, any other its review
    status (confirmed, or a movie described by hand). So the strip and the queue never disagree."""
    item = borders_items.get(view.borders.scene)
    if item is not None:
        return BADGES.get(item.rank, "new"), item.reason
    return status_of(view)


def acceptance(run: Run) -> list[dict] | None:
    """The run's vs_confirmed rows (placed minus confirmed, in frames); *_out is True outside ±BAND."""
    if run.report is None:
        return None
    rows = run.report.get("vs_confirmed")
    if not isinstance(rows, list):
        raise SourceError(f"{run.folder / 'report.json'}: no vs_confirmed list")
    out = []
    for r in rows:
        try:
            scene, start, end = str(r["scene"]), int(r["start_frames"]), int(r["end_frames"])
        except (KeyError, TypeError, ValueError) as e:
            raise SourceError(f"{run.folder / 'report.json'}: bad vs_confirmed row: {e}") from e
        out.append(
            {
                "scene": scene,
                "start_frames": start,
                "end_frames": end,
                "start_out": abs(start) > BAND,
                "end_out": abs(end) > BAND,
            }
        )
    return out


def chapter_payload(
    chapter: str, views: list[SceneView], borders_items: dict[str, QueueItem], run: Run
) -> dict:
    """GET /api/chapter/{chapter}: ids, numbers and states only; never script or heard text."""
    scenes = []
    for v in views:
        s = v.borders
        state, reason = scene_state(v, borders_items)
        scenes.append(
            {
                "scene": s.scene,
                "kind": s.kind,
                "start": v.start.value,  # the effective borders (after corrections), as the queue uses
                "end": v.end.value,
                "state": state,
                "reason": reason,
                "confidence": s.confidence,
                "cuts": list(s.cuts),
                "events": [
                    {"t": float(e["t"]), "code": str(e.get("code", "evt"))}
                    for e in s.events
                    if isinstance(e, dict) and "t" in e
                ],
            }
        )
    keys = ("scene", "event", "order", "t", "end", "score")
    lines = [{k: x[k] for k in keys} for x in run.lines or []]
    return {
        "chapter": chapter,
        "duration": max([s["end"] for s in scenes] + [x["end"] for x in lines], default=0.0),
        "scenes": scenes,
        "lines": lines,
        "acceptance": acceptance(run),
        "notes": run.notes,
    }


def script_line(table: Path, event: str, order: int) -> str | None:
    """The script table's text for one line, matched on its scene (the event id) and order; None if absent."""
    path = table / "script-table.jsonl"
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError as e:
                raise SourceError(f"{path} line {n} is not JSON") from e
            if isinstance(row, dict) and row.get("scene") == event and row.get("order") == order:
                text = row.get("text")
                return text if isinstance(text, str) else None
    return None


def line_detail(run: Run, event: str, order: int, table: Path | None) -> dict | None:
    """GET /api/chapter/{chapter}/line/{event}/{order}; None when no lines.json entry has that event and order.
    The event is only compared against the entries, never joined onto a path."""
    line = next((x for x in run.lines or [] if x["event"] == event and x["order"] == order), None)
    if line is None:
        return None
    return {
        "event": event,
        "order": order,
        "scene": line["scene"],
        "t": line["t"],
        "score": line["score"],
        "script": script_line(table, event, order) if table is not None else None,
        "heard": (run.heard or {}).get(f"{event}:{order}"),
    }
```

- [ ] **Step 4: Wire the routes in `review/src/fleet_review/app.py`**

Imports (after `from . import pages`):

```python
from .chapter import chapter_dirs, chapter_payload, line_detail, load_run
```

Signature and the first lines of `create_app`:

```python
def create_app(
    data: Path,
    token: str,
    port: int,
    *,
    store: Store | None = None,
    media: Media | None = None,
    table: Path | None = None,
) -> FastAPI:
    data = data.resolve()
    table = (
        table.resolve() if table is not None else None
    )  # the script table: read per line, on request
```

Before `return app`:

```python
def chapter_of(chapter: str):
    """The chapter's scene views, its queue items (borders panel) and its run; 404 if not a loaded chapter."""
    scenes, views, ds = state()
    folder = chapter_dirs(data, scenes).get(chapter)
    if folder is None:
        raise HTTPException(404, f"no chapter {chapter}")
    mine = [v for v in views.values() if v.borders.chapter == chapter]
    items = {i.scene: i for i in build_queue(scenes, store, ds) if i.panel == "borders"}
    return mine, items, load_run(folder, mine[0].borders.source_sha256)


@app.get("/api/chapter/{chapter}")
def api_chapter(chapter: str):
    mine, items, run = chapter_of(chapter)
    return chapter_payload(chapter, mine, items, run)


@app.get("/api/chapter/{chapter}/line/{event}/{order}")
def api_line(chapter: str, event: str, order: int):
    _, _, run = chapter_of(chapter)
    out = line_detail(run, event, order, table)
    if out is None:
        raise HTTPException(404, f"no line {event}:{order} in {chapter}/lines.json")
    return out
```

- [ ] **Step 5: `serve --table` in `review/src/fleet_review/cli.py`**

After `serve.add_argument("--no-browser", ...)`:

```python
    serve.add_argument(
        "--table",
        type=Path,
        help="the script-table folder fleet-segment reads (optional: the chapter view shows the script line)",
    )
```

After the `elif not a.data.is_dir(): ... return 2` block:

```python
    table = getattr(a, "table", None)
    if table is not None and not table.is_dir():
        print(f"no table folder: {table}", file=sys.stderr)
        return 2
```

and the app call:

```python
    uvicorn.run(
        create_app(a.data, token, port, store=store, table=table),
        host=HOST,
        port=port,
        log_level="warning",
    )
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run --project review pytest review/tests/test_chapter.py review/tests/test_cli.py -q`
Expected: all pass. Then the whole package: `uv run --project review pytest review/tests -q` (all pass).

- [ ] **Step 7: Mutation checks**

```bash
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py 'found.get("source_sha256") != source_sha256' 'found.get("source_sha256") == source_sha256'
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py '"start_out": abs(start) > BAND' '"start_out": abs(start) >= BAND'
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py '"end_out": abs(end) > BAND' '"end_out": abs(end) >= BAND'
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py 'return BADGES.get(item.rank, "new"), item.reason' 'return "new", item.reason'
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py 'row.get("scene") == event and ' ''
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py 'x["event"] == event and ' ''
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py '.get(f"{event}:{order}")' '.get(str(order))'
uv run --no-project scripts/mutate.py review/src/fleet_review/chapter.py '"end": v.end.value,' '"end": s.end,'
```

Expected: `CAUGHT` for every run.

- [ ] **Step 8: Lint and commit**

```bash
pre-commit run --files review/src/fleet_review/chapter.py review/src/fleet_review/app.py review/src/fleet_review/cli.py review/tests/test_chapter.py review/tests/test_cli.py
git add review/src/fleet_review/chapter.py review/src/fleet_review/app.py review/src/fleet_review/cli.py review/tests/test_chapter.py review/tests/test_cli.py
git commit -F - <<'EOF'
feat(review): chapter data and API, text one line at a time, serve --table (ADR 0051)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 3: Demo: an invented segmenter run and script table

Recommended model: cheap.

**Files:**
- Modify: `review/src/fleet_review/demo.py` (constants after `CARD`; `_write_run`; `build()` written list and call)
- Modify: `review/src/fleet_review/cli.py` (the demo serves its table)
- Test: `review/tests/test_demo.py`

**Interfaces:**
- Consumes: Task 2's `create_app(..., table=)` and the API routes; the chapter `d1` and `SCENES` already in `demo.py`.
- Produces: `demo.LINES: list[tuple[str, int, float, float, float, str, str]]` (scene, order, t, end, score, script,
  heard), `demo.VS_CONFIRMED`; demo files `d1/lines.json`, `d1/heard.json`, `d1/report.json`,
  `table/script-table.jsonl`, `table/evt-timeline.jsonl`. Task 4 and Task 5's browser checks rely on these exact
  values: 17 lines, orders 1-17, 4 below 0.6 and one at exactly 0.6 (order 14), duration 172 s (axis `0:00 – 2:52`),
  order 3 = script `Morning came late to the square.` / heard `morning came late to the square` at t 14.0 in d1-s002,
  and one acceptance mark outside ±2 (d1-s003's end, 4 frames).

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_demo.py`:

```python
def test_demo_has_a_chapter_run_with_invented_text_kept_out_of_the_payload(tmp_path, fake_ffmpeg):
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review.app import create_app
    from fleet_review.demo import LINES

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    for name in ("d1/lines.json", "d1/heard.json", "d1/report.json",
                 "table/script-table.jsonl", "table/evt-timeline.jsonl"):  # fmt: skip
        assert (data / name).is_file(), name
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    r = c.get("/api/chapter/d1")
    body = r.json()
    assert body["notes"] == [] and len(body["lines"]) == len(LINES) == 17
    assert body["duration"] == 172.0
    assert [a for a in body["acceptance"] if a["start_out"] or a["end_out"]] == [
        {
            "scene": "d1-s003",
            "start_frames": -1,
            "end_frames": 4,
            "start_out": False,
            "end_out": True,
        }
    ]
    assert {s["scene"]: s["state"] for s in body["scenes"]} == {
        "d1-s001": "muted", "d1-s002": "done", "d1-s003": "conflict", "d1-s004": "low",
        "d1-s005": "stale", "d1-s006": "new", "d1-s007": "neighbour", "d1-s008": "done",
    }  # fmt: skip
    assert sum(x["score"] < 0.6 for x in body["lines"]) == 4
    lines_json = (data / "d1" / "lines.json").read_text(encoding="utf-8")
    for _, order, *_, script, heard in LINES:
        assert script not in r.text and heard not in r.text and script not in lines_json, order
    event = next(
        x["event"] for x in body["lines"] if x["order"] == 3
    )  # a line is its event plus its order
    line = c.get(f"/api/chapter/d1/line/{event}/3").json()
    assert (line["event"], line["scene"], line["t"]) == (event, "d1-s002", 14.0)
    assert (line["script"], line["heard"]) == (
        "Morning came late to the square.",
        "morning came late to the square",
    )


def test_demo_serves_with_its_invented_table(tmp_path, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module
    from fleet_review import cli

    seen: dict = {}
    monkeypatch.setattr(cli, "build_demo", lambda d: d.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert cli.main(["demo", "--data", str(tmp_path / "demo"), "--no-browser"]) == 0
    assert seen["table"] == tmp_path / "demo" / "table"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project review pytest review/tests/test_demo.py -q`
Expected: FAIL: `ImportError: cannot import name 'LINES'` and `assert None == ...table`.

- [ ] **Step 3: Implement in `review/src/fleet_review/demo.py`**

Update the module docstring's last sentence to: "scenes, the card, the corrections, a segmenter run and a script
table are invented so that every queue reason, status and chapter-view row shows. Nothing here comes from the game."

After `CARD = {...}`:

```python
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
        ],  # fmt: skip
    )
```

In `build()`, extend `written` (keep the `# fmt: skip`):

```python
    written = [MARKER, "demo.mp4", "d1", "d1/borders.json", "d1/lines.json", "d1/heard.json", "d1/report.json",
               "d1-s002", "d1-s002/card-draft.json", "review", "review/corrections.db", "table",
               "table/script-table.jsonl", "table/evt-timeline.jsonl"]  # fmt: skip
```

and right after `(data / "d1" / "borders.json").write_text(...)`:

```python
    _write_run(data, doc["source_sha256"])
```

In `review/src/fleet_review/cli.py`, replace Task 2's `table = getattr(a, "table", None)` line with:

```python
table = (
    a.data / "table" if a.cmd == "demo" else getattr(a, "table", None)
)  # the demo's invented table
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project review pytest review/tests/test_demo.py review/tests/test_cli.py -q`
Expected: all pass. Then `uv run --project review pytest review/tests -q` (all pass).

- [ ] **Step 5: Lint and commit**

```bash
pre-commit run --files review/src/fleet_review/demo.py review/src/fleet_review/cli.py review/tests/test_demo.py
git add review/src/fleet_review/demo.py review/src/fleet_review/cli.py review/tests/test_demo.py
git commit -F - <<'EOF'
feat(review): demo chapter run and script table, all invented (ADR 0051)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 4: The chapter page shell, queue links and the scene page's `?at=`

Recommended model: standard.

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`assets`, `_page`, `queue_page`, `scene_page`; add `chapter_page`)
- Modify: `review/src/fleet_review/app.py` (`home`, `scene_page`; add the `/chapter/{chapter}` route)
- Create: `review/src/fleet_review/static/chapter.js` (first slice: load, notes, axis range, Whole chapter)
- Modify: `review/src/fleet_review/static/review.js` (`borders()`: seek to `data-at`)
- Modify: `review/tools/browser-check.mjs` (queue link, `?at=`, chapter page loads)
- Test: `review/tests/test_pages.py`, `review/tests/test_chapter.py`

**Interfaces:**
- Consumes: Task 2's `chapter_dirs`, `make_client`, `write_table`; Task 3's demo values (duration 172 s).
- Produces: `pages.chapter_page(chapter: str, has_table: bool) -> str` with element ids `chapter` (with
  `data-chapter`, `data-table` = `'0'|'1'`), `whole`, `axis-range`, `notes`, `strip`, `zoom-band`, `acceptance`,
  `alignment` (tabindex 0), `alignment-keys`, `axis`, `selection` (live region), `panel` (hidden), `p-order`, `p-scene`,
  `p-score`, `p-time`, `p-script`, `p-heard`, `p-frame` (img), `p-open` (a). Task 5's `chapter.js` uses exactly these.
  `pages.queue_page(items, views, chapters: Sequence[str] = ())`; `pages.scene_page(view, card, widen, at: float | None = None)`
  emits `data-at='<s.3f>'` on `#borders` when `at` is given.

- [ ] **Step 1: Write the failing tests**

In `review/tests/test_pages.py` change the first import to
`from fleet_review.pages import chapter_page, history_page, queue_page, scene_page, window` and append:

```python
def test_chapter_page_carries_its_rows_and_scripts():
    html = chapter_page("ch1", has_table=False)
    for needle in [
        "data-chapter='ch1'",
        "data-table='0'",
        "id=strip",
        "id=zoom-band",
        "id=acceptance",
        "At the run (frames moved from your confirmed borders)",
        "id=alignment",
        "tabindex=0",
        "id=panel",
        "id=p-script",
        "id=p-heard",
        "id=p-frame",
        "Open scene at this moment",
        "Whole chapter",
        "/static/review.js?v=",
        "/static/chapter.js?v=",
    ]:
        assert needle in html, needle
    assert "data-table='1'" in chapter_page("ch1", has_table=True)


def test_chapter_page_escapes_the_chapter_id():
    html = chapter_page("<b>", has_table=False)
    assert "<b>" not in html and "&lt;b&gt;" in html


def test_queue_page_links_each_chapter():
    html = queue_page([], {}, ["ch1", "ch2"])
    assert "href='/chapter/ch1'" in html and "href='/chapter/ch2'" in html


@pytest.mark.parametrize(("at", "want"), [(12.5, "12.500"), (-5.0, "0.000"), (999.0, "60.000")])
def test_scene_page_opens_at_a_moment_clamped_into_the_window(data, store, at, want):
    v = scene_views(load_scenes(data), store)["ch1-s002"]  # window 0-60 s
    assert f"data-at='{want}'" in scene_page(v, None, False, at)


def test_scene_page_without_at_has_no_moment(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    assert "data-at" not in scene_page(v, None, False)
```

Append to `review/tests/test_chapter.py`:

```python
def test_chapter_page_is_served_for_a_loaded_chapter(make_client, data):
    r = make_client().get("/chapter/ch1")
    assert r.status_code == 200 and "data-chapter='ch1'" in r.text and "data-table='0'" in r.text
    assert "data-table='1'" in make_client(write_table(data / "table")).get("/chapter/ch1").text


@pytest.mark.parametrize("chapter", ["ch9", "review", "stray", "%2e%2e"])
def test_chapter_page_is_404_for_an_unknown_chapter(make_client, data, chapter):
    (data / "stray").mkdir()
    (data / "stray" / "lines.json").write_text(json.dumps({"lines": LINES}), encoding="utf-8")
    assert make_client().get(f"/chapter/{chapter}").status_code == 404


def test_chapter_page_needs_the_token(data, store):
    c = TestClient(create_app(data, TOKEN, PORT, store=store), base_url=BASE)
    assert c.get("/chapter/ch1").status_code == 403


def test_queue_links_the_chapter_page(make_client):
    assert "href='/chapter/ch1'" in make_client().get("/").text


def test_scene_page_takes_a_moment_and_refuses_non_finite_ones(make_client):
    c = make_client()
    assert "data-at='12.500'" in c.get("/scene/ch1-s002?at=12.5").text
    for bad in ("nan", "inf", "-inf"):
        assert c.get(f"/scene/ch1-s002?at={bad}").status_code == 400, bad


def test_chapter_script_is_served(make_client):
    r = make_client().get("/static/chapter.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project review pytest review/tests/test_pages.py review/tests/test_chapter.py -q`
Expected: FAIL: `ImportError: cannot import name 'chapter_page'`, then 404s and missing `data-at`.

- [ ] **Step 3: Create the first slice of `review/src/fleet_review/static/chapter.js`**

```javascript
// fleet-review's chapter view (ADR 0051). This slice loads the chapter, shows its notes and the axis range; the
// rows are drawn in the next step.
"use strict";
const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

async function chapterView() {
  const sec = document.getElementById("chapter");
  if (!sec) return;
  const r = await fetch(`/api/chapter/${encodeURIComponent(sec.dataset.chapter)}`);
  if (!r.ok) { toast(`could not load the chapter: ${r.status}`, true); return; }
  const data = await r.json();
  const full = [0, Math.max(data.duration, 1)];
  let view = full.slice();
  const notes = document.getElementById("notes");
  for (const n of data.notes) {
    const p = document.createElement("p");
    p.className = "note"; p.textContent = n;
    notes.appendChild(p);
  }
  const whole = document.getElementById("whole");
  function draw() {
    document.getElementById("axis-range").textContent = `${clock(view[0])} – ${clock(view[1])}`;
    whole.disabled = view[0] === full[0] && view[1] === full[1];
  }
  whole.addEventListener("click", () => { view = full.slice(); draw(); });
  draw();
}

chapterView();
```

- [ ] **Step 4: Pages**

In `review/src/fleet_review/pages.py`:

`assets()` lists the new script:

```python
    names = ["review.js", "chapter.js", "review.css"] + [
```

`_page` takes extra scripts, loaded after `review.js` (whose `toast` they may call):

```python
def _page(title: str, body: str, crumb: str = "", scripts: tuple[str, ...] = ()) -> str:
    extra = "".join(f"<script src='{asset_url(s)}'></script>" for s in scripts)
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{esc(title)} · fleet-review</title>"
        f"<link rel=stylesheet href='{asset_url('review.css')}'></head><body>"
        "<header class=bar><a class=brand href='/'>fleet-review</a>"
        f"<span class=crumb>{crumb}</span>"
        "<nav><a href='/'>Queue</a><a class=next href='/next'>Next &rarr;</a></nav></header>"
        f"<main>{body}</main><div id=toast role=status aria-live=polite></div>"
        f"<script src='{asset_url('review.js')}'></script>{extra}</body></html>"
    )
```

`queue_page` gains the chapter links (add `from collections.abc import Sequence` to the imports):

```python
def queue_page(
    items: list[QueueItem], views: dict[str, SceneView], chapters: Sequence[str] = ()
) -> str:
```

and at its end:

```python
    links = (
        "<p class=chapters>Chapter view: "
        + "".join(f"<a href='/chapter/{esc(c)}'>{esc(c)}</a>" for c in chapters)
        + "</p>"
        if chapters
        else ""
    )
    return _page("Review queue", head + links + table)
```

`scene_page` takes the moment (signature and the `#borders` section):

```python
def scene_page(
    view: SceneView, card: CardState | None, widen: bool, at: float | None = None
) -> str:
```

```python
    # ?at= (the chapter view's "Open scene at this moment"): clamped into the preview's window
    at_attr = f"data-at='{min(hi, max(lo, at)):.3f}' " if at is not None else ""
    borders = (
        f"<section id=borders data-scene='{esc(s.scene)}' data-start='{view.start.value:.3f}' "
        f"data-end='{view.end.value:.3f}' data-from='{lo:.3f}' data-to='{hi:.3f}' {at_attr}"
        f"data-machine-start='{s.start:.3f}' data-machine-end='{s.end:.3f}' "
        f"data-ticks='{esc(json.dumps(ticks))}'>"
        f"<h1>Borders <span class=dim>{esc(s.scene)}</span></h1>"
        f"<p class=sub>{esc(s.event)} &middot; {esc(s.kind)}</p>"
        f"<div class=workbench>{stage}{side}</div></section>"
    )
```

New function, after `scene_page`'s helpers (before `_card` is fine):

```python
def chapter_page(chapter: str, has_table: bool) -> str:
    """The chapter view's shell (ADR 0051); chapter.js draws the rows from /api/chapter/{chapter}. No text from the
    game is on this page: the panel fetches one line's text when it opens."""
    rows = (
        "<div class=rows>"
        "<h2 class=row-title id=strip-title>Scenes</h2>"
        "<div id=strip class=strip aria-labelledby=strip-title>"
        "<div id=zoom-band class=zoom-band hidden></div></div>"
        "<h2 class=row-title id=acceptance-title>"
        "At the run (frames moved from your confirmed borders)</h2>"
        "<div id=acceptance class=acceptance aria-labelledby=acceptance-title></div>"
        "<h2 class=row-title id=alignment-title>Alignment <span class=dim>video time against table order; "
        "filled: aligned, hollow: weak</span></h2>"
        "<div id=alignment class=alignment tabindex=0 role=application "
        "aria-labelledby=alignment-title aria-describedby=alignment-keys></div>"
        "<div id=axis class=axis></div>"
        "<p id=alignment-keys class=keys>Click a dot, or focus the plot: the arrow keys move between lines "
        "in time order and Enter opens one.</p>"
        "<span id=selection class=sr-only aria-live=polite></span>"
        "</div>"
    )
    panel = (
        "<aside id=panel class='side line-panel' hidden>"
        "<h2>Line <span id=p-order class=num></span></h2>"
        "<dl class=meta><dt>Scene</dt><dd id=p-scene></dd><dt>Score</dt><dd id=p-score class=num></dd>"
        "<dt>Time</dt><dd id=p-time class=num></dd><dt>Script</dt><dd id=p-script></dd>"
        "<dt>Heard</dt><dd id=p-heard></dd></dl>"
        "<img id=p-frame alt=''>"
        "<p class=links><a id=p-open href='#'>Open scene at this moment</a></p></aside>"
    )
    body = (
        f"<section id=chapter data-chapter='{esc(chapter)}' data-table='{int(has_table)}'>"
        f"<h1>Chapter <span class=dim>{esc(chapter)}</span></h1>"
        "<p class=sub>Every scene, the acceptance check and every matched line on one time axis. "
        "Drag across the scenes to zoom.</p>"
        "<div class=chapter-tools><button id=whole disabled>Whole chapter</button>"
        "<span id=axis-range class='num dim'></span></div>"
        "<div id=notes></div>"
        f"<div class=chapter-grid>{rows}{panel}</div></section>"
    )
    return _page(f"Chapter {chapter}", body, crumb=esc(chapter), scripts=("chapter.js",))
```

- [ ] **Step 5: App routes**

In `review/src/fleet_review/app.py`, `home` passes the chapters:

```python
@app.get("/", response_class=HTMLResponse)
def home():
    scenes, views, ds = state()
    return pages.queue_page(build_queue(scenes, store, ds), views, list(chapter_dirs(data, scenes)))
```

`scene_page` takes `at`:

```python
    @app.get("/scene/{scene}", response_class=HTMLResponse)
    def scene_page(scene: str, widen: int = 0, at: float | None = None):
        if at is not None and not isfinite(at):
            raise HTTPException(400, "at must be a finite number of seconds")
        _, view, ds = view_of(scene)
        d = ds.get(scene)
        return pages.scene_page(view, card_state(view, d, store) if d else None, bool(widen), at)
```

and, next to Task 2's API routes:

```python
    @app.get("/chapter/{chapter}", response_class=HTMLResponse)
    def chapter_page(chapter: str):
        scenes, _, _ = state()
        if chapter not in chapter_dirs(data, scenes):
            raise HTTPException(404, f"no chapter {chapter}")
        return pages.chapter_page(chapter, table is not None)
```

- [ ] **Step 6: `review.js` seeks to the moment**

In `review/src/fleet_review/static/review.js`, inside `borders()`, directly after
`const video = document.getElementById("video");`:

```javascript
  // ?at=<seconds> (the chapter view's "Open scene at this moment"): start there; the server clamped it into the window.
  if (sec.dataset.at !== undefined) {
    const seek = () => { video.currentTime = +sec.dataset.at - from; };
    if (video.readyState >= 1) seek(); else video.addEventListener("loadedmetadata", seek, { once: true });
  }
```

- [ ] **Step 7: Run the pytest tests to verify they pass**

Run: `uv run --project review pytest review/tests -q`
Expected: all pass.

- [ ] **Step 8: Browser checks**

In `review/tools/browser-check.mjs`, after the `queue lists all 8 demo scenes` check:

```javascript
  check("the queue links the chapter view",
        await b.js("!!document.querySelector(\"a[href='/chapter/d1']\")"), "");
```

and directly before `check("nothing was fetched from outside the app", ...)`:

```javascript
  // ?at= opens a scene with the video at that moment, clamped into the window (d1-s007's window is 98-180 s)
  for (const [at, want] of [[140, 140], [20, 98]]) {
    await b.go(`${demo.base}/scene/d1-s007?at=${at}`);
    const landed = await b.until(`${V}.readyState >= 1 && !${V}.seeking && Math.abs(` +
      `+document.getElementById('borders').dataset.from + ${V}.currentTime - ${want}) < 0.05`, 90000);
    check(`?at=${at} opens the video at ${want} s`, landed,
          await b.js(`+document.getElementById('borders').dataset.from + ${V}.currentTime`));
  }

  // The chapter view (ADR 0051)
  await b.go(`${demo.base}/chapter/d1`);
  check("the chapter page shows the whole chapter's range",
        await b.until("document.getElementById('axis-range').textContent === '0:00 – 2:52'", 10000),
        await b.js("document.getElementById('axis-range').textContent"));
  check("a chapter with a matching run shows no notes",
        await b.js("document.querySelectorAll('#notes .note').length") === 0, "");
```

Run: `node review/tools/browser-check.mjs`
Expected: last line `ALL PASS (n)`; the four new lines read `PASS`. To see one fail first, run it once before Step 6
(the `?at=140` check fails), then again after.

- [ ] **Step 9: Mutation checks**

```bash
uv run --no-project scripts/mutate.py review/src/fleet_review/pages.py 'min(hi, max(lo, at))' 'at'
uv run --no-project scripts/mutate.py review/src/fleet_review/app.py 'if at is not None and not isfinite(at):' 'if False:'
```

Expected: `CAUGHT` for both.

- [ ] **Step 10: Lint and commit**

```bash
pre-commit run --files review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.js review/tools/browser-check.mjs review/tests/test_pages.py review/tests/test_chapter.py
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.js review/tools/browser-check.mjs review/tests/test_pages.py review/tests/test_chapter.py
git commit -F - <<'EOF'
feat(review): chapter page shell, queue links, open a scene at a moment (ADR 0051)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 5: The three rows, zoom, panel and keyboard; styles, browser check and captures

Recommended model: most capable.

**Files:**
- Modify (replace): `review/src/fleet_review/static/chapter.js`
- Modify: `review/src/fleet_review/static/review.css` (append)
- Modify: `review/tools/cdp.mjs` (`press`), `review/tools/browser-check.mjs`, `review/tools/capture.mjs`
- Test: `review/tests/test_pages.py`

**Interfaces:**
- Consumes: Task 4's element ids and `data-chapter`/`data-table`; Task 2's payload (incl. `start_out`/`end_out`) and line
  route; Task 3's demo values; `toast()` from `review.js` (a global function).
- Produces: in the DOM: `#strip a.block` (`href=/scene/{id}`, `aria-label="{id}: {state words}"`) with `rect.fill.{state}`;
  `#acceptance rect.mark` (`.out` outside the band; `data-scene`, `data-which` = `start|end`) and `rect.band`;
  `#alignment circle.dot.good|.weak` (`data-order`, `data-i`), `.sel` on the selected dot; `#axis text`.
  `press(b, key)` in `cdp.mjs` supports `,` `.` `ArrowLeft` `ArrowRight` `Enter`.

- [ ] **Step 1: Write the failing test**

Append to `review/tests/test_pages.py`:

```python
def test_chapter_js_sets_text_safely_and_shares_the_thresholds():
    import re
    from pathlib import Path

    from fleet_review.chapter import BAND
    from fleet_review.pages import asset

    js = asset("chapter.js").decode("utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in js, sink  # every string goes in with textContent
    align = Path(__file__).parents[2] / "segmenter" / "src" / "fleet_segment" / "align.py"
    good = re.search(r"^GOOD = ([\d.]+)", align.read_text(encoding="utf-8"), re.M).group(1)
    assert re.search(r"^const GOOD = ([\d.]+);", js, re.M).group(1) == good
    assert int(re.search(r"^const BAND = (\d+);", js, re.M).group(1)) == BAND
```

Run: `uv run --project review pytest review/tests/test_pages.py -q`
Expected: FAIL with `AttributeError: 'NoneType' object has no attribute 'group'` (Task 4's slice has no `GOOD`).

- [ ] **Step 2: Replace `review/src/fleet_review/static/chapter.js`**

```javascript
// fleet-review's chapter view (ADR 0051): the scenes, the acceptance check and every matched line on one time axis,
// drawn as SVG by hand (no library). The payload has no text; a line's script and heard text are fetched one line at
// a time when its panel opens, and every string is set with textContent, never parsed as markup.
"use strict";
const SVG_NS = "http://www.w3.org/2000/svg";
const GOOD = 0.6;
const BAND = 2;
// GOOD is fleet_segment.align.GOOD (a line counts as aligned at or above it); BAND is fleet_review.chapter.BAND
// (frames either way). test_pages.py keeps both equal to their Python sources.
const PAD = 10; // px at both ends of every row, so a border at 0 s is not cut in half
const HEIGHT = { strip: 64, acceptance: 96, alignment: 280, axis: 24 };
const STATE_WORDS = {
  conflict: "conflict", neighbour: "neighbour changed", stale: "stale", low: "low confidence",
  new: "not reviewed", done: "confirmed", muted: "movie, described by hand",
};
const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

function svgEl(name, attrs = {}, parent = null) {
  const e = document.createElementNS(SVG_NS, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (parent) parent.appendChild(e);
  return e;
}

function titled(e, text) {
  svgEl("title", {}, e).textContent = text; // a tooltip
  return e;
}

// A row's drawing surface: the old SVG and any "nothing here" line go; a new SVG as wide as the row, in px.
function surface(id) {
  const box = document.getElementById(id);
  box.querySelectorAll(":scope > svg, :scope > .row-empty").forEach(n => n.remove());
  const w = Math.max(box.clientWidth, 2 * PAD + 1), h = HEIGHT[id];
  const svg = svgEl("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}` });
  box.prepend(svg);
  return { svg, w, h };
}

function empty(id, text) {
  const box = document.getElementById(id);
  box.querySelectorAll(":scope > svg, :scope > .row-empty").forEach(n => n.remove());
  const p = document.createElement("p");
  p.className = "row-empty dim"; p.textContent = text;
  box.appendChild(p);
}

async function chapterView() {
  const sec = document.getElementById("chapter");
  if (!sec) return;
  const chapter = encodeURIComponent(sec.dataset.chapter);
  const r = await fetch(`/api/chapter/${chapter}`);
  if (!r.ok) { toast(`could not load the chapter: ${r.status}`, true); return; }
  const data = await r.json();
  const full = [0, Math.max(data.duration, 1)]; // never a zero span, even for an empty chapter
  let view = full.slice();
  let w = 1; // the rows' width in px, set by each draw
  const x = t => PAD + (t - view[0]) / (view[1] - view[0]) * (w - 2 * PAD);
  const clampX = px => Math.min(Math.max(px, PAD), w - PAD);
  const inView = (a, b) => b >= view[0] && a <= view[1];
  const byTime = data.lines.slice().sort((a, b) => a.t - b.t || a.order - b.order);
  let visible = [], selectedKey = null, panelKey = null;
  const keyOf = l => `${l.event}:${l.order}`; // a line is its game event plus its order (order may repeat)

  const notes = document.getElementById("notes");
  for (const n of data.notes) {
    const p = document.createElement("p");
    p.className = "note"; p.textContent = n;
    notes.appendChild(p);
  }

  function drawStrip() {
    const s = surface("strip"); w = s.w;
    for (const sc of data.scenes) {
      if (!inView(sc.start, sc.end)) continue;
      const a = svgEl("a", { href: `/scene/${encodeURIComponent(sc.scene)}`, class: "block",
                             "aria-label": `${sc.scene}: ${STATE_WORDS[sc.state] || sc.state}` }, s.svg);
      const x0 = clampX(x(sc.start)), x1 = clampX(x(sc.end));
      titled(svgEl("rect", { class: `fill ${sc.state}`, x: x0, y: 4, width: Math.max(x1 - x0 - 1, 1),
                             height: 34, rx: 3 }, a), `${sc.scene} · ${sc.reason}`);
      for (const c of sc.cuts) if (c >= view[0] && c <= view[1])
        titled(svgEl("line", { class: "tick-cut", x1: x(c), x2: x(c), y1: 42, y2: 52 }, s.svg), "cut");
      for (const ev of sc.events) if (ev.t >= view[0] && ev.t <= view[1])
        titled(svgEl("line", { class: "tick-evt", x1: x(ev.t), x2: x(ev.t), y1: 42, y2: 60 }, s.svg),
               `game event ${ev.code}`);
    }
  }

  function drawAcceptance() {
    if (data.acceptance === null) {
      empty("acceptance", "No report.json from a segmenter run on this video yet.");
      return;
    }
    const s = surface("acceptance"), mid = s.h / 2; w = s.w;
    const most = Math.max(BAND * 3,
      ...data.acceptance.flatMap(a => [Math.abs(a.start_frames), Math.abs(a.end_frames)]));
    const k = (mid - 6) / most; // px per frame
    titled(svgEl("rect", { class: "band", x: PAD, y: mid - BAND * k, width: w - 2 * PAD, height: 2 * BAND * k }, s.svg),
           `±${BAND} frames: the acceptance band`);
    svgEl("line", { class: "zero", x1: PAD, x2: w - PAD, y1: mid, y2: mid }, s.svg);
    const scenes = new Map(data.scenes.map(sc => [sc.scene, sc]));
    for (const a of data.acceptance) {
      const sc = scenes.get(a.scene);
      if (!sc) continue;
      for (const [which, t, f, out] of [["start", sc.start, a.start_frames, a.start_out],
                                        ["end", sc.end, a.end_frames, a.end_out]]) {
        if (t < view[0] || t > view[1]) continue;
        const hgt = Math.max(Math.abs(f) * k, 2);
        titled(svgEl("rect", { class: out ? "mark out" : "mark", "data-scene": a.scene, "data-which": which,
                               x: x(t) - 3, y: f > 0 ? mid - hgt : (f < 0 ? mid : mid - 1), width: 6, height: hgt },
                     s.svg),
               `${a.scene} ${which}: ${f > 0 ? "+" : ""}${f} frames`);
      }
    }
  }

  function drawAlignment() {
    if (!data.lines.length) {
      visible = [];
      empty("alignment", "No matched lines from a segmenter run yet.");
      return;
    }
    const s = surface("alignment"); w = s.w;
    const orders = data.lines.map(l => l.order);
    const lo = Math.min(...orders), hi = Math.max(...orders);
    const y = o => s.h - PAD - (hi === lo ? 0.5 : (o - lo) / (hi - lo)) * (s.h - 2 * PAD);
    for (const sc of data.scenes) if (inView(sc.start, sc.end)) {
      const x0 = clampX(x(sc.start)), x1 = clampX(x(sc.end));
      svgEl("rect", { class: "scene-band", x: x0, y: PAD / 2, width: Math.max(x1 - x0 - 1, 1), height: s.h - PAD },
            s.svg);
    }
    visible = byTime.filter(l => l.t >= view[0] && l.t <= view[1]);
    visible.forEach((l, i) => titled(svgEl("circle", {
      class: `dot ${l.score >= GOOD ? "good" : "weak"}${keyOf(l) === selectedKey ? " sel" : ""}`,
      cx: x(l.t), cy: y(l.order), r: 5, "data-order": l.order, "data-i": i }, s.svg),
      `line ${l.order} · ${l.scene} · score ${l.score.toFixed(2)}`));
  }

  function drawAxis() {
    const s = surface("axis"); w = s.w;
    const span = view[1] - view[0], fmt = span < 60 ? (t => `${t.toFixed(1)} s`) : clock;
    for (let i = 0; i <= 5; i++) {
      const t = view[0] + span * i / 5;
      svgEl("text", { x: x(t), y: 16, "text-anchor": i === 0 ? "start" : i === 5 ? "end" : "middle" }, s.svg)
        .textContent = fmt(t);
    }
    document.getElementById("axis-range").textContent = `${clock(view[0])} – ${clock(view[1])}`;
    document.getElementById("whole").disabled = view[0] === full[0] && view[1] === full[1];
  }

  function draw() { drawStrip(); drawAcceptance(); drawAlignment(); drawAxis(); }

  // The side panel: numbers from the payload at once, the two texts from one request for this line only.
  const panel = document.getElementById("panel");
  const set = (id, text) => { document.getElementById(id).textContent = text; };
  async function openPanel(l) {
    panelKey = keyOf(l);
    panel.hidden = false;
    set("p-order", String(l.order)); set("p-scene", l.scene); set("p-score", l.score.toFixed(2));
    set("p-time", `${l.t.toFixed(3)} s (${clock(l.t)})`);
    set("p-script", "loading…"); set("p-heard", "loading…");
    const img = document.getElementById("p-frame");
    img.src = `/media/${encodeURIComponent(l.scene)}/frame?t=${l.t.toFixed(3)}`;
    img.alt = `frame at ${l.t.toFixed(1)} s`;
    document.getElementById("p-open").href = `/scene/${encodeURIComponent(l.scene)}?at=${l.t.toFixed(3)}`;
    let d;
    try {
      const res = await fetch(`/api/chapter/${chapter}/line/${encodeURIComponent(l.event)}/${l.order}`);
      if (!res.ok) throw new Error(String(res.status));
      d = await res.json();
    } catch (e) {
      if (panelKey === keyOf(l)) { set("p-script", `could not load the line (${e.message})`); set("p-heard", ""); }
      return;
    }
    if (panelKey !== keyOf(l)) return; // a later click won
    set("p-script", d.script ?? (sec.dataset.table === "1" ? "not in the script table"
                                                           : "start fleet-review with --table to see the script line"));
    set("p-heard", d.heard ?? "no heard text for this line (heard.json is missing or from another video)");
  }

  // The plot is one tab stop; the arrow keys move between the visible dots in time order, Enter opens one.
  const plot = document.getElementById("alignment"), say = document.getElementById("selection");
  const current = () => visible.findIndex(l => keyOf(l) === selectedKey);
  function select(i, open) {
    if (!visible.length) return;
    const l = visible[Math.min(Math.max(i, 0), visible.length - 1)];
    selectedKey = keyOf(l);
    plot.querySelectorAll("circle.dot").forEach(c => c.classList.toggle("sel", +c.dataset.i === visible.indexOf(l)));
    say.textContent = `line ${l.order}, scene ${l.scene}, score ${l.score.toFixed(2)}, at ${clock(l.t)}`;
    if (open) openPanel(l);
  }
  plot.addEventListener("focus", () => { if (current() < 0) select(0, false); });
  plot.addEventListener("keydown", e => {
    const i = current();
    if (e.key === "ArrowRight") select(i + 1, false);
    else if (e.key === "ArrowLeft") select(i - 1, false);
    else if (e.key === "Enter" && i >= 0) openPanel(visible[i]);
    else return;
    e.preventDefault();
  });
  plot.addEventListener("click", e => {
    const c = e.target.closest("circle.dot");
    if (!c) return;
    plot.focus({ preventScroll: true });
    select(+c.dataset.i, true);
  });

  // Drag across the strip to zoom every row; a press without a drag is a click on the block's link.
  const strip = document.getElementById("strip"), zoomBand = document.getElementById("zoom-band");
  let drag = null, swallowClick = false;
  strip.addEventListener("dragstart", e => e.preventDefault()); // blocks are links: never drag a link
  strip.addEventListener("mousedown", e => {
    if (e.button !== 0) return;
    e.preventDefault(); // no text selection while dragging
    drag = { x0: e.clientX, left: strip.getBoundingClientRect().left };
  });
  window.addEventListener("mousemove", e => {
    if (!drag) return;
    const a = clampX(Math.min(drag.x0, e.clientX) - drag.left), b = clampX(Math.max(drag.x0, e.clientX) - drag.left);
    zoomBand.hidden = false;
    zoomBand.style.left = `${a}px`; zoomBand.style.width = `${b - a}px`;
  });
  window.addEventListener("mouseup", e => {
    if (!drag) return;
    const { x0, left } = drag;
    drag = null; zoomBand.hidden = true;
    if (Math.abs(e.clientX - x0) < 5) return;
    swallowClick = true; setTimeout(() => { swallowClick = false; }, 0);
    const t = px => view[0] + (clampX(px - left) - PAD) / (w - 2 * PAD) * (view[1] - view[0]);
    const a = t(Math.min(x0, e.clientX)), b = t(Math.max(x0, e.clientX));
    if (b - a >= 0.5) { view = [a, b]; draw(); }
  });
  strip.addEventListener("click", e => { if (swallowClick) e.preventDefault(); }, true);
  document.getElementById("whole").addEventListener("click", () => { view = full.slice(); draw(); });
  window.addEventListener("resize", draw);
  draw();
}

chapterView();
```

- [ ] **Step 3: Append the styles to `review/src/fleet_review/static/review.css`**

```css
/* ---- chapter view (ADR 0051): three rows on one time axis, and the line panel ---- */
.chapters a {
  margin-left: var(--space-3);
}
.chapter-tools {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  margin: var(--space-3) 0;
}
.chapter-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 20rem;
  gap: var(--space-5);
  align-items: start;
}
.chapter-grid:has(> .line-panel[hidden]) {
  grid-template-columns: minmax(0, 1fr);
}
@media (max-width: 60rem) {
  .chapter-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
.row-title {
  font-size: var(--step-0);
  margin: var(--space-4) 0 var(--space-2);
}
.row-empty {
  margin: var(--space-2) 0;
  font-size: var(--step--1);
}
.strip,
.acceptance,
.alignment,
.axis {
  position: relative;
}
.strip svg,
.acceptance svg,
.alignment svg,
.axis svg {
  display: block;
}
.strip {
  cursor: crosshair;
  user-select: none;
}
.zoom-band {
  position: absolute;
  top: 0;
  bottom: 0;
  background: var(--accent);
  opacity: 0.18;
  pointer-events: none;
}
.strip .fill {
  fill: var(--rule-soft);
}
.strip .fill.conflict {
  fill: var(--conflict);
}
.strip .fill.neighbour {
  fill: var(--neighbour);
}
.strip .fill.stale {
  fill: var(--stale);
}
.strip .fill.low {
  fill: var(--low);
}
.strip .fill.done {
  fill: var(--done);
}
.strip .fill.muted {
  fill: var(--muted);
  opacity: 0.45;
}
.strip .block:focus {
  outline: none;
}
.strip .block:focus-visible .fill {
  stroke: var(--ink);
  stroke-width: 3;
}
.tick-cut {
  stroke: var(--muted);
  stroke-width: 1.5;
}
.tick-evt {
  stroke: var(--accent);
  stroke-width: 2;
}
.acceptance .band {
  fill: var(--done);
  opacity: 0.16;
}
.acceptance .zero {
  stroke: var(--rule-soft);
}
.acceptance .mark {
  fill: var(--ink-soft);
}
.acceptance .mark.out {
  fill: var(--conflict);
}
.alignment {
  border-radius: var(--radius);
}
.alignment:focus-visible {
  outline: 3px solid var(--accent);
  outline-offset: 2px;
}
.alignment .scene-band {
  fill: var(--rule-soft);
  opacity: 0.35;
}
.alignment .dot {
  stroke: var(--ink);
  stroke-width: 1.5;
  cursor: pointer;
}
.alignment .dot.good {
  fill: var(--ink);
}
.alignment .dot.weak {
  fill: var(--paper);
}
.alignment .dot.sel {
  stroke: var(--accent);
  stroke-width: 3.5;
}
.axis text {
  fill: var(--muted);
  font-family: var(--font-text);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.line-panel dd {
  overflow-wrap: anywhere;
}
.line-panel img {
  display: block;
  width: 100%;
  margin-top: var(--space-3);
  border-radius: var(--radius);
}
```

- [ ] **Step 4: Run the pytest test to verify it passes**

Run: `uv run --project review pytest review/tests/test_pages.py -q`
Expected: all pass.

- [ ] **Step 5: `cdp.mjs` presses arrows and Enter, on pages without a video**

Replace `KEYS` and `press` in `review/tools/cdp.mjs`:

```javascript
// Keys as a person types them (CDP key events reach the page's handlers like a keyboard does).
// [Windows virtual key, code, text]; keys without text go as rawKeyDown, as a keyboard sends them.
const KEYS = { ",": [188, "Comma", ","], ".": [190, "Period", "."], ArrowLeft: [37, "ArrowLeft"],
               ArrowRight: [39, "ArrowRight"], Enter: [13, "Enter", "\r"] };
export async function press(b, k) {
  const [vk, code, text] = KEYS[k];
  await b.send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key: k, code,
                                           windowsVirtualKeyCode: vk, ...(text ? { text } : {}) });
  await b.send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: vk });
  await b.until("!document.getElementById('video')?.seeking", 5000); // the chapter page has no video
  await sleep(120);
}
```

- [ ] **Step 6: Browser checks for the rows**

In `review/tools/browser-check.mjs`, directly after Task 4's `a chapter with a matching run shows no notes` check
(the page is `/chapter/d1`):

```javascript
  const payload = await b.js("fetch('/api/chapter/d1').then(r => r.json())");
  check("one dot per matched line",
        await b.until(`document.querySelectorAll('#alignment circle.dot').length === ${payload.lines.length}`, 10000),
        payload.lines.length);
  const ch = await b.js(`({blocks: [...document.querySelectorAll('#strip a.block')].map(a => a.getAttribute('aria-label')),
    hrefs: [...document.querySelectorAll('#strip a.block')].map(a => a.getAttribute('href')),
    good: document.querySelectorAll('#alignment circle.dot.good').length,
    weak: document.querySelectorAll('#alignment circle.dot.weak').length})`);
  check("one strip block per scene", ch.blocks.length === payload.scenes.length, ch.blocks.length);
  check("a block is named by its scene and state", ch.blocks.every(n => /^d1-s00\d: \S/.test(n)), ch.blocks.join(" | "));
  check("a block links to its scene page", ch.hrefs.every(h => /^\/scene\/d1-s00\d$/.test(h)), ch.hrefs.join(" "));
  check("Tab can reach a block",
        await b.js("(() => { const a = document.querySelector('#strip a.block'); a.focus(); return document.activeElement === a; })()"), "");
  check("a score of 0.6 or more is filled, below is hollow", ch.good === 13 && ch.weak === 4,
        `good=${ch.good} weak=${ch.weak}`);
  const acc = await b.js(`(() => { const probe = document.createElement('span'); probe.style.color = 'var(--conflict)';
    document.body.appendChild(probe); const red = getComputedStyle(probe).color; probe.remove();
    const marks = [...document.querySelectorAll('#acceptance rect.mark')];
    return {marks: marks.length, red: marks.filter(m => getComputedStyle(m).fill === red)
      .map(m => m.dataset.scene + ' ' + m.dataset.which)}; })()`);
  check("a start and an end mark per confirmed scene the run placed", acc.marks === 8, acc.marks);
  check("only the mark outside ±2 frames is red", acc.red.length === 1 && acc.red[0] === "d1-s003 end",
        acc.red.join(",") || "none");

  // the keyboard path: focus the plot (selects the first dot in time), three steps right, Enter
  await b.js("document.getElementById('alignment').focus()");
  for (let i = 0; i < 3; i++) await press(b, "ArrowRight");
  await press(b, "Enter");
  const byTime = payload.lines.slice().sort((p, q) => p.t - q.t || p.order - q.order);
  check("the arrow keys and Enter open a line",
        await b.until(`!document.getElementById('panel').hidden && ` +
                      `document.getElementById('p-order').textContent === '${byTime[3].order}'`, 5000),
        await b.js("document.getElementById('p-order').textContent"));

  // a click opens the invented line's script and heard text, a frame and a link to that moment
  await click(b, "#alignment circle.dot[data-order='3']");
  check("clicking a dot shows the script and heard text",
        await b.until("document.getElementById('p-script').textContent === 'Morning came late to the square.' && " +
                      "document.getElementById('p-heard').textContent === 'morning came late to the square'", 5000),
        await b.js("document.getElementById('p-script').textContent + ' / ' + document.getElementById('p-heard').textContent"));
  check("the panel shows a frame",
        await b.until("document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0", 60000), "");
  const open = await b.js("document.getElementById('p-open').getAttribute('href')");
  check("the panel opens the scene at that moment", open === "/scene/d1-s002?at=14.000", open);

  // drag across the strip: every row zooms; Whole chapter restores
  const r0 = await b.js("document.getElementById('axis-range').textContent");
  const g = await b.js(`(() => { const s = document.getElementById('strip');
    s.scrollIntoView({block: 'center', behavior: 'instant'}); const q = s.getBoundingClientRect();
    return {x0: q.x + q.width * 0.25, x1: q.x + q.width * 0.5, y: q.y + 20}; })()`);
  await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: g.x0, y: g.y });
  await b.send("Input.dispatchMouseEvent", { type: "mousePressed", x: g.x0, y: g.y, button: "left", clickCount: 1 });
  for (let i = 1; i <= 10; i++)
    await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: g.x0 + (g.x1 - g.x0) * i / 10, y: g.y, button: "left" });
  await b.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: g.x1, y: g.y, button: "left", clickCount: 1 });
  await sleep(300);
  const z = await b.js(`({range: document.getElementById('axis-range').textContent,
    whole: document.getElementById('whole').disabled, path: location.pathname,
    dots: document.querySelectorAll('#alignment circle.dot').length})`);
  check("a drag across the strip zooms every row (and opens no scene)",
        z.range !== r0 && !z.whole && z.dots < payload.lines.length && z.path === "/chapter/d1", JSON.stringify(z));
  await click(b, "#whole");
  const back = await b.js(`({range: document.getElementById('axis-range').textContent,
    dots: document.querySelectorAll('#alignment circle.dot').length})`);
  check("Whole chapter restores the axis", back.range === r0 && back.dots === payload.lines.length, JSON.stringify(back));
```

Run: `node review/tools/browser-check.mjs`
Expected: `ALL PASS (n)`, including the existing `nothing was fetched from outside the app` line, which now also
covers the chapter page and its frame request.

- [ ] **Step 7: Prove the browser checks bite (manual mutations, restore after each)**

1. In `chapter.js` change `l.score >= GOOD` to `l.score > GOOD`; run the check; expect
   `FAIL a score of 0.6 or more is filled...` (`good=12 weak=5`; order 14 sits exactly on 0.6). Undo the edit.
2. In `chapter.js` change `class: out ? "mark out" : "mark"` to `class: "mark"`; expect
   `FAIL only the mark outside ±2 frames is red`. Undo the edit.

Record the two expected FAILs in the commit message body.

- [ ] **Step 8: Captures**

In `review/tools/capture.mjs`, change the header line "Writes PNG screenshots (light and dark) ..." to
"Writes PNG screenshots (light and dark, the chapter view included) ...", and inside the `for (const dark of ...)` loop,
after `await shot(b, \`scene-${t}\`);`:

```javascript
    await b.go(`${demo.base}/chapter/d1`);
    await b.until("document.querySelectorAll('#alignment circle.dot').length > 0", 15000);
    await click(b, "#alignment circle.dot[data-order='4']"); // a weak line: the panel shows why
    await b.until("document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0" +
                  " && document.getElementById('p-heard').textContent !== 'loading…'", 60000);
    await b.js("window.scrollTo(0, 0)");
    await shot(b, `chapter-${t}`);
```

Run: `node review/tools/capture.mjs` and open `chapter-light.png` and `chapter-dark.png` in the printed folder: three
rows visible, one red acceptance mark, the panel with the invented line 4, no game text.

- [ ] **Step 9: Lint and commit**

```bash
pre-commit run --files review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.css review/tools/cdp.mjs review/tools/browser-check.mjs review/tools/capture.mjs review/tests/test_pages.py
git add review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.css review/tools/cdp.mjs review/tools/browser-check.mjs review/tools/capture.mjs review/tests/test_pages.py
git commit -F - <<'EOF'
feat(review): chapter view rows, zoom, line panel and keyboard path (ADR 0051)

Browser check bites: '>' for '>=' GOOD fails the filled/hollow check; dropping the
out class fails the red-mark check.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 6: Script-table contract, runbook and spec record; full check

Recommended model: cheap.

**Files:**
- Create: `docs/script-table.md`
- Modify: `docs/runbook.md` (sections "Reviewing scenes (fleet-review, ADR 0046)", "Demo, browser check and portfolio
  images (ADR 0047)", "Segmenter: scene borders for a chapter")
- Modify: `docs/superpowers/specs/2026-12-03-chapter-view-design.md` (record the four deviations)

**Interfaces:**
- Consumes: everything above (wording, file names, flags).
- Produces: documentation only.

- [ ] **Step 1: Create `docs/script-table.md`**

```markdown
# The script table: what the segmenter reads (ADR 0051)

`fleet-segment` (and `fleet-review serve --table`) read a **table folder** holding two JSONL files: UTF-8, one JSON
object per line, blank lines skipped. Any game can be segmented once an exporter writes these two files from its own
data; nothing else in the fleet knows which game it is.

## `script-table.jsonl`

One row per text box, in any order.

| Field | Type | Meaning |
|---|---|---|
| `scene` | str | The scene id. The chapter is taken from its prefix: `ch1` reads scenes starting `e01_`. |
| `source` | `"evt"` or `"movie"` | An in-engine scene or a pre-rendered movie. |
| `order` | int | The line's position in the game's script; with the scene id it identifies a line (an order may repeat across scenes; `heard.json` and fleet-review key on event and order). |
| `text` | str | The line as shown. Game text: the table folder stays on the maintainer's machine. |
| `voice` | bool (evt rows) | Whether the line is spoken (any non-empty value counts as spoken). Unspoken evt lines still count for `first_order`. |
| `startFrame` | int or null | The frame, from the scene's start, at which the line's text box opens (evt rows). |

## `evt-timeline.jsonl`

One row per timed command in an evt scene: `scene` (str), `startFrame` (int), `duration` (int, frames). The scene's last
frame is the largest `startFrame + duration`. Other fields (`code`, ...) are ignored.

## What is Metaphor-specific

- The `eNN_` prefix rule that maps a chapter (`ch1`) to its scenes.
- That frames come from the game's event files.

A second game writes the same two files. Without event timing it omits `startFrame` and the `evt-timeline.jsonl` rows,
and scene starts come from the picture alone (ADR 0048, approach B). Revisit when a second game exists: replace the
prefix rule with an explicit `chapter` field.

## Who reads what

- `fleet-segment calibrate|run --table <folder>`: both files, every field above.
- `fleet-review serve --table <folder>`: only `script-table.jsonl`, only `scene`, `order` and `text`, and only for the
  one line whose panel is open in the chapter view.
```

- [ ] **Step 2: Runbook**

In `docs/runbook.md`, section "Reviewing scenes (fleet-review, ADR 0046)": after step 3 (the corrections log) insert a
new step and renumber the following ones (4 → 5, 5 → 6):

```markdown
4. **Chapter view** (ADR 0051): the queue links each chapter (`/chapter/<chapter>`). Three rows share one time axis:
   the scenes in their queue colours (a block opens its scene), the acceptance row (at the segmenter run: how many
   frames each confirmed scene's start and end moved, against a shaded ±2-frame band; red outside it) and the
   alignment plot (video time against table order; a dot is filled at a score of 0.6 or more). Drag across the scenes
   to zoom, **Whole chapter** resets. Click a dot, or focus the plot and use the arrow keys and Enter: the panel shows
   the score, a frame, the script line, what was heard and **Open scene at this moment**. The script line needs
   `serve --table <the folder fleet-segment reads>`; heard text needs the run's `heard.json`. A note says when the
   chapter has no run yet, or when `heard.json`/`report.json` come from a run on another video (their hash differs
   from `borders.json`'s); those files are then ignored.
```

In "Demo, browser check and portfolio images (ADR 0047)", replace the browser-check bullet's parenthesis
"(frame keys, Set and Go-to buttons, Save, the timeline, History, no off-site requests)" with
"(frame keys, Set and Go-to buttons, Save, the timeline, History, `?at=`, the chapter view's rows, zoom, panel and
keyboard path, no off-site requests)", append "`chapter.js`," after "`review.js`," in its last sentence, and in the
capture bullet replace "writes light and dark PNGs" with "writes light and dark PNGs (the chapter view included)".
Add one sentence to the section's first line: "The demo also serves an invented segmenter run and script table."

In "Segmenter: scene borders for a chapter", step 4, replace
"It writes `<chapter>\borders.json` and, with `--plot`, `<chapter>\alignment.svg` (a dot plot of the matches; no game text)."
with:

```markdown
   It writes `<chapter>\borders.json`, `<chapter>\lines.json` (times and scores, no text), `<chapter>\heard.json` (what
   the transcriber heard per matched line: derived text, it stays in the footage folder), `<chapter>\report.json` (the
   printed report, for fleet-review's chapter view) and, with `--plot`, `<chapter>\alignment.svg` (a dot plot of the
   matches; no game text). The table folder's format is in [script-table.md](script-table.md).
```

- [ ] **Step 3: Record the deviations in the spec**

In `docs/superpowers/specs/2026-12-03-chapter-view-design.md`:

- Data table, `report.json` row, Content cell: replace "(same keys as stdout, incl. `vs_confirmed`)" with
  "(byte-identical to stdout, incl. `vs_confirmed` and `runtime_s`; written by the CLI)".
- Routes table, `GET /api/chapter/{chapter}` row: replace
  "`acceptance: [{scene, start_frames, end_frames}] or null`" with
  "`acceptance: [{scene, start_frames, end_frames, start_out, end_out}] or null`".
- Add a bullet at the end of the "Routes" bullets:

```markdown
- Added while planning (2026-12-03): `start_out`/`end_out` are true outside ±2 frames, computed on the server so the
  band test runs under pytest and `scripts/mutate.py`. A line's script text is found by its `lines.json` entry's
  `event` and `order`, not by the `eNN_` chapter prefix (the demo chapter `d1` has none).
```

- [ ] **Step 4: Full check**

Run: `scripts/check.sh`
Expected: `pre-commit: ok` and every package's tests `ok`; read each summary line, not the exit code of a pipe.
Then `node review/tools/browser-check.mjs` once more: `ALL PASS (n)`.

- [ ] **Step 5: Commit**

```bash
git add docs/script-table.md docs/runbook.md docs/superpowers/specs/2026-12-03-chapter-view-design.md
git commit -F - <<'EOF'
docs: script-table contract, chapter view runbook, spec record (ADR 0051)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

## Self-review (done while writing)

- **Spec coverage:** heard/report files and `Match.heard` (T1); `--table`, optional files, hash rule, three routes,
  state from the queue logic, effective borders, duration, chapter lookup, token guard (T2, T4); queue links and
  `?at=` (T4); strip, acceptance, alignment, panel, zoom, no wheel zoom, keyboard, textContent, `assets()` (T4, T5);
  demo files and table, `written` (T3); browser check items and captures (T4, T5); mutation checks on the state
  mapping, the band and the hash (T2); `docs/script-table.md` (T6). Out of scope items are untouched.
- **Placeholders:** none; every code step carries its code.
- **Names:** `chapter_dirs`, `load_run`, `Run`, `chapter_payload`, `line_detail`, `script_line`, `scene_state`,
  `acceptance`, `BAND`, `make_client`, `write_run`, `write_table`, `LINES` (test and demo are different modules),
  element ids and `press` keys are used identically across tasks.
- **Resolved (Deviation 4):** the shared segmenter test fixture reuses `order` across scenes, so a line is keyed by its
  event plus order in `heard.json`, the line route and the payload. Task 2's
  `test_lines_sharing_an_order_in_different_events_each_get_their_own_text` pins it.
