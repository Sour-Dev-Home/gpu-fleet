# Story bible, one character at a time: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The story bible page shows one character at a time with fixed-height Keep | Drop tiles, a grease-pencil
circle for Keep, a searchable character list, honest progress ("12 of 31 characters done") and a Confirm that the page
and the server both refuse until every frame of every character is answered (ADR 0092, the bible half); every
problem in the bible audit (P1-P11) is gone.

**Architecture:** Answers are one new correction target, `bible.marks` (scene = the chapter, `based_on` = the draft's
SHA-256, value = the whole map `{entity id: {"<scene>:<shot>": "keep" | "drop"}}`). Pure functions in `bible.py`
read the marks, list each card's frames (current picks, candidates, and every marked shot), flag the first 8, and
decide "done". `POST /api/chapter/<ch>/bible` gains a `mark` action that writes today's `bible` row when a pick
changes plus one marks row; confirm refuses while anything is unanswered. `pages.bible_page` server-renders every
character's card (all but one `hidden`), the list panel and the progress; `bible.js` walks the cards client-side and
draws only the shown card's tiles; `bible-plan.js` holds the pure choices, tested in Node.

**Tech Stack:** Python 3.11, FastAPI, SQLite (`corrections.db`), plain browser JavaScript (no npm), pytest, the repo's
Node checks through `review/tools/cdp.mjs` and headless Edge.

**Spec:** `docs/superpowers/specs/2026-12-07-queue-and-bible-redesign-design.md` (ADR 0092): "The bible" (all of
it), "Design system" (the Keep circle, addition 3), "Data and state" (bible marks, bible state, Export/History) and
"Verification" (the bible lines). The queue half is already built and merged. Audit: the bible audit's P1-P11, all
quoted in the spec's table "The audit, problem by problem". Design rules: `.claude/skills/fleet-design/SKILL.md`.

## Global Constraints

- Run Python tests from `review/` with `uv run pytest tests/<file>.py -q`. Narrow tests while iterating;
  `scripts/check.sh` runs once, at the end (Task 7), never in two places at once.
- Every behaviour change has a test that is red without it.
- No schema change to `corrections.db`; it stays one append-only table with kinds `set`, `confirm`, `revert`.
- Marks: target `bible.marks`, scene = chapter id, kind `set`, `based_on` = `BibleState.draft_sha`, producer = the
  draft's model; value = the whole map. A row with another `based_on` is ignored; marks of an entity id no longer in
  the entity list are ignored. `bible.json` and pass 2 never see marks; export ignores them.
- Frame key: `"<scene>:<shot>"` (shot an int, no padding), e.g. `"d1-s001:2"`. Answers are exactly `"keep"` or `"drop"`.
- A character is **done** when it does not need placing, has no unsaved fields (page only), and every listed frame
  (shown or hidden) has an answer. A character with no frames is done when its label and full are non-empty.
- At most `SHOW = 8` tiles at first; the 8 are the first frame of each scene in story order, then the rest in story
  order; all tiles are displayed in story order.
- Exact copy: `Wren · 3 of 31` (the title, muted ` · 3 of 31`); `← Previous`, `Next →`, `All characters`;
  `This is the first character`; `Find a character`; `To mark (19)`, `Done (12)`; row reasons `6 frames to mark` /
  `1 frame to mark`, `needs placing`, `not saved`; meta `8 shots in 3 scenes` (a place: `place · 8 shots in 3 scenes`);
  pills `to mark` (todo), `done` (ok), `placed again` (stale); `Suggested: keep` / `Suggested: drop`; `Keep`, `Drop`,
  `Splits off`; `Show 4 more`; `Keep the rest as suggested (N)`; toast `Kept the rest as suggested (N).`;
  `12 of 31 characters done`; `Confirm bible`; reason `19 characters still to mark` / `1 character still to mark`
  followed by a link `Go to the next one →`; `Name in the script`; `Split off 2 scenes` (`Split off 1 scene`);
  `Merge into…`; `Save` with `Not saved` beside it while dirty; `View large`; fold `Where Wren speaks (3 frames)`.
- Design rules (fleet-design): one enabled `.btn.p` per view; nothing pre-selected (a saved answer from the server is
  pressed with `data-saved`); no text explaining what a button will do; a disabled control carries a visible reason
  linked by `aria-describedby`, shown only while disabled; controls 40px; text 4.5:1, edges 3:1 in both themes and
  on the stage; durations from `--dur` (0 under reduced motion); narrow screens first.
