# Names Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One game-wide record of when the player first knows each name, decided once on a `/names` page, with every
captured chapter's `names.json` generated from it.

**Architecture:**
- `review/src/fleet_review/names.py` owns the record (`<data>/names/names.json`), its corrections-log rows, the
  ch1 migration and the chapter-view generator.
- `review/src/fleet_review/namecands.py` reads the whole script table in game order and computes the candidate
  moments, the role proposals, shared forms and the Check list.
- `app.py` gains `GET /names` and `POST /api/names`. `pages.py` renders the page in the ADR 0083 frame.
  `static/names-plan.js` (pure, tested in Node) and `static/names.js` (DOM) run it.
- The corrections log is the truth, as for the bible: the record file and the chapter views are mirrors, rewritten
  after every change and every Undo.
- Pass 2, the listening room and the bible keep reading `<chapter>/names.json`. The one shape change is an optional
  `roles` key (Task 3), which both readers learn in the same PR.

**Tech Stack:** Python 3.11+ / FastAPI (server-rendered HTML strings), SQLite corrections log (`store.py`), vanilla
JS in `review/src/fleet_review/static/`, pytest (review and worker packages), Node check scripts driving headless
Edge (`review/tools/*.mjs`).

**Spec:** `docs/superpowers/specs/2026-12-04-names-page-design.md`. Section 12 (the maintainer's decisions,
2026-12-05) overrides the earlier sections. ADR: `docs/adr/0070-names-page-game-wide-reveals.md` (Proposed). Page
frame: `docs/superpowers/specs/2026-12-05-review-app-design-pass-design.md` (ADR 0083). Approved mockup (invented
names): https://claude.ai/artifact/FdrSxdj74b5K6nhGhmELUi.

## Global Constraints

- **Branches:** `feat/names-page` is created off `main` once `feat/review-design` (ADR 0083) has merged to main.
  - Each task is its own branch `feat/names-page-tN` off `feat/names-page`, with its own PR into `feat/names-page`
    (`gh pr create --base feat/names-page`, squash-merged after CI).
  - At the end, `feat/names-page` → `main` is held for the maintainer and merged with a **merge commit**.
