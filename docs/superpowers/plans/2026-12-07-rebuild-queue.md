# Queue and leftover clips: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every second of a chapter is a scene or skipped on purpose (ADR 0090), and the review queue shows one card
at a time in dependency order (ADR 0092, the queue half).

**Architecture:** Leftovers are computed live by a pure module (`leftovers.py`) from the shown borders and the
`leftover` rows in `corrections.db`; confirmed leftovers join the scene list in `load_scenes`. The queue keeps
`build_queue` as its one producer, now keyed by stage; `pages.queue_page` renders one work card, and a new
`queue.js` drives skip, leftover choices, Undo toasts and the stage-change line. A leftover page reuses the scene
page's stage and sliders.

**Tech Stack:** Python 3.11, FastAPI, SQLite (`corrections.db`), plain browser JavaScript (no npm), pytest, the
repo's Node checks through `review/tools/cdp.mjs` and headless Edge.

**Spec:** `docs/superpowers/specs/2026-12-07-leftover-clips-design.md` (ADR 0090, all of it) and
`docs/superpowers/specs/2026-12-07-queue-and-bible-redesign-design.md` (ADR 0092, "The queue", "Data and state"
for `QueueItem`, the queue half of "Design system" and "Verification"). The bible half is out of scope. Design
rules: `.claude/skills/fleet-design/SKILL.md` and `docs/superpowers/specs/2026-12-07-design-system-design.md`.

## Global Constraints

- Run every Python test from `review/` with `uv run pytest tests/<file>.py -q` (segmenter: from `segmenter/`).
  Narrow tests while iterating; `scripts/check.sh` runs once, at the end (Task 10), never in two places at once.
- Every behaviour change has a test that is red without it.
- No schema change to `corrections.db`; it stays one append-only table with kinds `set`, `confirm`, `revert`.
- `EPS = 0.0005` (from `state.py`); `MIN_LEFTOVER = 2.0`; a leftover is listed when `end - start >= 2.0 - EPS`.
- Borders saved rounded to 1 ms (`round(x, 3)`). Leftover edges are the neighbours' exact shown borders, never
  snapped; only the preview window start is snapped with `media.snap`.
- Leftover address: `/leftover/<chapter>/<start>-<end>` with 3-decimal seconds (`412.500-453.500`).
- Leftover scene ids `<chapter>-x<NNN>`, one counter per chapter, counting every `leftover` row (reverted ones too).
- Pages say "leftover", never "gap".
- Toast wording, exact: `Added 41 s to ch1-s004.`, `Made ch1-x001 from 41 s.`, `Marked 41 s as nothing to
  describe.`, `Skipped d1-s004 for now.`, `Started pass 1 on d1-s004.` (no Undo), `Confirmed the borders of
  d1-s004.` / `Saved the borders of d1-s004.`
- Design rules (fleet-design): one primary per view (the leftover choices have none); nothing pre-selected; no text
  explaining what a button will do; a disabled control carries a visible reason linked by `aria-describedby`;
  controls 40px; text 4.5:1, edges 3:1, both themes; durations from `--dur` (0 under reduced motion); narrow first.
- Invented demo data only; no absolute user paths; never read footage.
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- ADRs 0090 and 0092 stay **Proposed**.

## Rulings made while planning (recorded in the ledger)

- **R1 Stage line shows the current stage only** (dispatch and the approved Queue C mockup): `<Stage> <done> of
  <total>`; no list of the other stages, so no per-stage ✓ on it. "✓" appears in the stage-change line and the
  all-clear. Replaces the spec's five-name strip.
- **R2 `QueueItem.kind` keeps the chapter page's existing state words** (`conflict`, `neighbour`, `stale`, `low`,
  `new`, `not-run`, `leftover`, and the panel name for Check items) so `chapter.js` and its pills keep working
  unchanged; the chapter redesign may rename them later.
- **R3 The Keep circle inventory entry is the bible controller's**; this page adds the progress bar, the
  chapter-position bar and the leftover player to the inventory.