- Colour meanings: `--accent` act here (primary, the work card's rule, focus, links); `--done` ok pill and progress
  fill; `--stale` the "Splits off" and "placed again" pills; `--fleet-head` the pressed segment, the pressed
  "Splits off" toggle and the circle; `--muted` meta text and "Suggested: …".
- Invented demo data only; no absolute user paths; never read footage.
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- ADR 0092 stays **Proposed**.

## Rulings made while planning (recorded in the ledger)

- **B1 One `mark` action, not two posts.** Keep/Drop and "Keep the rest" send `{"action": "mark", "id", "marks":
  {key: answer}}`; the server writes today's `bible` row (via `set_shot`) when a pick changes, then one marks row,
  under `PLACES_LOCK`, and returns `recorded` oldest first. Same rows the spec names, written atomically.
- **B2 A marks-only answer skips the table checks.** An answer that changes no pick writes only the marks row and
  needs no script table; one that changes a pick goes through today's `shot` path (table + `problems`).
- **B3 A removed placed shot stays listed through its `drop` mark** (every answer writes a mark), instead of
  re-reading every edit row: `card_frames` lists current picks, candidates and every marked key. A split drops the
  moved scenes' keys from the old entity's marks (the split writes a marks row too), so they do not reappear there.
- **B4 `set_shot`'s candidate check applies to adding only**, and a shot with a mark for that entity may be added back.
  Removing any picked shot is allowed.
- **B5 A frameless character is done when label and full are non-empty** ("saved on this draft" has no per-entity
  record; an unsaved edit keeps it to mark on the page).
- **B6 Keep and Drop show no toast**: the circle and the pressed segment are the feedback (approved Bible C mockup);
  pressing the other segment changes the answer. "Keep the rest", Save, Split and Merge keep their toasts.
- **B7 All cards are server-rendered, all but one `hidden`**; only the shown card's tiles (and images) are in the DOM.
  The server opens the first character still to mark; `#c=<id>` overrides it.
- **B8 The progress sits at the top of the work area**, as on the queue page (`frame()` has no progress slot).
- **B9 On a card that needs placing**, the action row's left cell holds "View large" instead of "Suggested: …".
- **B10 The disabled-reason line lives in header row 2's right cell** (Previous's and Confirm's reasons), so the
  header keeps two fixed rows (P4).
- **B11 "Keep the rest as suggested (N)"** is a `.btn` in its own row directly under the stage panel; "Show N more"
  is a stage button inside the stage panel under the grid.
- **B12 The circle's stroke width is in SVG user units** (`preserveAspectRatio="none"`, no `vector-effect`), set so
  it draws about 3px at the 1440 layout and never under 2px at 390.

## Review Focus

1. **Two tabs / a stale page:** a mark posted after another tab changed the pick must not double-add or refuse
   wrongly: `mark` computes the change from the server's current pick, not the page's. Test in Task 2
   (`test_mark_uses_the_servers_current_pick`).
2. **A new draft:** marks made on the old draft no longer count (every character back to "to mark"), and confirm is
   refused again. Test in Task 1 (`test_marks_of_another_draft_are_ignored`) and Task 2
   (`test_new_draft_resets_marks_and_confirm_gate`).
3. **Undo after Keep the rest, then navigation:** reverting the marks row brings back exactly the unanswered frames,
   and the character reads "to mark" again. Test in Task 2 (`test_keep_the_rest_and_its_undo`) and the browser walk in
   Task 7.
4. **A merge or split:** the dropped entity's marks are ignored; the new split entity starts unmarked; the old
   entity's moved scenes leave its marks. Test in Task 2 (`test_split_and_merge_and_marks`).
5. **Bad bodies:** `marks` not a dict, an answer not keep/drop, a key not a frame of that card, an unknown id — all a
   400 that writes nothing. Test in Task 2 (`test_bad_mark_bodies_are_400_and_write_nothing`).

---

### Task 1: Marks and done in `bible.py` (pure)

**Files:**
- Modify: `review/src/fleet_review/bible.py` (`set_shot`, `card_frames`; new `MARKS`, `SHOW`, `frame_key`,
  `current_marks`, `with_answers`, `without_scenes`, `flag_shown`, `done_of`, `to_mark`)
- Test: `review/tests/test_bible.py`

**Interfaces:**
- Produces:
  - `MARKS = "bible.marks"`, `SHOW = 8`
  - `frame_key(scene: str, shot: int) -> str` → `"d1-s001:2"`
  - `current_marks(store, chapter: str, sha: str, entities: list[dict]) -> dict[str, dict[str, str]]`
  - `with_answers(marks, id_: str, answers: dict[str, str]) -> dict` (a new whole map; input not mutated)
  - `without_scenes(marks, id_: str, scenes: list[str]) -> dict`
  - `card_frames(entities, strips, cands, texts, scene_order, marks=None, shots=None) -> dict[str, list[dict]]`:
    frames `{scene, shot, t, end, src, text, picked}` (the `toggle` field goes)
  - `flag_shown(frames: list[dict], n: int = SHOW) -> list[dict]` (adds `"shown": bool`)
  - `done_of(e: dict, frames: list[dict], mine: dict[str, str]) -> bool`
  - `to_mark(entities, frames: dict[str, list[dict]], marks) -> list[str]` (ids not done, entity order)
  - `set_shot(..., known=None, also: frozenset[tuple[str, int]] = frozenset())`

- [ ] **Step 1: Write the failing tests** (append to `review/tests/test_bible.py`; reuse its existing `Store`
  fixture style — read the top of the file for the `store`/`tmp_path` helpers first)

```python
def _ent(id_="char-01", picked=(("d1-s001", 1),), cands=(), **kw):
    apps = {}
    for s, n in picked:
        apps.setdefault(s, []).append(n)
    return {
        "id": id_,
        "kind": "character",
        "label": "the courier",
        "full": "A courier.",
        "speaker": None,
        "first": {"scene": "d1-s001", "shot": 1},
        "appearances": [{"scene": s, "shots": v} for s, v in apps.items()],
        "candidates": [{"scene": s, "shot": n} for s, n in cands],
        **kw,
    }


def test_marks_of_another_draft_are_ignored(tmp_path):
    store = Store(tmp_path / "c.db")
    ents = [_ent()]
    store.add("d1", bible.MARKS, "set", {"char-01": {"d1-s001:1": "keep"}}, based_on="old")
    assert bible.current_marks(store, "d1", "new", ents) == {}
    store.add(
        "d1",
        bible.MARKS,
        "set",
        {"char-01": {"d1-s001:1": "keep"}, "char-99": {"x:1": "keep"}},
        based_on="new",
    )
    assert bible.current_marks(store, "d1", "new", ents) == {"char-01": {"d1-s001:1": "keep"}}


def test_a_reverted_marks_row_falls_back_to_the_one_before(tmp_path):
    store = Store(tmp_path / "c.db")
    store.add("d1", bible.MARKS, "set", {"char-01": {"d1-s001:1": "keep"}}, based_on="s")
    c = store.add("d1", bible.MARKS, "set", {"char-01": {"d1-s001:1": "drop"}}, based_on="s")
    store.revert(c.id)
    assert bible.current_marks(store, "d1", "s", [_ent()]) == {"char-01": {"d1-s001:1": "keep"}}


def test_with_answers_and_without_scenes_return_new_maps():
    m = {"char-01": {"d1-s001:1": "keep"}}
    out = bible.with_answers(m, "char-01", {"d1-s002:3": "drop"})
    assert out == {"char-01": {"d1-s001:1": "keep", "d1-s002:3": "drop"}} and m == {
        "char-01": {"d1-s001:1": "keep"}
    }
    assert bible.without_scenes(out, "char-01", ["d1-s002"]) == {"char-01": {"d1-s001:1": "keep"}}


def test_card_frames_list_a_marked_shot_that_is_no_longer_picked():
    e = _ent(picked=(("d1-s001", 1),))
    shots = {"d1-s001": [{"shot": 1, "start": 0.0}, {"shot": 2, "start": 4.0}]}
    strips = bible.entity_strips([e], ["d1-s001"], shots, {"d1-s001": 12.0})
    out = bible.card_frames(
        [e],
        strips,
        {"char-01": []},
        {},
        ["d1-s001"],
        marks={"char-01": {"d1-s001:2": "drop"}},
        shots=shots,
    )["char-01"]
    assert [(f["scene"], f["shot"], f["picked"]) for f in out] == [
        ("d1-s001", 1, True),
        ("d1-s001", 2, False),
    ]
    assert out[1]["src"] == bible.frame_url("d1-s001", 4.0) and out[1]["end"] is None
    assert "toggle" not in out[0]


def test_flag_shown_takes_each_scenes_first_frame_then_the_rest():
    fr = [{"scene": s, "shot": n} for s in ("a", "b", "c") for n in (1, 2, 3, 4)]  # 12 frames
    shown = [(f["scene"], f["shot"]) for f in bible.flag_shown(fr) if f["shown"]]
    assert shown == [("a", 1), ("a", 2), ("a", 3), ("a", 4), ("b", 1), ("b", 2), ("b", 3), ("c", 1)]
    fr10 = [{"scene": f"s{i:02d}", "shot": 1} for i in range(10)]
    assert [f["shown"] for f in bible.flag_shown(fr10)] == [True] * 8 + [False] * 2


def test_done_needs_every_frame_answered_hidden_ones_too():
    fr = [{"scene": "a", "shot": n} for n in range(1, 13)]
    e = _ent()
    eight = {f"a:{n}": "keep" for n in range(1, 9)}
    assert not bible.done_of(e, fr, eight)
    assert bible.done_of(e, fr, {f"a:{n}": "drop" for n in range(1, 13)})
    assert not bible.done_of(
        {**e, "needs_place": True}, fr, {f"a:{n}": "keep" for n in range(1, 13)}
    )


def test_a_character_with_no_frames_is_done_once_its_texts_are_filled():
    assert bible.done_of(_ent(), [], {})
    assert not bible.done_of({**_ent(), "full": " "}, [], {})


def test_to_mark_lists_ids_in_entity_order():
    a, b = _ent("char-01"), _ent("char-02")
    fr = {"char-01": [{"scene": "a", "shot": 1}], "char-02": [{"scene": "a", "shot": 1}]}
    assert bible.to_mark([a, b], fr, {"char-02": {"a:1": "keep"}}) == ["char-01"]


def test_set_shot_removes_a_picked_non_candidate_and_adds_back_a_marked_one():
    e = _ent(picked=(("d1-s001", 1), ("d1-s001", 3)), cands=(("d1-s001", 1), ("d1-s001", 2)))
    out = bible.set_shot([e], "char-01", "d1-s001", 3, False, ["d1-s001"])
    assert out[0]["appearances"] == [{"scene": "d1-s001", "shots": [1]}]
    with pytest.raises(ValueError):
        bible.set_shot(out, "char-01", "d1-s001", 3, True, ["d1-s001"])
    back = bible.set_shot(
        out, "char-01", "d1-s001", 3, True, ["d1-s001"], also=frozenset({("d1-s001", 3)})
    )
    assert back[0]["appearances"] == [{"scene": "d1-s001", "shots": [1, 3]}]
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_bible.py -q -k "marks or card_frames_list or flag_shown or done or to_mark or non_candidate"`
Expected: FAIL (`AttributeError: module 'fleet_review.bible' has no attribute 'MARKS'`, etc.)

- [ ] **Step 3: Implement** in `bible.py` (after `placed_for_clicks`, and edit `set_shot` / `card_frames`):

```python
MARKS = "bible.marks"  # ADR 0092: the reviewer's Keep/Drop answers, the whole map per row, against the draft's hash
SHOW = 8  # tiles shown before "Show N more"
ANSWERS = ("keep", "drop")


def frame_key(scene: str, shot: int) -> str:
    return f"{scene}:{int(shot)}"


def current_marks(
    store: Store, chapter: str, sha: str, entities: list[dict]
) -> dict[str, dict[str, str]]:
    """The answers in effect for this draft: the newest live marks row made on it. A row from another draft, an
    entity merged away, or a value that is not an answer is ignored."""
    c = store.effective(chapter, MARKS)
    if c is None or c.based_on != sha or not isinstance(c.value, dict):
        return {}
    ids = {e["id"] for e in entities}
    return {i: {k: v for k, v in m.items() if isinstance(k, str) and v in ANSWERS}
            for i, m in c.value.items() if i in ids and isinstance(m, dict)}  # fmt: skip


def with_answers(marks: dict, id_: str, answers: dict[str, str]) -> dict:
    out = {i: dict(m) for i, m in marks.items()}
    out.setdefault(id_, {}).update(answers)
    return out


def without_scenes(marks: dict, id_: str, scenes: list[str]) -> dict:
    """After a split: the moved scenes' answers leave the old entity (the new one starts unmarked)."""
    out = {i: dict(m) for i, m in marks.items()}
    if id_ in out:
        out[id_] = {k: v for k, v in out[id_].items() if k.rpartition(":")[0] not in scenes}
    return out


def flag_shown(frames: list[dict], n: int = SHOW) -> list[dict]:
    """The first n tiles: each scene's first frame in story order, then the rest in story order."""
    firsts, seen = [], set()
    for i, f in enumerate(frames):
        if f["scene"] not in seen:
            seen.add(f["scene"])
            firsts.append(i)
    rest = [i for i in range(len(frames)) if i not in set(firsts)]
    keep = set(firsts[:n] + rest[: max(0, n - len(firsts))])
    return [{**f, "shown": i in keep} for i, f in enumerate(frames)]


def done_of(e: dict, frames: list[dict], mine: dict[str, str]) -> bool:
    if e.get("needs_place"):
        return False
    if not frames:  # nothing to mark: done once its texts are written (ruling B5)
        return bool(e["label"].strip() and e["full"].strip())
    return all(frame_key(f["scene"], f["shot"]) in mine for f in frames)


def to_mark(entities: list[dict], frames: dict[str, list[dict]], marks: dict) -> list[str]:
    return [e["id"] for e in entities
            if not done_of(e, frames.get(e["id"], []), marks.get(e["id"], {}))]  # fmt: skip
```

`set_shot`: replace the candidate/known check with one that applies to `on` only:

```python
if on:
    if e.get("candidates"):  # an empty list (a split-off half) falls back to the scene's shots
        ok = (
            any(c["scene"] == scene and c["shot"] == shot for c in e["candidates"])
            or (scene, shot) in also
        )
        if not ok:
            raise ValueError(f"{id_}: shot {shot} is not one of its candidates")
    elif known is not None and shot not in known.get(scene, ()) and (scene, shot) not in also:
        raise ValueError(f"{id_}: shot {shot} is not a shot of the scene")
```

and update its docstring (ruling B4). `card_frames(entities, strips, cands, texts, scene_order, marks=None,
shots=None)`: drop `toggle`; after the strips loop add, for each key in `(marks or {}).get(e["id"], {})` whose scene
is in `scene_order` and which is not listed yet, a frame `{scene, shot, t, end, src, text: "", picked: False}` with
`t`/`end`/`src` from `shots[scene]` exactly as `candidate_frames` computes them (start of the shot, the next shot's
start, `frame_url`); a key whose shot `shots` does not know gets `t`/`end`/`src` `None`. Skip malformed keys (no
`:` or a non-digit shot). Update the docstring.

- [ ] **Step 4: Fix the existing tests that assert `toggle` or the old candidate refusal on remove** (search
  `grep -n "toggle\|not one of its candidates" review/tests/*.py`); change each to the new rule, never delete a
  test's intent. Run: `uv run pytest tests/test_bible.py -q` → all pass.

- [ ] **Step 5: Mutation check.** Run `uv run python ../scripts/mutate.py --help` to read its usage, then mutate
  `done_of`'s `all(` to `any(` and `flag_shown`'s `firsts[:n]` to `firsts[:n - 1]`; both must turn a test red.
  Record the commands and results in the commit body.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/bible.py review/tests/test_bible.py
git commit -m "feat(bible): marks against the draft, card frames with marked shots, done and the first 8 (ADR 0092)"
```

---

### Task 2: The `mark` action, the confirm gate, split/merge and History

**Files:**
- Modify: `review/src/fleet_review/app.py` (`bible_page`, `_save_bible`; a helper `_bible_frames`)
- Modify: `review/src/fleet_review/pages.py` (`TARGETS` gains `"bible.marks": "Marked frames"`)
- Test: `review/tests/test_bible.py`, `review/tests/test_export.py` (or wherever export is tested: `grep -ln "def
  test.*export" review/tests`)

**Interfaces:**
- Consumes: Task 1's `MARKS`, `frame_key`, `current_marks`, `with_answers`, `without_scenes`, `card_frames(...,
  marks, shots)`, `flag_shown`, `done_of`, `to_mark`, `set_shot(..., also=)`.
- Produces:
  - `POST /api/chapter/<ch>/bible` with `{"action": "mark", "id": str, "marks": {key: "keep"|"drop"}}` →
    `{"recorded": [bible_row_id?, marks_row_id], "picked": [[scene, shot], ...], "marks": {key: answer},
    "warnings": [...]}` (`recorded` oldest first; the bible row only when a pick changed).
  - `split` additionally writes a marks row when the old entity had marks in the moved scenes; `recorded` then has
    both ids.
  - `confirm` refuses with 400 `"<N> characters still to mark"` (`"1 character still to mark"`) after today's
    blockers (no table → `NO_SCRIPT`; `problems`), whenever `to_mark` is non-empty.
  - `pages.bible_page(..., frames=..., marks=..., ...)` receives frames already passed through `flag_shown` and
    the current marks (Task 4 renders them).

- [ ] **Step 1: Write the failing tests** (in `test_bible.py`; read the existing `client`/`data`/`make_client`
  fixtures and `test_edit_then_confirm_through_the_routes_keeps_the_edit` first, and build the request the same way)

Tests to add (each with exact asserts):
  - `test_keep_on_an_unpicked_candidate_writes_a_bible_row_and_a_marks_row`: post `mark` Keep on a candidate not
    picked → 200, `len(recorded) == 2`, `store.get(recorded[0]).target == "bible"`,
    `store.get(recorded[1]).target == "bible.marks"`, the entity's appearances now include the shot; the marks row's
    `based_on` equals the draft's SHA-256.
  - `test_keep_on_a_picked_frame_writes_only_a_marks_row` → `len(recorded) == 1`, target `bible.marks`, and it
    succeeds even with no script table (ruling B2): build the client without `--table` the way
    `test_the_page_shows_every_shot_lazily_and_says_when_the_table...` does.
  - `test_undo_reverts_both_rows`: after the Keep above, revert `recorded` newest first through
    `POST /api/correction/<id>/revert`; the shot is unpicked again and `current_marks` is `{}`.
  - `test_mark_uses_the_servers_current_pick`: post Keep twice for the same unpicked candidate (a second tab) → the
    second writes only a marks row and appearances hold the shot once.
  - `test_drop_on_a_picked_shot_keeps_it_listed_after_a_reload`: Drop a placed shot (on the char-04-like entity
    with no candidates) → GET the page; its `data-entities` lists that frame with `picked: false` and mark `drop`.
  - `test_keep_the_rest_and_its_undo`: an entity with 10 frames, 2 answered; post `mark` with the other 8 as
    suggested (`keep` for picked, `drop` for not) → one marks row (no bible row: nothing changes); every frame now
    answered; revert it → exactly the 8 are unanswered again.
  - `test_confirm_refused_while_any_frame_is_unanswered`: with every *shown* frame answered but one hidden one not
    (an entity with 9+ frames) → confirm 400 with detail `"1 character still to mark"`; answer it → confirm 200.
  - `test_new_draft_resets_marks_and_confirm_gate`: answer everything, rewrite `bible.draft.json` (changed bytes)
    → confirm 400 `"N characters still to mark"` with N = the number of entities with frames.
  - `test_split_and_merge_and_marks`: mark frames in two scenes of an entity, split one scene off → the response's
    `recorded` has 2 ids, the old entity's marks no longer hold the moved scene's keys, the new entity has none;
    merge another entity into the first → the dropped id's marks are not in `current_marks`.
  - `test_bad_mark_bodies_are_400_and_write_nothing`: `marks` a list; an answer `"maybe"`; a key `"d1-s009:1"` not a
    frame of that card; an unknown `id`; an empty `marks` → each 400, and `len(store.history("d1"))` unchanged.
  - `test_history_names_marked_frames` (in `test_pages.py` or here): `pages.history_page("d1", [...a marks row])`
    contains `Marked frames`.
  - `test_export_ignores_marks`: add a marks row, run the export the way its existing test does; output files are
    byte-identical to a run without the row.

Update every existing route test that confirms a bible (`grep -n '"confirm"' review/tests/test_bible.py`) to answer
all frames first with one `mark` post per entity (a helper `_answer_all(client, chapter)` that reads
`data-entities` from the page and posts each entity's suggestion map), so they keep testing what they tested.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_bible.py -q -k "mark or confirm_refused or new_draft_resets or split_and_merge or history_names or export_ignores"`
Expected: FAIL (`action must be edit, merge, split, shot, place or confirm`, missing fields).