- **Frame helpers** (from `pages.py` after the design pass merges; read them, don't re-create them):
  `frame(*, kicker, title, status, summary, primary="", primary_why="", work, rail="")`, `pill(kind, text)`,
  `todo_list(items)` with items `(href, text, mark)`, `rail_section(title, html)`, `fold(summary, html)`, `kbd(key)`.
  Status kinds: `todo`, `ok`, `bad`, `plain`. The accent button class is `btn p`.
- **Two accent buttons are accepted on this page** (spec 12.9): **Next undecided** in the header and **Known from
  here** in the open row. Every other button is plain.
- **Candidates are two kinds, permanently:** "someone says the name" (`said`) and "their first line" (`first`).
  "The box shows the name" is not planned: the game picks the box label at run time from story flags, so the
  exporter cannot write it. Wherever the page or a doc mentions it, the wording is "a run-time capture from the mod
  (not filed)".
- `speakerName` in the table is the character's **default** name. It equals the box label only for characters
  without aliases.
- **Default pick** (spec 12.2): the first `said` candidate; the `first` candidate only when nobody says the name.
  Nothing is saved until the maintainer clicks.
- **Uncaptured chapters** use event-id order and every candidate there carries `approximate: true`, shown as an
  "approximate" pill.
- **Chapter view shape:** `{chapter, speakers: [{speaker, box, forms, shown_from: {scene, order} | null}]}`, plus
  the optional `roles: [speaker, ...]` (Task 3), which is written only when it is not empty.
- **Record shape:** `{speakers: [{speaker, box, forms, kind, known_from, decided_by}], shared_forms: [form, ...]}`.
  - `kind` is `name` or `role`.
  - `known_from` is `{event, order}`, `null` (never) or `"unset"`.
  - `decided_by` is `maintainer` or `migrated`.
- **Every write is atomic** through `listen.write_json_atomic`. A chapter view whose content did not change is
  **not rewritten**: pass 2 hashes the raw bytes, so a needless rewrite would make its output stale.
- **No footage and no game text in tests or fixtures.** Use invented names and lines (Wren, Tamsin, Pell, Ilse, Bram,
  Ferryman, "Ask Wren about the lamps."). Error messages name files, speakers and `event:order` keys, never a
  line's text. Nothing logs text.
- **Local only:** the page shows game text. It is served by `fleet-review serve` on 127.0.0.1 behind the existing
  guard (`install_guard`), like every page.
- **Tests:** every behaviour change has a test that fails without it.
  - Narrow first: `cd review && uv run pytest tests/<file>.py -q` (worker: `cd worker && uv run pytest tests/<file>.py -q`).
  - Then `bash scripts/check.sh` once per task. Check its summary lines, not `$?` of a pipe.
- Every element id, `data-*` attribute and class that `names.js` or `names-check.mjs` reads is listed in Task 6, and
  kept.
- **Commit trailers** on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- Conventional commit subjects. No absolute paths or personal data in any committed file.

## Review Focus

1. **A stale chapter view left on disk.** A speaker becomes undecided again (Undo, or a new table speaker who talks
   in the chapter), and the old `names.json` stays, so pass 2 accepts names nobody confirmed. Expected: the file is
   removed and the chapter shows "names not confirmed". Pinned in Task 2 (`write_views` unlinks) and Task 5 (Undo
   re-mirrors).
2. **A rewrite that changes nothing but the bytes.** The migration or a decision about another chapter rewrites
   ch1's view with other whitespace, and every ch1 pass 2 output goes stale for nothing. Expected: an equal view is
   left untouched. Pinned in Task 2 (bytes and mtime unchanged).
3. **Two tabs deciding at once.** Both start from the same record, and one change is lost. Expected: every POST
   carries `based_on` (the record hash it was made on), and a stale one gets 409 "reload". Pinned in Task 5.
4. **The table grows** (a new export adds a speaker who talks in a captured chapter). Expected: the speaker shows
   as undecided, and that chapter's view is withdrawn until it is decided. Pinned in Task 2 (`waiting`) and Task 4
   (`with_table_speakers`).
5. **A name inside another word, or with a possessive.** "Wrenfield" must not match "Wren"; "Wren's" must. The
   guards' own matcher (`pass2rules._names_in`) does this. Pinned in Task 4.

## Choices this plan makes where the spec is silent or conflicts (approved by the maintainer, 2026-12-05: "yes")

1. **Roles need a reader change.** Spec 3 says the chapter views keep their shape and their readers are unchanged,
   but it also says roles are not guarded, and the guard is computed by those readers. The plan adds an optional
   `roles` key (Task 3). The alternative, readers opening the game-wide record, would add a second pass 2 input.
2. **A migrated `null` means "never" everywhere.** ch1's `shown_from: null` may mean "later" or "never". The plan
   keeps it as `null` (the name stays hidden: the safe side), listed under Check. A chapter captured later then
   hides that name until the row is decided.
3. **"Captured" means the chapter has a `borders.json`** (the room's scenes, the app's `chapter_dirs`), not
   `borders.confirmed.json` as spec 3 says. The scene ids are the same in both, and this is what the room, the demo
   and the tests have.
4. **Which speakers a chapter view lists:** those who talk in it, those whose name or form is said in it, and every
   migrated row. A view of every speaker in the game would make every chapter's pass 2 stale on each new
   decision.
5. **A new speaker's default box is their `speakerName`.** That's right for every character without aliases, and
   it lets the role proposal work for new speakers.

---

## File structure

| File | Responsibility | Task |
|---|---|---|
| `review/src/fleet_review/names.py` (new) | record shape, log rows, migration, chapter views, mirrors, `apply` (one change) | 1, 2, 3, 5 |
| `review/src/fleet_review/namecands.py` (new) | game lines in order, candidates, role proposals, shared forms, Check, page rows | 4 |
| `review/src/fleet_review/cli.py` | `names-migrate` subcommand | 1 |
| `review/src/fleet_review/listen.py`, `pass2rules.py`, `bible.py` | read `roles`, drop roles from the guard | 3 |
| `worker/src/fleet_worker/pass2/bundle.py`, `rules.py`, `speaker_bible.py` | the same, in the worker | 3 |
| `review/src/fleet_review/app.py` | `POST /api/names`, the revert hook, `GET /names`, queue items, the bible link | 5, 6, 7 |
| `review/src/fleet_review/pages.py` | `names_page`, the bible card's "name known from" line | 6, 7 |
| `review/src/fleet_review/static/names-plan.js`, `names.js` (new), `review.css` | the page's logic and DOM | 6 |
| `review/src/fleet_review/demo.py` | a names record and invented ch2 table rows | 8 |
| `review/tools/names-check.mjs` (new), `review/tools/js-check.mjs`, `scripts/check.sh` | checks | 6, 8 |
| `docs/script-table.md`, `docs/adr/0070-...md`, `docs/learning-log.md` | contract, ADR detail, log | 3, 7, 8 |

---

### Task 1: The game-wide record and the ch1 migration

**Files:**
- Create: `review/src/fleet_review/names.py`
- Modify: `review/src/fleet_review/cli.py` (a `names-migrate` subcommand)
- Modify: `review/tests/test_pages.py:7` (add `"names"` to the fresh-interpreter import list)
- Test: `review/tests/test_names.py` (new), `review/tests/test_cli.py`

**Interfaces:**
- Consumes:
  - `listen.read_names(folder) -> list[dict] | None`, `listen.write_json_atomic(path, obj)`, `listen.NAMES`;
  - `chapter.chapter_dirs(data, scenes)`, `chapter.load_run(folder, sha).lines`;
  - `sources.load_scenes(data)`, `sources.canonical_sha(obj)`;
  - `store.Store.add / effective`.
- Produces (later tasks rely on these exact names):
  - `RECORD_PARTS = ("names", "names.json")`, `TARGET = "names"`, `SCOPE = "names"`, `UNSET = "unset"`,
    `KINDS = ("name", "role")`, `DECIDERS = ("maintainer", "migrated")`.
  - `class RecordError(ValueError)`.
  - `record_path(data: Path) -> Path`.
  - `check_record(doc) -> dict`.
  - `game_rows(table: Path | None) -> list[dict] | None`: every table row with a str `scene` and an int `order`.
  - `chapter_of_event(event: str, captured: dict[str, str]) -> str | None`.
  - `chapter_rank(chapter: str | None) -> int | None`.
  - `@dataclass(frozen=True) ChapterScenes(chapter, order: tuple[str, ...], event_of: dict[str, str],
    scene_of_line: dict[tuple[str, int], str], times: dict[tuple[str, int], tuple[float, float]])` with
    `scene_for(event, order) -> str | None`.
  - `chapter_scenes(data: Path, scenes: list[SceneBorders]) -> dict[str, ChapterScenes]`.
  - `@dataclass(frozen=True) View(chapter: str, doc: dict | None, why: str, waiting: tuple[str, ...] = ())`.
  - `chapter_view(record: dict, cs: ChapterScenes, rows: list[dict], captured: dict[str, str]) -> View`. This task
    handles a reveal in this chapter and `null`. Task 2 completes it.
  - `migrate(speakers: list[dict], cs: ChapterScenes, rows: list[dict]) -> dict`.
  - `current(store) -> tuple[dict | None, Correction | None]`.
  - `save(data, store, record, change: dict, *, producer: str, reason: str | None = None) -> Correction`.
  - `migrate_chapter(data, store, chapter: str, table: Path | None) -> str`.

**Notes for the implementer:**
- The log row is `store.add(SCOPE, TARGET, "set", {"record": record, "change": change}, based_on=<previous
  record's canonical_sha or None>, producer=..., reason=...)`. `current()` is `store.effective(SCOPE, TARGET)`.
- The migration keeps each speaker's `box` as written. **A migrated box that differs from the table's `speakerName`
  is expected** for aliased characters (the box shows an alias, and `speakerName` is the default name). It is not an
  error, and nothing checks for it.
- The 9 progress-dependent ch1 speakers come in with their current values, `decided_by: "migrated"` (spec 12.3).
- `chapter_of_event`: the captured map first (every borders.json scene's `event` → its chapter), then the contract's
  prefix rule `eNN_` → `chN`, else `None`.
- `chapter_rank`: the trailing integer of the chapter id (`ch12` → 12, the demo's `d1` → 1), else `None`.

- [ ] **Step 1: Write the failing tests**

```python
# review/tests/test_names.py
"""The game-wide names record (ADR 0070). Invented names and lines only."""

import json

import pytest
from conftest import SCENES, write_borders
from fleet_review import names
from fleet_review.sources import load_scenes

# conftest's ch1: ch1-s001 (event e01_006_001), ch1-s002 (e01_007_001), ch1-s003 (e01_008_001)
LINES = [
    {"scene": "ch1-s001", "event": "e01_006_001", "order": 1, "t": 2.0, "end": 4.0, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 4, "t": 12.0, "end": 14.0, "score": 0.9},
    {"scene": "ch1-s003", "event": "e01_008_001", "order": 2, "t": 33.0, "end": 35.0, "score": 0.9},
]
ROWS = [
    {"scene": "e01_006_001", "order": 1, "text": "Shut the door.", "speakerName": "Tamsin"},
    {
        "scene": "e01_007_001",
        "order": 4,
        "text": "Ask Wren about the lamps.",
        "speakerName": "Tamsin",
    },
    {"scene": "e01_008_001", "order": 2, "text": "Nobody sent me.", "speakerName": "Wren"},
    {"scene": "e01_008_001", "order": 3, "text": "Row on.", "speakerName": "Ferryman"},
]
TODAY = {
    "chapter": "ch1",
    "speakers": [
        {"speaker": "Tamsin", "box": "???", "forms": ["Tam"], "shown_from": {"scene": "ch1-s002", "order": 4}},
        # an aliased character: the box is an alias, not the table's speakerName (expected, not an error)
        {"speaker": "Wren", "box": "the stranger", "forms": [], "shown_from": None},
        {"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": {"scene": "ch1-s001", "order": 0}},
    ],
}  # fmt: skip


def write_table(data, rows):
    (data / "table").mkdir(exist_ok=True)
    (data / "table" / "script-table.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), "utf-8"
    )


@pytest.fixture
def ch1(data):
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY, indent=2), "utf-8")
    write_table(data, ROWS)
    return data


def _cs(data):
    scenes = load_scenes(data)
    return names.chapter_scenes(data, scenes)["ch1"], {s.event: s.chapter for s in scenes}


def test_migrate_maps_each_reveal_to_its_event_and_marks_it_migrated(ch1):
    cs, _ = _cs(ch1)
    rec = names.migrate(TODAY["speakers"], cs, ROWS)
    assert rec["shared_forms"] == []
    assert [r["decided_by"] for r in rec["speakers"]] == ["migrated"] * 3
    assert [r["kind"] for r in rec["speakers"]] == ["name"] * 3
    assert rec["speakers"][0]["known_from"] == {"event": "e01_007_001", "order": 4}
    assert rec["speakers"][1]["known_from"] is None
    assert (
        rec["speakers"][1]["box"] == "the stranger"
    )  # kept as written: an alias box is not an error


def test_the_regenerated_ch1_view_equals_todays_file(ch1):
    cs, captured = _cs(ch1)
    rec = names.migrate(TODAY["speakers"], cs, ROWS)
    got = names.chapter_view(rec, cs, ROWS, captured)
    assert got.doc == TODAY and got.why == "written"


def test_migrate_refuses_a_chapter_file_missing_a_speaker_who_talks_in_it(ch1):
    cs, _ = _cs(ch1)
    with pytest.raises(names.RecordError, match="Ferryman"):
        names.migrate(TODAY["speakers"][:2], cs, ROWS)


def test_migrate_refuses_a_reveal_in_a_scene_the_borders_do_not_hold(ch1):
    cs, _ = _cs(ch1)
    bad = [
        {**TODAY["speakers"][0], "shown_from": {"scene": "ch1-s099", "order": 4}},
        *TODAY["speakers"][1:],
    ]
    with pytest.raises(names.RecordError, match="ch1-s099"):
        names.migrate(bad, cs, ROWS)


@pytest.mark.parametrize("doc", [
    {"speakers": []},  # no shared_forms
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [], "kind": "hero", "known_from": None,
                   "decided_by": "maintainer"}], "shared_forms": []},
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [" "], "kind": "name", "known_from": None,
                   "decided_by": "maintainer"}], "shared_forms": []},
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [], "kind": "name",
                   "known_from": {"event": "e01_001", "order": -1}, "decided_by": "maintainer"}],
     "shared_forms": []},
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [], "kind": "name", "known_from": None,
                   "decided_by": "maintainer"}] * 2, "shared_forms": []},
])  # fmt: skip
def test_check_record_refuses_a_bad_shape(doc):
    with pytest.raises(names.RecordError):
        names.check_record(doc)


def test_chapter_of_event_prefers_the_borders_then_the_prefix_rule():
    assert names.chapter_of_event("e09_012", {}) == "ch9"
    assert names.chapter_of_event("demo_001", {"demo_001": "d1"}) == "d1"
    assert names.chapter_of_event("demo_001", {}) is None
    assert [names.chapter_rank(c) for c in ("ch12", "d1", "demo", None)] == [12, 1, None, None]


def test_migrate_chapter_logs_one_row_writes_the_record_and_leaves_the_view_bytes_alone(ch1, store):
    before = (ch1 / "ch1" / "names.json").read_bytes()
    msg = names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert "3 speaker(s)" in msg
    rec, row = names.current(store)
    assert row.producer == "names-migrate" and row.value["change"] == {
        "action": "migrate",
        "chapter": "ch1",
    }
    assert json.loads(names.record_path(ch1).read_text("utf-8")) == rec
    assert (ch1 / "ch1" / "names.json").read_bytes() == before
    with pytest.raises(names.RecordError, match="exists already"):
        names.migrate_chapter(ch1, store, "ch1", ch1 / "table")


def test_migrate_chapter_refuses_when_the_round_trip_would_change_ch1(ch1, store):
    # two scenes share an event and the reveal line is not in lines.json: the view would point at the first one
    twin = [dict(SCENES[0]), dict(SCENES[1]), {**SCENES[2], "event": "e01_007_001"}]
    write_borders(ch1, twin)
    moved = {**TODAY, "speakers": [{**TODAY["speakers"][0], "shown_from": {"scene": "ch1-s003", "order": 9}},
                                   *TODAY["speakers"][1:]]}  # fmt: skip
    (ch1 / "ch1" / "names.json").write_text(json.dumps(moved), "utf-8")
    with pytest.raises(names.RecordError, match="Tamsin"):
        names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert names.current(store) == (None, None) and not names.record_path(ch1).exists()


def test_migrate_chapter_needs_the_table(ch1, store):
    with pytest.raises(names.RecordError, match="script table"):
        names.migrate_chapter(ch1, store, "ch1", None)
```

Add to `review/tests/test_cli.py`:

```python
def test_cli_names_migrate_reports_and_refuses_a_second_run(data, capsys):
    from test_names import LINES, ROWS, TODAY, write_table

    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY), "utf-8")
    write_table(data, ROWS)
    argv = [
        "names-migrate",
        "--data",
        str(data),
        "--chapter",
        "ch1",
        "--table",
        str(data / "table"),
    ]
    assert cli.main(argv) == 0
    assert "migrated 3 speaker(s) from ch1" in capsys.readouterr().out
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert "exists already" in err and "Traceback" not in err
```

In `review/tests/test_pages.py`, change the parametrize list to `["listen", "pages", "bible", "cli", "names"]`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_names.py tests/test_cli.py -q`
Expected: FAIL with `ImportError: cannot import name 'names' from 'fleet_review'`.

- [ ] **Step 3: Write the implementation**

`review/src/fleet_review/names.py`:

```python
"""The game-wide names record (ADR 0070): when the player first knows each name, decided once on the names page.
The corrections log is the truth (one row per change, Undo by revert); <data>/names/names.json and each captured
chapter's names.json are mirrors, written atomically. Messages name speakers and event:order keys, never a line."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import listen
from .chapter import chapter_dirs, load_run
from .sources import SceneBorders, SourceError, canonical_sha, load_scenes
from .store import Correction, Store

RECORD_PARTS = ("names", "names.json")
TARGET = "names"  # the corrections log's target
SCOPE = "names"  # the log's scene column: the record is game-wide
UNSET = "unset"
KINDS = ("name", "role")
DECIDERS = ("maintainer", "migrated")
ROW_KEYS = {"speaker", "box", "forms", "kind", "known_from", "decided_by"}
_PREFIX = re.compile(r"e(\d+)_")


class RecordError(ValueError):
    """The record, or a migration source, is not what ADR 0070 says."""


def record_path(data: Path) -> Path:
    return data.joinpath(*RECORD_PARTS)


def _known_ok(k) -> bool:
    return k is None or k == UNSET or (
        isinstance(k, dict) and set(k) == {"event", "order"} and isinstance(k["event"], str) and k["event"] != ""
        and isinstance(k["order"], int) and not isinstance(k["order"], bool) and k["order"] >= 0
    )  # fmt: skip


def _row_ok(r) -> bool:
    return (
        isinstance(r, dict) and set(r) == ROW_KEYS
        and isinstance(r["speaker"], str) and r["speaker"].strip() != ""
        and isinstance(r["box"], str) and isinstance(r["forms"], list)
        and all(isinstance(f, str) and f.strip() != "" for f in r["forms"])
        and r["kind"] in KINDS and _known_ok(r["known_from"]) and r["decided_by"] in DECIDERS
    )  # fmt: skip


def check_record(doc) -> dict:
    if (
        not isinstance(doc, dict)
        or set(doc) != {"speakers", "shared_forms"}
        or not isinstance(doc["speakers"], list)
    ):
        raise RecordError("the names record is {speakers, shared_forms}")
    if not isinstance(doc["shared_forms"], list) or not all(
        isinstance(f, str) and f.strip() for f in doc["shared_forms"]
    ):
        raise RecordError("shared_forms is a list of forms")
    seen: set[str] = set()
    for r in doc["speakers"]:
        if not _row_ok(r):
            raise RecordError("a speaker is {speaker, box, forms, kind, known_from, decided_by}")
        if r["speaker"] in seen:
            raise RecordError(f"{r['speaker']}: listed twice")
        seen.add(r["speaker"])
    return doc


def game_rows(table: Path | None) -> list[dict] | None:
    """Every script-table row (the whole game, local only) with a str scene (the event id) and an int order."""
    if table is None or not (table / "script-table.jsonl").is_file():
        return None
    path = table / "script-table.jsonl"
    out = []
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError as e:
                raise SourceError(f"{path} line {n} is not JSON") from e
            if (
                isinstance(row, dict)
                and isinstance(row.get("scene"), str)
                and isinstance(row.get("order"), int)
            ):
                out.append(row)
    return out


def chapter_of_event(event: str, captured: dict[str, str]) -> str | None:
    if event in captured:
        return captured[event]
    m = _PREFIX.match(event)
    return f"ch{int(m.group(1))}" if m else None


def chapter_rank(chapter: str | None) -> int | None:
    m = re.search(r"(\d+)$", chapter or "")
    return int(m.group(1)) if m else None


@dataclass(frozen=True)
class ChapterScenes:
    chapter: str
    order: tuple[str, ...]  # scene ids by start: the room's order
    event_of: dict[str, str]  # scene -> event
    scene_of_line: dict[
        tuple[str, int], str
    ]  # (event, order) -> scene, from lines.json (heard lines)
    times: dict[tuple[str, int], tuple[float, float]]  # (event, order) -> (t, end), heard lines

    def scene_for(self, event: str, order: int) -> str | None:
        """The scene holding a line: lines.json's, else the first scene of that event, else None (a gap)."""
        return self.scene_of_line.get((event, order)) or next(
            (s for s in self.order if self.event_of[s] == event), None
        )


def chapter_scenes(data: Path, scenes: list[SceneBorders]) -> dict[str, ChapterScenes]:
    out = {}
    for ch, folder in chapter_dirs(data, scenes).items():
        mine = sorted((s for s in scenes if s.chapter == ch), key=lambda s: s.start)
        lines = load_run(folder, mine[0].source_sha256).lines or []
        out[ch] = ChapterScenes(
            ch, tuple(s.scene for s in mine), {s.scene: s.event for s in mine},
            {(x["event"], x["order"]): x["scene"] for x in lines},
            {(x["event"], x["order"]): (x["t"], x["end"]) for x in lines},
        )  # fmt: skip
    return out


@dataclass(frozen=True)
class View:
    chapter: str
    doc: dict | None  # None: not written, so the chapter's names are "not confirmed"
    why: str  # "written", or why not
    waiting: tuple[str, ...] = ()


def chapter_view(
    record: dict, cs: ChapterScenes, rows: list[dict], captured: dict[str, str]
) -> View:
    """This task: a reveal in this chapter, or null. Task 2 adds the other cases."""
    out = []
    for r in record["speakers"]:
        k = r["known_from"]
        at = (
            None
            if k is None
            else {"scene": cs.scene_for(k["event"], k["order"]), "order": k["order"]}
        )
        out.append(
            {"speaker": r["speaker"], "box": r["box"], "forms": list(r["forms"]), "shown_from": at}
        )
    return View(cs.chapter, {"chapter": cs.chapter, "speakers": out}, "written")


def _talking(rows: list[dict]) -> set[str]:
    return {
        r["speakerName"]
        for r in rows
        if isinstance(r.get("speakerName"), str) and r["speakerName"].strip()
    }


def migrate(speakers: list[dict], cs: ChapterScenes, rows: list[dict]) -> dict:
    missing = sorted(_talking(rows) - {sp["speaker"] for sp in speakers}, key=str.lower)
    if missing:
        raise RecordError(
            f"{cs.chapter}/names.json lacks {len(missing)} speaker(s) who talk in it: {', '.join(missing)}"
        )
    out = []
    for sp in speakers:
        at = sp["shown_from"]
        if at is not None and at["scene"] not in cs.event_of:
            raise RecordError(
                f"{sp['speaker']}: shown_from {at['scene']} is not in {cs.chapter}'s borders"
            )
        k = None if at is None else {"event": cs.event_of[at["scene"]], "order": at["order"]}
        out.append({"speaker": sp["speaker"], "box": sp["box"], "forms": list(sp["forms"]), "kind": "name",
                    "known_from": k, "decided_by": "migrated"})  # fmt: skip
    return check_record({"speakers": out, "shared_forms": []})


def current(store: Store) -> tuple[dict | None, Correction | None]:
    c = store.effective(SCOPE, TARGET)
    return (c.value["record"], c) if c is not None else (None, None)


def save(data: Path, store: Store, record: dict, change: dict, *, producer: str,
         reason: str | None = None) -> Correction:  # fmt: skip
    check_record(record)
    before, _ = current(store)
    c = store.add(SCOPE, TARGET, "set", {"record": record, "change": change},
                  based_on=canonical_sha(before) if before is not None else None,
                  producer=producer, reason=reason)  # fmt: skip
    listen.write_json_atomic(record_path(data), record)
    return c


def migrate_chapter(data: Path, store: Store, chapter: str, table: Path | None) -> str:
    if current(store)[0] is not None:
        raise RecordError("the names record exists already; the names page owns it now")
    scenes = load_scenes(data)
    folder = chapter_dirs(data, scenes).get(chapter)
    if folder is None:
        raise RecordError(f"no chapter {chapter}")
    speakers = listen.read_names(folder)
    if speakers is None:
        raise RecordError(f"no {chapter}/names.json to migrate")
    every = game_rows(table)
    if every is None:
        raise RecordError("the migration needs the script table: pass --table")
    captured = {s.event: s.chapter for s in scenes}
    rows = [r for r in every if chapter_of_event(r["scene"], captured) == chapter]
    cs = chapter_scenes(data, scenes)[chapter]
    rec = migrate(speakers, cs, rows)
    got = chapter_view(rec, cs, rows, captured).doc
    today = {sp["speaker"]: sp for sp in speakers}
    differ = [
        sp["speaker"] for sp in (got or {}).get("speakers", []) if today.get(sp["speaker"]) != sp
    ]
    if got is None or differ or len(got["speakers"]) != len(speakers):
        raise RecordError(
            f"the regenerated {chapter}/names.json would differ for: {', '.join(differ) or '(all)'}"
        )
    save(
        data,
        store,
        rec,
        {"action": "migrate", "chapter": chapter},
        producer="names-migrate",
        reason=chapter,
    )
    return (
        f"migrated {len(rec['speakers'])} speaker(s) from {chapter}; {chapter}/names.json unchanged"
    )
```

In `cli.py`, add the subcommand next to `migrate-drafts`:

```python
nm = sub.add_parser(
    "names-migrate",
    help="make a chapter's hand-written names.json the game-wide names record (once)",
)
nm.add_argument("--data", type=Path, required=True)
nm.add_argument("--chapter", required=True)
nm.add_argument("--table", type=Path, required=True)
```

and handle it after `store = Store(...)` is opened:

```python
    if a.cmd == "names-migrate":
        try:
            print(names.migrate_chapter(a.data, store, a.chapter, table))
        except (names.RecordError, SourceError) as e:
            print(f"fleet-review: names-migrate: {e}", file=sys.stderr)
            return 1
        return 0
```

(`table` is already resolved from `a.table` by the existing `getattr(a, "table", None)` line.)

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest tests/test_names.py tests/test_cli.py tests/test_pages.py -q`
Expected: PASS.

- [ ] **Step 5: Run the migration on the real data (controller, local only)**

Run: `uv run --directory review fleet-review names-migrate --data "$FLEET_DATA" --chapter ch1 --table "$FLEET_TABLE"`.
Expected: `migrated 30 speaker(s) from ch1; ch1/names.json unchanged`. If it refuses, stop and report the
message to the maintainer. Don't edit ch1's file to make it pass. Don't paste any line text into chat.

- [ ] **Step 6: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review/names.py review/src/fleet_review/cli.py review/tests/test_names.py review/tests/test_cli.py review/tests/test_pages.py
git commit -m "feat(review): the game-wide names record and the ch1 migration (ADR 0070)"
```

---

### Task 2: The chapter-view generator

**Files:**
- Modify: `review/src/fleet_review/names.py` (`chapter_view` complete, `write_views`)
- Test: `review/tests/test_names.py`, `worker/tests/test_pass2_names_view.py` (new)

**Interfaces:**
- Consumes: Task 1's `ChapterScenes`, `View`, `chapter_of_event`, `chapter_rank`, `UNSET`; `pass2rules._names_in`.
- Produces:
  - `chapter_view(record, cs, rows, captured) -> View`, complete. A chapter view lists a record row when the
    speaker **talks in the chapter**, or **their name or a form is said in it**, or the row is **`migrated`** (so ch1
    keeps every row it had).
    - Reveal in a later chapter, a chapter it can't place, or `null`: `shown_from: null`.
    - Reveal in this chapter: `{scene, order}`, the scene from `cs.scene_for`. When the event is in no scene, the
      view is not written and `why` names the speaker and `event:order`.
    - Reveal in an earlier chapter: `{scene: cs.order[0], order: 0}`.
    - `"unset"`, for a speaker who talks here: the view is not written (`waiting`). For a speaker who doesn't talk
      here: `shown_from: null`.
    - A table speaker who talks here and has no record row: `waiting`.
  - `write_views(data, record, chapters: dict[str, ChapterScenes], rows_by_chapter: dict[str, list[dict]],
    captured) -> dict[str, View]`. It writes only a view whose content changed, removes the file of a view that is
    not written, and returns every chapter's `View`.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_names.py`:

```python
from fleet_review import listen, pass2rules

CH2 = [
    {**SCENES[1], "scene": "ch2-s001", "event": "e02_001", "start": 0.0, "end": 20.0, "events": []},
    {
        **SCENES[1],
        "scene": "ch2-s002",
        "event": "e02_002",
        "start": 20.0,
        "end": 40.0,
        "events": [],
    },
]
ROWS2 = [
    {"scene": "e02_001", "order": 0, "text": "Morning.", "speakerName": "Tamsin"},
    {"scene": "e02_002", "order": 5, "text": "Thank you, Pell.", "speakerName": "Wren"},
]


def _row(speaker, known, kind="name", by="maintainer", forms=()):
    return {"speaker": speaker, "box": "???", "forms": list(forms), "kind": kind, "known_from": known,
            "decided_by": by}  # fmt: skip


def _two(data):
    write_borders(data, CH2, chapter="ch2")
    scenes = load_scenes(data)
    return names.chapter_scenes(data, scenes), {s.event: s.chapter for s in scenes}


def _at(view, speaker):
    return next(sp["shown_from"] for sp in view.doc["speakers"] if sp["speaker"] == speaker)


def test_a_reveal_in_an_earlier_chapter_is_known_from_line_one_and_a_later_one_is_hidden(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", {"event": "e01_007_001", "order": 4}),
                        _row("Wren", {"event": "e02_002", "order": 5}), _row("Ferryman", None)],
           "shared_forms": []}  # fmt: skip
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert _at(v2, "Tamsin") == {"scene": "ch2-s001", "order": 0}
    assert _at(v2, "Wren") == {"scene": "ch2-s002", "order": 5}
    v1 = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert _at(v1, "Wren") is None and _at(v1, "Tamsin") == {"scene": "ch1-s002", "order": 4}


def test_a_reveal_in_an_uncaptured_chapter_or_never_is_null(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", {"event": "e09_012", "order": 34}), _row("Wren", None),
                        _row("Ferryman", None)], "shared_forms": []}  # fmt: skip
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert _at(v, "Tamsin") is None and _at(v, "Wren") is None


def test_an_unset_speaker_who_talks_here_withholds_the_view_and_elsewhere_is_null(ch1):
    chapters, captured = _two(ch1)
    rec = {
        "speakers": [_row("Tamsin", None), _row("Wren", "unset"), _row("Ferryman", None)],
        "shared_forms": [],
    }
    v1 = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v1.doc is None and v1.waiting == ("Wren",) and "waits for 1" in v1.why
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert v2.doc is None and v2.waiting == ("Wren",)  # Wren talks in ch2 too


def test_a_table_speaker_with_no_record_row_who_talks_here_withholds_the_view(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", None), _row("Ferryman", None)], "shared_forms": []}
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v.doc is None and v.waiting == ("Wren",)


def test_a_reveal_in_a_segmentation_gap_withholds_the_view_and_says_why(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", {"event": "e01_099", "order": 1}), _row("Wren", None),
                        _row("Ferryman", None)], "shared_forms": []}  # fmt: skip
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v.doc is None and "Tamsin" in v.why and "e01_099:1" in v.why


def test_a_view_lists_who_talks_who_is_said_and_migrated_rows_only(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", None), _row("Wren", None), _row("Ferryman", None),
                        _row("Pell", None),  # said in ch2 ("Thank you, Pell."), talks nowhere
                        _row("Oswin", None),  # talks nowhere, said nowhere: in no view
                        _row("Ada", None, by="migrated")]}  # fmt: skip
    rec["shared_forms"] = []
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert [sp["speaker"] for sp in v2.doc["speakers"]] == ["Tamsin", "Wren", "Pell", "Ada"]


def test_write_views_rewrites_only_changed_views_and_removes_withheld_ones(ch1):
    chapters, captured = _two(ch1)
    path1 = ch1 / "ch1" / "names.json"
    cs1 = chapters["ch1"]
    rec = names.migrate(TODAY["speakers"], cs1, ROWS)
    before, mtime = path1.read_bytes(), path1.stat().st_mtime_ns
    views = names.write_views(ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured)
    assert (
        path1.read_bytes() == before and path1.stat().st_mtime_ns == mtime
    )  # equal content: untouched
    assert views["ch2"].doc is not None and (ch1 / "ch2" / "names.json").is_file()
    rec["speakers"][1]["known_from"] = "unset"  # Wren undecided again (an Undo, say)
    views = names.write_views(ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured)
    assert views["ch1"].doc is None and not path1.exists()  # never a stale view left behind
    assert not (ch1 / "ch2" / "names.json").exists()


# The order-0 pin: "known from an earlier chapter" is {first scene, order 0}; every consumer reads it as named from
# line 1 of the chapter (every line's order is >= 0), and not before line 1 (the orientation is strict).
EARLY = [
    {
        "speaker": "Tamsin",
        "box": "???",
        "forms": ["Tam"],
        "shown_from": {"scene": "ch2-s001", "order": 0},
    }
]
ORDER2 = ["ch2-s001", "ch2-s002"]


def test_order_zero_means_named_from_line_one_in_the_room_and_the_rules():
    assert listen.box_text(EARLY, ORDER2, "ch2-s001", "Tamsin", 0) == "Tamsin"
    assert listen.box_text(EARLY, ORDER2, "ch2-s002", "Tamsin", 0) == "Tamsin"
    assert "Tam" in pass2rules.shown_by(EARLY, ORDER2, "ch2-s001", 0, strict=False)
    assert (
        pass2rules.shown_by(EARLY, ORDER2, "ch2-s001", 0, strict=True) == []
    )  # before line 1: not yet
    assert "Tamsin" in pass2rules.shown_by(EARLY, ORDER2, "ch2-s002", None, strict=True)
    got = pass2rules.shown_names(EARLY, ORDER2, "ch2-s001", 0, [("e02_001", 0)], before_line1=True)
    assert got["summary"] == [] and "Tamsin" in got["e02_001:0"]
```

Create `worker/tests/test_pass2_names_view.py`:

```python
"""The order-0 pin (ADR 0070) against pass 2's own readers: a generated view's {first scene, order 0} names the
speaker from line 1 of the chapter. The view is written literally here: the worker cannot import fleet_review."""

from fleet_worker.pass2 import rules

EARLY = [
    {
        "speaker": "Tamsin",
        "box": "???",
        "forms": ["Tam"],
        "shown_from": {"scene": "ch2-s001", "order": 0},
    }
]
ORDER = ["ch2-s001", "ch2-s002"]


def test_order_zero_names_the_speaker_from_line_one():
    assert rules.box_text(EARLY, ORDER, "ch2-s001", "Tamsin", 0) == "Tamsin"
    assert rules.box_text(EARLY, ORDER, "ch2-s002", "Tamsin", 3) == "Tamsin"
    assert "Tam" in rules.shown_by(EARLY, ORDER, "ch2-s001", 0, strict=False)
    assert (
        rules.shown_by(EARLY, ORDER, "ch2-s001", 0, strict=True) == []
    )  # the orientation: before line 1


def test_a_generated_view_loads_in_the_bundle(tmp_path):
    import json

    from fleet_worker.pass2 import bundle

    raw = json.dumps({"chapter": "ch2", "speakers": EARLY}).encode()
    assert bundle._names(raw) == EARLY
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_names.py -q`
Expected: the new view tests FAIL (Task 1's `chapter_view` lists every row and never withholds). The order-0 pins
pass already. They pin today's behaviour, so the step-3 code must keep them green.
Run: `cd worker && uv run pytest tests/test_pass2_names_view.py -q`. Expected: PASS (a pin, as above).

- [ ] **Step 3: Write the implementation**

Replace `chapter_view` in `names.py`, and add `write_views`:

```python
from . import pass2rules


def chapter_view(
    record: dict, cs: ChapterScenes, rows: list[dict], captured: dict[str, str]
) -> View:
    here = chapter_rank(cs.chapter)
    talking = _talking(rows)
    texts = [r["text"] for r in rows if isinstance(r.get("text"), str)]
    known = {r["speaker"] for r in record["speakers"]}
    waiting = sorted(talking - known, key=str.lower)  # a table speaker with no row yet is undecided
    speakers, gaps = [], []
    for r in record["speakers"]:
        own = [r["speaker"], *r["forms"]]
        said = any(pass2rules._names_in(t, own) for t in texts)
        if not (r["speaker"] in talking or said or r["decided_by"] == "migrated"):
            continue
        k = r["known_from"]
        if k == UNSET:
            if r["speaker"] in talking:
                waiting.append(r["speaker"])
                continue
            at = None
        elif k is None:
            at = None
        else:
            where = chapter_of_event(k["event"], captured)
            rank = chapter_rank(where)
            if where == cs.chapter:
                scene = cs.scene_for(k["event"], k["order"])
                if scene is None:
                    gaps.append(
                        f"{r['speaker']}: {k['event']}:{k['order']} is in no scene of {cs.chapter}"
                    )
                    continue
                at = {"scene": scene, "order": k["order"]}
            elif rank is not None and here is not None and rank < here:
                at = {"scene": cs.order[0], "order": 0}
            else:
                at = None  # a later chapter, or one the record cannot place: hidden (the safe side)
        speakers.append(
            {"speaker": r["speaker"], "box": r["box"], "forms": list(r["forms"]), "shown_from": at}
        )
    if gaps:
        return View(cs.chapter, None, "; ".join(gaps))
    if waiting:
        w = tuple(sorted(set(waiting), key=str.lower))
        return View(cs.chapter, None, f"waits for {len(w)}: {', '.join(w)}", w)
    return View(cs.chapter, {"chapter": cs.chapter, "speakers": speakers}, "written")


def _same(path: Path, doc: dict) -> bool:
    try:
        return path.is_file() and listen._read_json(path) == doc
    except SourceError:
        return False  # an unreadable file is replaced


def write_views(data: Path, record: dict, chapters: dict[str, ChapterScenes],
                rows_by_chapter: dict[str, list[dict]], captured: dict[str, str]) -> dict[str, View]:  # fmt: skip
    out = {}
    for ch, cs in chapters.items():
        v = chapter_view(record, cs, rows_by_chapter.get(ch, []), captured)
        path = data / ch / listen.NAMES
        if v.doc is None:
            path.unlink(
                missing_ok=True
            )  # "names not confirmed": pass 2 refuses, the room names nobody
        elif not _same(path, v.doc):
            listen.write_json_atomic(path, v.doc)
        out[ch] = v
    return out
```

`chapters` keys come from `chapter_dirs`, so `data / ch` is always a known chapter folder and never a request
string.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest tests/test_names.py -q` and `cd worker && uv run pytest tests/test_pass2_names_view.py -q`.
Expected: PASS, Task 1's round-trip test included.

- [ ] **Step 5: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review/names.py review/tests/test_names.py worker/tests/test_pass2_names_view.py
git commit -m "feat(review): generate each captured chapter's names.json from the record (ADR 0070)"
```

---

### Task 3: Roles leave the guard

**Files:**
- Modify: `review/src/fleet_review/names.py` (`chapter_view` writes `roles`)
- Modify: `review/src/fleet_review/listen.py` (`read_names` accepts `roles`; new `read_roles`; the two
  `guarded_names` calls at about lines 511 and 567 pass the roles)
- Modify: `review/src/fleet_review/pass2rules.py:204` (`guarded_names(..., roles=())`)
- Modify: `review/src/fleet_review/bible.py:298` (`_guarded` takes and passes roles; `app.py` passes
  `listen.read_roles(folder)` where it calls `bible.speaker_labels` and `bible.problems`)
- Modify: `worker/src/fleet_worker/pass2/bundle.py` (`_names` accepts `roles`; new `_roles`; `Chapter.roles`; the
  `guarded_names` call at about line 338)
- Modify: `worker/src/fleet_worker/pass2/rules.py:172` (same `guarded_names`), `speaker_bible.py:451` (pass
  `ch.roles`)
- Modify: `docs/adr/0070-names-page-game-wide-reveals.md` (Decision: the `roles` key)
- Test: `review/tests/test_names.py`, `review/tests/test_pass2rules.py`, `review/tests/test_bible.py`,
  `worker/tests/test_pass2_rules.py`, `worker/tests/test_pass2_bundle.py`

**Interfaces:**
- Consumes: Task 2's `chapter_view`.
- Produces:
  - `pass2rules.guarded_names(table_speakers, names, roles: Iterable[str] = ()) -> list[str]`. The worker's
    `rules.guarded_names` is identical (the "keep them identical" block).
  - `listen.read_roles(folder: Path) -> list[str]`: `[]` without the key or the file.
  - `bundle.Chapter.roles: list[str]`.
  - A role row in a view: `shown_from: {first scene, 0}`, and its speaker listed in `roles`.

**Why a shape change** (record it in ADR 0070's Decision, still Proposed): the guard is computed by the readers from
every table `speakerName`. A role can only leave it if the readers know which speakers are roles. The optional
`roles` key is written only when it isn't empty, so ch1's migrated view stays byte-equal (Task 1's test).

- [ ] **Step 1: Write the failing tests**

`review/tests/test_names.py`:

```python
def test_a_role_is_known_from_line_one_and_listed_in_roles(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", None), _row("Wren", None),
                        {**_row("Ferryman", "unset", kind="role"), "box": "Ferryman"}], "shared_forms": []}  # fmt: skip
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v.doc["roles"] == ["Ferryman"]
    assert _at(v, "Ferryman") == {"scene": "ch1-s001", "order": 0}


def test_no_roles_key_without_a_role(ch1):
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    assert "roles" not in names.chapter_view(rec, chapters["ch1"], ROWS, captured).doc
```

`review/tests/test_pass2rules.py`:

```python
def test_a_role_is_not_guarded_but_a_name_is():
    got = pass2rules.guarded_names(["Ilse", "Ferryman"], NAMES, roles=["Ferryman"])
    assert "Ferryman" not in got and "Ilse" in got


def test_read_names_accepts_roles_and_read_roles_reads_them(tmp_path):
    from fleet_review import listen
    from fleet_review.sources import SourceError

    doc = {"chapter": "d1", "speakers": NAMES, "roles": ["Wren"]}
    (tmp_path / "names.json").write_text(json.dumps(doc), "utf-8")
    assert listen.read_names(tmp_path) == NAMES and listen.read_roles(tmp_path) == ["Wren"]
    (tmp_path / "names.json").write_text(json.dumps({**doc, "roles": ["Nobody"]}), "utf-8")
    with pytest.raises(SourceError, match="roles"):  # a role must be one of the speakers
        listen.read_names(tmp_path)
```

`review/tests/test_bible.py`:

```python
def test_a_confirmed_role_can_be_suggested_as_a_label():
    names = [_sp("Gil", "Resting Soldier")]
    rows = [{"speakerName": "Resting Soldier"}]
    assert (
        bible.speaker_labels(ENTS, names, rows, [], CFG)["Gil"]["suggest"] is None
    )  # guarded today
    got = bible.speaker_labels(ENTS, names, rows, [], CFG, roles=["Resting Soldier"])
    assert got["Gil"]["suggest"] == "the resting soldier"
```

`worker/tests/test_pass2_rules.py`:

```python
def test_a_role_is_not_guarded_but_a_name_is():
    names = [{"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None}]
    got = rules.guarded_names(["Ilse", "Ferryman"], names, roles=["Ferryman"])
    assert got == ["Ilse"]
```

`worker/tests/test_pass2_bundle.py`:

```python
def test_roles_in_names_json_reach_the_chapter_and_leave_the_guard(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    path = tmp_path / "data" / "ch1" / "names.json"
    doc = json.loads(path.read_text("utf-8"))
    doc["roles"] = ["Bram"]
    path.write_text(json.dumps(doc), "utf-8")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    assert ch.roles == ["Bram"]
    doc["roles"] = ["Nobody"]
    path.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(bundle.ChapterError, match="roles"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
```

(Check `make_chapter`'s signature and where it writes the table before running this: `make_chapter(data, table)`.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_names.py tests/test_pass2rules.py tests/test_bible.py -q` and
`cd worker && uv run pytest tests/test_pass2_rules.py tests/test_pass2_bundle.py -q`.
Expected: FAIL. `guarded_names() got an unexpected keyword argument 'roles'`, `read_roles` missing, and the
`roles` key is refused as an unknown shape.

- [ ] **Step 3: Write the implementation**

`chapter_view`: handle `kind == "role"` before `known_from`, and add the key:

```python
        if r["kind"] == "role":
            roles.append(r["speaker"])
            at = {"scene": cs.order[0], "order": 0}  # the box shows it from line 1; never guarded
        elif k == UNSET:
            ...
    doc = {"chapter": cs.chapter, "speakers": speakers}
    if roles:
        doc["roles"] = roles
```

(`roles: list[str] = []` next to `speakers`.)

`pass2rules.guarded_names`, and the same in the worker's `rules.guarded_names`:

```python
def guarded_names(
    table_speakers: list[str], names: list[dict] | None, roles: Iterable[str] = ()
) -> list[str]:
    out = {n.strip() for n in table_speakers if isinstance(n, str) and n.strip()}
    for sp in names or []:
        out.add(sp["speaker"])
        out.update(f for f in sp.get("forms", []) if f.strip())
    free = {
        r.casefold() for r in roles
    }  # a role (ADR 0070) is what the box shows from line 1: not a secret
    return sorted((n for n in out if n.casefold() not in free), key=str.lower)
```

`listen.read_names`: accept `set(doc) in ({"chapter", "speakers"}, {"chapter", "speakers", "roles"})`. When
`roles` is present, it must be a list of strings, each a `speaker` of `speakers`, else
`SourceError(f"{path}: roles must be speakers of names.json")`. Add:

```python
def read_roles(folder: Path) -> list[str]:
    """names.json's roles (ADR 0070): speakers whose box shows a role from line 1, so they are not guarded."""
    if read_names(folder) is None:
        return []
    return list(_read_json(folder / NAMES).get("roles", []))
```

`bundle._names`: the same acceptance and message (`ChapterError("names.json: roles must be speakers of
names.json")`). Add `_roles(raw) -> list[str]`, `Chapter.roles: list[str]` filled by `load_chapter`, and pass
`ch.roles` to `guarded_names` in `bundle.py` and `speaker_bible._text_rules`.

`bible._guarded(names, rows, roles=())`, `speaker_labels(..., roles=())` and `problems(..., roles=())` pass the
roles through. `app.py` passes `listen.read_roles(folder)` to both calls. In `listen.py` the room's context gains
`roles: list[str]` (read where `names=read_names(folder)` is), passed to both `guarded_names` calls.

ADR 0070, Decision, after "Roles are not guarded":
"A chapter view lists its roles in an optional `roles` key (written only when not empty); `listen.read_names` and
pass 2's `bundle._names` accept it, and `guarded_names` leaves those speakers out."

- [ ] **Step 4: Run the tests to verify they pass**

Run the step-2 commands. Expected: PASS. Then `cd review && uv run pytest -q` and `cd worker && uv run pytest -q`:
every existing reader test still passes.

- [ ] **Step 5: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review/names.py review/src/fleet_review/listen.py review/src/fleet_review/pass2rules.py review/src/fleet_review/bible.py review/src/fleet_review/app.py worker/src/fleet_worker/pass2/bundle.py worker/src/fleet_worker/pass2/rules.py worker/src/fleet_worker/pass2/speaker_bible.py docs/adr/0070-names-page-game-wide-reveals.md review/tests worker/tests
git commit -m "feat(pass2): confirmed roles leave the name guard, via names.json's roles (ADR 0070)"
```

---

### Task 4: Candidates, role proposals, shared forms and Check

**Files:**
- Create: `review/src/fleet_review/namecands.py`
- Modify: `review/tests/test_pages.py:7` (add `"namecands"`)
- Test: `review/tests/test_namecands.py` (new)

**Interfaces:**
- Consumes: `names.ChapterScenes`, `names.chapter_of_event`, `names.chapter_rank`, `names.UNSET`,
  `pass2rules._names_in`, `bible.token_fallback`, `store.Store.history`.
- Produces:
  - `@dataclass(frozen=True) Line(key: tuple, chapter: str | None, event: str, order: int, speaker: str | None,
    text: str, scene: str | None, t: float | None, end: float | None, approximate: bool)`.
  - `game_lines(rows, chapters: dict[str, ChapterScenes], captured) -> list[Line]`, in game order:
    - a captured chapter's lines by scene position, then order;
    - its gap lines and every uncaptured chapter's lines by event id, then order (`approximate=True`);
    - lines of an unknown chapter last.
  - `candidates(row: dict, lines: list[Line], per: int = 5) -> dict`:
    `{"said": [cand...], "said_more": int, "first": [cand] | []}`. A cand is
    `{kind, index, event, order, chapter, scene, t, end, speaker, text, context: [{speaker, text}], approximate, hits}`.
  - `default_pick(c: dict) -> dict | None`.
  - `propose_role(row: dict, lines: list[Line]) -> bool`.
  - `shared_forms(rows: list[dict]) -> dict[str, list[str]]`: casefolded form → speakers, only forms on 2 or more
    speakers.
  - `last_picks(store) -> dict[str, dict]`: speaker → the `pick` of their latest live `decide` row.
  - `check_reason(row: dict, pick: dict | None, c: dict) -> str | None`.
  - `with_table_speakers(record: dict, lines: list[Line]) -> list[dict]`: record rows, then a new row
    `{speaker, box: speaker, forms: [], kind: "name", known_from: "unset", decided_by: "maintainer"}` for each table
    speaker without one, in game order of their first line. The default box is the `speakerName`: right for every
    character without aliases.
  - `page_rows(record, lines, picks, captured_chapters: set[str]) -> list[dict]`: one dict per speaker for the page
    (Task 6 lists its keys).

- [ ] **Step 1: Write the failing tests**

```python
# review/tests/test_namecands.py
"""Candidate moments for the names page (ADR 0070, spec 4 and 12). Invented names and lines."""

import json

import pytest
from conftest import SCENES, write_borders
from fleet_review import namecands, names
from fleet_review.sources import load_scenes
from fleet_review.store import Store

# ch1 is captured, and its borders put e01_008_001 BEFORE e01_007_001: game order follows the scenes, not the ids
CH1 = [
    {**SCENES[0]},
    {**SCENES[2], "start": 10.0, "end": 30.0},
    {**SCENES[1], "start": 30.0, "end": 50.0},
]
LINES = [
    {"scene": "ch1-s003", "event": "e01_008_001", "order": 1, "t": 12.0, "end": 14.0, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 1, "t": 32.0, "end": 34.0, "score": 0.9},
]
ROWS = [
    {
        "scene": "e01_007_001",
        "order": 1,
        "text": "Wren, don't argue with him.",
        "speakerName": "Pell",
    },
    {"scene": "e01_008_001", "order": 0, "text": "The bridge is out.", "speakerName": "Pell"},
    {"scene": "e01_008_001", "order": 1, "text": "Nobody sent me.", "speakerName": "Wren"},
    {"scene": "e02_003", "order": 34, "text": "Halloway. Wren Halloway.", "speakerName": "Pell"},
    {"scene": "e02_001", "order": 2, "text": "Wrenfield is a town.", "speakerName": "Pell"},
    {"scene": "e02_001", "order": 1, "text": "Ask the ferryman.", "speakerName": "Ferryman"},
    {"scene": "e02_002", "order": 1, "text": "The lamp is Wren's.", "speakerName": "Ferryman"},
]
WREN = {"speaker": "Wren", "box": "the stranger", "forms": ["Halloway"], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip


@pytest.fixture
def lines(tmp_path):
    write_borders(tmp_path, CH1)
    (tmp_path / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    scenes = load_scenes(tmp_path)
    captured = {s.event: s.chapter for s in scenes}
    return namecands.game_lines(ROWS, names.chapter_scenes(tmp_path, scenes), captured)


def test_game_order_follows_captured_scenes_then_event_ids_and_marks_uncaptured_approximate(lines):
    got = [(x.event, x.order, x.approximate) for x in lines]
    assert got == [
        ("e01_008_001", 0, False), ("e01_008_001", 1, False), ("e01_007_001", 1, False),
        ("e02_001", 1, True), ("e02_001", 2, True), ("e02_002", 1, True), ("e02_003", 34, True),
    ]  # fmt: skip
    assert lines[1].scene == "ch1-s003" and lines[1].t == 12.0 and lines[3].scene is None


def test_said_matches_whole_words_and_forms_case_insensitively_in_game_order(lines):
    c = namecands.candidates(WREN, lines)
    said = [(x["event"], x["order"]) for x in c["said"]]
    assert said == [
        ("e01_007_001", 1),
        ("e02_002", 1),
        ("e02_003", 34),
    ]  # not "Wrenfield"; "Wren's" counts
    assert c["said"][2]["hits"] == ["Wren", "Halloway"]
    assert c["first"][0]["order"] == 1 and c["first"][0]["event"] == "e01_008_001"


def test_a_candidate_carries_up_to_two_earlier_lines_of_its_own_event(lines):
    town = {**WREN, "speaker": "Wrenfield", "forms": []}
    said = namecands.candidates(town, lines)["said"]
    assert said[0]["context"] == [
        {"speaker": "Ferryman", "text": "Ask the ferryman."}
    ]  # same event, one before
    first = namecands.candidates({**WREN, "speaker": "Ferryman", "forms": []}, lines)["first"][0]
    assert (
        first["event"] == "e02_001" and first["context"] == []
    )  # the event's first line: nothing before it
    wren = namecands.candidates({**WREN, "forms": []}, lines)["said"]
    assert wren[0]["context"] == []  # the line before is another event's: not context
    assert wren[2]["approximate"] is True and wren[2]["scene"] is None


def test_up_to_per_said_candidates_then_a_count_of_the_rest(lines):
    c = namecands.candidates(WREN, lines, per=2)
    assert len(c["said"]) == 2 and c["said_more"] == 1
    assert [x["index"] for x in c["said"]] == [0, 1]


def test_the_default_pick_is_the_first_said_else_the_first_line(lines):
    assert namecands.default_pick(namecands.candidates(WREN, lines))["kind"] == "said"
    quiet = {**WREN, "speaker": "Ferryman", "forms": []}
    assert namecands.default_pick(namecands.candidates(quiet, lines))["kind"] == "first"
    assert namecands.default_pick({"said": [], "said_more": 0, "first": []}) is None


def test_a_role_is_proposed_when_the_box_is_the_speaker_and_nobody_says_it_as_a_name(lines):
    ferry = {**WREN, "speaker": "Ferryman", "box": "Ferryman", "forms": []}
    assert namecands.propose_role(ferry, lines)  # "Ask the ferryman." is not a name
    pell = {**WREN, "speaker": "Pell", "box": "Pell", "forms": []}
    assert namecands.propose_role(pell, lines)  # nobody says "Pell"
    assert not namecands.propose_role(
        {**WREN, "box": "Wren"}, lines
    )  # "The lamp is Wren's.": said as a name
    assert not namecands.propose_role(
        ferry | {"box": "the boatman"}, lines
    )  # box is not the speaker
    assert not namecands.propose_role(
        ferry | {"decided_by": "maintainer", "known_from": None}, lines
    )


def test_shared_forms_list_every_form_on_two_speakers():
    ada = {**WREN, "speaker": "Ada", "forms": ["halloway"]}
    assert namecands.shared_forms([WREN, ada]) == {"halloway": ["Ada", "Wren"]}


def test_with_table_speakers_adds_an_undecided_row_per_new_speaker_in_game_order(lines):
    got = namecands.with_table_speakers({"speakers": [WREN], "shared_forms": []}, lines)
    assert [r["speaker"] for r in got] == ["Wren", "Pell", "Ferryman"]
    assert got[1] == {"speaker": "Pell", "box": "Pell", "forms": [], "kind": "name", "known_from": "unset",
                      "decided_by": "maintainer"}  # fmt: skip


def test_check_lists_migrated_rows_and_approximate_picks_whose_moment_moved(lines):
    c = namecands.candidates(WREN, lines)
    assert namecands.check_reason({**WREN, "decided_by": "migrated"}, None, c) is not None
    same = {"kind": "said", "index": 0, "event": "e01_007_001", "order": 1, "approximate": True}
    assert namecands.check_reason(WREN, same, c) is None  # captured since, and the same moment
    moved = {**same, "event": "e01_099", "order": 4}
    assert "captured" in namecands.check_reason(WREN, moved, c)
    still = {**same, "index": 2, "event": "e02_003", "order": 34}
    assert namecands.check_reason(WREN, still, c) is None  # its chapter is still uncaptured


def test_last_picks_follow_reverts(tmp_path):
    store = Store(tmp_path / "c.db")
    rec = {"speakers": [], "shared_forms": []}
    pick = {"kind": "said", "index": 0, "event": "e01_007_001", "order": 1, "approximate": False}
    a = store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "decide", "speaker": "Wren",
                  "known_from": {"event": "e01_007_001", "order": 1}, "pick": pick}})  # fmt: skip
    assert namecands.last_picks(store) == {"Wren": pick}
    store.revert(a.id)
    assert namecands.last_picks(store) == {}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_namecands.py -q`
Expected: FAIL with `ImportError: cannot import name 'namecands'`.

- [ ] **Step 3: Write the implementation**

```python
"""Candidate moments for the names page (ADR 0070): the whole script table in game order, "someone says the name"
and "their first line" (two kinds, permanently: the box label is chosen at run time by the game, so the table
cannot carry it). Pure over the table, the borders and the log; never logs a line."""

import re
from dataclasses import dataclass

from . import bible, names, pass2rules
from .store import Store

FAR = 10**9


@dataclass(frozen=True)
class Line:
    key: tuple
    chapter: str | None
    event: str
    order: int
    speaker: str | None
    text: str
    scene: str | None
    t: float | None
    end: float | None
    approximate: bool


def game_lines(rows, chapters, captured) -> list[Line]:
    out = []
    for r in rows:
        ev, o = r["scene"], r["order"]
        ch = names.chapter_of_event(ev, captured)
        rank = names.chapter_rank(ch)
        cs = chapters.get(ch) if ch else None
        scene = cs.scene_for(ev, o) if cs else None
        if ch is None:
            key = (1, FAR, 1, ev, o)
        elif scene is not None:
            key = (0, rank if rank is not None else FAR, 0, cs.order.index(scene), o)
        else:
            key = (0, rank if rank is not None else FAR, 1, ev, o)
        t, end = cs.times.get((ev, o), (None, None)) if cs else (None, None)
        who = r.get("speakerName") if isinstance(r.get("speakerName"), str) else None
        text = r["text"] if isinstance(r.get("text"), str) else ""
        out.append(Line(key, ch, ev, o, who, text, scene, t, end, scene is None))
    return sorted(out, key=lambda x: x.key)


def _own(row) -> list[str]:
    return [row["speaker"], *row["forms"]]


def _cand(kind, lines, i, index, own) -> dict:
    ln = lines[i]
    ctx = [x for x in lines[max(0, i - 2) : i] if x.event == ln.event]
    return {"kind": kind, "index": index, "event": ln.event, "order": ln.order, "chapter": ln.chapter,
            "scene": ln.scene, "t": ln.t, "end": ln.end, "speaker": ln.speaker, "text": ln.text,
            "context": [{"speaker": x.speaker, "text": x.text} for x in ctx], "approximate": ln.approximate,
            "hits": pass2rules._names_in(ln.text, own)}  # fmt: skip


def candidates(row: dict, lines: list[Line], per: int = 5) -> dict:
    own = _own(row)
    said = [i for i, x in enumerate(lines) if pass2rules._names_in(x.text, own)]
    first = next((i for i, x in enumerate(lines) if x.speaker == row["speaker"]), None)
    return {
        "said": [_cand("said", lines, i, n, own) for n, i in enumerate(said[:per])],
        "said_more": max(0, len(said) - per),
        "first": [] if first is None else [_cand("first", lines, first, 0, own)],
    }


def default_pick(c: dict) -> dict | None:
    return (c["said"] or c["first"] or [None])[0]


def _said_as_name(text: str, word: str) -> bool:
    """Case-sensitive, whole word, and not where a sentence starts (where any word is capitalised)."""
    for m in re.finditer(rf"(?<!\w){re.escape(word)}(?!\w)", text):
        before = text[: m.start()].rstrip()
        if before and before[-1] not in '.!?"“':
            return True
    return False


def propose_role(row: dict, lines: list[Line]) -> bool:
    if row["kind"] != "name" or (
        row["decided_by"] == "maintainer" and row["known_from"] != names.UNSET
    ):
        return False
    if (
        bible.token_fallback(row) is not None
        or row["box"].strip().casefold() != row["speaker"].casefold()
    ):
        return False
    return not any(_said_as_name(x.text, row["speaker"]) for x in lines)


def shared_forms(rows: list[dict]) -> dict[str, list[str]]:
    by: dict[str, set[str]] = {}
    for r in rows:
        for f in {r["speaker"], *r["forms"]}:
            by.setdefault(f.casefold(), set()).add(r["speaker"])
    return {f: sorted(s, key=str.lower) for f, s in by.items() if len(s) > 1}


def last_picks(store: Store) -> dict[str, dict]:
    rows = [c for c in store.history(names.SCOPE) if c.target == names.TARGET]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    out: dict[str, dict] = {}
    for c in rows:
        ch = c.value.get("change", {}) if c.kind != "revert" and c.id not in undone else {}
        if ch.get("action") == "decide":
            if ch.get("pick"):
                out[ch["speaker"]] = ch["pick"]
            else:
                out.pop(ch["speaker"], None)
    return out


def check_reason(row: dict, pick: dict | None, c: dict) -> str | None:
    if row["decided_by"] == "migrated":
        return "moved from the hand-written chapter file"
    if not pick or not pick.get("approximate"):
        return None
    now = c.get(pick["kind"], [])
    at = now[pick["index"]] if pick["index"] < len(now) else None
    if at is not None and at["approximate"]:
        return None  # its chapter is still not captured
    if at is None or (at["event"], at["order"]) != (pick["event"], pick["order"]):
        return "its chapter was captured and that moment moved"
    return None


def with_table_speakers(record: dict, lines: list[Line]) -> list[dict]:
    have = {r["speaker"] for r in record["speakers"]}
    extra = []
    for x in lines:
        if x.speaker and x.speaker.strip() and x.speaker not in have:
            have.add(x.speaker)
            extra.append({"speaker": x.speaker, "box": x.speaker, "forms": [], "kind": "name",
                          "known_from": names.UNSET, "decided_by": "maintainer"})  # fmt: skip
    return record["speakers"] + extra
```

`page_rows` is written in Task 6, where its consumer is.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest tests/test_namecands.py tests/test_pages.py -q`. Expected: PASS.

- [ ] **Step 5: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review/namecands.py review/tests/test_namecands.py review/tests/test_pages.py
git commit -m "feat(review): candidate moments, role proposals and shared forms for the names page (ADR 0070)"
```

---

### Task 5: One change at a time: `POST /api/names`, the mirrors and Undo

**Files:**
- Modify: `review/src/fleet_review/names.py` (`apply`, `mirror`)
- Modify: `review/src/fleet_review/app.py` (`NAMES_LOCK`, a `names_inputs()` helper, `POST /api/names`, the
  revert hook in `revert()`)
- Test: `review/tests/test_names_app.py` (new)

**Interfaces:**
- Consumes: Tasks 1-4.
- Produces:
  - `names.apply(record: dict, rows: list[dict], body: dict, keys: set[tuple[str, int]]) -> tuple[dict, dict]`
    returns `(new_record, change)`. It raises `ValueError` (400) or `LookupError` (404). `rows` is
    `namecands.with_table_speakers(...)`, and `keys` is every `(event, order)` in the table.
  - `names.mirror(data, store, table, scenes) -> dict[str, View] | None`: rewrites the record file and every
    captured chapter's view from the log. Returns `None` when there's no record or no table.
  - `POST /api/names` bodies (all carry `based_on`, the record's `canonical_sha`):
    - `{"action": "decide", "speaker", "known_from": {event, order} | null, "pick"?: {kind, index, event, order,
      approximate}, "box"?, "forms"?}`. `known_from: null` is **Never in the game**.
    - `{"action": "edit", "speaker", "box", "forms"}`: a decided row's Save.
    - `{"action": "kind", "speaker", "kind": "role" | "name"}`: **Confirm role**, or **Keep as name**.
    - `{"action": "shared", "form", "on": bool}`: "shared on purpose".
    - `{"action": "rewrite"}`: rewrite the views from the record (no log row).
  - Response: `{"recorded": [id], "record_sha": str, "views": {chapter: why}}`.
  - Errors: 409 when there's no record ("run fleet-review names-migrate") or a stale `based_on` ("the names
    changed in another tab: reload"). 400 when there's no table (`pass2rules.NO_SCRIPT`) or the body is bad. 404 for
    an unknown speaker.
  - The revert hook: reverting a `names` row re-mirrors. Reverting the **migration** row is refused (400).

**Rules `apply` enforces:**
- A token speaker (`bible.token_fallback(row) is not None`, the protagonist) keeps its forms. Any other `forms`
  gives "the protagonist's forms are fixed".
- `forms` is a list of non-empty strings, trimmed, with duplicates dropped (casefold). `box` is a string.
- `known_from` must be a table key, or `null`.
- `edit` on an undecided name row gives "an undecided row saves its box and forms with its decision" (spec 12.5).
- `decide` sets `decided_by: "maintainer"`. `kind` sets it too, and leaves `known_from` as it is.
- A speaker who has no record row yet (a table-only speaker) is appended on their first change.

- [ ] **Step 1: Write the failing tests**

```python
# review/tests/test_names_app.py
"""The names page's endpoint (ADR 0070). Invented names and lines."""

import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import names
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import canonical_sha
from test_names import LINES, ROWS, TODAY, write_table


@pytest.fixture
def app_data(data, store):
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY), "utf-8")
    write_table(data, ROWS)
    names.migrate_chapter(data, store, "ch1", data / "table")
    # then a new export adds Pell, who talks in ch1 and has no row yet (Review Focus 4)
    write_table(
        data,
        ROWS
        + [{"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}],
    )
    return data


def _client(data, store, table=True):
    app = create_app(data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None),
                     table=data / "table" if table else None)  # fmt: skip
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


@pytest.fixture
def client(app_data, store):
    return _client(app_data, store)


def _sha(store):
    return canonical_sha(names.current(store)[0])


def _post(client, store, **body):
    return client.post("/api/names", json={"based_on": _sha(store), **body})


def test_a_decision_is_one_log_row_and_rewrites_the_record_and_the_view(client, app_data, store):
    # Pell talks in ch1 and has no row: ch1's view is withheld until Pell is decided
    assert _post(client, store, action="rewrite").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()
    r = _post(client, store, action="decide", speaker="Pell", known_from={"event": "e01_008_001", "order": 5},
              pick={"kind": "first", "index": 0, "event": "e01_008_001", "order": 5, "approximate": False},
              box="the clerk", forms=["Pell"])  # fmt: skip
    assert r.status_code == 200, r.text
    rec, row = names.current(store)
    pell = next(x for x in rec["speakers"] if x["speaker"] == "Pell")
    assert pell == {"speaker": "Pell", "box": "the clerk", "forms": ["Pell"], "kind": "name",
                    "known_from": {"event": "e01_008_001", "order": 5}, "decided_by": "maintainer"}  # fmt: skip
    assert row.value["change"]["action"] == "decide" and r.json()["recorded"] == [row.id]
    assert json.loads(names.record_path(app_data).read_text("utf-8")) == rec
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    assert {"speaker": "Pell", "box": "the clerk", "forms": ["Pell"],
            "shown_from": {"scene": "ch1-s003", "order": 5}} in view["speakers"]  # fmt: skip
    assert r.json()["views"]["ch1"] == "written"


def test_never_in_the_game_is_known_from_null(client, store):
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    rec, _ = names.current(store)
    assert next(x for x in rec["speakers"] if x["speaker"] == "Pell")["known_from"] is None


def test_undo_reverts_the_row_and_withdraws_the_view_again(client, app_data, store):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert (app_data / "ch1" / "names.json").exists()
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()  # Pell is undecided again: no stale view
    assert "Pell" not in names.record_path(app_data).read_text("utf-8")


def test_the_migration_cannot_be_undone_from_the_page(client, store):
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 400


def test_a_change_from_a_stale_tab_is_refused(client, store):
    old = _sha(store)
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    r = client.post(
        "/api/names",
        json={"based_on": old, "action": "decide", "speaker": "Wren", "known_from": None},
    )
    assert r.status_code == 409 and "reload" in r.text


@pytest.mark.parametrize("body, code, msg", [
    ({"action": "decide", "speaker": "Nobody", "known_from": None}, 404, "Nobody"),
    ({"action": "decide", "speaker": "Pell", "known_from": {"event": "e01_999", "order": 1}}, 400, "not a line"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "forms": ["", "x"]}, 400, "forms"),
    ({"action": "edit", "speaker": "Pell", "box": "x", "forms": []}, 400, "undecided"),
    ({"action": "kind", "speaker": "Pell", "kind": "hero"}, 400, "kind"),
    ({"action": "fly"}, 400, "action"),
])  # fmt: skip
def test_bad_changes_are_refused_and_nothing_is_logged(client, store, body, code, msg):
    before = names.current(store)[1].id
    r = _post(client, store, **body)
    assert r.status_code == code and msg in r.text
    assert names.current(store)[1].id == before


def test_the_protagonists_forms_are_fixed(client, store):
    rec, _ = names.current(store)
    joker = {"speaker": "Joker", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "kind": "name",
             "known_from": "unset", "decided_by": "migrated"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [joker]},
              "change": {"action": "test"}})  # fmt: skip
    r = _post(client, store, action="decide", speaker="Joker", known_from=None, forms=["Joe"])
    assert r.status_code == 400 and "forms are fixed" in r.text


def test_shared_on_purpose_is_stored_and_can_be_taken_back(client, store):
    assert _post(client, store, action="shared", form="Halloway", on=True).status_code == 200
    assert names.current(store)[0]["shared_forms"] == ["Halloway"]
    assert _post(client, store, action="shared", form="halloway", on=False).status_code == 200
    assert names.current(store)[0]["shared_forms"] == []


def test_without_a_record_or_a_table_changes_are_refused(store, app_data):
    from fleet_review.store import Store

    tableless = _client(app_data, store, table=False)
    assert _post(tableless, store, action="rewrite").status_code == 400
    empty = _client(app_data, Store(app_data / "review" / "other.db"))  # a log with no names rows
    r = empty.post("/api/names", json={"based_on": "", "action": "rewrite"})
    assert r.status_code == 409 and "names-migrate" in r.text
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_names_app.py -q`
Expected: FAIL with 404 on `/api/names` (no route) and 200 on reverting the migration.

- [ ] **Step 3: Write the implementation**

`names.py`:

```python
def _forms(v) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(f, str) and f.strip() for f in v):
        raise ValueError("forms is a list of non-empty strings, one per line")
    seen, out = set(), []
    for f in (x.strip() for x in v):
        if f.casefold() not in seen:
            seen.add(f.casefold())
            out.append(f)
    return out


def apply(
    record: dict, rows: list[dict], body: dict, keys: set[tuple[str, int]]
) -> tuple[dict, dict]:
    from .bible import (
        token_fallback,
    )  # bible imports listen; kept local so `names` imports first cleanly

    action = body.get("action")
    if action == "shared":
        form, on = body.get("form"), body.get("on")
        if not isinstance(form, str) or not form.strip() or not isinstance(on, bool):
            raise ValueError("shared needs a form and on (true or false)")
        kept = [f for f in record["shared_forms"] if f.casefold() != form.strip().casefold()]
        new = {**record, "shared_forms": kept + ([form.strip()] if on else [])}
        return check_record(new), {"action": "shared", "form": form.strip(), "on": on}
    if action not in ("decide", "edit", "kind"):
        raise ValueError("action must be decide, edit, kind, shared or rewrite")
    speaker = body.get("speaker")
    row = next((dict(r) for r in rows if r["speaker"] == speaker), None)
    if row is None:
        raise LookupError(f"no speaker {speaker!r} in the record or the script table")
    if "box" in body:
        if not isinstance(body["box"], str):
            raise ValueError("box is a string")
        row["box"] = body["box"]
    if "forms" in body:
        forms = _forms(body["forms"])
        if token_fallback(row) is not None and forms != row["forms"]:
            raise ValueError("the protagonist's forms are fixed")
        row["forms"] = forms
    change: dict = {"action": action, "speaker": speaker}
    if action == "decide":
        k = body.get("known_from")
        if k is not None and not (_known_ok(k) and k != UNSET and (k["event"], k["order"]) in keys):
            raise ValueError(
                "known_from is null or {event, order} of a line in the script table: not a line"
            )
        row.update(known_from=k, decided_by="maintainer")
        change.update(known_from=k, pick=_pick(body.get("pick")))
    elif action == "edit":
        if row["kind"] == "name" and row["known_from"] == UNSET:
            raise ValueError("an undecided row saves its box and forms with its decision")
    else:
        if body.get("kind") not in KINDS:
            raise ValueError("kind is name or role")
        row.update(kind=body["kind"], decided_by="maintainer")
        change["kind"] = body["kind"]
    out = [row if r["speaker"] == speaker else r for r in record["speakers"]]
    if speaker not in {r["speaker"] for r in record["speakers"]}:
        out.append(row)
    return check_record({**record, "speakers": out}), change


def _pick(p) -> dict | None:
    if p is None:
        return None
    ok = (isinstance(p, dict) and set(p) == {"kind", "index", "event", "order", "approximate"}
          and p["kind"] in ("said", "first") and isinstance(p["index"], int) and isinstance(p["event"], str)
          and isinstance(p["order"], int) and isinstance(p["approximate"], bool))  # fmt: skip
    if not ok:
        raise ValueError("pick is {kind, index, event, order, approximate}")
    return p


def inputs(data: Path, table: Path | None, scenes: list[SceneBorders]):
    """(chapters, rows_by_chapter, captured, every_row) for the generator; every_row None without the table."""
    every = game_rows(table)
    captured = {s.event: s.chapter for s in scenes}
    chapters = chapter_scenes(data, scenes)
    by: dict[str, list[dict]] = {}
    for r in every or []:
        if (ch := chapter_of_event(r["scene"], captured)) in chapters:
            by.setdefault(ch, []).append(r)
    return chapters, by, captured, every


def mirror(
    data: Path, store: Store, table: Path | None, scenes: list[SceneBorders]
) -> dict[str, View] | None:
    record, _ = current(store)
    if record is None:
        return None
    listen.write_json_atomic(record_path(data), record)
    chapters, by, captured, every = inputs(data, table, scenes)
    if every is None:
        return None  # no table: who talks where is unknown, so no view is touched
    return write_views(data, record, chapters, by, captured)
```

`app.py`:

```python
NAMES_LOCK = threading.Lock()  # one names change at a time: read the record, change it, log it, mirror it

    @app.post("/api/names")
    def save_names(body: dict):
        with NAMES_LOCK:
            record, _ = names.current(store)
            if record is None:
                raise HTTPException(409, "no names record yet: run fleet-review names-migrate --chapter ch1")
            scenes = load_scenes(data)
            chapters, by, captured, every = names.inputs(data, table, scenes)
            if every is None:
                raise HTTPException(400, pass2rules.NO_SCRIPT)
            if body.get("based_on") != canonical_sha(record):
                raise HTTPException(409, "the names changed in another tab: reload")
            ids = []
            if body.get("action") != "rewrite":
                lines = namecands.game_lines(every, chapters, captured)
                rows = namecands.with_table_speakers(record, lines)
                try:
                    record, change = names.apply(record, rows, body, {(x.event, x.order) for x in lines})
                except LookupError as e:
                    raise HTTPException(404, str(e)) from e
                except ValueError as e:
                    raise HTTPException(400, str(e)) from e
                ids = [names.save(data, store, record, change, producer="fleet-review").id]
            views = names.write_views(data, record, chapters, by, captured)
            return {"recorded": ids, "record_sha": canonical_sha(record),
                    "views": {ch: v.why for ch, v in views.items()}}  # fmt: skip
```

In `revert()`, before `store.revert`:

```python
c0 = store.get(correction_id)
if (
    c0 is not None
    and c0.target == names.TARGET
    and c0.kind != "revert"
    and c0.value.get("change", {}).get("action") == "migrate"
):
    raise HTTPException(400, "the migration is not undone here")
```

and after it, next to the bible hook:

```python
        if c.supersedes is not None and store.get(c.supersedes).target == names.TARGET:
            with NAMES_LOCK:
                names.mirror(data, store, table, load_scenes(data))
```

Import `names`, `namecands` and `canonical_sha` in `app.py`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest tests/test_names_app.py tests/test_names.py -q`. Expected: PASS.

- [ ] **Step 5: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review/names.py review/src/fleet_review/app.py review/tests/test_names_app.py
git commit -m "feat(review): POST /api/names: one change per log row, mirrored views, Undo (ADR 0070)"
```

---

### Task 6: The page in the frame

**Files:**
- Modify: `review/src/fleet_review/namecands.py` (`page_rows`)
- Modify: `review/src/fleet_review/pages.py` (`names_page`; `assets()` gains `names-plan.js`, `names.js`)
- Modify: `review/src/fleet_review/app.py` (`GET /names`)
- Create: `review/src/fleet_review/static/names-plan.js`, `review/src/fleet_review/static/names.js`
- Modify: `review/src/fleet_review/static/review.css` (`.nrow`, `.cands`, `.cand`, `.cand.sel`, `.ctx`, `.grp`,
  `.seg`, from the mockup, using the existing tokens)
- Modify: `review/tools/js-check.mjs` (NamesPlan tests)
- Test: `review/tests/test_names_app.py`, `review/tests/test_pages.py`

**Interfaces:**
- Consumes: Tasks 1-5; `pages.frame`, `pill`, `todo_list`, `rail_section`, `fold`; `bible.frame_url(scene, t)`;
  `BiblePlan.clipOf` and `BiblePlan.clipUrl` (load `bible-plan.js` on this page for Play).
- Produces:
  - `namecands.page_rows(record, lines, picks, captured_chapters) -> list[dict]`. Each row has these keys:
    - `speaker`, `id` (`"sp-" + sha256(speaker)[:10]`), `box`, `forms`, `kind`, `known_from`, `decided_by`;
    - `group`: `undecided`, `role?`, `check` or `decided`;
    - `check` (reason or `None`), `token` (bool), `not_in_table` (bool), `chapters` (where they talk, sorted by
      rank), `first_key` (game-order key or `None`), `cands` (`candidates()`), `pick` (`default_pick()`);
    - `shared` (forms shared with another speaker and not marked on purpose), `reveal` (label text);
    - `affects` (the captured chapters whose views this row's change can rewrite).
    Rows are sorted undecided first, then `role?`, `check`, `decided`, then by `first_key`. Rows not in the table
    come last.
  - `pages.names_page(model: dict) -> str`, with `model` keys:
    - `rows`, `based_on`, `views` (chapter → `View`), `counts`;
    - `chapters_total`, `captured` (sorted ids), `last` (latest live non-migrate log row or `None`);
    - `migrated` (bool: a record exists), `has_table` (bool).
  - Ids, classes and `data-*` attributes the JS and the checks read (keep them):
    - `#next-undecided` (the header's `.btn.p`), `#names-search`, `.seg button[data-filter]`, `#names-chapter`,
      `#names-list[data-based-on]`;
    - `article.nrow[data-speaker][data-group][data-chapters][data-search]`, `.nrow .open-row`, `.nrow .detail`;
    - `.cand input[type=radio][data-kind][data-index][data-event][data-order][data-approximate]`;
    - `.cand .play[data-scene][data-t][data-end]`;
    - `button.known` (`.btn.p`), `button.never`, `input.box`, `textarea.forms`, `select.kind`, `button.save-edit`;
    - `button.confirm-role`, `button.keep-name`, `input.shared-ok[data-form]`;
    - `#names-undo[data-id]`, `#per-kind`, `#hide-uncaptured`.
  - `NamesPlan` (global, pure):
    - `filterRows(rows, {query, filter, chapter, hideUncaptured}) -> ids`;
    - `knownLabel(cand) -> string`;
    - `editState(orig, cur) -> {changed, label}`;
    - `parseForms(text) -> string[]`;
    - `nextUndecided(rows, afterId, captured) -> id | null`;
    - `body(action, row, extra) -> object`.

**The page** (copy the mockup's structure and wording; the mockup's names are invented):
- `frame(kicker=f"Whole game · {chapters_total} chapters in the script, {len(captured)} captured", title="Names",
  status=("todo", f"{n} undecided") or ("ok", "every speaker decided"), summary=f"{d} of {total} speakers decided")`.
- `primary`: `<button class='btn p' id=next-undecided>Next undecided →</button>`. It is disabled when nothing is
  undecided, with `primary_why` "Every speaker is decided". Otherwise `primary_why` names the first captured chapter
  that waits: "ch2's names.json waits for 2 of them: Wren, Pell".
- **Work:** the filters, then `#names-list` with the group headers `#grp-undecided`, `#grp-roles`, `#grp-check` and
  `#grp-decided`, and one `article.nrow` per row.
  - The summary line shows the name (and "forms: …"), the kind pill (`name`, `role`, `role?` in `todo`, `protagonist`,
    `shared form` in `bad`), the box, the reveal and `.open-row`.
  - `.detail` (hidden until opened) holds the question, then the candidates:
    - the `said` candidates, then the `first` one;
    - each with a frame `<img loading=lazy src=frame_url(scene, t)>` and a `.play` button when `scene` and `t` are
      set, or else "not captured yet, no frame";
    - the `approximate` pill, and the `.where` line `ch2 · e02_019 · line 14 · scene ch2-s004`;
    - the context list, with the hit marked in `<mark>`;
    - "N more" when `said_more > 0`.
  - The default pick's radio is checked. A `p.later` line reads: "The box shows the name" would need a run-time
    capture from the mod (not filed).
  - Below the candidates: `input.box`, `textarea.forms` (readonly for a token row, with "the protagonist's forms are
    fixed: <HERO_NAME>"), `select.kind`, and one red `.prob` line per shared form with an `input.shared-ok`
    ("shared on purpose").
  - The decision row:
    - an undecided row has `button.known.btn.p` ("Known from here: <label>") and `button.never` ("Never in the
      game");
    - a decided row has `button.save-edit` (disabled "Saved" until box or forms change, then accent "Save") and
      `button.known` (plain: "Move the moment here");
    - a `role?` row has `button.confirm-role` and `button.keep-name`;
    - the hint "Rewrites the names.json of: ch1, ch2" (from `affects`).
- **Rail:**
  - To do (`todo_list`): Undecided, Undecided talk in chN (one per captured chapter), Roles to confirm, Check.
  - Problems: shared forms, as `<li class=bad>`.
  - Chapter files: one per captured chapter, with `pill("ok", "written")`, `pill("todo", f"waits for {n}")` or
    `pill("bad", why)` for a gap.
  - Last change: a one-line summary ("Wren: known from ch2 · ch2-s004 · 14", "Ferryman: role", "Halloway:
    shared on purpose"; any other action shows its action name) and `#names-undo`. Absent when the last row is
    the migration.
  - `fold("How this page works", …)`: the mockup's three paragraphs.
  - `fold("Settings", …)`: `#per-kind` (3 or 5) and `#hide-uncaptured`.
- **No record:** the page still renders in the frame. `status=("bad", "not migrated")`, and the work area says "Run
  `fleet-review names-migrate --data … --chapter ch1 --table …` once." There's no primary.
- **No table:** status `("plain", "read only")`, and the work area says the page needs `--table`.

**names.js** (the DOM only; every rule is in NamesPlan):
- Read the rows' data attributes and filter on input.
- Open the row from `location.hash` on load, and scroll it into view.
- Wire `#next-undecided` to `NamesPlan.nextUndecided`, opening and focusing that row.
- A radio change updates `button.known`'s label via `knownLabel`.
- Box and forms edits update `save-edit` via `editState`.
- Every button posts `NamesPlan.body(...)` to `/api/names` with `based_on` from `#names-list`.
  - On 200: `location.assign('/names?' + current params + '#' + next row id)`. The next row is the next undecided
    after this one, or this row when it was an edit.
  - On 409: a toast "The names changed in another tab: reload". On 400: a toast with the server's message.
- `#names-undo` posts `/api/correction/{id}/revert`, then reloads.
- `.play` opens `#lightbox` with `<video preload=none>` at `BiblePlan.clipUrl(scene, BiblePlan.clipOf(t, end,
  BiblePlan.LINE_LEAD))`.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_names_app.py`:

```python
def test_the_page_uses_the_frame_with_one_header_primary_and_undecided_first(client, store):
    page = client.get("/names").text
    head = page.split("<div class=work>")[0]
    assert head.count("btn p") == 1 and "id=next-undecided" in head
    assert "Next undecided" in head and "waits for 1" in head  # ch1 waits for Pell
    order = [page.index(f"data-speaker='{s}'") for s in ("Pell", "Tamsin")]
    assert order[0] < order[1]  # Pell is undecided; Tamsin is migrated (Check)
    assert "id=grp-check" in page and "moved from the hand-written chapter file" in page


def test_an_open_row_offers_the_two_candidate_kinds_with_the_said_one_picked(client):
    page = client.get("/names").text
    pell = page.split("data-speaker='Pell'")[1].split("</article>")[0]
    assert "Their first line" in pell and "class='btn p known'" in pell
    assert "run-time capture from the mod (not filed)" in pell
    import re

    wren = page.split("data-speaker='Wren'")[1].split("</article>")[
        0
    ]  # "Ask Wren about the lamps."
    radios = re.findall(r"<input[^>]*type=radio[^>]*>", wren)
    first_said = next(r for r in radios if "data-kind='said'" in r)
    assert " checked" in first_said and not any(" checked" in r for r in radios if r != first_said)


def test_the_rail_lists_chapter_files_and_offers_undo_after_a_change(client, store):
    page = client.get("/names").text
    assert "id=names-undo" not in page  # only the migration so far
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    page = client.get("/names").text
    _, row = names.current(store)
    assert f"data-id='{row.id}'" in page and "written" in page


def test_without_a_record_the_page_says_how_to_migrate(data, store):
    c = _client(data, store)
    page = c.get("/names").text
    assert c.get("/names").status_code == 200 and "names-migrate" in page and "btn p" not in page


def test_a_record_row_the_table_no_longer_has_is_kept_and_marked(client, store):
    rec, _ = names.current(store)
    oswin = {"speaker": "Oswin", "box": "the monk", "forms": [], "kind": "name", "known_from": None,
             "decided_by": "maintainer"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [oswin]},
              "change": {"action": "test"}})  # fmt: skip
    row = client.get("/names").text.split("data-speaker='Oswin'")[1].split("</article>")[0]
    assert "not in the table" in row  # renamed by a new export, say: shown, never deleted


def test_a_shared_form_is_red_on_both_rows_until_marked(client, store):
    rec, _ = names.current(store)
    rec["speakers"][0]["forms"] = ["Tam", "Halloway"]
    rec["speakers"][1]["forms"] = ["Halloway"]
    store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "test"}})
    page = client.get("/names").text
    assert page.count("shared form") >= 2 and "class=bad" in page
    _post(client, store, action="shared", form="Halloway", on=True)
    assert "shared form" not in client.get("/names").text