- **R4 The leftover page shows no "comes back as a leftover" sentence** (mockup predates rule "no text explaining
  what a button will do"); the scene page's moved readout stays.
- **R5 The server returns the toast sentence** (`said`) with `recorded` from `POST /api/leftover/...`, so the
  wording is tested in pytest.
- **R6 A leftover scene whose video changed** is made stale by deriving its `SceneBorders.sha256` with a
  `|video-changed` suffix when the `leftover` row's `based_on` is not the chapter's current `source_sha256`; its
  border rows then no longer match, and `scene_views` marks it stale with no new rule.

## Review Focus

1. **Two chapters loaded:** leftovers, extents and progress are per chapter; a leftover in d2 never bounds by a d1
   scene. Test in Task 1 (`test_two_chapters_do_not_mix`).
2. **A leftover address with float noise** (`412.5-453.5`, `412.5000-453.5`): matched within `EPS`, not by string.
   Test in Task 3 (`test_address_matches_within_eps`).
3. **Double click / two tabs:** the second identical `POST /api/leftover` gets 409 and writes nothing. Test in
   Task 3 (`test_second_post_is_409`).
4. **Undo after the page reloaded:** the toast restored from `sessionStorage` reverts the recorded ids newest first
   and the same leftover is back at the same address. Test in Task 3 (`test_revert_join_brings_back_same_address`)
   and the browser walk in Task 10.
5. **A chapter with no scenes left after reverts / an empty queue:** the all-clear page renders with no primary
   and no error; `/next` redirects to `/`. Test in Task 7 (`test_all_clear_has_no_primary`).

---

### Task 1: `leftovers.py`, the pure computation

**Files:**
- Create: `review/src/fleet_review/leftovers.py`
- Test: `review/tests/test_leftovers.py`

**Interfaces:**
- Consumes: `state.EPS`, `state.SceneView`, `sources.SceneBorders`, `store.Store`, `store.Correction`.
- Produces (exact):
  ```python
  MIN_LEFTOVER = 2.0
  TARGET = "leftover"
  JOINED = "leftover joined: "          # reason prefix of a join row

  @dataclass(frozen=True)
  class Leftover:
      chapter: str
      start: float
      end: float
      before: str | None   # scene whose shown end == start (within EPS)
      after: str | None    # scene whose shown start == end (within EPS)
      @property
      def seconds(self) -> float: ...           # end - start
      @property
      def address(self) -> str: ...             # f"{start:.3f}-{end:.3f}"
      @property
      def url(self) -> str: ...                 # f"/leftover/{chapter}/{address}"

  @dataclass(frozen=True)
  class Stretch:            # a live `leftover` row
      id: str; chapter: str; start: float; end: float; as_: str   # "scene" | "skip"
      correction: Correction

  def secs(x: float) -> str                      # 41.0 -> "41", 28.5 -> "28.5" (one decimal, ".0" dropped)
  def clock(t: float) -> str                     # 412.5 -> "6:52" (floor seconds, m:ss, minutes may pass 59)
  def stretches(store: Store) -> list[Stretch]   # live (not reverted) leftover rows, id order
  def extent(chapter: str, scenes: list[SceneBorders], views: dict[str, SceneView]) -> tuple[float, float] | None
  def find(chapter, scenes, views, store) -> list[Leftover]           # sorted by start
  def all_leftovers(scenes, views, store) -> dict[str, list[Leftover]]  # every chapter with scenes, maybe []
  def coverage(chapter, scenes, views, store) -> int                  # whole per cent, rounded down
  def match(leftovers: list[Leftover], start: float, end: float) -> Leftover | None   # within EPS
  def parse_address(span: str) -> tuple[float, float]                 # ValueError on anything else
  def next_id(store: Store, chapter: str) -> str                      # f"{chapter}-x{n:03d}"
  def joined(store: Store, scene: str) -> list[Correction]            # live border rows with the JOINED reason
  ```

- [ ] **Step 1: Write the failing tests** (`review/tests/test_leftovers.py`). Use the conftest fixtures `data` and
  `store` and its `write_borders`; build views with `scene_views(load_scenes(data, store), store)` once Task 2
  lands; for Task 1 use `load_scenes(data)` (leftover scenes are not needed yet).

```python
import pytest
from conftest import SCENES, write_borders
from fleet_review import leftovers as lv
from fleet_review.sources import load_scenes
from fleet_review.state import scene_views


def views_of(data, store):
    scenes = load_scenes(data)
    return scenes, scene_views(scenes, store)


def gap_scenes(a_end=10.0, b_start=12.0):
    s = [dict(x) for x in SCENES]
    s[0]["end"] = a_end
    s[1]["start"] = b_start
    return s


def test_a_hole_of_two_seconds_is_a_leftover(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 12.0))
    scenes, views = views_of(tmp_path, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [
        (10.0, 12.0, "ch1-s001", "ch1-s002")
    ]
    assert got[0].address == "10.000-12.000" and got[0].url == "/leftover/ch1/10.000-12.000"


def test_a_hole_under_two_seconds_is_ignored(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 11.999))
    scenes, views = views_of(tmp_path, store)
    assert lv.find("ch1", scenes, views, store) == []


def test_a_shortened_scene_leaves_a_leftover_from_its_shown_border(data, store):
    # ch1-s002 shows 10..30; its corrected end 25 frees 25..30 before ch1-s003 (machine start 30)
    scenes = load_scenes(data)
    s2 = next(s for s in scenes if s.scene == "ch1-s002")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=s2.sha256)
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [
        (25.0, 30.0, "ch1-s002", "ch1-s003")
    ]


def test_a_shortened_first_scene_leaves_one_at_the_extent_start(data, store):
    scenes = load_scenes(data)
    s1 = scenes[0]
    store.add("ch1-s001", "border.start", "set", 4.0, based_on=s1.sha256)
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [(0.0, 4.0, None, "ch1-s001")]


def test_a_stale_correction_shows_and_covers_the_machine_border(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 25.0, based_on="old-hash")  # stale: never applied
    views = scene_views(scenes, store)
    assert lv.find("ch1", scenes, views, store) == []


def test_a_skipped_stretch_covers(data, store):
    scenes = load_scenes(data)
    s2 = next(s for s in scenes if s.scene == "ch1-s002")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=s2.sha256)
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {
            "chapter": "ch1",
            "as": "skip",
            "start": 25.0,
            "end": 30.0,
            "source_sha256": scenes[0].source_sha256,
        },
        based_on=scenes[0].source_sha256,
        producer="fleet-review",
        reason="nothing to describe here",
    )
    views = scene_views(scenes, store)
    assert lv.find("ch1", scenes, views, store) == []
    assert lv.coverage("ch1", scenes, views, store) == 100


def test_a_side_touching_a_skip_has_no_scene(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 16.0))
    scenes, _ = views_of(tmp_path, store)
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {
            "chapter": "ch1",
            "as": "skip",
            "start": 10.0,
            "end": 13.0,
            "source_sha256": scenes[0].source_sha256,
        },
        based_on=scenes[0].source_sha256,
        producer="fleet-review",
    )
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [(13.0, 16.0, None, "ch1-s002")]


def test_coverage_rounds_down(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 12.0))  # 2 s of 50 s: 96%
    scenes, views = views_of(tmp_path, store)
    assert lv.coverage("ch1", scenes, views, store) == 96


def test_two_chapters_do_not_mix(tmp_path, store):
    write_borders(tmp_path, SCENES, "ch1")
    d2 = [dict(x, scene=x["scene"].replace("ch1", "ch2")) for x in SCENES]
    d2[1]["start"] = 13.0
    write_borders(tmp_path, d2, "ch2")
    scenes, views = views_of(tmp_path, store)
    got = lv.all_leftovers(scenes, views, store)
    assert got["ch1"] == []
    assert [(x.chapter, x.start, x.end) for x in got["ch2"]] == [("ch2", 10.0, 13.0)]


def test_next_id_counts_reverted_rows_and_never_s_ids(store):
    c = store.add(
        "ch1-x001", "leftover", "set", {"chapter": "ch1", "as": "skip", "start": 1.0, "end": 4.0}
    )
    store.revert(c.id)
    store.add("ch1-s009", "border.end", "set", 3.0)
    assert lv.next_id(store, "ch1") == "ch1-x002"
    assert lv.next_id(store, "ch2") == "ch2-x001"


@pytest.mark.parametrize(
    "span", ["1-2", "a-b", "1.000", "-1.000-2.000", "nan-2.000", "2.000-1.000"]
)
def test_parse_address_refuses(span):
    with pytest.raises(ValueError):
        lv.parse_address(span)


def test_secs_and_clock():
    assert lv.secs(41.0) == "41" and lv.secs(28.5) == "28.5" and lv.secs(2.04) == "2"
    assert lv.clock(412.5) == "6:52" and lv.clock(3725) == "62:05"
```

  `parse_address` accepts only `^\d+\.\d{3}-\d+\.\d{3}$` with start < end (so `"1-2"` is refused).

- [ ] **Step 2: Run, expect failure:** `cd review && uv run pytest tests/test_leftovers.py -q` → ImportError.

- [ ] **Step 3: Implement** `leftovers.py`:

```python
"""Leftover clips (ADR 0090): stretches of a chapter in no scene, computed from the shown borders, never stored."""

import math
import re
from dataclasses import dataclass

from .sources import SceneBorders
from .state import EPS, SceneView
from .store import Correction, Store

MIN_LEFTOVER = 2.0
TARGET = "leftover"
JOINED = "leftover joined: "
_ADDRESS = re.compile(r"(\d+\.\d{3})-(\d+\.\d{3})")


@dataclass(frozen=True)
class Leftover:
    chapter: str
    start: float
    end: float
    before: str | None
    after: str | None

    @property
    def seconds(self) -> float:
        return self.end - self.start

    @property
    def address(self) -> str:
        return f"{self.start:.3f}-{self.end:.3f}"

    @property
    def url(self) -> str:
        return f"/leftover/{self.chapter}/{self.address}"


@dataclass(frozen=True)
class Stretch:
    id: str
    chapter: str
    start: float
    end: float
    as_: str
    correction: Correction


def secs(x: float) -> str:
    return f"{x:.1f}".removesuffix(".0")


def clock(t: float) -> str:
    n = int(math.floor(t))
    return f"{n // 60}:{n % 60:02d}"


def _live(store: Store, target: str) -> list[Correction]:
    rows = [c for c in store.history() if c.target == target]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    return [c for c in rows if c.kind != "revert" and c.id not in undone]


def stretches(store: Store) -> list[Stretch]:
    out = []
    for c in _live(store, TARGET):
        v = c.value if isinstance(c.value, dict) else {}
        try:
            out.append(
                Stretch(
                    c.scene, str(v["chapter"]), float(v["start"]), float(v["end"]), str(v["as"]), c
                )
            )
        except (KeyError, TypeError, ValueError):
            continue  # a malformed row covers nothing; History still lists it
    return out


def _chapter_scenes(chapter, scenes, views):
    return [views[s.scene] for s in scenes if s.chapter == chapter and s.scene in views]


def extent(chapter, scenes, views):
    vs = _chapter_scenes(chapter, scenes, views)
    if not vs:
        return None
    lo = min(min(v.borders.start, v.start.value) for v in vs)
    hi = max(max(v.borders.end, v.end.value) for v in vs)
    return lo, hi


def _merged(intervals):
    out: list[list[float]] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + EPS:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def find(chapter, scenes, views, store) -> list[Leftover]:
    ext = extent(chapter, scenes, views)
    if ext is None:
        return []
    vs = _chapter_scenes(chapter, scenes, views)
    covered = [(v.start.value, v.end.value) for v in vs]
    covered += [
        (s.start, s.end) for s in stretches(store) if s.chapter == chapter and s.as_ == "skip"
    ]
    holes, at = [], ext[0]
    for a, b in _merged(covered):
        if a > at:
            holes.append((at, min(a, ext[1])))
        at = max(at, b)
    if at < ext[1]:
        holes.append((at, ext[1]))
    out = []
    for a, b in holes:
        if b - a < MIN_LEFTOVER - EPS:
            continue
        before = next((v.borders.scene for v in vs if abs(v.end.value - a) < EPS), None)
        after = next((v.borders.scene for v in vs if abs(v.start.value - b) < EPS), None)
        out.append(Leftover(chapter, a, b, before, after))
    return out


def all_leftovers(scenes, views, store):
    return {ch: find(ch, scenes, views, store) for ch in sorted({s.chapter for s in scenes})}


def coverage(chapter, scenes, views, store) -> int:
    ext = extent(chapter, scenes, views)
    if ext is None or ext[1] <= ext[0]:
        return 100
    left = sum(x.seconds for x in find(chapter, scenes, views, store))
    return math.floor(100 * (1 - left / (ext[1] - ext[0])) + 1e-9)


def match(leftovers, start, end):
    return next(
        (x for x in leftovers if abs(x.start - start) < EPS and abs(x.end - end) < EPS), None
    )


def parse_address(span: str) -> tuple[float, float]:
    m = _ADDRESS.fullmatch(span)
    if not m:
        raise ValueError(f"not a leftover address: {span!r}")
    a, b = float(m.group(1)), float(m.group(2))
    if not a < b:
        raise ValueError("a leftover's start must be before its end")
    return a, b


def next_id(store: Store, chapter: str) -> str:
    pat = re.compile(rf"{re.escape(chapter)}-x(\d{{3}})")
    n = max(
        (
            int(m.group(1))
            for c in store.history()
            if c.target == TARGET and (m := pat.fullmatch(c.scene))
        ),
        default=0,
    )
    return f"{chapter}-x{n + 1:03d}"


def joined(store: Store, scene: str) -> list[Correction]:
    """Live join rows on this scene: the effective border row whose reason starts with JOINED."""
    out = []
    for target in ("border.start", "border.end"):
        c = store.effective(scene, target)
        if c is not None and (c.reason or "").startswith(JOINED):
            out.append(c)
    return out
```

  Note: the skip covers even where a scene later grows into it (spec: the scene wins); `_merged` handles overlap.

- [ ] **Step 4: Run** `uv run pytest tests/test_leftovers.py -q` → all pass.
- [ ] **Step 5: Mutation check** `uv run python ../scripts/mutate.py` on the `MIN_LEFTOVER - EPS` comparison and the
  `abs(v.end.value - a) < EPS` side test (read `scripts/mutate.py --help` for its arguments); every mutant must be
  killed. Record the result in the task report.
- [ ] **Step 6: Commit** `feat(review): compute leftover clips live from the shown borders (ADR 0090)`.

---

### Task 2: Leftover scenes in the scene list, export, History and the scene page

**Files:**
- Modify: `review/src/fleet_review/sources.py` (`load_scenes`)
- Modify: `review/src/fleet_review/app.py` (`state()`, `proxy_jobs`), `review/src/fleet_review/export.py`
- Modify: `review/src/fleet_review/pages.py` (`TARGETS` in `history_page`, the scene page kicker)
- Test: `review/tests/test_sources.py`, `review/tests/test_leftovers.py` (export cases), `review/tests/test_pages.py`

**Interfaces:**
- Consumes: Task 1's `leftovers.stretches`, `TARGET`.
- Produces: `load_scenes(data: Path, store: Store | None = None) -> list[SceneBorders]` (leftover scenes appended
  when a store is given); `pages.KIND_WORDS = {"evt": "in-engine scene", "movie": "movie", "leftover": "leftover"}`.

- [ ] **Step 1: Failing tests.**
  - `load_scenes(data, store)` with a live `"as": "scene"` row `ch1-x001` 25.0-30.0 returns a `SceneBorders`
    with `event=""`, `kind="leftover"`, `confidence="high"`, `cuts=()`, `events=()`,
    `sha256 == border_sha({"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 25.0, "end": 30.0})`,
    `producer="fleet-review"`, the chapter's `source`/`source_sha256`, sorted by `(chapter, start)`.
  - A reverted row, an `"as": "skip"` row, or a row for a chapter with no `borders.json` adds nothing.
  - A `borders.json` scene with the same id wins (the row is ignored).
  - **Staleness (R6):** after writing the three rows (leftover set + `border.start`/`border.end` confirm with
    `based_on=` that sha), `scene_views` shows the scene reviewed and not stale; rewriting `src.mkv` with other bytes
    and rewriting `borders.json` with `write_borders` (new `source_sha256`) makes the view `stale is True`.
  - `export(data, store)` writes `{"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 25.0, "end": 30.0}`
    in `scenes` and `"skipped": [{"id": "ch1-x002", "start": 30.0, "end": 33.0}]` for a skip row of ch1; a chapter
    with no skips has no `skipped` key.
  - `history_page("ch1-x001", rows)` labels target `leftover` as "Leftover" (assert the text in the HTML).
  - `scene_page` for a leftover scene's view shows "leftover" in its kicker and "in-engine scene" for an `evt` one.

- [ ] **Step 2: Run, expect failures.**

- [ ] **Step 3: Implement.**
  - `sources.load_scenes(data, store=None)`: after reading every `borders.json`, if `store` is given, for each
    `leftovers.stretches(store)` with `as_ == "scene"` whose chapter has a doc and whose id is not already a scene,
    build:
    ```python
    entry = {"scene": st.id, "event": "", "kind": "leftover", "start": st.start, "end": st.end}
    sha = border_sha(entry)
    if st.correction.based_on != doc["source_sha256"]:
        sha += "|video-changed"  # R6: the video changed since this leftover was confirmed
    SceneBorders(
        chapter,
        st.id,
        "",
        "leftover",
        st.start,
        st.end,
        "high",
        (),
        (),
        (),
        sha,
        "fleet-review",
        doc["source"],
        doc["source_sha256"],
    )
    ```
    Import `leftovers` inside the function to avoid an import cycle (`leftovers` imports `sources`). Keep `_scene`'s
    `evt`/`movie` check for `borders.json` entries.
  - `app.state()` and `proxy_jobs` and `export.export` call `load_scenes(data, store)`. Leave the names callers on
    `load_scenes(data)` (names never read leftover scenes).
  - `export`: after `scenes`, add `"skipped": [{"id", "start", "end"}]` from `stretches(store)` with
    `as_ == "skip"` and this chapter, sorted by start, only when non-empty.
  - `pages.TARGETS["leftover"] = "Leftover"`; the scene page kicker uses `KIND_WORDS.get(s.kind, s.kind)` and drops
    an empty event: `" · ".join(x for x in (f"Scene {s.scene}", s.event, KIND_WORDS.get(s.kind, s.kind)) if x)`.

- [ ] **Step 4: Run** `uv run pytest tests/test_sources.py tests/test_leftovers.py tests/test_pages.py tests/test_app.py -q`.
- [ ] **Step 5: Commit** `feat(review): confirmed leftovers are scenes; export writes skipped stretches (ADR 0090)`.

---

### Task 3: The leftover endpoints

**Files:**
- Modify: `review/src/fleet_review/app.py`
- Test: `review/tests/test_leftover_app.py` (new)

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces:
  - `POST /api/leftover/{chapter}/{span}` body `{"action": "before"|"after"|"scene"|"skip", "start"?, "end"?}` →
    `{"recorded": [ids], "said": str}`.
  - `GET /media/leftover/{chapter}/{span}/preview` → the mp4, header `X-Preview-Start`.
  - App helper `leftover_window(lo: Leftover) -> tuple[float, float]` = `(snap(max(0.0, lo.start - 2.0)), lo.end + 2.0)`,
    exported as `pages.leftover_window` (pure, in `pages.py`, so the page and the route agree).

- [ ] **Step 1: Failing tests** (use the `client`, `store`, `data` fixtures; read `conftest.py` for `client` and
  `calls`). Build a leftover by `store.add("ch1-s002", "border.end", "set", 25.0, based_on=<s2 sha>)` → leftover
  `25.000-30.000` before `ch1-s002`, after `ch1-s003`. Tests (each exact):
  - `test_before_writes_one_end_row_on_the_previous_scene`: `action=before` → one new row: scene `ch1-s002`,
    target `border.end`, kind `set`, value `30.0`, `based_on` = s2's `SceneBorders.sha256`, producer `test`,
    reason `"leftover joined: 25.000-30.000"`; response `said == "Added 5 s to ch1-s002."`; the leftover is gone
    (`GET /api/queue` has no `panel == "leftover"` item).
  - `test_after_writes_one_start_row_on_the_next_scene`: mirror, target `border.start` on `ch1-s003`, value 25.0,
    `said == "Added 5 s to ch1-s003."`.
  - `test_a_join_does_not_confirm_the_neighbour`: after `before`, `ch1-s002` is still not reviewed.
  - `test_a_confirmed_neighbour_stays_confirmed`: confirm both borders of ch1-s003 first, then `after` → reviewed.
  - `test_scene_writes_three_rows_and_confirms`: `action=scene` with no start/end → rows `leftover` (value
    `{"chapter": "ch1", "as": "scene", "start": 25.0, "end": 30.0, "source_sha256": <sha>}`, `based_on` that sha,
    producer `fleet-review`), `border.start` confirm 25.0 and `border.end` confirm 30.0 with
    `based_on=border_sha(entry)`; `said == "Made ch1-x001 from 5 s."`; the scene `ch1-x001` is confirmed.
  - `test_trimmed_scene_leaves_the_pieces`: set ch1-s002's end to 20.0 instead (leftover `20.000-30.000`), save
    `scene` 22.5-27.0 → the leftovers are exactly `20.000-22.500` and `27.000-30.000`.
  - `test_scene_outside_the_leftover_is_400_and_writes_nothing`: start 24.0 → 400, row count unchanged; end 31.0 →
    400; start ≥ end → 400.
  - `test_skip_writes_one_row`: one `leftover` row with `"as": "skip"`, reason `"nothing to describe here"`;
    `said == "Marked 5 s as nothing to describe."`; the leftover is gone.
  - `test_before_at_extent_start_is_400`: shorten ch1-s001's start to 4.0 → leftover `0.000-4.000` has no before;
    `action=before` → 400, nothing written. Mirror for `after` at the extent end (shorten ch1-s003's end to 45.0).
  - `test_a_side_touching_a_skip_has_no_add`: per Task 1's skip case, `before` → 400.
  - `test_second_post_is_409`: the same `skip` twice → second is 409 with body containing "This stretch changed",
    row count unchanged.
  - `test_address_matches_within_eps`: `POST /api/leftover/ch1/25.000-30.000` works; `25.0-30.0` → 404 (not an
    address); `25.0004-…` is not parseable either (3 decimals only) → 404.
  - `test_unknown_action_is_400`, `test_unknown_chapter_is_404`.
  - `test_revert_join_brings_back_same_address`: `before`, then `POST /api/correction/<id>/revert` → `/api/queue`
    has a leftover item whose `url == "/leftover/ch1/25.000-30.000"`.
  - `test_x_counter_skips_reverted`: `scene`, revert its three rows newest first, `scene` again → `ch1-x002`.
  - `test_join_onto_a_leftover_scene_keeps_it_fresh`: make `ch1-x001` from 25-28 (trim), then the remaining
    leftover 28-30 is 2 s → `before` joins onto `ch1-x001` (border.end 30.0); `ch1-x001` view is not stale and its
    end shows 30.0.
  - `test_join_onto_a_stale_neighbour_clears_that_border_only`: give ch1-s002 a stale `border.start` row
    (`based_on="old"`) and a fresh `border.end` 25.0; `before` → ch1-s002's end row is fresh (value 30.0), its start
    still stale, and the view stays stale.
  - `test_leftover_preview_404_for_a_non_leftover` and `test_leftover_preview_window` (with the `calls` fixture: the
    ffmpeg call's window starts at `snap(23.0) == 23.0` and ends at 32.0).
  - `test_neighbour_changed_after_a_join`: after `before` on ch1-s002 (not confirmed) the queue's first border item
    for ch1-s001 or ch1-s003 says "neighbour changed" (Task 5 rewrites this sentence; assert `kind == "neighbour"`
    once Task 5 lands, and until then the old reason prefix).

- [ ] **Step 2: Run, expect failures.**

- [ ] **Step 3: Implement** in `create_app`:

```python
def leftover_of(chapter: str, span: str):
    """(scenes, views, ds, the current leftover) or 404/409; nothing is written before this passes."""
    try:
        a, b = leftovers.parse_address(span)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    scenes, views, ds = state()
    if chapter not in {s.chapter for s in scenes}:
        raise HTTPException(404, f"no chapter {chapter}")
    lo = leftovers.match(leftovers.find(chapter, scenes, views, store), a, b)
    if lo is None:
        raise HTTPException(409, "This stretch changed: reload to see the current leftovers")
    return scenes, views, ds, lo


@app.post("/api/leftover/{chapter}/{span}")
def leftover_action(chapter: str, span: str, body: dict):
    action = body.get("action")
    if action not in ("before", "after", "scene", "skip"):
        raise HTTPException(400, "action must be before, after, scene or skip")
    with LEFTOVER_LOCK:  # module-level threading.Lock(): the check and the rows are one step
        scenes, views, _, lo = leftover_of(chapter, span)
        n = leftovers.secs(lo.seconds)
        if action in ("before", "after"):
            name = lo.before if action == "before" else lo.after
            if name is None:
                raise HTTPException(400, f"no scene {action} this leftover")
            v = views[name]
            target, value = (
                ("border.end", lo.end) if action == "before" else ("border.start", lo.start)
            )
            c = store.add(
                name,
                target,
                "set",
                round(value, 3),
                based_on=v.borders.sha256,
                producer=v.borders.producer,
                reason=f"{leftovers.JOINED}{lo.address}",
            )
            return {"recorded": [c.id], "said": f"Added {n} s to {name}."}
        sha = next(s.source_sha256 for s in scenes if s.chapter == chapter)
        new = leftovers.next_id(store, chapter)
        if action == "skip":
            c = store.add(
                new,
                leftovers.TARGET,
                "set",
                {
                    "chapter": chapter,
                    "as": "skip",
                    "start": lo.start,
                    "end": lo.end,
                    "source_sha256": sha,
                },
                based_on=sha,
                producer="fleet-review",
                reason=body.get("reason") or "nothing to describe here",
            )
            return {"recorded": [c.id], "said": f"Marked {n} s as nothing to describe."}
        try:
            start = round(float(body.get("start", lo.start)), 3)
            end = round(float(body.get("end", lo.end)), 3)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "start and end are seconds") from e
        if not (
            isfinite(start) and isfinite(end) and lo.start - EPS <= start < end <= lo.end + EPS
        ):
            raise HTTPException(
                400, "start and end must stay inside the leftover, start before end"
            )
        entry = {"scene": new, "event": "", "kind": "leftover", "start": start, "end": end}
        rows = [
            store.add(
                new,
                leftovers.TARGET,
                "set",
                {
                    "chapter": chapter,
                    "as": "scene",
                    "start": start,
                    "end": end,
                    "source_sha256": sha,
                },
                based_on=sha,
                producer="fleet-review",
                reason=body.get("reason"),
            )
        ]
        for k in ("start", "end"):
            rows.append(
                store.add(
                    new,
                    f"border.{k}",
                    "confirm",
                    entry[k],
                    based_on=border_sha(entry),
                    producer="fleet-review",
                )
            )
        return {
            "recorded": [c.id for c in rows],
            "said": f"Made {new} from {leftovers.secs(end - start)} s.",
        }
```

  The preview route mirrors `preview()`: `leftover_of` (but a 409 there becomes 404: wrap and re-raise 404),
  window from `pages.leftover_window(lo)`, `from`/`to` clamped into it, source from any scene view of the chapter,
  `chapter_spans(views.values())` for the span, same `FileResponse` and header.

- [ ] **Step 4: Run** `uv run pytest tests/test_leftover_app.py tests/test_app.py -q`.
- [ ] **Step 5: Mutation checks** on the inward-only comparison, the join target choice and `name is None`.
- [ ] **Step 6: Commit** `feat(review): leftover actions and preview endpoints (ADR 0090)`.

---

### Task 4: The segmenter skips leftover scenes

**Files:**
- Modify: `segmenter/src/fleet_segment/pipeline.py` (`_known`, `calibrate`), `segmenter/src/fleet_segment/borders.py`
  (`map_blank`), `segmenter/src/fleet_segment/calibrate.py` (`samples_from`)
- Test: `segmenter/tests/test_pipeline.py`, `segmenter/tests/test_borders.py`, `segmenter/tests/test_calibrate.py`,
  `segmenter/tests/test_cutting.py`

- [ ] **Step 1: Failing tests:**
  - `map_blank([{"scene": "ch1-x001", "start": 0, "end": 10, "leftover": True}], {"e1": 5.0}, known)` leaves
    `known` empty and returns no note for it.
  - `_known` on a chapter dir whose `borders.confirmed.json` holds a `kind: "leftover"` entry returns it in `blank`
    with `"leftover": True`, so `run`'s `taken` still lists it.
  - `samples_from` takes no sample from a `kind: "leftover"` entry even when `events_by_scene` maps it.
  - `assign_ids("ch1", ["e1"], {}, ["ch1-x001"])` gives `{"e1": "ch1-s001"}` (unchanged by an `x` id).
  - `cut_chapter` cuts `ch1-x001` from a `borders.confirmed.json` (follow the existing test pattern in
    `test_cutting.py`; if it already passes, note it as a guard, not a red test).
- [ ] **Step 2: Run** `cd segmenter && uv run pytest -q tests/test_borders.py tests/test_pipeline.py tests/test_calibrate.py` → red.
- [ ] **Step 3: Implement:** `_known` adds `"leftover": s.get("kind") == "leftover"` to each blank entry;
  `map_blank` `continue`s on `b.get("leftover")`; `calibrate` filters `s.get("kind") != "leftover"` before
  `map_blank`; `samples_from` `continue`s on `c.get("kind") == "leftover"`.
- [ ] **Step 4: Run** the segmenter tests → pass.
- [ ] **Step 5: Commit** `feat(segmenter): never map or calibrate on leftover scenes (ADR 0090)`.

---

### Task 5: Queue model: stages, sentences, skips, leftover and describe-again items, progress

**Files:**
- Modify: `review/src/fleet_review/state.py`, `review/src/fleet_review/app.py`, `review/src/fleet_review/chapter.py`
  (`scene_state`), `bible.py`, `namecands.py`, `pass2review.py` (their `queue_items`), `pages.py` (drop `BADGES`
  and `_RANK_PILL` users only as far as needed to keep the old page rendering until Task 7)
- Test: `review/tests/test_state.py`, `review/tests/test_queue_app.py` (new), and every test that asserted an old
  reason string or `rank` (`grep -rn "rank\|not reviewed\|neighbour changed\|low confidence" review/tests`)

**Interfaces:**
- Produces:
  ```python
  @dataclass(frozen=True)
  class QueueItem:
      scene: str
      panel: str      # borders | leftover | run-<type> | card | names | bible | pass2
      stage: int      # 0 file problem (a note, not a card), 1 Disagree, 2 Borders, 3 Leftovers, 4 Describe, 5 Check
      reason: str     # one plain sentence
      url: str | None = None
      kind: str = ""  # the chapter page's state word (R2)
      skipped: bool = False
      @property
      def key(self) -> tuple[str, str, str]: return (self.panel, self.scene, self.url or "")

  STAGES = {1: "Disagree", 2: "Borders", 3: "Leftovers", 4: "Describe", 5: "Check"}
  PANEL_ORDER = {"borders": 0, "leftover": 1, "card": 3, "names": 4, "bible": 5, "pass2": 6}  # run-*: 2

  def build_queue(scenes, store, drafts, more=(), not_run=None, leftover_items=(), skips: Mapping[tuple, int] = {})
      -> list[QueueItem]
      # skips: key -> the stage it was skipped in, insertion order = oldest skip first
  def leftover_item(lo: Leftover, first_scene: str) -> QueueItem
  @dataclass(frozen=True)
  class Progress: done: int; total: int; stage_done: dict[int, int]; stage_open: dict[int, int]
  def progress(items: list[QueueItem], chapter_of: Mapping[str, str], chapter: str,
               stage_done: Mapping[int, int]) -> Progress
  ```
  `chapter_of` maps scene id → chapter. `/api/queue` returns each item's `scene, panel, stage, reason, url, kind,
  skipped`; `rank` is gone.

**The sentences (exact; `clock` and `secs` from `leftovers`):**

| Reason | stage | kind | Sentence |
|---|---|---|---|
| conflict with prev | 1 | conflict | `Two saves disagree: {prev} now ends at {clock(prev_end)}, after this scene starts at {clock(start)}.` |
| conflict with next | 1 | conflict | `Two saves disagree: {next} now starts at {clock(next_start)}, before this scene ends at {clock(end)}.` |
| neighbour changed (moved) | 2 | neighbour | `You moved {s}'s {end\|start} by {delta:+.1f} s, so this {start\|end} may need to follow.` |
| neighbour changed (confirmed) | 2 | neighbour | `You confirmed {s}'s {end\|start}, so this {start\|end} may need to follow.` |
| neighbour changed (revert) | 2 | neighbour | `You undid a change to {s}'s {end\|start}, so this {start\|end} may need to follow.` |
| stale | 2 | stale | `The machine borders changed after you confirmed them; check them again.` |
| stale leftover scene | 2 | stale | `The video changed since this leftover was confirmed.` |
| low confidence | 2 | low | `The machine is unsure here: {reasons joined by "; "}.` |
| not reviewed | 2 | new | `Nobody has checked these borders yet.` |
| leftover | 3 | leftover | `{secs} s after {before} are in no scene.` (no before: `{secs} s before {after} are in no scene.`) |
| job not run | 4 | not-run | `The borders are confirmed; {label lower} has not run on this scene yet.` |
| describe again | 4 | not-run | `Described before the leftover was joined; {label lower} has to run again.` |
| card not reviewed | 5 | card | `The scene card draft is waiting for you.` |
| card stale | 5 | card | `The card draft changed after you reviewed it.` |
| bible not confirmed | 5 | bible | `The story bible for {chapter} is not confirmed yet.` |
| names undecided | 5 | names | `{n} speakers in {chapter} have no name decided yet.` |
| names out of date | 5 | names | `names.json for {chapter} is out of date; rewrite it.` |
| names held back | 5 | names | `Names for {chapter} are held back: {parts}.` |
| pass 2 stale | 5 | pass2 | `Pass 2 ran again after your review.` |
| importance unconfirmed | 5 | pass2 | `The importance of this scene's lines is not confirmed yet.` |
| pass 2 not reviewed | 5 | pass2 | `The pass 2 texts are waiting for you.` |
| pass 2 flag | 5 | pass2 | `Pass 2 flagged this scene: {flag}.` |
| full review | 5 | pass2 | `A sampled entry in this chapter was wrong; review every entry here.` |
| accuracy need / unsure | 5 | pass2 | `{n} sampled entries need a verdict.` / `{n} unsure verdicts need a decision.` |
| bible skipped, names skipped, pass 2 unreadable | 0 | problem | `Can't read: {the error text}` |

  The conflict sentence is built in `build_queue` from the views (prev's `end.value` against this `start.value`,
  next's `start.value` against this `end.value`, same `EPS` test as `scene_views`), not by parsing
  `SceneView.conflict` (which stays as is for the scene page note). The neighbour sentence: the item scene is the
  `next` of `last.scene` → "this start" follows "{s}'s end"; it is the `prev` → "this end" follows "{s}'s start";
  the moved border is `last.target`.

- [ ] **Step 1: Failing tests** in `test_state.py` (rewrite the rank tests; keep their scenarios):
  - stage of every reason above (one test per row, exact sentence and kind);
  - `test_chapter_order_inside_a_stage`: a low-confidence ch1-s003 and a stale ch1-s001 → ch1-s001 first (chapter
    order), both stage 2; the old rank order is gone;
  - `test_after_a_border_save_the_next_scene_is_first`: confirm ch1-s001's end with a move → ch1-s002's neighbour
    item is the first stage-2 item in chapter order after ch1-s001 is no longer queued;
  - `test_a_leftover_after_every_border_item` and `test_not_run_after_every_leftover` and
    `test_check_items_last_in_panel_order` (card, names, bible, pass2);
  - `test_a_skipped_item_is_last_in_its_stage_only`: skip ch1-s001's border item → it is after ch1-s003's border item
    but before any stage-3 item; `skipped is True`;
  - `test_a_skip_ends_when_the_item_changes_stage`: skip recorded at stage 2, item now stage 1 → not skipped;
  - `test_oldest_skip_first`: skip A then B → order …, A, B;
  - `test_file_problems_are_stage_0`;
  - progress: `done + open == total`; a stale confirmed scene moves one from done to open; a leftover adds one.
  In `test_queue_app.py` (app level, `client` fixture):
  - `POST /api/queue/skip {"key": [...], "on": true}` → 200, `/api/queue` lists it last in its stage with
    `skipped: true`; `on: false` restores; an unknown key → 400; `/next` honours a skip (skip the first item → `/next`
    redirects to the second item's url);
  - a leftover item is in `/api/queue` with `panel == "leftover"`, `stage == 3`, `url` the address and `scene` the
    scene before it (or the chapter's first scene when it has none: `test_leftover_before_the_first_scene_sorts`);
  - describe again: with a fake runner (see `tests/test_run_panel.py` for how a runner is faked) whose snapshot
    state is `done` and a results folder `<data>/ch1-s002/pass1/x.json` with an mtime older than a join row on
    ch1-s002 → a stage-4 item with the describe-again sentence; touching the results file newer clears it; reverting
    the join clears it.
  - `/api/queue` items have no `rank`.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement.**
  - `state.py`: the dataclass above; `build_queue` assigns stage/kind/sentence per the table, appends
    `leftover_items` and `more`, then:
    ```python
    skip_pos = {k: i for i, k in enumerate(skips)}


    def is_skipped(i):
        return i.key in skips and skips[i.key] == i.stage


    items = [dataclasses.replace(i, skipped=is_skipped(i)) for i in items]
    return sorted(
        items,
        key=lambda i: (
            i.stage,
            skip_pos[i.key] + 1 if i.skipped else 0,
            order.get(i.scene, len(order)),
            PANEL_ORDER.get(i.panel, 2),
        ),
    )
    ```
    `leftover_item(lo, first_scene)` → `QueueItem(lo.before or first_scene, "leftover", 3, sentence, url=lo.url,
    kind="leftover")`. The stale sentence depends on `v.borders.kind == "leftover"`.
  - `progress(...)`: open per stage counts the chapter's items with `stage > 0` (by `chapter_of[item.scene]`);
    `done = sum(stage_done.values())`, `total = done + open`.
  - Producers (`bible.queue_items`, `namecands.queue_items`, `pass2review.queue_items`, `verdict_items`,
    `app.names_items`) pass stage, sentence and kind per the table.
  - `app.py`: `skips: dict[tuple, int] = {}` in `create_app` (insertion-ordered); `queue()` builds
    `leftover_items` from `leftovers.all_leftovers` (first scene per chapter as `extra_items` does), prunes `skips`
    of keys no longer in the queue, passes `skips`; `not_run` adds the describe-again test:
    ```python
    def described_before_join(scene: str, t) -> bool:
        rows = leftovers.joined(store, scene)
        folder = data / scene / t.results
        if not rows or not folder.is_dir():
            return False
        newest = max((p.stat().st_mtime for p in folder.rglob("*") if p.is_file()), default=None)
        made = max(datetime.fromisoformat(c.made_at).timestamp() for c in rows)
        return newest is not None and made > newest
    ```
    (a join row that is stale is not "live": `joined` uses `store.effective`; also skip it when the scene's view
    `stale` is true for that border). State `none` → the not-run sentence; state `done` and `described_before_join`
    → the describe-again sentence. `POST /api/queue/skip`: body `key` a 3-list of strings and `on` a bool, else 400;
    the key must be a current deck item's key (stage > 0) for `on: true`, or in `skips` for `on: false`, else 400;
    returns `{"skipped": bool}`. `stage_done(chapter)` in app: stage 2 = confirmed non-leftover scenes of the
    chapter; stage 3 = live `leftover` stretches of the chapter + live join rows on its scenes; stage 4 = job types
    in state `done` or `running` on runnable scenes (0 without a runner) minus describe-again ones; stage 5 =
    reviewed cards + pass 2 texts reviewed + 1 for a confirmed bible + 1 for decided names (a chapter view with a
    doc). Wrap each source in the same `SourceError`/`BibleFileError` guards `extra_items` uses.
  - `chapter.scene_state` returns `(item.kind, item.reason)` for a queued scene; `pages.BADGES` and `_RANK_PILL`
    go once Task 7 lands (keep the old queue page compiling now by mapping `i.stage` to a pill: 1 → bad, else todo).
  - `/api/queue` returns `{k: v for k, v in i.__dict__.items()}` (no rank).
- [ ] **Step 4: Run** `uv run pytest -q` (the whole review suite: many files assert reasons) → pass.
- [ ] **Step 5: Mutation checks** on the sort key, the stage map, and `is_skipped`'s stage test.
- [ ] **Step 6: Commit** `feat(review): queue stages in dependency order, plain sentences, skips (ADR 0092)`.

---

### Task 6: Design-system additions: progress bar, chapter-position bar, leftover player

**Files:**
- Modify: `review/src/fleet_review/static/review.css`, `review/src/fleet_review/styleguide.py`,
  `review/tools/design-rules.mjs`, `review/tools/design-check.mjs` (only if a kind needs gathering),
  `docs/adr/0091-...md` (inventory list: three entries "added by ADR 0092")
- Test: `review/tests/test_styleguide.py`, `review/tools/js-check.mjs` (design-rules cases)

**Interfaces — CSS classes later tasks use (exact):**
- `.progress` (wrapper) with `<p class=progress-line>` and `<div class=progress-bar role=progressbar
  aria-valuenow=N aria-valuemax=M aria-label="12 of 21 done in d1"><i style="width:57%"></i></div>`: 6px high,
  track `var(--rule-soft)`, fill `var(--done)`, radius 3px; the fill's width transition uses `--dur`.
- `.posbar` `role=img aria-label="6:52 to 7:41 of 38:40"`: 8px high, track `var(--rule-soft)`, scene dividers
  `<span style="left:x%">` 1px `var(--rule)`, the current span `<b style="left:x%;width:y%">` `var(--ink)`,
  `min-width: 3px`; a leftover span `<b class=leftover>` hatched with `var(--ink)`
  (`repeating-linear-gradient(135deg, var(--ink) 0 2px, transparent 2px 4px)` plus a 1px `var(--ink)` outline);
  then `<p class=posbar-time>` muted text with the same sentence.
- `.lplayer`: the leftover player, a `.stage` panel holding `<video controls preload=metadata>` at 16:9, max 100%.
- `.qcard`: the queue's work card: `class="qcard card-rule needs"`; `.qcard .acts` flex row, wrap, gap
  `var(--space-3)`, the `.linkish` skip pushed right (`margin-left:auto`), column on `max-width: 560px`.
- `.stages` (one line, `--step-0`, `font-weight:600`, its `<span class=n>` muted 400) and `.moment` (the
  stage-change line, `role=status`, `color: var(--ink)`, its ✓ in `var(--done)`).

- [ ] **Step 1: Failing tests:** `test_styleguide.py` asserts the inventory page has rows titled "Progress bar",
  "Chapter-position bar" and "Leftover player" with `data-sg-measure` samples; a `cssfacts.py` check (read
  `tests/cssfacts.py`) that `.progress-bar` is 6px and `.posbar` 8px high.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement** the CSS (tokens only, no raw colours), the three inventory rows under
  "Rows, cards and callouts" with invented sample data, and the ADR 0091 inventory lines.
- [ ] **Step 4: Run** `uv run pytest tests/test_styleguide.py -q` and `node review/tools/js-check.mjs`.
- [ ] **Step 5: Commit** `feat(review): progress bar, position bar and leftover player join the inventory (ADR 0092)`.

---

### Task 7: The queue page: one card, the list view, queue.js

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`queue_page`, new `leftover_block`, `position_bar`), `app.py`
  (`home`, a `view` query parameter, the decision-block data), `review/src/fleet_review/demo.py` (one leftover)
- Create: `review/src/fleet_review/static/queue.js`
- Modify: `review/tools/browser-check.mjs` (the queue section), `review/tools/design-check.mjs` (`ROUTES` gains
  `/?view=all`), `review/src/fleet_review/styleguide.py` (delete drift `D9`)
- Test: `review/tests/test_pages.py`, `review/tests/test_queue_app.py`, `review/tests/test_demo.py`

**Interfaces:**
- `pages.queue_page(q: QueuePage) -> str` with
  ```python
  @dataclass(frozen=True)
  class Neighbour:
      side: str
      scene: str
      kind: str
      seconds: float
      line: tuple[str, int] | None  # (event, order)


  @dataclass(frozen=True)
  class Decision:  # the leftover decision block, shared with the leftover page (Task 8)
      leftover: Leftover
      before: Neighbour | None
      after: Neighbour | None
      spoken: str  # "No spoken lines" | "1 spoken line, from d1-s007's event" | "2 spoken lines, from …" |
      # "… from no scene's event" | "Spoken lines not known"
      has_table: bool


  @dataclass(frozen=True)
  class QueuePage:
      items: list[QueueItem]  # the whole sorted queue, stage-0 included
      chapters: list[str]
      chapter: str | None  # the current card's chapter (or the last worked on, for all clear)
      progress: Progress | None
      card_span: tuple[float, float] | None  # the current card's span; None for a chapter item
      scenes_spans: list[tuple[float, float]]  # the chapter's scene spans, for the position bar
      extent: tuple[float, float] | None
      decision: Decision | None  # set when the first deck item is a leftover
      run_label: str | None  # "pass 1" for a Describe card
      agreement: dict
      names_todo: int | None
      view_all: bool
  ```
- `app.decision_for(lo, scenes, views) -> Decision`: neighbours from `views` (kind word, seconds = shown span);
  `line` = the neighbour's last placed line (first for the after side) from the chapter's `lines.json`
  (`chapter.load_run(folder, sha).lines`, lines whose `event == neighbour.borders.event`, by `t`), `None` without
  lines or for a leftover neighbour; `spoken` from lines whose `t < lo.end - EPS and end > lo.start + EPS`, scene
  named by the event's scene in `borders.json` (a `SceneBorders` with that `event`), "Spoken lines not known" when
  `lines` is `None`. `has_table = table is not None`.

**Markup contract** (tests assert these; JS relies on them):
- Header: `frame(kicker=f"Chapter {chapter}" or "Review queue", title="Review queue", status=("todo", f"{n}
  waiting") or ("ok", "All caught up"), summary="", primary="", work=..., rail=...)`. No primary in the header.
- Work, in order: file-problem notes `<p class='note conflict'>Can't read: …</p>` (each with a link to the item's
  url); `.progress` ("12 of 21 done in d1"); `<p class=stages data-chapter=d1 data-open='{"1":0,"2":5,...}'>
  <b>Borders</b> <span class=n>9 of 14</span></p>`; `<p id=moment class=moment role=status></p>`; the card; nothing
  after it but the "Why this order?" fold inside the card.
- Card: `<article class="qcard card-rule needs" data-key='<json key, esc>' data-stage=2>` → `<p class=sect>Borders</p>`
  → `<h2>d1-s005</h2>` (leftover: `<h2><a href='/leftover/…'>41 s after d1-s004</a></h2>`, at an edge `… before
  d1-s001`; chapter item: `Chapter d1 story bible` / `Chapter d1 names`) → stage 1 only: `pill("bad", "needs you")`
  → `<p class=reason>` sentence → `.posbar` + `.posbar-time` (not for chapter items) → the decision block (leftover
  only) → `<div class=acts>` → `<details><summary>Why this order?</summary><ol><li>Two saves that disagree come
  first: one has to win.</li><li>Borders before leftovers: a moved border makes or removes time in no
  scene.</li><li>Leftovers before describing: pass 1 describes what the borders hold.</li></ol></details>`.
- Actions: Disagree/Borders `<a class='btn p' href='/scene/{id}#borders'>Check this scene →</a>`; Describe
  `<button type=button class='btn p' data-run='{scene}' data-type='{type}'>Run {label}</button>`; Check
  `<a class='btn p' href='{url}'>Open the scene card →|Open names →|Open the story bible →|Open pass 2 →</a>`
  (card: `/scene/{id}#card`); leftover: four `<button type=button class=btn data-choice=before|after|scene|skip>`
  in that order, the Add buttons absent on a side with no scene; every card then `<button type=button
  class=linkish data-skip>Skip for now</button>`.
- Decision block: `<div class=decision data-chapter=… data-address=…>` → `<div class='stage lplayer'><video
  controls preload=metadata src='/media/leftover/{ch}/{address}/preview'></video></div>` → `<p
  class=nb>Before: <a href='/scene/{id}'>{id}</a> · {kind word} · {secs} s<q data-event=… data-order=…
  hidden></q></p>` (the `q` only when `has_table` and a line exists; queue.js fetches
  `/api/chapter/{ch}/line/{event}/{order}` and fills ` · "…"` with `textContent`, unhiding it) → same for After →
  `<p class=spoken>{spoken}</p>`. No other text.
- All clear (no deck items): `<section class=empty><p>Nothing is waiting ✓</p><p>Every scene's borders are
  confirmed, no time sits outside a scene, and every job has run.</p><p><a href='/chapter/{ch}'>Open chapter {ch}
  →</a></p></section>`; no `.btn.p` anywhere on the page.
- List view (`/?view=all`): title "All items", `<h2 class=sect>{Stage}</h2><ol class=qlist>` per stage with items,
  each `<li><a href=…><b>{scene}</b> <span>{sentence}</span></a> [pill only for stage 1: needs you] [<span
  class=dim>skipped</span>]</li>`; then `<h2>Model agreement</h2>` + the agreement table.
- Rail: "Chapters" (links), `<a href='/?view=all'>All items ({n})</a>`, `<a href='/names'>Names{ · N to
  decide}</a>`, and on the card view a "Keys" section: `s` skip for now, `u` undo.
- The "All scenes" table is gone from the queue page.

**queue.js** (loaded by `queue_page` only; no inline script; every string set with `textContent`):
1. On load: read `sessionStorage["fleet-toast"]` (`{said, recorded, kind}`), remove it, show it with
   `toast(said, false, undo)` where Undo posts `/api/correction/{id}/revert` for each id in `recorded` reversed,
   then reloads; `kind: "skip"` Undo posts `/api/queue/skip` `{key, on:false}`; no `recorded` → no Undo.
2. Stage-change line: `sessionStorage["fleet-stages:" + chapter]` holds the last `data-open`; when a stage went from
   >0 to 0 write `✓ {Stage} done` into `#moment`, plus ` · {n} {word} appeared` for each later stage that grew
   (`leftovers`, `borders`, `disagreements`, `to describe`, `to check`); when a toast is shown too, the line is
   the toast's second sentence instead (`said + " " + line`), and `#moment` stays empty. Then store the new counts.
3. Focus: the card's `.btn.p` if any, else the decision block's `video`.
4. Skip button and key `s`: POST `/api/queue/skip {key, on:true}`; store `{said: "Skipped {title} for now.", kind:
   "skip", key}` and reload. Key `u`: click the visible toast's Undo. Keys are ignored in a field and with
   Ctrl/Meta/Alt.
5. Leftover choices: POST `/api/leftover/{ch}/{address}` `{action}`; on 200 store `{said, recorded}` and reload; on
   409 show the error toast "This stretch changed" and reload after 1.5 s; other errors as error toasts.
6. Run: POST `/api/run/{scene}` `{type}`; on 200 store `{said: "Started {label} on {scene}."}` (no Undo) and reload.
   Read `start_run`/`job_type` in `app.py` for the body shape before writing this.
7. Quote fill (decision block), as above.

**Demo:** in `demo._seed`, before the d1-s008 rows, add `add("d1-s007", "start", "set", 136.0, reason="starts after
the walk")` → one leftover `128.000-136.000` (8 s) after d1-s006, before d1-s007, with "1 spoken line, from
d1-s007's event". Update `test_demo.py` and any browser check that counted demo items.

- [ ] **Step 1: Failing tests** (`test_pages.py`, `test_queue_app.py`):
  - a border card: exactly one enabled `.btn.p`, text "Check this scene →", href ends `#borders`; no element posts a
    border (no `data-choice`, no `form`);
  - a leftover card: no `.btn.p`; the four `data-choice` buttons in order; with no scene before, no
    `data-choice=before`; a `video` whose src is the leftover preview; "Before:" and "After:" lines; the spoken line;
    no text node after the `.acts` buttons except the skip button and the fold;
  - a Describe card and a Check card: one enabled `.btn.p` each;
  - the stage line shows only the current stage with "done of total" (`Borders 9 of 14` style);
  - `test_all_clear_has_no_primary`: empty queue → "Nothing is waiting ✓", no `.btn.p`, status "All caught up";
    `/next` → 303 to `/`;
  - stage-0 items render as notes above the card and never as the card;
  - the list view groups by stage names in order and marks skipped items;
  - the queue page has no "All scenes" heading and no `table.scenes`;
  - the card's title for a leftover links to its leftover page;
  - `GET /` on the demo-like fixture with a leftover first in the deck renders the decision block.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement** pages, app (`home(view: str = "")` → `view == "all"`), queue.js, demo seed.
- [ ] **Step 4: Run** `uv run pytest -q tests/test_pages.py tests/test_queue_app.py tests/test_demo.py`.
- [ ] **Step 5: Browser check:** rewrite browser-check.mjs's queue section for the card: the first card is a
  Disagree card with "needs you" and "Check this scene →" opening `/scene/<id>#borders`; Skip moves to the next card
  and its toast's Undo brings it back; the list view lists all demo items. Run `node review/tools/browser-check.mjs`
  (only this one browser check, alone). Then `node review/tools/design-check.mjs` with `D9` removed.
- [ ] **Step 6: Commit** `feat(review): the queue as one card in dependency order (ADR 0092)`.

---

### Task 8: The leftover page

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`leftover_page`, `stretch_changed_page`), `app.py` (route),
  `review/src/fleet_review/static/review.js` (`borders()` inward bounds, missing Save buttons)
- Create: `review/src/fleet_review/static/leftover.js`
- Modify: `review/tools/browser-check.mjs`, `review/tools/design-check.mjs` (`ROUTES` gains the demo leftover page)
- Test: `review/tests/test_pages.py`, `review/tests/test_leftover_app.py`

**Interfaces:** `GET /leftover/{chapter}/{span}` → the page, or the "This stretch changed" page (status 200) when
the address parses but is no current leftover (404 when it does not parse or the chapter is unknown).

**Markup:**
- `frame(kicker=f"Leftover · {ch}", title=f"{lo.seconds:.1f} s in no scene", status=("todo", "leftover"),
  summary="after ch1-s004, before ch1-s005" | "before ch1-s001" | "after ch1-s012", primary="", ...)`.
- Work: the scene page's stage (same ids: `#video`, `#start`, `#end`, `#timeline`, readout, border rows with Go
  to / Set buttons) inside `<section id=borders data-mode=leftover data-chapter data-address data-lo data-hi
  data-start data-end data-from data-to data-machine-start data-machine-end data-ticks>`: `data-lo`/`data-hi` are
  the leftover's edges, `data-start`/`data-end` start there too, `data-from`/`data-to` the leftover window
  (`pages.leftover_window`), the video src the leftover preview, ticks = the neighbours' cuts inside the window
  (`kind: "cut"`), no event ticks. The legend says "leftover" for the range. Then the decision block **without its
  player** (the stage is the player): neighbour lines and spoken line; then `<div class=acts>` with the four
  `data-choice` buttons (no skip). No `#confirm`, no `#save`, no `.btn.p`.
- Rail: "To do" = the chapter's other leftovers (`todo_list`, each `(url, "after X" / "before Y", "{secs} s")`),
  "Keys" (as the scene page, without Snap's label change), `fold("How this page works", "<p>Trim with the sliders,
  then Make it a scene: what you trim off comes back as a smaller leftover.</p><p>Add to the scene before or after
  takes the whole leftover; to give a neighbour only part, move its border on its own page.</p>")`.
- "This stretch changed": kicker `Leftover · {ch}`, title "This stretch changed", status `("stale", "changed")`,
  work: a list of links to the current leftovers and scenes overlapping the old stretch.

**review.js:** in `borders()`, when `section.dataset.mode === "leftover"`, clamp both sliders to
`[data-lo, data-hi]` (min/max attributes and every Set/Go path), and skip wiring `#confirm`/`#save` when absent.
Read `borders()` fully before changing it; the scene page's behaviour must not change (browser-check covers it).

**leftover.js:** each `data-choice` posts `/api/leftover/{ch}/{address}` with `{action}` and, for `scene`, `{start,
end}` from the sliders' values (seconds, as review.js stores them); on 200 store `{said, recorded}` in
`sessionStorage["fleet-toast"]` and go to `/`; on 409 show "This stretch changed" as an error toast and reload.
Focus starts on the video.

- [ ] **Step 1: Failing tests:** the page has no `.btn.p`, four choices in order (an Add missing at an edge), sliders
  bounded by `data-lo`/`data-hi`, no text after the choices; the server refuses a `scene` save outside (Task 3 has
  the 400); a changed address renders "This stretch changed" with links to what overlaps now; the scene page still
  has `#confirm` and `#save`.
- [ ] **Step 2: Run, expect failures.** **Step 3: Implement.** **Step 4:** pytest for the two files; then
  browser-check (alone): open the demo leftover, trim the start inward, the slider cannot pass `data-lo`, Make it a
  scene lands on `/` with the toast "Made d1-x001 from …" and Undo; after Undo the leftover is back.
- [ ] **Step 5: Commit** `feat(review): the leftover page: trim, four choices, toast with Undo on the queue (ADR 0090)`.

---

### Task 9: Return to the queue after a save; the chapter view's leftovers, coverage and History links

**Files:**
- Modify: `review/src/fleet_review/static/review.js` (border and card saves), `app.py` (`chapter_page`,
  `api_chapter`), `review/src/fleet_review/chapter.py` (`chapter_payload`), `pages.py` (`chapter_summary`,
  `chapter_page`), `review/src/fleet_review/static/chapter.js`
- Test: `review/tests/test_chapter.py`, `review/tests/test_pages.py`, `review/tools/browser-check.mjs`

- [ ] **Step 1: Failing tests:**
  - `/api/chapter/ch1` has `leftovers: [{"start", "end", "url", "before", "after"}]`, `skipped: [{"id", "start",
    "end"}]`, and `duration` = the extent's end (a leftover at the end is inside it);
  - the chapter page summary reads `"{n} scenes · {done} confirmed · {p} with a problem · covered {c}% ·
    {k} leftovers ({secs} s)"` (the leftover part only when k > 0; "1 leftover"); status "all confirmed" only when
    every scene is confirmed and no leftover remains, else `"{n} to review"` with leftovers counted;
  - `Review next →` goes to a leftover's url when the queue's first borders-or-leftover item of the chapter is one;
  - the chapter page's scene list rows (chapter.js) link History: a `js-check`/browser assertion that each row has
    `a[href="/history/<id>"]`.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement.**
  - review.js: after a border save, `sessionStorage["fleet-toast"] = {said: "Confirmed the borders of {id}." |
    "Saved the borders of {id}.", recorded: r.recorded}` and `location.href = "/"` (no 700 ms wait); the card save
    the same with "Saved the scene card of {id}.". `save_borders` and `save_card` keep returning `next` (other
    callers may read it) but the page no longer follows it.
  - chapter.js: hatched `rect.fill.leftover` blocks (a CSS pattern fill or `stroke-dasharray`, tokens only) linking
    the leftover url with aria-label `leftover, {secs} s in no scene`; skipped stretches as `rect.fill.skipped`
    (muted) linking `/history/{id}`; a "History" link in each scene row.
  - queue page and chapter page share `leftovers.coverage`.
- [ ] **Step 4: Run** pytest for the files, `node review/tools/js-check.mjs`, then browser-check alone.
- [ ] **Step 5: Commit** `feat(review): saves return to the queue; the chapter view shows leftovers and coverage`.

---

### Task 10: The whole walk, docs, screenshots, full check

**Files:**
- Modify: `review/tools/browser-check.mjs` (the end-to-end walk), `docs/runbook.md` ("Fixing a border",
  "Segmenter"), `docs/learning-log.md`, `docs/adr/README.md` only if an index line is wrong
- Test: browser-check, design-check, `scripts/check.sh`

- [ ] **Step 1: Browser walk** (demo data): from `/`, reach the leftover card (skip earlier cards); "Add to the scene
  before" → toast "Added 8 s to d1-s006." with Undo → Undo → the card is back; "Make it a scene" from the leftover
  page after trimming → a smaller leftover appears in the queue; on it "Nothing to describe here" → toast; History
  Revert of the skip brings it back; the stage-change line appears when the last Borders card is done (simulate by
  confirming the remaining border scenes through the API in the check, then loading `/`); the chapter view reaches
  "covered 100%" and, after confirming every scene, "all confirmed"; all clear shows "Nothing is waiting ✓".
- [ ] **Step 2: Docs:** runbook "Fixing a border" (leftovers appear in the queue; the five choices; Undo) and
  "Segmenter" (never run a segmenter older than this change on a chapter with leftover scenes; leftover scenes are
  kept by the review app); learning-log entry with the numbers (tests added, check durations, any failure).
- [ ] **Step 3: Screenshots** with `node review/tools/capture.mjs` (read its header for arguments) of `/`, the
  leftover card, the leftover page, `/?view=all` and the chapter page at 1280 and 390, light and dark; look at each
  against `queue-c.html` and the leftover mockups; fix what is clearly off.
- [ ] **Step 4: Full check** `bash scripts/check.sh`; exit 0 required; record its per-stage lines.
- [ ] **Step 5: Commit** `docs: runbook and learning log for leftovers and the one-card queue`.