- [ ] **Step 3: Implement** in `app.py`:

  1. A helper inside `create_app`, used by the page, `mark` and `confirm`:

```python
def _bible_frames(st, mine, views, rows, marks):
    """Each card's frames (ADR 0092): current picks, candidates and every marked shot, the first 8 flagged."""
    order = [s.scene for s in mine]
    wanted = {a["scene"] for e in st.entities for a in e["appearances"]} & set(order)
    extra = {k.rpartition(":")[0] for m in marks.values() for k in m}
    cand_scenes = {c["scene"] for e in st.entities for c in e.get("candidates") or []}
    read = {
        s: listen.read_shots(inside(data, data / s))
        for s in (wanted | cand_scenes | extra) & set(order)
    }
    cands = bible.candidate_frames(st.entities, read)
    strips = bible.entity_strips(st.entities, order, {s: read[s] for s in wanted},
                                 {s: views[s].end.value for s in wanted if s in views})  # fmt: skip
    frames = bible.card_frames(
        st.entities, strips, cands, bible.line_texts(rows), order, marks, read
    )
    return {i: bible.flag_shown(f) for i, f in frames.items()}, strips
```

  `bible_page` uses it (keep `strips` for `pages.bible_page`'s existing argument) and passes
  `marks=bible.current_marks(store, chapter, st.draft_sha, st.entities)`.

  2. In `_save_bible`, before the `try` that dispatches edit/merge/…, handle `action == "mark"` (like `place`):
     validate (`marks` a non-empty dict of str → `"keep"|"drop"`, `id` a known entity, every key a listed frame of
     that entity from `_bible_frames`), else 400 with nothing written. Compute from the **server's** entity: for each
     key, Keep on an unpicked shot → `set_shot(on=True, also=<the entity's marked or listed keys as (scene, shot)>)`,
     Drop on a picked shot → `set_shot(on=False)`. If any pick changed: require the table (`NO_SCRIPT`) and run
     `bible.problems(..., draft=True, ...)` as today, then `store.add(chapter, bible.TARGET, "set", new, ...)` and
     the places mirror as today. Then always `store.add(chapter, bible.MARKS, "set", bible.with_answers(marks, id,
     answers), based_on=st.draft_sha, producer=st.draft["model"])`. Return `recorded` (oldest first), the entity's
     new `picked` pairs, its marks and `bible.warnings(new)`.
  3. `split`: after the bible row, if `bible.current_marks(...)` holds keys of the moved scenes for that id, add a
     marks row with `bible.without_scenes(...)`; return both ids.
  4. `confirm`: after the `problems` check and before `bible.confirm(...)`, compute `_bible_frames` and
     `bible.to_mark(new, frames, marks)`; if non-empty raise `HTTPException(400, f"{pages.count(n, 'character')}
     still to mark")` — check `pages.count`'s output form first (`grep -n "def count" -A6 pages.py`).
  5. The 400 message for an unknown action lists `mark` too.
  6. `pages.TARGETS["bible.marks"] = "Marked frames"`.

- [ ] **Step 4: Run** `uv run pytest tests/test_bible.py tests/test_pages.py -q` and the export test file → all
  pass.

- [ ] **Step 5: Mutation check** with `scripts/mutate.py`: remove the confirm gate's `if` (always pass) and flip
  `mark`'s "pick changed" test; each must turn a test red. Note results in the commit body.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/app.py review/src/fleet_review/pages.py review/tests/
git commit -m "feat(bible): the mark action, marks through split and merge, confirm refused until every frame is answered (ADR 0092)"
```

---

### Task 3: The Keep circle and the frame tile in the design system

**Files:**
- Modify: `review/src/fleet_review/static/review.css` (new `figure.tile` rules and `.gp` circle; scope the names
  page's global `.cand` rules to `.ncard .cand, .nrow .cand` — audit P1/P10)
- Modify: `review/src/fleet_review/styleguide.py` (inventory rows "Frame tile" and "Keep circle")
- Modify: `review/tools/design-rules.mjs` (a `keep-circle` kind; `figure.tile` replaces `.bible .cands figure.cand`
  in `EDGED`), `review/tools/design-check.mjs` (measure the circle: stroke `--fleet-head`, halo `--fleet-stage`,
  transition duration 0 under reduced motion), `review/tools/js-check.mjs` (unit tests of any new rule function)
- Test: `review/tests/test_styleguide.py` (or the file that tests the inventory: `grep -ln styleguide review/tests`)

**Interfaces:**
- Produces (Task 4 and 6 build exactly this markup):

```html
<figure class=tile data-key="d1-s001:2" data-m="">            <!-- data-m: "" | keep | drop; data-split on a ticked scene -->
  <div class=tframe>
    <button type=button class=thumb aria-label="Show d1-s001 shot 2 large" data-scene data-t data-end data-kind=shot data-src data-alt>
      <img loading=lazy src=… alt="d1-s001 shot 2" width=320 height=180></button>
    <svg class=gp viewBox="0 0 160 90" preserveAspectRatio=none aria-hidden=true focusable=false>
      <path class=gp-halo pathLength=1 d="M40 10C78 0 140 4 152 36C162 70 104 92 52 86C14 82 2 58 12 34C20 18 40 10 66 8"/>
      <path class=gp-ink  pathLength=1 d="(same d)"/></svg>
    <span class="pill stale tsplit">Splits off</span></div>
  <figcaption><a href="/scene/d1-s001/listen">d1-s001 shot 2</a><span class=line> · “…”</span></figcaption>
  <div class=trow><span class=tsug>Suggested: keep</span>
    <div class=seg role=group aria-label="d1-s001 shot 2" data-decision>
      <button type=button aria-pressed=false data-answer=keep>Keep</button>
      <button type=button aria-pressed=false data-answer=drop>Drop</button></div></div>
  <button type=button class=tsplit-toggle aria-pressed=false>Splits off</button>
</figure>
```

- [ ] **Step 1: Write the failing test**: the styleguide page contains a row titled "Keep circle" with selector
  `.gp` and a "Frame tile" row with `figure.tile`, sampled on a `.stage` in four states (unanswered, Keep with the
  circle drawn, Drop, Splits off), one sample marked `data-sg-measure`, one `canon`. Assert with the same helpers the
  existing inventory tests use (read them first).

- [ ] **Step 2: Run** `uv run pytest tests/test_styleguide.py -q` (or the found file) → FAIL.

- [ ] **Step 3: Implement the CSS** (values from tokens only):
  - `figure.tile { display:grid; grid-template-rows: auto calc(2 * 1.4em) 40px 40px; gap: var(--space-1); margin:0 }`
    — fixed shape (P1, P10): frame, a caption clamped to two lines (`-webkit-line-clamp: 2`, `overflow:hidden`, the
    full text in `title`), the action row, the Splits off line. No `cursor: pointer` on the figure.
  - `.tframe { position:relative; aspect-ratio:16/9; border:1px solid var(--fleet-dim); border-radius:3px }`;
    `figure.tile[data-m=keep] .tframe { border-color: transparent }` (the circle is the kept cue, approved);
    `figure.tile[data-m=drop] .tframe img, figure.tile[data-split] .tframe img { opacity:.45 }` (only the image
    fades, P3); the `.tsplit` pill sits over the top-left corner and is `display:none` unless `[data-split]`.
  - `.trow { display:grid; grid-template-columns: 1fr auto; align-items:center; margin-top:auto }`;
    `.tsug { color: var(--fleet-dim) }` (muted on the stage; check 4.5:1 on `--fleet-stage`); the stage segment
    variant already exists (`.stage .seg`); make each segment button 40px high.
  - `.tsplit-toggle` is a stage button (40px); `[aria-pressed=true]` uses `--fleet-head` fill and `--fleet-stage`
    text (ink pressed, never yellow); `visibility:hidden` (not `display:none`) when the tile's shot is not in the
    card, so every tile keeps its height.
  - `.gp { position:absolute; inset:-7px; width:calc(100% + 14px); height:calc(100% + 14px); overflow:visible;
    pointer-events:none }`; both paths `fill:none; stroke-linecap:round; stroke-linejoin:round;
    stroke-dasharray:1 1; stroke-dashoffset:1; opacity:0; transition: stroke-dashoffset var(--dur) var(--ease-out)`;
    `.gp-halo { stroke: var(--fleet-stage); stroke-width: <ink + 2px worth> }`, `.gp-ink { stroke: var(--fleet-head);
    stroke-width: <about 3px at 1440, ≥2px at 390> }` (ruling B12: user units, measure in the browser and note the
    numbers in the commit); `figure.tile[data-m=keep] .gp path { stroke-dashoffset:0; opacity:1 }`;
    `.still .gp path { transition:none }`. **No `vector-effect: non-scaling-stroke`** (it cut the stroke short on
    wide tiles). Under reduced motion `--dur` is already 0.
  - Scope the names page's global `.cand { … align-items:start; cursor:pointer }` (`grep -n "^\.cand" review.css`) to
    `.ncard .cand, .nrow .cand` and confirm the names page still renders the same (`names-check` runs in Task 7).

- [ ] **Step 4: Inventory rows** in `styleguide._rows`: "Frame tile" (`figure.tile`) and "Keep circle" (`.gp`),
  samples inside `<div class=stage>` built with `_FRAME` as the image. Add the `keep-circle` kind to
  `design-rules.mjs` and to `SIZED` only if it has a size rule (it does not: it is judged on colour and motion).
  In `design-check.mjs`'s `collect`, record for each visible `.gp-ink` its computed `stroke`, the halo's `stroke`
  and the transition duration; `judge` fails when the stroke is not `--fleet-head`, the halo not `--fleet-stage`,
  or the duration is non-zero (the check runs under reduced motion). Add a `MUTATIONS` entry `circle` that sets
  `.gp-ink { stroke: var(--accent) }` and must fail.

- [ ] **Step 5: Run** the narrow tests → pass. Then (only you run this, once) `node review/tools/design-check.mjs
  --mutate circle` → must FAIL; `node review/tools/js-check.mjs` → pass.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/review.css review/src/fleet_review/styleguide.py review/tools/ review/tests/
git commit -m "feat(design): the frame tile and the Keep circle join the inventory (ADR 0091 amended by 0092)"
```

---

### Task 4: The page markup (`pages.bible_page`)

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`bible_page`, `bible_todo`, `_speaker_card`; drop `BIBLE_LOCK` from the
  header's reason)
- Test: `review/tests/test_bible.py` (page tests), `review/tests/test_pages.py`

**Interfaces:**
- Consumes: Task 2's `frames` (flagged) and `marks` arguments; Task 1's `done_of`, `frame_key`.
- Produces (Task 6's JS reads these):
  - `div.bible[data-chapter][data-method][data-entities][data-labels][data-open="<id>"]`; `data-entities` is a JSON
    list in entity order of `{id, kind, label, full, speaker, shown, draft, needs_place, moved, place, placed, thumb,
    picked: [[scene, shot]…], frames: [{scene, shot, t, end, src, text, picked, shown}], marks: {key: answer},
    done: bool}`.
  - one `article.entity.card-rule` per entity, `id=card-<id>`, `data-id`, every one but `data-open`'s `hidden`;
    the open one has class `needs` (the work card's accent rule).
  - header `header.chead` with exactly two rows:
    `div.chead-1` = `h2` (`span.cname` + `span.cpos` " · 3 of 31") and `div.cnav` (`button.btn.prev`
    "← Previous", `button.btn.p.next` "Next →" — or, on the last entity, `button#confirm.btn.p` "Confirm bible" —
    and `button.btn.all` "All characters" `aria-expanded=false aria-controls=clist`);
    `div.chead-2` = `p.cmeta` ("8 shots in 3 scenes"), `span.state` (one pill), and `span.why` reasons:
    `id=card-<id>-prev-why` "This is the first character" (only on entity 1; Previous `disabled`
    `aria-describedby` it), and on the last card `id=confirm-why` (the server's blocker, else
    "N characters still to mark") plus `a.next-todo` "Go to the next one →" `href="#c=<first to mark>"`.
  - `div.stage.tiles > div.tgrid` (empty; bible.js fills it) and `button.more` (hidden; bible.js sets its text);
    `div.rest-row > button.btn.rest` (hidden until bible.js counts); `div.fields` with three labels: Label
    (`input.label`), Full (`textarea.full`), "Name in the script" (`select.speaker`, the canonical field box);
    `div.actions`: `button.btn.save` "Save", `span.dirty` "Not saved" (hidden), `button.btn.split` "Split off 0
    scenes" `disabled aria-describedby=card-<id>-split-why` + `span.why` with today's `splitProblem` text,
    `button.btn.merge` "Merge into…" `aria-expanded=false`, `div.merge-choices` hidden.
  - `details.speaks > summary` "Where Wren speaks (3 frames)" holding `_speaker_card` for the entity's speaker,
    only when that speaker has a card.
  - `div#clist.ref-panel[hidden]` directly before the open article: `label[for=clist-q]` "Find a character",
    `input#clist-q[type=search][autocomplete=off]`, `section.clist-todo` (`p.sect` "To mark (19)", `ul` of
    `li.lrow > button[data-id]` name + `span.dim` reason), `details.clist-done` (`summary` "Done (12)", same rows),
    `p.empty[hidden]` "No character by that name."
  - the progress at the top of the work area: `div.progress > p.progress-line` "12 of 31 characters done" +
    `div.progress-bar[role=progressbar][aria-valuenow][aria-valuemax][aria-label]` with `<i style="width:…%">`
    (the queue's markup; reuse `pages._progress`'s shape — factor a `progress_html(done, total, said)` both use).
  - `details.all-speakers > summary` "Characters in the script" at the page foot, holding the speaker cards or
    today's note.
  - `frame(...)`: no primary; status pill as today; summary `"<version> · drafted <date>"`.
  - rail: To do (`bible_todo` links `#c=<id>`), Shortcuts (← →, `/`, Ctrl+S), "How this page works" (intro, how,
    `BIBLE_LOCK`, the pending note, and the skipped-scenes acknowledgement checkbox `#ack-skipped` when the draft
    skipped scenes).
  - Removed: `.badge`, the `code` id in the header, `p.ask`, the "Frames" `p.sect` hint, `.card-actions`,
    "Who is this (name in the script)", the header's Confirm, "Saved" text on Save.

- [ ] **Step 1: Write the failing tests** (page GET on the demo-like fixture the existing page tests use):
  - exactly one `article.entity` without `hidden`, and it is the first entity not done; with `marks` making entity 1
    done, the second is open;
  - its `h2` reads `"<name> · 1 of 4"` (or the fixture's count) and has no `char-` id text; meta has no "character"
    word; a `place` entity's meta starts `place · `;
  - entity 1's Previous is `disabled` with `aria-describedby` → a `span.why` "This is the first character";
  - only the last article has `#confirm`, `disabled`, `aria-describedby=confirm-why`, reason `"N characters still
    to mark"` (`"1 character …"` singular) and an `a.next-todo`; with no table the reason is today's no-table
    sentence; with everything answered and no blockers Confirm is enabled and no `confirm-why` is linked;
  - the page has no `.badge`, no `.ask`, no `.card-actions`, no "Who is this"; the label "Name in the script";
  - exactly one enabled `.btn.p` in the open article and none in `.phead`;
  - `data-entities` holds `frames` with `shown` flags and `marks`, and `done`;
  - `#clist` is `hidden`, lists To mark and Done counts that add up to the entity count;
  - the progress line reads `"<done> of <total> characters done"` and `aria-valuenow` = done;
  - rail To do links start `#c=`; "How this page works" holds `BIBLE_LOCK`; on a skipped-scenes draft
    `#ack-skipped` sits inside that fold;
  - `details.speaks` summary "Where Ilse speaks (N frames)" for a speaker with a card.

- [ ] **Step 2: Run** `uv run pytest tests/test_bible.py tests/test_pages.py -q` → the new ones FAIL.

- [ ] **Step 3: Implement** `bible_page` to that markup. Escape every attribute and text with `esc`; JSON goes in
  `data-*` through `esc(json.dumps(...))` as today. `moved` comes from the existing `moved` argument. The pill:
  `stale` "placed again" if moved, else `ok` "done" if done, else `todo` "to mark". Count shots as
  `len(e["appearances"]` shots)`. Update every old page test that asserted removed markup to the new markup (keep
  its intent).

- [ ] **Step 4: Run** the two files → pass.

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/pages.py review/tests/
git commit -m "feat(bible): one character card at a time, two fixed header rows, the list panel and progress (ADR 0092)"
```

---

### Task 5: `bible-plan.js`: the pure choices

**Files:**
- Modify: `review/src/fleet_review/static/bible-plan.js`
- Test: `review/tools/js-check.mjs` (the `BP` section)

**Interfaces:**
- Produces (exported on `BiblePlan`):
  - `key(scene, shot) -> "scene:shot"`
  - `doneOf(e, marks, dirty) -> bool` (`e.frames`, `e.needs_place`, `e.label`, `e.full`; same rule as `done_of`)
  - `firstToMark(entities) -> id | null` (first with `done` false, else the first id, else null)
  - `tileState(choice, mark, ticked) -> {m: "" | "keep" | "drop", pressed: "keep" | "drop" | null, suggested:
    "Suggested: keep" | "Suggested: drop" | "", split: bool, canSplit: bool}` (`choice.picked`; canSplit = picked)
  - `unanswered(e, marks) -> frames[]`; `restAnswers(e, marks) -> {key: "keep"|"drop"}` (suggestion = picked ? keep
    : drop, for every unanswered frame, shown or hidden)
  - `rowReason(e, marks, dirty) -> string` ("needs placing" > "not saved" > "N frames to mark" > "")
  - `cardState(e, marks, dirty) -> {kind, text}` (stale "placed again" if `e.moved`, ok "done", todo "to mark")
  - `confirmState(server, notDone) -> {disabled, why}` (the server's blocker first; else `"N characters still to
    mark"`; else enabled with `why` "")
  - `progressLine(done, total) -> "12 of 31 characters done"`
  - `matches(e, q) -> bool` (shown name or label, case-insensitive, trimmed; empty q matches)
  - `moreLabel(hidden) -> "Show 4 more"`, `restLabel(n) -> "Keep the rest as suggested (8)"`,
    `splitLabel(n) -> "Split off 2 scenes"`
  - removed: `keepRemoved`, `candidateChoices`, `savedLine`; `splitProblem` and `tickedScenes` stay.

- [ ] **Step 1: Write the failing tests** in `js-check.mjs` (follow its `test(name, fn)` + `assert` style):

```js
test("bible: a character is done only when every frame is answered, hidden ones too", () => {
  const e = { label: "x", full: "y", frames: Array.from({ length: 12 }, (_, i) => ({ scene: "a", shot: i + 1, picked: true })) };
  const eight = Object.fromEntries(e.frames.slice(0, 8).map(f => [BP.key(f.scene, f.shot), "keep"]));
  assert.equal(BP.doneOf(e, eight, false), false);
  const all = Object.fromEntries(e.frames.map(f => [BP.key(f.scene, f.shot), "drop"]));
  assert.equal(BP.doneOf(e, all, false), true);
  assert.equal(BP.doneOf(e, all, true), false);
  assert.equal(BP.doneOf({ ...e, needs_place: true }, all, false), false);
  assert.equal(BP.doneOf({ label: "x", full: "y", frames: [] }, {}, false), true);
  assert.equal(BP.doneOf({ label: "x", full: " ", frames: [] }, {}, false), false);
});
test("bible: tile state shows the suggestion only before an answer, nothing pressed", () => {
  assert.deepEqual(BP.tileState({ picked: true }, undefined, false),
    { m: "", pressed: null, suggested: "Suggested: keep", split: false, canSplit: true });
  assert.deepEqual(BP.tileState({ picked: false }, "keep", false),
    { m: "keep", pressed: "keep", suggested: "", split: false, canSplit: false });
  assert.equal(BP.tileState({ picked: true }, "drop", true).split, true);
});
test("bible: keep the rest answers every unanswered frame with its suggestion", () => {
  const e = { frames: [{ scene: "a", shot: 1, picked: true }, { scene: "a", shot: 2, picked: false }, { scene: "b", shot: 1, picked: true, shown: false }] };
  assert.deepEqual(BP.restAnswers(e, { "a:1": "drop" }), { "a:2": "drop", "b:1": "keep" });
});
test("bible: first to mark, row reasons, card state, confirm and labels", () => {
  assert.equal(BP.firstToMark([{ id: "a", done: true }, { id: "b", done: false }]), "b");
  assert.equal(BP.firstToMark([{ id: "a", done: true }]), "a");
  const e = { label: "x", full: "y", frames: [{ scene: "a", shot: 1 }, { scene: "a", shot: 2 }] };
  assert.equal(BP.rowReason(e, {}, false), "2 frames to mark");
  assert.equal(BP.rowReason(e, { "a:1": "keep" }, false), "1 frame to mark");
  assert.equal(BP.rowReason(e, {}, true), "not saved");
  assert.equal(BP.rowReason({ ...e, needs_place: true }, {}, true), "needs placing");
  assert.deepEqual(BP.cardState({ ...e, moved: true }, {}, false), { kind: "stale", text: "placed again" });
  assert.deepEqual(BP.cardState(e, { "a:1": "keep", "a:2": "drop" }, false), { kind: "ok", text: "done" });
  assert.deepEqual(BP.cardState(e, {}, false), { kind: "todo", text: "to mark" });
  assert.deepEqual(BP.confirmState({ disabled: true, why: "No script table." }, 3), { disabled: true, why: "No script table." });
  assert.deepEqual(BP.confirmState({ disabled: false, why: "" }, 1), { disabled: true, why: "1 character still to mark" });
  assert.deepEqual(BP.confirmState({ disabled: false, why: "" }, 0), { disabled: false, why: "" });
  assert.equal(BP.progressLine(12, 31), "12 of 31 characters done");
  assert.equal(BP.moreLabel(4), "Show 4 more");
  assert.equal(BP.restLabel(8), "Keep the rest as suggested (8)");
  assert.equal(BP.splitLabel(1), "Split off 1 scene");
  assert.equal(BP.matches({ shown: "Wren", label: "the courier" }, " COUR "), true);
  assert.equal(BP.matches({ shown: "Wren", label: "the courier" }, "char-01"), false);
});
```

  Delete or rewrite the old tests of `keepRemoved`, `candidateChoices`, `savedLine`, `cardState`, `confirmState`.

- [ ] **Step 2: Run** `node review/tools/js-check.mjs` → the new tests FAIL.

- [ ] **Step 3: Implement** the functions in `bible-plan.js` (pure, no DOM; `plural` already exists). Keep the
  header comment accurate.

- [ ] **Step 4: Run** `node review/tools/js-check.mjs` → pass.

- [ ] **Step 5: Mutation check:** mutate `doneOf`'s `every` to `some` and `confirmState`'s `notDone` test with
  `scripts/mutate.py`; both red. Note in the commit body.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/bible-plan.js review/tools/js-check.mjs
git commit -m "feat(bible): bible-plan's choices for marks, done, tiles and the list (ADR 0092)"
```

---

### Task 6: `bible.js` and the page CSS

**Files:**
- Modify: `review/src/fleet_review/static/bible.js` (rewrite the card part; keep the lightbox, merge, label rule,
  place click and placed fill)
- Modify: `review/src/fleet_review/static/review.css` (the bible page: `.chead`, `.cnav`, `#clist`, `.fields`,
  `.actions`, `.rest-row`, the place-frame tile; delete the dead `.bible .cands …`, `.card-actions`, `.ask`,
  `.flag`, `.badge`-in-header and `button.thumb.view-large` rules)
- Test: `review/tools/bible-check.mjs` is rewritten in Task 7; here run the page by hand in the demo once.

**Interfaces:**
- Consumes: Task 4's markup, Task 5's `BiblePlan`, Task 2's `mark` response, Task 3's tile markup and CSS.

Behaviour, each line a requirement:
- [ ] **Step 1: Navigation.** On load open `#c=<id>` if it names an entity, else `data-open`. `show(id, {focus})`
  hides the current article, unhides the target, empties every other card's `.tgrid` (only the shown card's
  images are in the DOM), draws the target's tiles with class `still` on the grid (removed after two
  `requestAnimationFrame`s, so kept circles show drawn without motion), updates `history.replaceState(null, "",
  "#c=" + id)`, and focuses the `h2` (`tabindex=-1`, `preventScroll`). Previous/Next walk entity order and never
  wrap. Keys on `document`: ← / → when focus is not in `input, textarea, select` and no dialog is open; `[` / `]`
  also when an image button has focus; `/` opens the list with the search focused (`preventDefault`). `hashchange`
  (rail To do links) calls `show`. Ctrl/Cmd+S clicks the shown card's Save.
- [ ] **Step 2: Tiles.** Draw each frame of `e.frames` with `shown` true, or all once "Show N more" was pressed for
  that entity this session (a `Set`); the markup is exactly Task 3's. `paint(tile)` applies `BP.tileState`:
  `data-m`, `aria-pressed` on both segments, `data-saved` on the pressed one when the answer came from the server,
  the `.tsug` text, `data-split` and the toggle's `aria-pressed`, the toggle's `visibility` (canSplit). On a card
  that needs placing, the image is `img.place-target` (no button), and `.tsug` is replaced by a stage button
  `button.view-large` "View large" that opens the lightbox (ruling B9); the place marker as today.
- [ ] **Step 3: Keep / Drop.** A click on a segment whose answer differs from the current mark posts
  `{action: "mark", id, marks: {key: answer}}` (pressing the pressed one does nothing). Paint immediately
  (optimistic), and on the reply set `e.picked` and `e.marks` from it and repaint that tile and the header state; on
  an error toast it and repaint from the old values. No toast on success (ruling B6). Nothing else on the page
  moves: no re-render of the grid.
- [ ] **Step 4: Splits off.** Toggles the tile's scene: every tile of that scene in this card gets `data-split`
  and its toggle `aria-pressed`. "Split off N scenes" counts ticked scenes; disabled with `BP.splitProblem`'s text
  in its `span.why` while it applies; a click sends today's `split` (after the unsaved-fields guard) and reloads to
  `#c=<id>`.
- [ ] **Step 5: Show more and Keep the rest.** "Show N more" (hidden when nothing is hidden) appends the hidden
  tiles in story order, removes itself, and focuses the first new tile's Keep. "Keep the rest as suggested (N)"
  (hidden when N = 0; N counts hidden frames too) posts one `mark` with `BP.restAnswers`, repaints, and toasts
  `Kept the rest as suggested (N).` with Undo: Undo reverts `recorded` newest first via
  `POST /api/correction/<id>/revert`, once (guard double clicks), then refreshes this entity's data from a GET of
  the page (`data-entities`) and repaints; a failed revert toasts the error and reloads.
- [ ] **Step 6: Header state, list and progress.** After any change recompute with `BP.doneOf` (dirty = unsaved
  fields): the row 2 pill (`BP.cardState`), each entity's `done`, the progress line and bar (`BP.progressLine`),
  the list rows and counts, Confirm (`BP.confirmState(server, notDone)` where `server` is what the page rendered;
  reason linked only while disabled; `a.next-todo` href = `#c=` + `BP.firstToMark`, hidden when Confirm is enabled).
  "All characters" toggles `#clist` in place under the header (`aria-expanded`), clears and focuses the search;
  typing filters both groups with `BP.matches`; To mark rows in entity order with `BP.rowReason`, the shown one
  `aria-current=true`; Done is a closed `details` (opened when the search matches only done rows); no match shows
  `p.empty`; a row click shows that character and closes the panel; Escape closes it and returns focus to the button.
- [ ] **Step 7: Fields and actions.** Per-character typed fields stay in their (hidden) article, so they survive
  navigation; dirty shows `span.dirty` "Not saved" beside Save and makes the character "not saved"/to mark. Save
  posts today's `edit` and toasts `Saved <name>.`; Merge, the speaker select's label rule, `fillPlaced` and the
  place click keep today's behaviour; a whole-page action (split, merge, confirm) is refused while any card is
  dirty, naming them (`BP.reloadProblem`). Confirm posts `confirm` with `#ack-skipped`'s value.
- [ ] **Step 8: CSS.** `.chead` is a grid of two rows, `div.chead-1 { display:grid; grid-template-columns: 1fr auto;
  align-items:center }`, `div.chead-2 { display:grid; grid-template-columns: 1fr auto; min-height: 40px }`
  (P4: the height never depends on text); `.cpos { color: var(--muted); font-weight:400 }`; `.tgrid` two columns
  under 44rem and four above, `gap`; `.fields { display:grid; grid-template-columns: 1fr 2fr 1fr;
  align-items:end }` (one column under 44rem), and the select gets the input's field box (`border:1px solid
  var(--field-edge)`, same padding, `margin-top:0`, `min-height` equal to the input's; P8); `.actions` with a gap
  (`display:flex; flex-wrap:wrap; gap: var(--space-2)`); the disabled `.btn.p` follows ADR 0091's disabled rule
  (P11: check what `.btn:disabled` does in review.css and don't override it). Every control 40px.
- [ ] **Step 9: Check by hand once** in the demo (`uv run fleet-review demo` from `review/`, then open
  `/chapter/d1/bible` in headless Edge through `review/tools/cdp.mjs` or `capture.mjs`): navigation, a Keep, Show
  more, Keep the rest + Undo. Stop the demo and Edge afterwards (their PIDs, never by name).
- [ ] **Step 10: Run** `node review/tools/js-check.mjs` and `uv run pytest tests/test_bible.py tests/test_pages.py -q`
  → pass. Commit:

```bash
git add review/src/fleet_review/static/
git commit -m "feat(bible): one character at a time, Keep | Drop with the circle, the list, Keep the rest with Undo (ADR 0092)"
```

---

### Task 7: Demo data, browser checks, drift, docs, screenshots, full check

**Files:**
- Modify: `review/src/fleet_review/demo.py` (`_bible_draft`: a fifth entity with no speaker and no candidates,
  `char-05` "the lamplighter", placed in all nine demo shots of d1-s001..d1-s003, so it has 9 frames and "Show 1
  more"; check the demo writes shots for those three scenes first: `grep -n "DRAFTS = " -A3 demo.py`)
- Modify: `review/tools/bible-check.mjs` (rewrite), `review/tools/design-check.mjs` (the bible route's ready
  condition: `document.querySelectorAll('figure.tile').length >= 1 && …images`), `review/src/fleet_review/styleguide.py`
  (delete the bible's DRIFT entries and selectors: D3, D4, D12, D22, A16 whole; `.bible .cands .row button` from D1;
  `.bible .cands .place-marker` from D5 if the marker became canonical, else rename its selector; `.bible .cands .row
  button:hover:not(:disabled)` from D7; adjust `bible` in each case's page list), any other check that asserted the
  old bible page (`grep -rln "cand-toggle\|not-this\|card-actions\|figure.cand" review/tools review/tests`)
- Modify: `docs/learning-log.md` (what was built, numbers: presses vs answers on the demo, check counts, failures)
- Test: `review/tools/bible-check.mjs`

- [ ] **Step 1: Demo.** Add `char-05`; fix tests that count the demo's entities.
- [ ] **Step 2: Rewrite `bible-check.mjs`** (keep its harness: `startDemo`, `startEdge`, `finally` stopping both)
  at 1440 and 900, light and dark (the full walk at 1440 light; layout and contrast asserts at the others):
  1. The page opens on the first character to mark; the URL has `#c=`; title `"<name> · N of 5"`.
  2. Next → / ← Previous and → / ← keys move; Previous on character 1 is disabled with its reason.
  3. `/` opens the list with the search focused; typing "lamp" leaves one To mark row; Done fold closed; a row click
     opens that character and closes the list; Escape closes and returns focus to "All characters".
  4. Keep on an unpicked candidate: record every element's `getBoundingClientRect` in the open card before and
     after; nothing moves more than 0.5px; the circle path's `stroke-dashoffset` animates to 0; under emulated
     `prefers-reduced-motion: reduce` (CDP `Emulation.setEmulatedMedia`) the circle is drawn at once (computed
     transition duration 0s).
  5. Drop fades the image only; the segment and the "Splits off" line keep full contrast (≥ 4.5:1 text).
  6. On char-05: "Show 1 more" reveals the ninth tile in place; "Keep the rest as suggested (N)" with N counting
     the hidden frame; press it → toast with Undo; the character reads done; Undo → to mark again, N back.
     Confirm stays disabled until pressed.
  7. Splits off on a kept tile ticks every tile of its scene; "Split off 1 scene" is enabled; clicking it splits
     (the page reloads to the same character and the new entity is in the list).
  8. On the last character Confirm is disabled with "N characters still to mark" and "Go to the next one →"; after
     answering everything (Keep the rest on each, saving Cass's texts after placing her) Confirm is enabled and a
     click confirms (toast, status pill "confirmed").
  9. Unsaved text in one character survives Next and Previous and blocks Split with the reloadProblem toast.
- [ ] **Step 3: Drift.** Remove the bible's DRIFT entries/selectors listed above. Run
  `node review/tools/design-check.mjs` once → passes with no stale case and no bible finding.
- [ ] **Step 4: Screenshots.** `node review/tools/capture.mjs` (read its usage first) of `/chapter/d1/bible` at
  1280 and 390, light and dark, into the job's tmp folder (outside the repo). The controller compares them with
  the approved Bible C mockup.
- [ ] **Step 5: Docs.** `docs/learning-log.md`: an entry for the bible rebuild with the numbers. ADR 0092 stays
  Proposed; add an "Implementation notes" line listing rulings B1-B12 only if the ADR has such a section.
- [ ] **Step 6: Full check** (once): `bash scripts/check.sh` with `set -o pipefail` → exit 0; note the pytest and
  browser-check counts.
- [ ] **Step 7: Commit**

```bash
git add review/ docs/learning-log.md
git commit -m "test(bible): the one-character walk in bible-check; bible drift cases removed; demo lamplighter (ADR 0092)"
```