```

Add to `review/tools/js-check.mjs`, after the BiblePlan block:

```js
// names-plan.js: the names page's choices (ADR 0070), pure over the rows' data attributes
const NP = load("names-plan.js").NamesPlan;
const ROWS = [
  { id: "sp-a", speaker: "Wren", forms: ["Halloway"], group: "undecided", chapters: ["ch2"], captured: true },
  { id: "sp-b", speaker: "Pell", forms: [], group: "undecided", chapters: ["ch4"], captured: false },
  { id: "sp-c", speaker: "Ferryman", forms: [], group: "role?", chapters: ["ch2"], captured: true },
  { id: "sp-d", speaker: "Tamsin", forms: ["Tam"], group: "decided", chapters: ["ch1"], captured: true },
];
test("names: search matches a name or a form, case-insensitively", () => {
  assert.deepEqual(plain(NP.filterRows(ROWS, { query: "halloway", filter: "all", chapter: "", hideUncaptured: false })), ["sp-a"]);
});
test("names: the filters and the chapter combine", () => {
  assert.deepEqual(plain(NP.filterRows(ROWS, { query: "", filter: "undecided", chapter: "ch2", hideUncaptured: false })), ["sp-a"]);
  assert.deepEqual(plain(NP.filterRows(ROWS, { query: "", filter: "undecided", chapter: "", hideUncaptured: true })), ["sp-a"]);
  assert.deepEqual(plain(NP.filterRows(ROWS, { query: "", filter: "roles", chapter: "", hideUncaptured: false })), ["sp-c"]);
});
test("names: the button names the picked moment", () => {
  assert.equal(NP.knownLabel({ chapter: "ch2", event: "e02_019", order: 14, approximate: false }), "Known from here: ch2 · e02_019 · 14");
  assert.equal(NP.knownLabel({ chapter: "ch4", event: "e04_012", order: 34, approximate: true }), "Known from here: ch4 · e04_012 · 34 (approximate)");
});
test("names: forms are one per line, trimmed, without blanks or repeats", () => {
  assert.deepEqual(plain(NP.parseForms(" Wren \n\nHalloway\nwren\n")), ["Wren", "Halloway"]);
});
test("names: Save turns accent only when box or forms changed", () => {
  assert.deepEqual(plain(NP.editState({ box: "a", forms: ["x"] }, { box: "a", forms: ["x"] })), { changed: false, label: "Saved" });
  assert.deepEqual(plain(NP.editState({ box: "a", forms: ["x"] }, { box: "b", forms: ["x"] })), { changed: true, label: "Save" });
});
test("names: next undecided prefers captured chapters, then wraps", () => {
  assert.equal(NP.nextUndecided(ROWS, null), "sp-a");
  assert.equal(NP.nextUndecided(ROWS, "sp-a"), "sp-b");
  assert.equal(NP.nextUndecided(ROWS.filter(r => r.group !== "undecided"), null), null);
});
test("names: a decision body carries based_on, the moment and the pick", () => {
  const cand = { kind: "said", index: 0, event: "e02_019", order: 14, approximate: false };
  assert.deepEqual(plain(NP.body("decide", "Wren", { basedOn: "h", cand, box: "the stranger", formsText: "Wren\nHalloway" })), {
    action: "decide", speaker: "Wren", based_on: "h", known_from: { event: "e02_019", order: 14 },
    pick: cand, box: "the stranger", forms: ["Wren", "Halloway"] });
  assert.deepEqual(plain(NP.body("never", "Wren", { basedOn: "h" })), { action: "decide", speaker: "Wren", based_on: "h", known_from: null });
});
```

Also add `"names.js", "names-plan.js"` to the js-check loop that syntax-checks page scripts (the
`for (const f of ["bible.js", "bible-plan.js"])` line).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_names_app.py -q` and `node review/tools/js-check.mjs`.
Expected: FAIL. `/names` is a 404, and `names-plan.js` is missing (ENOENT).

- [ ] **Step 3: Write the implementation**

`names-plan.js`:

```js
// The names page's choices (ADR 0070), pure over the rows' data attributes; names.js does the DOM and
// review/tools/js-check.mjs tests these in Node.
"use strict";
(function (root) {
  const GROUP = { undecided: "undecided", roles: "role?", check: "check", decided: "decided" };

  function filterRows(rows, { query, filter, chapter, hideUncaptured }) {
    const q = (query || "").trim().toLowerCase();
    return rows.filter(r =>
      (!q || [r.speaker, ...r.forms].some(s => s.toLowerCase().includes(q))) &&
      (filter === "all" || !filter || r.group === GROUP[filter]) &&
      (!chapter || r.chapters.includes(chapter)) &&
      (!hideUncaptured || r.captured)).map(r => r.id);
  }
  const knownLabel = c => `Known from here: ${c.chapter} · ${c.event} · ${c.order}${c.approximate ? " (approximate)" : ""}`;
  function parseForms(text) {
    const seen = new Set(), out = [];
    for (const f of text.split("\n").map(s => s.trim()).filter(Boolean))
      if (!seen.has(f.toLowerCase())) { seen.add(f.toLowerCase()); out.push(f); }
    return out;
  }
  function editState(orig, cur) {
    const changed = orig.box !== cur.box || JSON.stringify(orig.forms) !== JSON.stringify(cur.forms);
    return { changed, label: changed ? "Save" : "Saved" };
  }
  function nextUndecided(rows, afterId) {
    const und = rows.filter(r => r.group === "undecided");
    const ranked = [...und.filter(r => r.captured), ...und.filter(r => !r.captured)];
    if (!ranked.length) return null;
    const i = ranked.findIndex(r => r.id === afterId);
    return ranked[(i + 1) % ranked.length].id === afterId ? null : ranked[(i + 1) % ranked.length].id;
  }
  function body(action, speaker, x) {
    const b = { action: action === "never" ? "decide" : action, speaker, based_on: x.basedOn };
    if (action === "never") b.known_from = null;
    if (action === "decide") { b.known_from = { event: x.cand.event, order: x.cand.order }; b.pick = x.cand; }
    if (action === "decide" || action === "edit") {
      if (x.box !== undefined) b.box = x.box;
      if (x.formsText !== undefined) b.forms = parseForms(x.formsText);
    }
    if (action === "kind") b.kind = x.kind;
    return b;
  }
  root.NamesPlan = { filterRows, knownLabel, parseForms, editState, nextUndecided, body };
})(globalThis);
```

(The `pick` object sent must be exactly `{kind, index, event, order, approximate}`. `names.js` builds `cand` from
the radio's data attributes with those five keys.)

`page_rows` in `namecands.py`, `names_page` in `pages.py` and `GET /names` in `app.py` follow the layout above.
- The route builds the model from `names.current`, `names.inputs`, `namecands.game_lines`, `with_table_speakers`,
  `last_picks`, `page_rows` and `chapter_view` per captured chapter (to show the files' state without writing).
- It reads every value through `esc()`.
- A row's `data-search` holds the speaker and forms, lowercased.
- `data-chapters` is space-separated.
- `data-captured` is `1` when any of its chapters is captured.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest tests/test_names_app.py tests/test_pages.py -q` and `node review/tools/js-check.mjs`.
Expected: PASS.

- [ ] **Step 5: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`, the existing browser checks unchanged.

```bash
git add review/src/fleet_review review/tools/js-check.mjs review/tests
git commit -m "feat(review): the names page in the ADR 0083 frame (ADR 0070)"
```

---

### Task 7: The queue item, the bible's link, and the script-table contract

**Files:**
- Modify: `review/src/fleet_review/app.py` (`extra_items` gains the names items; `bible_page` passes `known`)
- Modify: `review/src/fleet_review/namecands.py` (`queue_items`)
- Modify: `review/src/fleet_review/pages.py` (the bible's speaker card shows "name known from")
- Modify: `docs/script-table.md` (document `speakerName`)
- Test: `review/tests/test_names_app.py`

**Interfaces:**
- Consumes: `state.QueueItem(scene, panel, rank, reason, url)`; Task 2's `chapter_view`; Task 6's `page_rows`.
- Produces:
  - `namecands.queue_items(views: dict[str, View], first_scene: dict[str, str]) -> list[QueueItem]`, one item per
    captured chapter whose view is withheld:
    - `QueueItem(first_scene[ch], "names", 5, f"names undecided: {n} speakers", url=f"/names?filter=undecided&chapter={ch}")`
      when `waiting`;
    - `QueueItem(..., "names", 1, f"names: {why}", url="/names")` for a gap.
  - The bible's speaker card (`article.speaker-card[data-speaker]`, whichever function renders it after the design
    pass) gains `<p class=known>name known from: <a href='/names#sp-…'>ch9 · ch9-s012 · 34</a></p>` (chapter ·
    scene · order; event id instead of scene, plus "(approximate)", for an uncaptured chapter). It reads "never in
    the game" or "undecided" when that applies. The same label is `page_rows`' `reveal`.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_queue_points_at_the_names_page_for_a_chapter_waiting_on_a_speaker(client):
    q = client.get("/api/queue").json()
    item = next(i for i in q if i.get("panel") == "names")
    assert item["reason"] == "names undecided: 1 speakers"
    assert item["url"] == "/names?filter=undecided&chapter=ch1"


def test_no_names_queue_item_once_everyone_who_talks_is_decided(client, store):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert not [i for i in client.get("/api/queue").json() if i.get("panel") == "names"]


def test_the_bible_card_says_when_the_name_is_known_and_links_to_its_row(client, app_data, store):
    from test_bible import draft  # the bible test's draft writer

    draft(app_data / "ch1")
    page = client.get("/chapter/ch1/bible").text
    card = page.split("data-speaker='Tamsin'")[1].split("</article>")[0]
    assert "name known from:" in card and "/names#sp-" in card and "ch1 · ch1-s002 · 4" in card
```

(Check `/api/queue`'s JSON keys and `test_bible.draft`'s signature before running: `grep -n "def api_queue" -A4
review/src/fleet_review/app.py` and `grep -n "^def draft" review/tests/test_bible.py`.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd review && uv run pytest tests/test_names_app.py -q -k "queue or bible_card"`.
Expected: FAIL (no `names` item, no "name known from").

- [ ] **Step 3: Write the implementation**

- `extra_items(scenes)`: when a record exists and the table is loaded, add
  `namecands.queue_items(views, first)`, where `views` comes from `chapter_view` per captured chapter (computed, not
  written). Without a record or a table, there's no item.
- `bible_page`: pass `known={speaker: (label, href)}` built from the record and `page_rows`, and render it on each
  speaker card.
- `docs/script-table.md`:
  - add `speakerName` to the `script-table.jsonl` table: "str, optional. Who speaks the line: the character's
    default name. It equals the box label only for characters without aliases; the game picks the label at run
    time from story flags, so the table cannot carry it (a run-time capture from the mod, not filed).";
  - add to "Who reads what": "`fleet-review serve --table`: also `speakerName` and `text` of every row, for the
    listening room, the bible and the names page (ADR 0070)".

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd review && uv run pytest tests/test_names_app.py tests/test_bible.py -q`. Expected: PASS.

- [ ] **Step 5: Full check and commit**

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review docs/script-table.md review/tests/test_names_app.py
git commit -m "feat(review): names queue item, the bible's name-known-from link, speakerName documented (ADR 0070)"
```

---

### Task 8: The browser check, the demo and the log

**Files:**
- Modify: `review/src/fleet_review/demo.py` (invented ch2 table rows; a names record migrated from `d1`; `written`
  gains `names` and `names/names.json`)
- Create: `review/tools/names-check.mjs`
- Modify: `scripts/check.sh` (add `names-check` to the `review_js` loop)
- Modify: `review/tools/capture.mjs` (add `/names` to the pages it captures)
- Modify: `docs/learning-log.md`
- Test: `review/tests/test_demo.py`, `review/tools/names-check.mjs`

**Interfaces:**
- Consumes: everything above; `cdp.mjs` (`startDemo`, `startEdge`, `click`, `sleep`), as `bible-check.mjs` uses
  them.
- Produces:
  - `demo.NAMES_ROWS`: invented, uncaptured `e02_*` rows.
    - Wren talks: "Thank you, Pell." (so Pell is said as a name and is not proposed as a role).
    - Pell says "Ask Wren about the lamps." and "Halloway. Wren Halloway." (Wren is said: undecided, not a role).
    - The Ferryman says "Row on." Pell says "Ask the ferryman." (lowercase: not a name, so Ferryman is `role?`).
    - Result: Wren and Pell are undecided, the Ferryman is `role?`, and d1's Ilse, Bram and Cass are under Check.
  - `build()` runs `names.migrate_chapter(data, store, "d1", data / "table")` after `_seed`.

- [ ] **Step 1: Write the failing tests**

`review/tests/test_demo.py`:

```python
def test_the_demo_has_a_names_record_migrated_from_d1(tmp_path, fake_ffmpeg):
    from fleet_review import names
    from fleet_review.store import Store

    build(tmp_path / "d", run=fake_ffmpeg)
    store = Store(tmp_path / "d" / "review" / "corrections.db")
    rec, row = names.current(store)
    assert row.producer == "names-migrate" and {r["speaker"] for r in rec["speakers"]} >= {
        "Ilse",
        "Bram",
    }
    assert names.record_path(tmp_path / "d").is_file()
    store.close()
```

(`build` and the `fake_ffmpeg` fixture are what `test_demo.py`'s other tests already use.)

`review/tools/names-check.mjs`. Copy `bible-check.mjs`'s skeleton (results, `check`, error capture, `finally`
cleanup), then:

```js
await b.go(`${demo.base}/names`);
await b.until("document.querySelector('#next-undecided') !== null");
check("one accent button in the header", await b.js("document.querySelectorAll('.phead .btn.p').length === 1"), "header");

// Next undecided opens the first undecided row (captured chapters first; the demo's are all in uncaptured ch2)
await click(b, "#next-undecided");
const open = await b.until("document.querySelector('article.nrow .detail:not([hidden])') !== null", 3000);
check("Next undecided opens a row", open, "detail");
const inView = await b.js(`(() => { const r = document.querySelector('article.nrow .detail:not([hidden])')
  .closest('article').getBoundingClientRect(); return r.top >= 0 && r.top < innerHeight; })()`);
check("the opened row is in view", inView, "rect");

// Wren: "someone says the name" is picked; the uncaptured one says approximate; picking another moves the label
const wren = "article.nrow[data-speaker='Wren']";
const wid = await b.js(`document.querySelector("${wren}").id`);
await b.go(`${demo.base}/names#${wid}`);  // a link to a row opens it
await b.until(`!document.querySelector("${wren} .detail").hidden`, 3000);
check("the said candidate is the default", await b.js(`document.querySelector("${wren} .cand input:checked").dataset.kind === "said"`), "pick");
check("uncaptured candidates say approximate", await b.js(`document.querySelector("${wren} .cand").textContent.includes("approximate")`), "pill");
await click(b, `${wren} .cand input[data-kind='first']`);
check("the button follows the pick", await b.js(`document.querySelector("${wren} button.known").textContent.includes("(approximate)")`),
      await b.js(`document.querySelector("${wren} button.known").textContent`));

// decide: the row moves out of Undecided and Undo appears; Undo brings it back
await click(b, `${wren} button.known`);
await b.until(`document.querySelector("${wren}")?.dataset.group === "decided"`, 5000);
check("a decision saves at once", await b.js(`document.querySelector("${wren}").dataset.group === "decided"`), "group");
await click(b, "#names-undo");
await b.until(`document.querySelector("${wren}")?.dataset.group === "undecided"`, 5000);
check("Undo brings it back", await b.js(`document.querySelector("${wren}").dataset.group === "undecided"`), "group");

// filters: search by part of a name; the Roles filter shows the Ferryman proposal (box = speaker, never said as a name)
const shown = `[...document.querySelectorAll("article.nrow")].filter(a => !a.hidden).map(a => a.dataset.speaker).join()`;
await b.js(`const s = document.getElementById("names-search"); s.value = "wre"; s.dispatchEvent(new Event("input")); true`);
check("search finds a name", await b.js(`${shown} === "Wren"`), await b.js(shown));
await b.js(`const s = document.getElementById("names-search"); s.value = ""; s.dispatchEvent(new Event("input")); true`);
await click(b, ".seg button[data-filter='roles']");
check("the Roles filter shows the proposal", await b.js(`${shown} === "Ferryman"`), await b.js(shown));
check("no console errors", errors.length === 0, errors.join(" | "));
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run pytest tests/test_demo.py -q -k names` and `node review/tools/names-check.mjs`.
Expected: FAIL (no record in the demo; `/names` shows "not migrated").

- [ ] **Step 3: Implement**

- In `demo.py`, append `NAMES_ROWS` to the `script-table.jsonl` rows. They are `e02_*` events, which no demo scene
  holds, so `table_rows(events)` never returns them to the room, the chapter view or the bible.
- After `_seed`, call `names.migrate_chapter`, and add the two paths to `written`.
- Add `names-check` to the `for t in js-check cleanup-check bible-check browser-check listen-check` loop in
  `scripts/check.sh`.
- Add `/names` to `capture.mjs`'s page list.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd review && uv run pytest tests/test_demo.py -q` and `node review/tools/names-check.mjs`. Expected: every
check `PASS`. Then `bash scripts/check.sh review-js`. Expected: `listen-check`, `browser-check` and `bible-check`
still `ok`. A failure there means the demo rows leaked into a page; fix the demo, not the check.

- [ ] **Step 5: Screenshots (controller, kept out of git)**

Run `node review/tools/capture.mjs` (demo data only) at 1440 px and 900 px, light and dark. Look at `/names`
against the mockup before the handover. Store the images in the session scratchpad, never in the repo.

- [ ] **Step 6: Learning log, full check, commit**

Append to `docs/learning-log.md`:
- what was built: the record, the views, the page;
- the numbers: speakers migrated, table rows, the page's response time on the real table (measure `GET /names`
  once);
- every failed attempt and what it taught.

Run: `bash scripts/check.sh`. Expected: every stage `ok`.

```bash
git add review/src/fleet_review/demo.py review/tools/names-check.mjs review/tools/capture.mjs scripts/check.sh review/tests/test_demo.py docs/learning-log.md
git commit -m "test(review): names page browser check on demo data; learning log (ADR 0070)"
```

---

## After the tasks (controller)

1. A fresh UI review of the Task 8 screenshots against the mockup and spec sections 5 and 12.
2. The final whole-branch review (the most capable model), given the diff and the spec, not this plan's summary.
3. The 3-4 checkpoint questions (CLAUDE.md, Learning mode step 5).
4. The PR `feat/names-page` → `main`, **held** for the maintainer, merged with a merge commit. ADR 0070 stays
   Proposed until the maintainer approves it.
5. After the merge, on the real data:
   - the first decision on the page regenerates every captured chapter's view;
   - check that `ch1/names.json` is byte-unchanged until a ch1 speaker is decided (Review Focus 2).
