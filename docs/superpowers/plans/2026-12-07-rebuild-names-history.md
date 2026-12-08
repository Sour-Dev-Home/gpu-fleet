# Names and History pages in the design system: implementation plan

**Read at:** written at `feat/rebuild` `ee19780`; **refreshed for `dfeaf95`** (`feat/rebuild-names-history`, after the
chapter `30f12f7`, pass 2 `097a4b2` and listen `dfeaf95` pages merged). Line numbers and quoted code below are from
`dfeaf95`. The controller also commits this plan as `docs/superpowers/plans/2026-12-07-rebuild-names-history.md` on
the page branch (BRIEF step 1).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/names` and `/history/{scene}` follow the approved "After" boards (ADR 0093, Names items 1-6, History items
1-5): the names card's answers become pressed ink segments marked `data-saved`, one accent rule at a time, "Not saved"
only when true, no consequence lines; History says "in effect" once, shows kinds as sentence-case text, links back to
the scene, hides record ids behind a switch, and answers Revert with a toast whose Undo calls the new
`POST /api/correction/{id}/undo` (a copy of the reverted row, ADR 0046 amendment).

**Architecture:** One server addition: `Store.undo_revert` plus its endpoint, sharing the places mirror with Revert
(Task 1). History is server-rendered (`pages.history_page`) and a new small `history.js` redraws the tables from a
fresh GET after Revert/Undo (Tasks 2-3). Names keeps its reload-after-save design: the markup changes in `pages.py`
and `namecands.py` (Task 4); `names-plan.js` gets two pure helpers (the save line and the after-reload toast) and
`names.js`/`review.css`/`design-rules.mjs` implement the one-accent and one-primary rules (Task 5). A global **U** key
in `review.js` presses the visible toast's Undo on pages without their own U (Task 3). Two extra tasks: the chapter
panel's line rows show the line's script text (Task 6, approved by the maintainer), and `capture.mjs` works again on
the rebuilt chapter page and shoots `/names` and `/history/d1-s003` at 1280/390 (Task 7).

**Tech Stack:** Python 3.11, FastAPI, SQLite, plain browser JavaScript (no npm), pytest, Node 22 (`node:test`),
headless Edge through `review/tools/cdp.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-07-pages-redesign-design.md`, sections "The toast with Undo", "Pressed
values and `data-saved`", "Names (`/names`)", "History (`/history/{scene}`)" (incl. "Undo of a Revert: a new server
action"), and the Verification lines for `/api/correction/{id}/undo`, `browser-check.mjs` (history Revert, its toast
and Undo), `names-check.mjs` and design-check. Approved boards (outside the repo; never commit their paths; the
controller has them): `tmp\concepts3\names.html`, `tmp\concepts3\history.html`. Design rules:
`.claude/skills/fleet-design/SKILL.md` (load before UI work).

## Global Constraints

- Work in the page worktree `.claude/worktrees/rebuild-names-history` on branch `feat/rebuild-names-history`. Tasks
  1-5 do not touch chapter-only files (`chapter.js`, `chapter-plan.js`, `chapter.py`, `choices.py`, `pages.py`
  `chapter_page`). The chapter page is merged now (`30f12f7`), so **Task 6 only** may edit `chapter.js`,
  `chapter.py`, the `.plines` rules in `review.css`, `chapter-check.mjs` and `test_chapter.py`; Task 7 edits only
  `capture.mjs`.
- Python tests from `review/`: `uv run pytest tests/<file>.py -q` (narrow, `-k` allowed). Node pure checks:
  `node --test-name-pattern="<pattern>" review/tools/js-check.mjs` while iterating, `node review/tools/js-check.mjs` at
  the end of a task. Browser checks (`browser-check.mjs`, `names-check.mjs`, `design-check.mjs`, `chapter-check.mjs`,
  `capture.mjs`) only in Tasks 3, 5, 6 and 7 and by the controller, **never two browser runs at once**. `scripts/check.sh` runs once, by the controller.
- Use `set -o pipefail` whenever output is trimmed; read the tool's own summary line before saying anything passed.
- Every behaviour change has a test that is red without it (run it red first).
- `toast()` is the existing global in `review.js` (line 57): `toast(message, error = false, undo = null)`. (The spec
  writes `toast(message, {undo})`; the merged queue, chapter, pass 2 and listen pages use the positional form. Keep
  it.) Its Undo button is `#toast.show .undo`; pressing it hides the toast and removes the button before `undo()` runs.
- U already exists **per page** at `dfeaf95`: `queue.js:78`, `chapter.js:681`, `listen.js:337` (capture phase) and
  `pass2.js:188` (via `Pass2Plan.keyAction`); each calls `e.preventDefault()` when it acts. ADR 0093's listen ruling
  calls U "page-local as on pass 2". Task 3's U is a **fallback** for the other pages (see Ruling 3).
- Exact copy:
  - History: kinds `Set`, `Confirm`, `Revert`; pill `in effect`; reverted row `reverted`; back link
    `← Back to the scene`; switch `Show record ids`; summary `Your corrections, newest first`; fold
    `How this page works` with `Every correction is kept. Revert takes the value before it back; the revert is a new
    row, so nothing is lost.`; Revert toast `{Target} is {value} again.` or `{Target} is the machine's again.` (no
    earlier live row) or `{Target}: the earlier value is back.` (a value with no words); Undo answer `Undone.`; an
    undo-copy row's Why `undid a revert`; target names `Start`, `End`, `Scene card`, `Pass 2 texts`, `Importance`,
    `Verdicts`, `Placed speakers`, `Story bible`, `Frame marks`, `Leftover` (other targets show their raw name).
  - Server: undo reason `undoes revert #<id>`; errors 404 `no such correction`, 400 `only a revert can be undone here`,
    400 `the names keep their own Undo`, 409 `changed since: reload`.
  - Names: disabled Save reason `No changes` (or `Type what the text box shows`); dirty line `Not saved`; toast after
    a saved reload `Saved. {last change}`; kicker `Whole game`; migrated check `moment moved`; moments
    `d1-s001 at 0:03` (scene at `m:ss`), else the scene alone, else `{chapter or 'no chapter'} · {event}`.
- Times: History values `m:ss.ss` from rounded centiseconds (59.999 s is `1:00.00`); History timestamps
  `7 Dec, 05:43` (the stored UTC, no conversion); names moments `m:ss` (`leftovers.clock`, whole seconds).
- Design rules: one enabled `.btn.p` per view; a disabled control's reason visible beside it and linked by
  `aria-describedby`, shown only while disabled; no line saying what a button will do; a pressed option in a
  `data-decision` group carries `data-saved`; controls 40px; text 4.5:1, edges 3:1; `--accent` means act here.
- The log stays append-only: no new `kind`, no change to `Store.effective`.
- Invented demo data only; no absolute user paths; never read footage.
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- ADR 0093 stays **Proposed**.

## Rulings on spec gaps (controller: record these in the ledger)

1. **A16 is not a names case.** It was the bible's `.ask` bar and was removed by the bible migration
   (`c0b7bef`). Only **A15** is deleted here.
2. **Drift entries this work makes stale are trimmed, the rest stay.** design-check fails a case whose selectors
   match nothing, so: delete A15 (Task 5), D10 and **D19** (Task 2: the listen rebuild already cut D19 down to
   `.history tr.live td:first-child`, which Task 2 removes, so the whole entry goes); D20's page becomes `"names"`
   (History's back link is canonical after Task 2). **D5 needs nothing:** the chapter rebuild (`77281da`) deleted the
   whole entry, `.ncard button.ans.p` included. D1, D6, D7, D15, D17, D18, D23, T1 stay (parked).
3. **U: a fallback in `review.js`, not a second handler.** The spec wants U on every page, but queue, chapter, listen
   and pass 2 already own U. The `review.js` handler listens on `window` in the bubble phase (after every page's
   `document` handler) and does nothing when `e.defaultPrevented`, so a page's own U wins and nothing fires twice
   (an Undo whose callback showed a new Undo toast synchronously would otherwise be pressed twice). History, names,
   borders, bible and the rest get U from it.
4. **Names toast copy:** `Saved. {the rail's Last change}` (the rail text already says what was saved); the "kind"
   change reads `name`/`label`, not `role`.
5. **Names card primaries:** the card's `.btn.p` buttons (Keep, From this line, Not in the lines loaded yet when no
   line exists) lose `.p` while a table row is open and get it back when it closes (spec Names 1, "one accent fill").
6. **"Not saved" replaces the change count** (`1 change not saved` goes): the board and the canonical `.dirty` say
   `Not saved`.
7. **Consequence lines removed beyond the three named:** "Enter does the same.", "Saves the spellings only; this step
   stays open.", "puts it back on the card", "Now: a name.", "Rewrites the names.json of: …" and "Click a name to open
   it." (rule 2; the board has none of them). "Pick a line above first." stays (a disabled reason).
8. **Bible keeps its long moment text:** `row["reveal"]` (read by the bible card, a finished page) is unchanged; the
   names table uses a new short `usable` text.
9. **History narrow:** the spec's sideways scroll and When column dropped below 40rem (not the board's 600px card
   layout).
10. **History's back link CSS is `.work > a.back`**, not `main a.back`: the listening room's `#back-borders` is also an
    `a.back` (inside `p.backline`) and must not change in this PR.
11. **Chapter panel text (Task 6) is the script table's text** (`listen.table_rows`, as the listening room and pass 2
    use), carried in the chapter payload as `lines[].text` (`null` without `--table` or for a line the table lacks).
    Heard text stays per line on request. ADR 0093 records the maintainer's yes as an amendment of 0051.
12. **The `Store.undo_revert` check and its insert are not one locked step** (the store's lock covers single
    statements). Accepted: one local user; the API answers a lost race with a second row, never a lost one.

## Review Focus

1. **Undo after the target moved on** (another tab saved, or a second Revert): the server answers 409, nothing is
   written, the page redraws and shows the error toast. Pinned: Task 1 `test_undo_revert_refuses_…_not_the_newest` and
   the API 409 test; Task 3's JS error path is exercised by `browser-check` pressing Undo after the copy exists.
2. **Revert of the only live row on a target** (nothing earlier): the toast says `… is the machine's again.`, never an
   empty value. Pinned: Task 2 `test_revert_names_the_value_that_comes_back`.
3. **Bible place clicks** (many entities on one `place` target): Revert is offered per entity, the toast names that
   entity's earlier click, and Undo re-mirrors `bible.places.json`. Pinned: Task 1 mirror test, Task 2 per-entity test.
4. **A names reload that was not a save** (stale, unsure, rewritten, undone) must not carry Undo, or Undo would revert
   someone else's change. Pinned: Task 5 `loadToast` js-check test.
5. **Card step 3 with a blank box:** Keep disabled with its visible, linked reason; with a filled box no reason line at
   all. Pinned: Task 4 markup test, Task 5 names-check.
6. **U pressed once, Undo pressed once:** on pages with their own U (queue, chapter, listen, pass 2) the fallback must
   not act too. Pinned: Task 3's static check for `e.defaultPrevented`; the queue's `tap("u")` checks in browser-check.
7. **The chapter payload carries script text only** (never heard text, never another event's line). Pinned: Task 6
   `test_chapter_payload_has_the_contract_shape_and_the_script_text`.

---

### Task 1: `Store.undo_revert` and `POST /api/correction/{id}/undo`

**Files:**
- Modify: `review/src/fleet_review/store.py` (after `revert`, lines 135-143; `add` now wraps `add_many`, unchanged
  for this task). No collision: the listen page's "Use this rate" Undo is file-based (`listen.undo_rate`,
  `POST /api/speech-rate/undo`), not a store method.
- Modify: `review/src/fleet_review/app.py:955-1004` (extract the places mirror; add the endpoint after `revert`;
  the store import is line 61, `from .store import Store`)
- Modify: `docs/adr/0046-local-review-app-and-corrections-log.md` (one "Amended by" line under its header)
- Test: `review/tests/test_store.py`, `review/tests/test_app.py`, `review/tests/test_bible.py`

**Interfaces:**
- Produces: `store.StaleUndo(Exception)`; `Store.undo_revert(revert_id: int) -> Correction` (raises `KeyError`
  missing, `ValueError` not a revert, `StaleUndo` not the newest row on its scene+target);
  `POST /api/correction/{correction_id}/undo` → `{"recorded": [id]}` (Task 3 calls it).

- [ ] **Step 1: Write the failing store tests** (append to `review/tests/test_store.py`; add
  `from fleet_review.store import StaleUndo` to its imports)

```python
def test_undo_revert_copies_the_reverted_row(store):
    # ADR 0093 (amends 0046): Undo of a Revert is a new row copying the reverted one; append-only, no new kind
    c = store.add(
        "ch1-s001", "border.start", "set", 274.0, based_on="abc", producer="me", reason="why"
    )
    r = store.revert(c.id)
    u = store.undo_revert(r.id)
    assert (u.scene, u.target, u.kind, u.value, u.based_on, u.producer) == (
        "ch1-s001",
        "border.start",
        "set",
        274.0,
        "abc",
        "me",
    )
    assert u.reason == f"undoes revert #{r.id}" and u.supersedes is None and u.id > r.id
    assert store.effective("ch1-s001", "border.start").id == u.id


def test_undo_revert_refuses_a_revert_that_is_not_the_newest_on_its_target(store):
    c = store.add("ch1-s001", "border.start", "set", 274.0)
    r = store.revert(c.id)
    store.add("ch1-s001", "border.start", "set", 275.0)
    with pytest.raises(StaleUndo):
        store.undo_revert(r.id)
    assert store.effective("ch1-s001", "border.start").value == 275.0  # nothing written


def test_undo_revert_looks_only_at_its_own_scene_and_target(store):
    c = store.add("ch1-s001", "border.start", "set", 274.0)
    r = store.revert(c.id)
    store.add("ch1-s001", "border.end", "set", 400.0)
    store.add("ch1-s002", "border.start", "set", 10.0)
    assert store.undo_revert(r.id).value == 274.0


def test_undo_revert_refuses_a_non_revert_a_missing_row_and_a_second_undo(store):
    c = store.add("ch1-s001", "border.start", "set", 274.0)
    with pytest.raises(ValueError):
        store.undo_revert(c.id)
    with pytest.raises(KeyError):
        store.undo_revert(99999)
    r = store.revert(c.id)
    store.undo_revert(r.id)
    with pytest.raises(StaleUndo):  # the copy is the newest row now
        store.undo_revert(r.id)
```

(`test_store.py` already imports `pytest` and `from fleet_review.store import Store` at lines 3-4; make the latter
`from fleet_review.store import StaleUndo, Store`.)

- [ ] **Step 2: Run them red**

Run: `cd review && uv run pytest tests/test_store.py -q -k undo_revert`
Expected: FAIL, `ImportError: cannot import name 'StaleUndo'`.

- [ ] **Step 3: Implement in `store.py`** (class above `Store`; method after `revert`)

```python
class StaleUndo(Exception):
    """An Undo of a revert that is no longer the newest row on its scene and target (ADR 0093)."""
```

```python
def undo_revert(self, revert_id: int) -> Correction:
    """ADR 0093 (amends 0046): undo a revert by a new row that copies the row it reverted (same target, kind,
    value, based_on and producer). Only while the revert is still the newest row on its scene and target."""
    r = self.get(revert_id)
    if r is None:
        raise KeyError(revert_id)
    if r.kind != "revert":
        raise ValueError("only a revert can be undone here")
    rows = [c for c in self.history(r.scene) if c.target == r.target]
    if rows[-1].id != r.id:
        raise StaleUndo("changed since: reload")
    old = self.get(r.supersedes)
    return self.add(
        old.scene,
        old.target,
        old.kind,
        old.value,
        based_on=old.based_on,
        producer=old.producer,
        reason=f"undoes revert #{r.id}",
    )
```

- [ ] **Step 4: Run them green**

Run: `cd review && uv run pytest tests/test_store.py -q`
Expected: all pass.

- [ ] **Step 5: Write the failing API tests** (append to `review/tests/test_app.py`)

```python
def test_undo_of_a_revert_via_api(client, store):
    client.post("/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 32.2})
    cid = store.effective("ch1-s002", "border.end").id
    rid = client.post(f"/api/correction/{cid}/revert").json()["recorded"][0]
    r = client.post(f"/api/correction/{rid}/undo")
    assert r.status_code == 200
    new = r.json()["recorded"][0]
    assert store.effective("ch1-s002", "border.end").id == new
    assert store.get(new).value == store.get(cid).value
    assert client.post(f"/api/correction/{rid}/undo").status_code == 409  # the copy is newer now
    assert client.post(f"/api/correction/{cid}/undo").status_code == 400  # not a revert
    assert client.post("/api/correction/99999/undo").status_code == 404


def test_undo_refuses_the_names_target(client, store):
    # the names keep their own Undo (the rail's, through names.after_revert); this action never touches them
    c = store.add("names", "names", "set", {"speakers": []})
    r = store.revert(c.id)
    assert client.post(f"/api/correction/{r.id}/undo").status_code == 400
    assert store.history("names")[-1].id == r.id  # nothing written
```

And in `review/tests/test_bible.py`, after `test_reverting_a_click_updates_the_mirror` (lines 968-978; `CLICK`,
`URL` and `_place_draft` are at 895-899):

```python
def test_undoing_a_reverted_click_mirrors_it_again(make_client, room, store):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    click = store.effective("ch1", bible.PLACE).id
    rid = c.post(f"/api/correction/{click}/revert").json()["recorded"][0]
    assert json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))["places"] == {}
    assert c.post(f"/api/correction/{rid}/undo").status_code == 200
    mirror = json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))
    assert mirror["places"]["char-02"]["x"] == CLICK["x"]
```

- [ ] **Step 6: Run them red**

Run: `cd review && uv run pytest tests/test_app.py tests/test_bible.py -q -k "undo"`
Expected: FAIL (405/404 from the missing route).

- [ ] **Step 7: Implement in `app.py`.** Line 61 becomes `from .store import StaleUndo, Store`. Inside `create_app`,
  before the `revert` route (line 955), add the shared helper:

```python
    def mirror_places_after(row) -> None:
        """A place click or a bible card that a revert or its undo changed: bible.places.json follows (ADR 0080),
        only for the draft the row was made on."""
        if row.target not in (bible.PLACE, bible.TARGET):
            return
        folder = chapter_dirs(data, state()[0]).get(row.scene)
        with PLACES_LOCK:
            cur = bible.bible_state(folder, row.scene, store) if folder is not None else None
            if cur is not None and cur.draft_sha == row.based_on:
                bible.mirror_places(folder, row.scene, row.based_on, store, cur.entities)
```

Replace lines 991-1003 of `revert` (the `if c.supersedes is not None and (old := store.get(c.supersedes)).target in (`
block, through `bible.mirror_places(folder, old.scene, old.based_on, store, cur.entities)`; keep the final
`return JSONResponse({"recorded": [c.id]})` at 1004) with:

```python
        if c.supersedes is not None:
            mirror_places_after(store.get(c.supersedes))
```

Add the route after `revert`:

```python
    @app.post("/api/correction/{correction_id}/undo")
    def undo_revert(correction_id: int):
        """ADR 0093 (amends 0046): History's Undo of a Revert, a copy of the reverted row."""
        r0 = store.get(correction_id)
        if r0 is not None and r0.target == names.TARGET:
            raise HTTPException(400, "the names keep their own Undo")
        try:
            c = store.undo_revert(correction_id)
        except KeyError as e:
            raise HTTPException(404, "no such correction") from e
        except StaleUndo as e:
            raise HTTPException(409, "changed since: reload") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        mirror_places_after(c)
        return JSONResponse({"recorded": [c.id]})
```

- [ ] **Step 8: Run green, plus the revert tests it touched**

Run: `cd review && uv run pytest tests/test_app.py tests/test_bible.py tests/test_store.py -q`
Expected: all pass (the existing revert/mirror tests included).

- [ ] **Step 9: Mutation check on the newest-row rule** (from the repo root)

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/store.py "if rows[-1].id != r.id:" "if False:" --pkg review -- tests/test_store.py -q`
Expected: `CAUGHT`.

- [ ] **Step 10: ADR 0046 note.** Under its header block add one line:
  `**Amended by:** [0093](0093-listen-script-view-pass2-one-text-and-page-fixes.md): a revert can be undone, by a new
  row that copies the reverted one (\`POST /api/correction/{id}/undo\`).`

- [ ] **Step 11: Commit**

```bash
git add review/src/fleet_review/store.py review/src/fleet_review/app.py review/tests/test_store.py review/tests/test_app.py review/tests/test_bible.py docs/adr/0046-local-review-app-and-corrections-log.md
git commit -m "feat(history): undo a revert by copying the reverted row (ADR 0093, amends 0046)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 2: History markup, CSS and drift

**Files:**
- Modify: `review/src/fleet_review/pages.py`: `TARGETS` and `history_page` (lines 1052-1126), imports (lines 3-17:
  add `from datetime import datetime`). `frame()` (lines 122-166) needs **no change**: the chapter/listen rebuilds
  already made `status: tuple[str, str] | None` with no pill for `None`, and its `how=` draws
  `<details class=how><summary>How this page works</summary>…`.
- Modify: `review/src/fleet_review/static/review.css:397-449` (the `/* ---- history ---- */` block and every `.kind*`
  rule; `.kind` is used nowhere else but `styleguide.py`'s D10 sample, deleted below)
- Modify: `review/src/fleet_review/styleguide.py` (DRIFT D10 and D19 deleted; D20's page `"names"`)
- Test: `review/tests/test_pages.py` (history tests at 316-325, 451-475, 1116-1131, 1147-1150),
  `review/tests/test_styleguide.py:216-222`

**Interfaces:**
- Consumes: nothing from Task 1 (markup only).
- Produces (Task 3 relies on these): `<div id=history-tables>` holding `section.history[data-target]` with
  `<h2 tabindex=-1>`; each in-effect row's `<button type=button class=btn data-revert='{id}' data-back='{toast}'>`;
  `<input type=checkbox id=show-ids>`; `main.show-ids` reveals `td.id` and `.json`. `pages.fine_clock(t) -> str`.
  `frame(status=None)` renders no pill (already true at `dfeaf95`).

- [ ] **Step 1: Write the failing tests** (in `review/tests/test_pages.py`; add `fine_clock` to the
  `from fleet_review.pages import (…)` block at lines 2-9. The file imports `re` locally inside each test that needs
  it (lines 127, 214, …), so the one new test that uses it does the same)

```python
@pytest.mark.parametrize(
    ("t", "text"), [(84.0, "1:24.00"), (59.999, "1:00.00"), (0.5, "0:00.50"), (274.043, "4:34.04")]
)
def test_fine_clock_rounds_centiseconds(t, text):
    assert fine_clock(t) == text


def test_history_says_in_effect_once_and_kinds_in_sentence_case(store):
    store.add("ch1-s001", "border.start", "confirm", 273.0)
    store.add("ch1-s001", "border.start", "set", 274.043)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert "<td class=w>Confirm</td>" in html and "<td class=w>Set</td>" in html
    assert "class='kind" not in html and "class='live'" not in html
    assert html.count("in effect") == 1 and "<span class='pill ok'>in effect</span>" in html
    assert "<button type=button class=btn data-revert=" in html  # ink, not a chip colour


def test_history_header_link_fold_and_switch(store):
    store.add("ch1-s001", "border.start", "set", 270.0)
    store.add("ch1-s001", "border.end", "set", 400.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    head = html[: html.index("<div class=work>")]
    assert "pill" not in head and "save" not in head and "Your corrections, newest first" in head
    assert "<details class=how><summary>How this page works</summary>" in html
    back = "<a class=back href='/scene/ch1-s001'>&larr; Back to the scene</a>"
    assert html.index(back) < html.index("<div id=history-tables>")
    assert html.index(
        "</div><p class=ids><label class=check><input type=checkbox id=show-ids> Show record ids</label></p>"
    ) > html.index("<div id=history-tables>")


def test_history_values_are_clock_times_and_counts_with_json_behind_the_ids(store):
    import re

    store.add("ch1-s001", "border.start", "set", 84.0)
    store.add("ch1-s001", "pass2", "set", {"entries": [{"id": f"e{i}"} for i in range(7)]})
    store.add(
        "ch1-s001",
        "pass2.verdict",
        "set",
        {"model": "m", "entries": {f"e{i}": "correct" for i in range(5)}},
    )
    store.add("ch1-s001", "card", "set", {"time_of_day": "day"})
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert "<td class='v num'>1:24.00</td>" in html
    assert (
        "<td class=v>7 texts<span class=json>" in html
        and "<td class=v>5 verdicts<span class=json>" in html
    )
    assert "<td class=v>the scene card<span class=json>" in html
    for name in ("Start", "Pass 2 texts", "Verdicts", "Scene card"):
        assert f"<h2 tabindex=-1>{name}</h2>" in html
    assert re.search(r"<td class='when dim'>\d{1,2} [A-Z][a-z]{2}, \d\d:\d\d</td>", html)


def test_revert_names_the_value_that_comes_back(store):
    store.add("ch1-s001", "border.start", "confirm", 84.0)
    store.add("ch1-s001", "border.start", "set", 85.5)
    store.add("ch1-s001", "border.end", "set", 120.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert "data-back='Start is 1:24.00 again.'" in html
    assert "data-back='End is the machine&#x27;s again.'" in html


def test_history_place_clicks_revert_per_entity_with_their_own_message(store):
    a1 = store.add("ch1", "place", "set", {"id": "char-01", "x": 0.1, "y": 0.1})
    b1 = store.add("ch1", "place", "set", {"id": "char-02", "x": 0.2, "y": 0.2})
    b2 = store.add("ch1", "place", "set", {"id": "char-02", "x": 0.3, "y": 0.3})
    html = history_page("ch1", store.history("ch1"))
    assert f"data-revert='{a1.id}' data-back='Placed speakers is the machine&#x27;s again.'" in html
    assert f"data-revert='{b2.id}' data-back='Placed speakers: the earlier value is back.'" in html
    assert f"data-revert='{b1.id}'" not in html


def test_history_ids_and_an_undo_copy(store):
    c = store.add("ch1-s001", "border.start", "set", 84.0)
    r = store.revert(c.id)
    u = store.undo_revert(r.id)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert f"<td class=id>#{r.id} <span>&rarr; #{c.id}</span></td>" in html
    assert "<span class=dim>reverted</span>" in html and "reverted by" not in html
    assert f"<td class=v>undoes 1:24.00</td>" in html
    assert (
        "<td class='why dim'>undid a revert</td>" in html and f"undoes revert #{r.id}" not in html
    )
    assert f"data-revert='{u.id}'" in html
```

Update the existing history tests:
- `test_history_shortens_long_values_without_breaking_an_entity` (457-460): the JSON now ends a span; assert
  `"&amp</span>" not in html and "&am</span>" not in html and "&a</span>" not in html`.
- `test_history_offers_revert_only_on_what_is_in_effect` (463-475): replace line 474
  `assert f"reverted by #{undo.id}" in html` with
  `assert f"<td class=id>#{undo.id} <span>&rarr; #{old.id}</span></td>" in html`; keep the rest (the
  `>#{id}<` index checks still match `<td class=id>#5</td>`, and `html.count("in effect") == 2` still holds: two live
  rows, one pill each).
- `test_history_tables_share_their_column_widths` (1118-1123): unchanged, still passes (two `<colgroup>`, the
  `<span class='pill ok'>in effect</span>` pill).
- `test_history_pill_counts_saves_in_the_singular_and_plural` (1126-1131, with its `parametrize` line): replace with
  `test_history_header_has_no_count_and_no_primary` asserting, for n in (0, 1, 2), `"pill plain" not in html` and
  `"class='btn p'" not in html`.
- Lines 316-325: `>#{id}<` still matches `<td class=id>#5</td>`, but its headings become
  `"<h2 tabindex=-1>Start</h2>"` and `"<h2 tabindex=-1>End</h2>"`; line 1150: `"<h2 tabindex=-1>Leftover</h2>"`.

In `review/tests/test_bible.py`, `test_history_names_marked_frames` (1918-1925) asserts the old label: line 1925
becomes `assert "<h2 tabindex=-1>Frame marks</h2>" in pages.history_page("ch1", store.history("ch1"))` (the spec's
copy; `test_the_history_page_shows_each_placed_entitys_live_click_in_effect` at 1224 keeps passing: one pill per live
click).

In `review/tests/test_styleguide.py`, `test_the_rebuilt_listening_room_has_no_drift_left` (216-222): replace its
last two lines (221-222) with

```python
assert (
    "D19" not in by_id and "D10" not in by_id
)  # History rebuilt (ADR 0093): no live accent bar, no kind chips
assert by_id["D20"].page == "names"
```

- [ ] **Step 2: Run them red**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_styleguide.py -q -k "history or fine_clock or listening_room"`
Expected: FAIL (`ImportError: fine_clock`, then markup assertions; the D19 assertion).

- [ ] **Step 3: `frame()`: nothing to do.** It already takes `status=None` (no pill; a non-empty summary still draws
  `<span>{summary}</span>`). Do not edit it: the chapter and listen pages depend on its current branches.

- [ ] **Step 4: Rewrite `TARGETS` and `history_page`** (replace lines 1052-1126, from `TARGETS = {` through the
  closing `)` of `history_page`'s `return _page(…)`; `CLOSE_NOTE` at 1129 stays). Note the current `TARGETS` says
  `"bible.marks": "Marked frames"`; the spec's copy is `Frame marks`:

```python
TARGETS = {
    "border.start": "Start",
    "border.end": "End",
    "card": "Scene card",
    "pass2": "Pass 2 texts",
    "pass2.importance": "Importance",
    "pass2.verdict": "Verdicts",
    "place": "Placed speakers",
    "bible": "Story bible",
    "bible.marks": "Frame marks",
    "leftover": "Leftover",
}
KIND_WORD = {"set": "Set", "confirm": "Confirm", "revert": "Revert"}
HISTORY_HOW = (
    "<p>Every correction is kept. Revert takes the value before it back; the revert is a new row, so nothing is "
    "lost.</p>"
)
UNDO_REASON = re.compile(r"undoes revert #\d+")


def fine_clock(t: float) -> str:
    """`m:ss.ss` from rounded centiseconds (59.999 s is 1:00.00), the borders page's clock (borders-plan.js)."""
    cs = round(t * 100)
    return f"{cs // 6000}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _held(target: str, value) -> str | None:
    """What a row holds, in words (ADR 0093 History): a time, a count of texts or verdicts, the scene card, a
    leftover's choice; None when there are no short words for it. Plain text: callers escape it."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return fine_clock(value)
    if target == "card":
        return "the scene card"
    if isinstance(value, dict):
        items = value.get("entries", value.get("lines"))
        if isinstance(items, list | dict):
            return count(len(items), "verdict" if target == "pass2.verdict" else "text")
        if target == "leftover" and isinstance(value.get("as"), str):
            return value["as"]
    return None


def _stamp(made_at: str) -> str:
    """`7 Dec, 05:43`: the stored time (UTC) without year or seconds."""
    d = datetime.fromisoformat(made_at)
    return f"{d.day} {d:%b}, {d:%H:%M}"


def history_page(scene: str, corrections: list[Correction]) -> str:
    """One table per target, newest first (the maintainer's pick, 2026-12-03; ADR 0093). Revert only on the row each
    target uses now (as Store.effective; a bible click per entity, ADR 0080), carrying the toast that says which value
    comes back. Record ids and raw values show only behind "Show record ids"."""
    by_id = {c.id: c for c in corrections}
    reverted_by = {c.supersedes: c.id for c in corrections if c.kind == "revert"}

    def group(c: Correction) -> tuple:
        who = c.value.get("id") if c.target == "place" and isinstance(c.value, dict) else None
        return (c.target, who)

    live_rows: dict[tuple, list[Correction]] = {}
    for c in sorted(corrections, key=lambda c: c.id):
        if c.kind != "revert" and c.id not in reverted_by:
            live_rows.setdefault(group(c), []).append(c)
    live = {rows[-1].id for rows in live_rows.values()}
    name = lambda t: TARGETS.get(t, t)  # noqa: E731

    def back(c: Correction) -> str:
        earlier = live_rows[group(c)][:-1]
        if not earlier:
            return f"{name(c.target)} is the machine's again."
        held = _held(c.target, earlier[-1].value)
        return (
            f"{name(c.target)} is {held} again."
            if held
            else f"{name(c.target)}: the earlier value is back."
        )

    def value(c: Correction) -> str:
        if c.kind == "revert":
            old = by_id.get(c.supersedes)
            return f"<td class=v>undoes {esc(_held(old.target, old.value) or 'a change') if old else 'a row'}</td>"
        if isinstance(c.value, int | float) and not isinstance(c.value, bool):
            return f"<td class='v num'>{fine_clock(c.value)}</td>"
        raw = esc(json.dumps(c.value)[:200])  # shorten, then escape: a cut never splits an entity
        return f"<td class=v>{esc(_held(c.target, c.value) or 'a change')}<span class=json>{raw}</span></td>"

    def why(c: Correction) -> str:
        return (
            "undid a revert" if c.reason and UNDO_REASON.fullmatch(c.reason) else (c.reason or "")
        )

    def action(c: Correction) -> str:
        if c.id in live:
            return (
                f"<span class=in-effect>{pill('ok', 'in effect')}<button type=button class=btn "
                f"data-revert='{c.id}' data-back='{esc(back(c))}'>Revert</button></span>"
            )
        return "<span class=dim>reverted</span>" if c.id in reverted_by else ""

    def row(c: Correction) -> str:
        arrow = f" <span>&rarr; #{c.supersedes}</span>" if c.kind == "revert" else ""
        return (
            f"<tr{' class=reverted' if c.id in reverted_by else ''}><td class=id>#{c.id}{arrow}</td>"
            f"<td class=w>{KIND_WORD.get(c.kind, esc(c.kind))}</td>{value(c)}"
            f"<td class='why dim'>{esc(why(c))}</td><td class='when dim'>{_stamp(c.made_at)}</td>"
            f"<td class=act>{action(c)}</td></tr>"
        )

    order = list(TARGETS)
    targets = sorted({c.target for c in corrections},
                     key=lambda t: (order.index(t) if t in order else len(order), t))  # fmt: skip
    cols = "<colgroup>" + "".join(
        f"<col class={c}>" for c in ("id", "what", "value", "why", "when", "act")
    )
    sections = "".join(
        f"<section class=history data-target='{esc(t)}'><h2 tabindex=-1>{esc(name(t))}</h2><table>{cols}"
        "</colgroup><tbody>"
        + "".join(
            row(c) for c in sorted(corrections, key=lambda c: c.id, reverse=True) if c.target == t
        )
        + "</tbody></table></section>"
        for t in targets
    )
    switch = (
        "<p class=ids><label class=check><input type=checkbox id=show-ids> Show record ids</label></p>"
        if sections else ""
    )  # fmt: skip
    work = (
        f"<a class=back href='/scene/{esc(scene)}'>&larr; Back to the scene</a>"
        f"<div id=history-tables>{sections or '<p class=empty>No corrections yet.</p>'}</div>{switch}"
    )
    return _page(
        f"History {scene}",
        frame(kicker=f"Scene {scene}", title="History", status=None,
              summary="Your corrections, newest first", work=work, how=HISTORY_HOW),
        crumb=esc(scene),
        scripts=("history.js",),
    )  # fmt: skip
```

`scripts=("history.js",)` makes the page request a file Task 3 creates; until then create an empty placeholder
`review/src/fleet_review/static/history.js` containing only `"use strict";` so `asset_url` works (Task 3 fills it).

- [ ] **Step 5: CSS.** In `review.css` replace the `/* ---- history ---- */` block and every `.kind` rule
  (lines 397-449, from `/* ---- history ---- */` through `.kind.revert { color: var(--stale); }`; `.stage` at 451
  stays) with:

```css
/* ---- history (ADR 0093): in effect said once, kinds as text, ids behind "Show record ids" ---- */
.work > a.back { display: inline-flex; align-items: center; min-height: 40px; font-size: var(--step--1); }
.history { overflow-x: auto; }               /* narrow: the table scrolls inside its section */
.history h2 { margin-top: var(--space-5); }
.history table { table-layout: fixed; min-width: 30rem; }
.history col.what { width: 7rem; }
.history col.value { width: 9.5rem; }
.history col.when { width: 9rem; }
.history col.act { width: 12rem; }
.history col.id { width: 0; }
.history td { overflow-wrap: anywhere; padding: var(--space-3) var(--space-3) var(--space-3) 0; }
.history td.id { padding: 0; overflow: hidden; white-space: nowrap; }
.history td.act { text-align: right; white-space: nowrap; }
.history .in-effect { display: inline-flex; gap: var(--space-2); align-items: center; }
.history tr.reverted td.v, .history tr.reverted td.w { text-decoration: line-through; color: var(--muted); }
.history .json { display: none; }
.show-ids .history col.id { width: 5rem; }
.show-ids .history td.id { padding-right: var(--space-3); }
.show-ids .history .json { display: block; color: var(--muted); font-size: var(--step--2); }
.ids { margin-top: var(--space-5); }
@media (max-width: 40rem) {
  .history col.when, .history td.when { display: none; }
}
```

- [ ] **Step 6: Drift.** In `styleguide.py` DRIFT: delete the whole `D10` entry (lines 610-618) and the whole `D19`
  entry (650-658; the listen rebuild already left it only `.history tr.live td:first-child`, which this task removes);
  in `D20` (659-667) change the page `"names, history"` to `"names"`.

- [ ] **Step 7: Run green**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_styleguide.py tests/test_app.py tests/test_bible.py -q`
Expected: all pass. If any other test asserted the old history markup (`grep -rn "reverted by\|kind revert\|saves</span>\|Marked frames" review/tests`), update it to the new markup above.

- [ ] **Step 8: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/static/review.css review/src/fleet_review/static/history.js review/src/fleet_review/styleguide.py review/tests/test_pages.py review/tests/test_styleguide.py review/tests/test_bible.py
git commit -m "rebuild(history): in effect once, kinds as text, a back link, record ids behind a switch (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 3: History's Revert with a toast and Undo; the U fallback

**Files:**
- Modify: `review/src/fleet_review/static/history.js` (the placeholder from Task 2)
- Modify: `review/src/fleet_review/static/review.js:372-378` (drop `revertButtons`; add the U fallback)
- Test: `review/tests/test_pages.py` (static checks), `review/tools/browser-check.mjs:405-410` (behaviour)

**Interfaces:**
- Consumes: Task 1's `POST /api/correction/{id}/undo`; Task 2's `#history-tables`, `section.history[data-target]`,
  `[data-revert][data-back]`, `#show-ids`; `review.js` globals `post(url, body)` (throws `Error(detail)` on non-2xx)
  and `toast(message, error, undo)`.
- Produces: the U fallback for every page without its own U (Task 5's names toast uses it).

- [ ] **Step 1: Write the failing checks.** In `test_pages.py`:

```python
def test_history_page_loads_its_script_and_review_js_no_longer_reloads_on_revert(store):
    from fleet_review.pages import asset, asset_url

    store.add("ch1-s001", "border.start", "set", 270.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert asset_url("history.js") in html
    js = asset("history.js").decode()
    assert "/undo`" in js and "location.reload" not in js
    review = asset("review.js").decode()
    assert "revertButtons" not in review
    # U is a fallback: a page's own U handler (queue, chapter, listen, pass 2) prevents the default and wins
    assert "e.defaultPrevented" in review and 'querySelector("#toast.show .undo")' in review
```

In `browser-check.mjs`, after the two History checks at lines 409-410 (`check("History groups by border", …)` and
`check("History offers Revert once per border in effect", …)`), add:

```js
  // History (ADR 0093): Revert redraws without a reload, the toast says which value is back; U undoes it by a copy
  await b.js("window.__kept = 1; true");
  const rowsBefore = await b.js("document.querySelectorAll('.history tbody tr').length");
  await click(b, ".history [data-revert]");
  const reverted = await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  const said = await b.js("document.getElementById('toast').textContent");
  check("History's Revert redraws without a reload and says which value is back",
        reverted && await b.js("window.__kept === 1") && /^(Start|End) is .+ again\.\s*Undo$/.test(said), said);
  check("the revert is a new row and the reverted row says so",
        await b.js("document.querySelectorAll('.history tbody tr').length") === rowsBefore + 1
          && await b.js("!!document.querySelector('.history tr.reverted')"), "rows");
  await tap("u");
  check("U undoes the revert with a copy row, without a reload",
        await b.until("document.querySelectorAll('[data-revert]').length === 2 && /Undone\\./.test(document.getElementById('toast').textContent)", 5000)
          && await b.js("document.querySelectorAll('.history tbody tr').length") === rowsBefore + 2
          && await b.js("window.__kept === 1"), await b.js("document.getElementById('toast').textContent"));
  check("record ids stay hidden until Show record ids",
        await b.js("document.querySelector('.history td.id').getBoundingClientRect().width < 1"), "hidden");
  await click(b, "#show-ids");
  check("Show record ids shows them", await b.js("document.querySelector('.history td.id').getBoundingClientRect().width > 20"), "shown");
  check("the way back is a link above the tables", await b.js(`(() => { const a = document.querySelector('main a.back');
    return !!a && a.getAttribute('href') === '/scene/d1-s006'
      && !!(a.compareDocumentPosition(document.getElementById('history-tables')) & Node.DOCUMENT_POSITION_FOLLOWING); })()`), "back");
```

(`tap` is the file's helper at line 77; `click` and `b.until` come from `cdp.mjs`, imported at line 6.) The existing
History-of-the-skip check (lines 572-578) clicks `[data-revert]` and then reads `/api/queue`; it keeps working because
Revert still posts `/revert`.

- [ ] **Step 2: Run the pytest red**

Run: `cd review && uv run pytest tests/test_pages.py -q -k "loads_its_script"`
Expected: FAIL (`/undo\`` not in the placeholder, `revertButtons` still in review.js, no `e.defaultPrevented`).

- [ ] **Step 3: Write `history.js`:**

```js
// History (ADR 0093): Revert acts, then confirms. The tables redraw from a fresh GET (no reload), the toast says which
// value is back (the server wrote it on the button) and carries Undo: POST /api/correction/{id}/undo, a copy of the
// reverted row. Record ids show only while "Show record ids" is ticked; a view setting, not remembered.
"use strict";
(function () {
  const tables = document.getElementById("history-tables");
  if (!tables) return;
  async function redraw(target) {
    const r = await fetch(location.pathname, { cache: "no-store" });
    const fresh = new DOMParser().parseFromString(await r.text(), "text/html").getElementById("history-tables");
    if (fresh) tables.replaceChildren(...fresh.childNodes);
    // the clicked button is gone: the focus goes to its section's Revert, else its heading
    const sec = [...tables.querySelectorAll("section.history")].find(s => s.dataset.target === target);
    if (sec) (sec.querySelector("[data-revert]") || sec.querySelector("h2")).focus();
  }
  async function undo(id, target) {
    try {
      await post(`/api/correction/${encodeURIComponent(id)}/undo`);
      await redraw(target);
      toast("Undone.");
    } catch (e) {
      toast(e.message, true);
      redraw(target).catch(() => {});
    }
  }
  let busy = false; // one Revert at a time: a double click must not meet its own "already reverted"
  tables.addEventListener("click", async e => {
    const b = e.target.closest("[data-revert]");
    if (!b || busy) return;
    busy = true;
    const target = b.closest("section.history").dataset.target, said = b.dataset.back;
    try {
      const r = await post(`/api/correction/${encodeURIComponent(b.dataset.revert)}/revert`);
      await redraw(target);
      toast(said, false, () => undo(r.recorded[0], target));
    } catch (err) {
      toast(err.message, true);
    } finally {
      busy = false;
    }
  });
  const ids = document.getElementById("show-ids");
  if (ids) ids.addEventListener("change", () => document.querySelector("main").classList.toggle("show-ids", ids.checked));
})();
```

- [ ] **Step 4: `review.js`.** Delete `function revertButtons() { … }` (lines 372-376, with its comment about not
  naming it "history") and change the last line (378) from `borders(); card(); revertButtons();` to
  `borders(); card();`. Append the U fallback:

```js
// U presses the visible toast's Undo (ADR 0093 "The toast with Undo"), ignored while typing or with a modifier. A
// fallback: on `window` in the bubble phase, it runs after every page's own `document` handler (queue, chapter,
// listen, pass 2), and one that acted called preventDefault, so U never presses two Undos.
window.addEventListener("keydown", e => {
  if (e.defaultPrevented || e.key !== "u" || e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
  const t = e.target;
  if (t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement
      || (t instanceof HTMLElement && t.isContentEditable)) return;
  const u = document.querySelector("#toast.show .undo");
  if (u) { e.preventDefault(); u.click(); }
});
```

- [ ] **Step 5: Run green**

Run: `cd review && uv run pytest tests/test_pages.py -q` then `node review/tools/js-check.mjs`
Expected: pass; js-check summary `# fail 0`.

- [ ] **Step 6: Browser check** (alone; nothing else running a browser)

Run: `set -o pipefail; node review/tools/browser-check.mjs 2>&1 | tail -40`
Expected: every line `PASS`, including the five new History lines and "History's Revert of the skip brings the
leftover back"; the queue's U checks (`tap("u")` at lines 80, 149 and 368) still pass with the fallback.

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/static/history.js review/src/fleet_review/static/review.js review/tests/test_pages.py review/tools/browser-check.mjs
git commit -m "rebuild(history): Revert answers with a toast and Undo, U on every page (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 4: Names markup: pressed segments, no consequence lines, the hidden facts

**Files:**
- Modify: `review/src/fleet_review/namecands.py` (`check_reason` 235-237, new `at_label` near `where` 270, `_usable`
  324-332, `page_rows` 423, `describe_change` 508-530)
- Modify: `review/src/fleet_review/pages.py` (the names code is unchanged since `ee19780` but sits 40 lines higher:
  `_moment` 1714-1757, `_usable_cell` 1832-1866 (the waiting branch 1854-1858), `_row_detail` 1867-1910 (the two
  `saves now` spans at 1875/1880), `_answers` 1951-1958, `_card_step` 1961-2045, `_names_rail` 2087-2145 (`How names
  work` fold at 2136), `names_page` 2146-2265 (`Click a name to open it.` at 2230))
- No `styleguide.py` change: D5 (with `.ncard button.ans.p`) was deleted whole by the chapter rebuild (`77281da`).
- Test: `review/tests/test_names_card.py`, `test_names_table.py`, `test_names_app.py`, `test_namecands.py`,
  `test_names_groups.py`, `test_undecided_save.py` (all unchanged since `ee19780`: their line numbers below hold)

**Interfaces:**
- Produces (Task 5 relies on these): card answers for steps `kind` and `case` as
  `<div class=seg role=group aria-label=… data-decision>` of `<button type=button class=ans data-answer=… aria-pressed=…>`,
  the pressed one with `data-saved`; Keep's reason `<span class=reason id=card-box-why hidden></span>` right after
  it; an open row's decide block `<span class=reason id='{rid}-save-why'>No changes</span><span class=dirty hidden>Not saved</span>`;
  `#names-undo` with `data-said='{last_text}'`; `namecands.at_label(chapter, scene, event, t) -> str`.

- [ ] **Step 1: Write the failing tests.** In `test_names_card.py` replace the body of
  `test_step_one_lights_the_current_kind_and_says_why` (lines 33-37) with:

```python
kind = _step(_card(client.get("/names").text), "kind")
assert (
    "<div class=seg role=group aria-label='Name or label' data-decision>"
    "<button type=button class=ans data-answer=name aria-pressed=true data-saved>A name: hide it until it's "
    "revealed</button><button type=button class=ans data-answer=role aria-pressed=false>A label: show it "
    "from the start</button></div>"
) in kind
assert "Why we ask: names stay hidden until a line reveals them" in kind
assert "Each answer saves" not in kind and "Now: a name" not in kind and "btn ans p" not in kind
```

and add:

```python
def test_every_pressed_card_answer_is_marked_saved(client):  # noqa: F811
    # ADR 0091 rule 4 / design-check rule 5: a pressed option in a decision group is a saved answer, never a preset
    card = _card(client.get("/names").text)
    groups = re.findall(r"<div class=seg role=group[^>]*data-decision>(.*?)</div>", card)
    assert groups
    for g in groups:
        for b in re.findall(r"<button[^>]*>", g):
            assert ("aria-pressed=true" in b) == ("data-saved" in b), b


def test_the_box_step_keeps_no_consequence_line(client):  # noqa: F811
    box = _step(_card(client.get("/names").text), "box")
    assert (
        "data-answer=box>Keep &ldquo;Pell&rdquo;</button><span class=reason id=card-box-why hidden></span>"
        in box
    )
    assert "Enter does the same" not in box
```

(add `import re` at the top). Further edits in `test_names_card.py`:
- line 62: `"data-answer=no aria-pressed=true data-saved>No, any spelling</button>" in case`;
- line 69: replace the asserted string with the one in `test_the_box_step_keeps_no_consequence_line`;
- line 99: `"data-answer=yes aria-pressed=true data-saved>" in _step(`;
- line 153: `assert "<span>3 need a look</span>" in head and "speakers" not in head` (the pill alone says
  "1 to decide").

In `test_names_table.py` line 62: expect
`f"Save changes</button><span class=reason id='{rid}-save-why'>No changes</span><span class=dirty hidden>Not saved</span>"`,
and line 35: `"needs a look</span><span class=why>moment moved"`. In `test_names_app.py`: line 575 `"moment moved" in page`;
line 816 the same decide-block string as a regex
(`r"Save changes</button><span class=reason id='\1-save-why'>No changes</span><span class=dirty hidden>Not saved</span>"`);
line 824 becomes `assert "Rewrites the names.json" not in pell and "nothing is rewritten" not in pell`; line 849
becomes `assert "How names work" not in rail and "<summary>Chapter files</summary>" in rail and "<summary>Settings</summary>" in rail`;
lines 727/731 (the moment's where-line) become `"e01_007_001" not in wren.split("class=where>")[1].split("<")[0]`-style
checks replaced by: `assert "ch1-s002 at " in wren and "line 4" not in wren` and
`assert "ch4 · e04_012_001" in wren and "line 30" not in wren`. Add, in `test_names_app.py`:

```python
def test_names_header_says_only_what_to_act_on(client):  # noqa: F811
    page = client.get("/names").text
    head = page[: page.index("<div class=work>")]
    assert (
        "<p class=kick>Whole game</p>" in head and "captured" not in head and "speaker" not in head
    )
    assert "last change" not in head
    assert "<details class=how><summary>How this page works</summary>" in page
    assert "Click a name to open it" not in page and "saves now" not in page


def test_the_rail_undo_carries_what_it_undoes(client):  # noqa: F811
    _post(
        client, {"action": "kind", "speaker": "Pell", "kind": "role"}
    )  # use the file's _post body form
    rail = client.get("/names").text.split("class=rail")[1]
    assert re.search(r"id=names-undo data-id='\d+' data-said='Pell: label'", rail)
```

(Check `_post`'s signature in `test_names_app.py` before writing the call; it is the helper the other names tests use
to POST `/api/names` with a fresh `based_on`. Adjust the body keys to what `names.apply` reads for `kind`.)

In `test_namecands.py`: line 197 `== "moment moved"`; lines 223/227 the decide text uses `at_label`:
`assert re.fullmatch(r"Wren: known from ch1-s003 at \d+:\d\d", <same call>)` and
`== "Wren: known from e09_001"` for the line not in the table. Add:

```python
@pytest.mark.parametrize(
    ("args", "text"),
    [
        (("d1", "d1-s001", "e01_001", 3.4), "d1-s001 at 0:03"),
        (("d1", "d1-s001", "e01_001", None), "d1-s001"),
        (("ch4", None, "e04_012_001", None), "ch4 · e04_012_001"),
        ((None, None, "e9", None), "no chapter · e9"),
    ],
)
def test_at_label_has_no_line_numbers(args, text):
    assert namecands.at_label(*args) == text
```

In `test_names_groups.py` line 93, the expected usable text becomes `"no chapter · e9 (approximate)"` if that case
reads `usable`; if it reads `reveal`, leave it (Ruling 8). `test_undecided_save.py:76` is unchanged (the when-step
keeps `.btn ans p`).

- [ ] **Step 2: Run them red**

Run: `cd review && uv run pytest tests/test_names_card.py tests/test_names_table.py tests/test_names_app.py tests/test_namecands.py tests/test_names_groups.py -q`
Expected: FAIL on the new markup and texts.

- [ ] **Step 3: `namecands.py`.** Add `from .leftovers import clock as mmss` to the imports (leftovers imports only
  `state` and `store`: no cycle). In `check_reason` return `"moment moved"` for `decided_by == "migrated"`. Add after
  `where`:

```python
def at_label(chapter: str | None, scene: str | None, event: str, t: float | None) -> str:
    """A moment as a person reads it (ADR 0093 Names 6): `d1-s001 at 0:03` once captured and timed, else the scene
    alone, else the chapter and event (`ch4 · e04_012_001`). No line numbers."""
    if scene and t is not None:
        return f"{scene} at {mmss(t)}"
    if scene:
        return scene
    return f"{chapter or 'no chapter'} · {event}"


def _when(row: dict, at: dict) -> str:
    """Usable from for a decided name: `_reveal` in at_label's words (the bible card keeps `reveal`)."""
    k = row["known_from"]
    ln = at.get((k["event"], k["order"]))
    if ln is None:
        return at_label(names.chapter_of_event(k["event"], {}), None, k["event"], None)
    return at_label(ln.chapter, ln.scene, ln.event, ln.t) + (
        " (approximate)" if ln.approximate else ""
    )
```

Change `_usable(row, group, reveal)` to `_usable(row, group, at)` with the last line `return _when(row, at)`, and in
`page_rows` pass `"usable": _usable(r, group, at)`. In `describe_change`: the decide branch's `at` becomes
`at_label(ln.chapter, ln.scene, ln.event, ln.t) if ln else str(k.get("event"))`; the kind branch returns
`f"{who}: {'label' if change.get('kind') == 'role' else 'name'}"`.

- [ ] **Step 4: `pages.py`, the card.** Replace `_answers` with two helpers:

```python
def _answers(*buttons: tuple[str, str, bool]) -> str:
    """Step 4's actions (data-answer, label HTML, lit): each one posts; the lit one is the step's primary."""
    out = "".join(
        f"<button type=button class='btn ans{' p' if lit else ''}' data-answer={a}>{label}</button>"
        for a, label, lit in buttons
    )
    return f"<div class=acts>{out}</div>"


def _seg(label: str, *buttons: tuple[str, str, bool]) -> str:
    """A step's answers as one segmented choice (ADR 0093 Names 1): the row's current value pressed, and marked saved:
    it comes from the names record, never a pre-selection (ADR 0091 rule 4)."""
    out = "".join(
        f"<button type=button class=ans data-answer={a} aria-pressed={'true' if on else 'false'}"
        f"{' data-saved' if on else ''}>{text}</button>"
        for a, text, on in buttons
    )
    return f"<div class=seg role=group aria-label='{esc(label)}' data-decision>{out}</div>"
```

In `_card_step`: the kind step ends with
`+ _seg("Name or label", ("name", "A name: hide it until it's revealed", row["kind"] == "name"), ("role", "A label: show it from the start", row["kind"] == "role"))`
(drop `now` and the `note=`); the case step uses
`_seg("Capital only", ("yes", f"Yes, capital &ldquo;{name}&rdquo; only", row["exact_case"]), ("no", "No, any spelling", not row["exact_case"]))`;
the box step's acts become
`"<div class=acts><button type=button class='btn p ans' data-answer=box>Keep &ldquo;{box}&rdquo;</button><span class=reason id=card-box-why hidden></span></div>"`;
the spellings acts become `"<div class=acts><button type=button class='btn ans' data-answer=forms>Save spellings</button></div>"`.

- [ ] **Step 5: `pages.py`, the table and the page.**
  - `_moment`: `at = _nc().at_label(c["chapter"], c["scene"], c["event"], c["t"])` and, in the frame branch,
    `when = at` (drop the `scene · clock` form and the `tail`).
  - `_row_detail`: drop both `<span class=reason>saves now</span>`, the `files`/`hint` lines and the trailing
    `<p class=hint>{esc(hint)}</p>`; the decide block becomes
    `f"Save changes</button><span class=reason id='{rid}-save-why'>No changes</span><span class=dirty hidden>Not saved</span>"`.
  - `_usable_cell`: `links.append("<button type=button class='btn unwait'>Decide now</button>")`.
  - `_names_rail`: the Chapter files block becomes `rail += fold("Chapter files", f"<ul class='todo files'>{files}</ul><p class=hint>Only captured chapters get a file. A moved moment makes their pass 2 drafts stale.</p>")`;
    Last change goes before it, with `f"<button type=button class=btn id=names-undo data-id='{last.id}' data-said='{esc(model.get('last_text') or '')}'>Undo</button>"`;
    delete `rail += fold("How names work", NAMES_HOW)`.
    Final rail order: To do, Problems (when any), Last change, Chapter files, Settings.
  - `names_page`: delete `"<p class=hint>Click a name to open it.</p>"`; `bits = [count(counts["check"], "needs a look", "need a look")] if counts["check"] else []`
    plus the waiting bit when non-zero (empty summary when both are zero), no speaker count, no "to decide", no "last change"; `frame(kicker="Whole game", …, how=NAMES_HOW)`.

- [ ] **Step 6: Drift: nothing.** D5 is already gone (`test_styleguide.py:396` asserts `"D5" not in pages_of`). With
  it gone nothing excuses the card's lit `button.ans.p` any more, which is one more reason Step 4 turns the kind and
  case answers into segments.

- [ ] **Step 7: Run green**

Run: `cd review && uv run pytest tests/test_names_card.py tests/test_names_table.py tests/test_names_app.py tests/test_namecands.py tests/test_names_groups.py tests/test_undecided_save.py tests/test_names_waiting.py tests/test_names_counts.py tests/test_bible.py tests/test_styleguide.py -q`
Expected: all pass (`test_bible.py` proves the bible card's `reveal` text is unchanged).

- [ ] **Step 8: Commit**

```bash
git add review/src/fleet_review/namecands.py review/src/fleet_review/pages.py review/tests/
git commit -m "rebuild(names): saved answers as pressed segments, no consequence lines, short moments (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 5: Names behaviour: "Not saved" only when true, the toast with Undo, one accent and one primary

**Files:**
- Modify: `review/src/fleet_review/static/names-plan.js` (`dirtyText` 47 → `saveLine`; new `loadToast` near `onLoad`
  177; export list 180)
- Modify: `review/src/fleet_review/static/names.js` (box hint 177-191, `openRow`/`closeRow` 241-256, `updateSave`
  273-283, Undo 328-333, on load 350-356)
  (`names-plan.js`, `names.js` and `names-check.mjs` are unchanged since `ee19780`: their line numbers hold)
- Modify: `review/src/fleet_review/static/review.css` (names rules: `.nrow.open[data-group='card']` 1723,
  `.decide .reason.dirty` 1771, `.ncard .acts.first` 1807)
- Modify: `review/tools/design-rules.mjs:35-37` (the comment and the `border-top-color` accent allow, which today is
  `".btn.p, button.p, .card-rule.needs, .work:not(:has(.nrow.open)) > .ncard"`), `review/tools/js-check.mjs` (the
  `dirtyText` asserts at 1002-1004 inside the `dirtyCount` test, and the colour test at 1332-1339),
  `review/tools/names-check.mjs`
- Modify: `review/src/fleet_review/styleguide.py` (delete A15)

**Interfaces:**
- Consumes: Task 4's markup (see its Produces); Task 3's U fallback (`names.js` has no U of its own);
  `toast(message, error, undo)`.
- Produces: `NamesPlan.saveLine(n: number, blank: boolean) -> {reason: string|null, dirty: boolean}`;
  `NamesPlan.loadToast(note: string|null, said: string) -> {message, error, undo} | null`.

- [ ] **Step 1: Write the failing js-check tests.** Delete the three `NP.dirtyText(…)` asserts (js-check 1002-1004)
  from their test and add these two tests right after that test's closing `});` (1005):

```js
test("names: the open row's line says No changes while Save is off, Not saved only when true", () => {
  assert.deepEqual(plain(NP.saveLine(0, false)), { reason: "No changes", dirty: false });
  assert.deepEqual(plain(NP.saveLine(2, false)), { reason: null, dirty: true });
  assert.deepEqual(plain(NP.saveLine(1, true)), { reason: "Type what the text box shows", dirty: true });
  assert.deepEqual(plain(NP.saveLine(0, true)), { reason: "Type what the text box shows", dirty: false });
  assert.equal(NP.dirtyText, undefined);
});
test("names: a saved reload's toast carries Undo; any other note never does", () => {
  assert.deepEqual(plain(NP.loadToast("Saved", "Pell: label")), { message: "Saved. Pell: label", error: false, undo: true });
  assert.deepEqual(plain(NP.loadToast(NP.NOTES.waited, "Pell: waiting for later lines")),
                   { message: NP.NOTES.waited, error: false, undo: true });
  assert.deepEqual(plain(NP.loadToast("Saved", "")), { message: "Saved", error: false, undo: false });
  for (const n of [NP.NOTES.undone, NP.NOTES.rewritten])
    assert.deepEqual(plain(NP.loadToast(n, "Pell: label")), { message: n, error: false, undo: false });
  for (const n of [NP.NOTES.stale, NP.NOTES.staleUndo, `${NP.NOTES.unsure} (x)`])
    assert.deepEqual(plain(NP.loadToast(n, "Pell: label")), { message: n, error: true, undo: false });
  assert.equal(NP.loadToast(null, "Pell: label"), null);
});
```

Replace the colour test at 1332-1339 (`test("colour: the accent top rule admits the next-step card (.ncard, no row
open), not another card", …)`) with:

```js
test("colour: one accent rule on the names page: the card while no row is open, else an open row still to decide", () => {
  // ADR 0093 Names 2: with a row open the card's rule turns ink and the open to-decide row holds the accent
  const rule = DR.COLOUR_RULES.find(r => r.token === "accent" && r.props.includes("border-top-color"));
  const parts = rule.allow.split(/,\s*(?![^(]*\))/);
  const cards = parts.filter(p => /card|nrow|entity/.test(p));
  assert.deepStrictEqual(cards, [".card-rule.needs", ".work:not(:has(.nrow.open)) > .ncard", ".nrow.open[data-group='card']"]);
});
```

- [ ] **Step 2: Run them red**

Run: `node --test-name-pattern="names:|colour: one accent" review/tools/js-check.mjs`
Expected: FAIL (`NP.saveLine is not a function`, the allow list).

- [ ] **Step 3: `names-plan.js`.** Replace `dirtyText` with:

```js
  // An open row's line beside Save (ADR 0093 Names 4): the disabled Save's reason ("No changes", or the blank box),
  // and "Not saved" only while something differs from the server.
  const saveLine = (n, blank) => ({ reason: blank ? BOX_REASON : n === 0 ? "No changes" : null, dirty: n > 0 });
```

(define it after `BOX_REASON`). After `onLoad` add:

```js
  // The toast after a reload (ADR 0093): a save says what it saved, from the rail's Last change, with Undo (the rail's
  // revert). A refused, unsure, undone or rewritten reload never carries Undo: it would revert some other change.
  function loadToast(note, said) {
    const l = onLoad(note);
    if (!l.note) return null;
    if (l.error) return { message: l.note, error: true, undo: false };
    const undoable = (l.note === NOTES.saved || l.note === NOTES.waited) && !!said;
    const message = undoable && l.note === NOTES.saved ? `Saved. ${said}` : l.note;
    return { message, error: false, undo: undoable };
  }
```

Export `saveLine` and `loadToast` in `root.NamesPlan`; drop `dirtyText`.

- [ ] **Step 4: `names.js`.**
  - Box hint (177-191): `const hint = $("#card-box-why", card);` and in the input handler
    `hint.textContent = blank ? P.BOX_REASON : ""; hint.hidden = !blank;` plus
    `if (blank) keepBtn.setAttribute("aria-describedby", "card-box-why"); else keepBtn.removeAttribute("aria-describedby");`
    (remove `hintWas`).
  - `updateSave` (273-283):

```js
  function updateSave(a) {
    const n = P.dirtyCount(held(a), now(a));
    const box = $("input.box", a), blank = P.boxBlank(box.value), was = $("p.changed", a);
    const save = $("button.save-edit", a), why = $(".decide .reason", a), dirty = $(".decide .dirty", a);
    if (!busy) save.disabled = P.saveBlocked(n, blank);
    const line = P.saveLine(n, blank);
    // rule 3 (ADR 0091): a reason only while Save is disabled; "Not saved" only when it is true (ADR 0093 Names 4)
    why.textContent = line.reason || "";
    why.hidden = !save.disabled || !line.reason;
    dirty.hidden = !line.dirty;
    if (save.disabled && line.reason) save.setAttribute("aria-describedby", why.id); else save.removeAttribute("aria-describedby");
    was.textContent = `Changed from “${box.defaultValue}”.`;
    was.hidden = box.value.trim() === box.defaultValue.trim();
  }
```

  - One primary (after `toggle`):

```js
  // one primary (ADR 0093 Names 1-2): while a table row is open its Save changes is the page's one accent fill, so the
  // card's lit buttons (Keep, From this line, Not in the lines loaded yet) step down, and take it back on close
  const cardPrimaries = card ? [...card.querySelectorAll("button.p")] : [];
  const syncPrimary = () => {
    const open = !!list.querySelector("article.nrow.open");
    for (const b of cardPrimaries) b.classList.toggle("p", !open);
  };
```

    and call `syncPrimary()` at the end of `closeRow` and `openRow`.
  - Undo: turn the rail handler into `async function runUndo() { … }` (same body) and
    `if (undo) undo.addEventListener("click", runUndo);`.
  - On load (353-356):

```js
  const note = sessionStorage.getItem(NOTE);
  sessionStorage.removeItem(NOTE);
  const load = P.onLoad(note);
  openHash(load.focus); // after a save's reload the reopened row, or the card's question, takes the focus (review M2)
  const said = P.loadToast(note, undo ? undo.dataset.said : "");
  if (said) toast(said.message, said.error, said.undo && undo ? runUndo : null);
```

- [ ] **Step 5: CSS and the colour rule.** In `review.css`: after `.nrow.open[data-group='card'] { … }` add
  `.work:has(.nrow.open) > .ncard { border-top-color: var(--ink); }  /* one accent rule (ADR 0093 Names 2) */`;
  replace `.decide .reason.dirty { color: var(--ink-soft); }` with `.decide .dirty { flex-basis: auto; }`;
  add `.ncard .seg { margin: 0 0 0.2rem; }` after `.ncard .acts.first` (1807). In `design-rules.mjs` line 37 the
  allow becomes `".btn.p, button.p, .card-rule.needs, .work:not(:has(.nrow.open)) > .ncard, .nrow.open[data-group='card']"`
  and the comment above it (35-36, which today ends "(with a row open its rule should be ink: drift A15)"):
  `// the work card that holds the next action: a card marked needs, the names card while no table row is open, else
  the open row still to decide (ADR 0093 Names 2)`. In `styleguide.py` delete the A15 entry (lines 686-694, the
  last in `DRIFT`).

- [ ] **Step 6: Run the pure checks green**

Run: `node review/tools/js-check.mjs 2>&1 | tail -5` (with `set -o pipefail`) and
`cd review && uv run pytest tests/test_styleguide.py tests/test_js.py tests/test_pages.py -q`
Expected: js-check `# fail 0`; pytest all pass (`test_pages.py:927` still finds `P.onLoad(` and `P.hashId(`).

- [ ] **Step 7: `names-check.mjs`.** Edits (line numbers hold at `dfeaf95`; the file is unchanged since `ee19780`):
  - 57: `const lit = () => b.js(\`[...document.querySelectorAll(${q(STEP + " button.ans[aria-pressed=true]")})].map(x => x.dataset.answer).join()\`);`
  - after 91, add:

```js
  check("the lit answer is a saved pressed segment, never the accent",
        await b.js(`(() => { const x = document.querySelector(${q(STEP + " .seg[data-decision] button[aria-pressed=true]")});
          return !!x && x.hasAttribute("data-saved") && !x.classList.contains("p"); })()`), "pressed");
  // one accent rule (ADR 0093 Names 2): a row still to decide opens; the card's rule turns ink, the row holds the accent
  const topOf = sel => b.js(`getComputedStyle(document.querySelector(${q(sel)})).borderTopColor`);
  const accentRgb = await b.js(`(() => { const p = document.createElement("span"); p.style.color = "var(--accent)";
    document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; })()`);
  check("with no row open the card holds the accent rule", await topOf("#card") === accentRgb, await topOf("#card"));
  await click(b, `${row("Wren")} .open-row`);
  check("with a to-decide row open the card's rule is ink and the row holds the accent",
        await topOf("#card") !== accentRgb && await topOf(row("Wren")) === accentRgb, `${await topOf("#card")} ${await topOf(row("Wren"))}`);
  await click(b, `${row("Wren")} .open-row`);
  check("closing the row gives the card its accent back", await topOf("#card") === accentRgb, await topOf("#card"));
```

  - 194: `check("the save says what it saved, with Undo", /^Saved\. Wren: known from \S+ at \d+:\d\d\s*Undo$/.test(await toastText()) && await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());`
  - 220: `dirty = \`${row("Wren")} .decide .dirty\`, why = \`${row("Wren")} .decide .reason\``; every later
    `q(dirty)` that reads the reason ("No changes", "Type what the text box shows", the aria-describedby link at 222)
    reads `q(why)` instead.
  - 225-226: `check("a clean row's Save is disabled with No changes beside it and no Not saved", … textContent of why === "No changes" && await b.js(\`document.querySelector(${q(dirty)}).hidden\`), "clean");`
  - 228: `check("an edit shows Not saved and hides the reason", await b.js(\`!document.querySelector(${q(dirty)}).hidden\`) && await b.js(\`document.querySelector(${q(why)}).hidden\`) && …the existing enabled/changed parts…, …);`
  - 231 title: `"an enabled Save links no reason"`.
  - 252-255: read `q(why)` for "No changes" and add `&& await b.js(\`document.querySelector(${q(dirty)}).hidden\`)`.
  - 271/275: `const out = { disabled: sv.disabled, dirty: !a.querySelector(".decide .dirty").hidden };` and expect
    `JSON.stringify({ disabled: false, dirty: true })`.
  - 281-284: replace the `#names-undo` click with the toast's Undo via U:
    `await arm(); await press(b, "u");` and keep the "Undo brings the old box back" check; add before it
    `check("the row's save toast carries Undo", await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());`
    (the page has just reloaded after Save changes; the focus is on the row's opener, not a field, so U is not typed).
  - 308: `check("back to undecided shows Not saved", await b.js(\`!document.querySelector(${q(row("Wren") + " .decide .dirty")}).hidden\`), "dirty");`
  - 128-130 (blank box): the reason is now `#card-box-why`; keep `nextElementSibling` (it is that span) and add
    `&& await b.js(\`document.querySelector(${q(keepSel)}).getAttribute("aria-describedby") === "card-box-why"\`)`.

- [ ] **Step 8: Browser checks** (alone, one after the other)

Run: `set -o pipefail; node review/tools/names-check.mjs 2>&1 | tail -60`
Expected: every line `PASS`, "no script errors on the page" included.
Run: `set -o pipefail; node review/tools/design-check.mjs 2>&1 | tail -30`
Expected: no FAIL and no stale drift case; A15, D10, D19 gone from the report; `/names` (open row) and
`/history/d1-s003` clean (design-check's page list has both, lines 41 and 43).

- [ ] **Step 9: Mutation check on the toast rule**

Run (repo root): `uv run --no-project scripts/mutate.py review/src/fleet_review/static/names-plan.js "(l.note === NOTES.saved || l.note === NOTES.waited) && !!said" "!!said" --pkg review -- tests/test_js.py -q`
Expected: `CAUGHT` (test_js runs js-check).

- [ ] **Step 10: Commit**

```bash
git add review/src/fleet_review/static/names-plan.js review/src/fleet_review/static/names.js review/src/fleet_review/static/review.css review/src/fleet_review/styleguide.py review/tools/design-rules.mjs review/tools/js-check.mjs review/tools/names-check.mjs
git commit -m "rebuild(names): Not saved only when true, a toast with Undo, one accent rule and one primary (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 6: The chapter panel's line rows show the line's script text (maintainer: yes, 2026-12-07)

The scene panel on `/chapter/{chapter}` lists its lines as `0:37 Line 6` because ADR 0051 kept the payload text-free.
The maintainer said yes to showing the dialogue there. The chapter board shows each row as time, the script text
(one line, cut with an ellipsis) and "weak match"; this task follows it. The data class is `derived` text served only by
the local fleet-review app, as the listening room and pass 2 already do. The source is the same: the script table
read through `listen.table_rows` (`--table`), keyed by event id and order. Heard text stays one line per request.

**Files:**
- Modify: `review/src/fleet_review/chapter.py` (module docstring 1-8; `chapter_payload` 139-191: a `texts` keyword,
  `lines[].text`)
- Modify: `review/src/fleet_review/app.py:1504-1520` (`api_chapter` builds `texts` from `listen.table_rows`;
  `chapter.py` cannot import `listen`, because `listen.py:21` imports `chapter`)
- Modify: `review/src/fleet_review/static/chapter.js` (header comment 1-4; the scene panel's rows 317-327)
- Modify: `review/src/fleet_review/static/review.css` (after `.plines .w { … }` at 935)
- Modify: `docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md` (lines 7-8, the 0051 amendment; one
  Trade-offs row after line 70)
- Test: `review/tests/test_chapter.py` (docstring line 1; `test_chapter_payload_has_the_contract_shape_and_no_text`
  92-110; one new test), `review/tools/chapter-check.mjs` (after the "Lines N counts" check, 157-159)

**Interfaces:**
- Consumes: `listen.table_rows(table, events) -> list[dict] | None` (rows with `scene` = event id, `order`, `text`).
- Produces: `chapter_payload(…, texts: dict[tuple[str, int], str] | None = None)`; each payload line gains
  `text: str | null` (null without `--table`, or for a line the table lacks).
- `test_pages.py:598-603` already fails if `chapter.js` uses `innerHTML`, `outerHTML`, `insertAdjacentHTML` or
  `document.write`; the text goes in through `el()` (`chapter.js:50-55`, `textContent`).

- [ ] **Step 1: Write the failing pytest.** In `review/tests/test_chapter.py`, line 1 becomes

```python
"""The chapter view (ADR 0051, 0093). Invented lines only. "SECRET heard" and "SECRET wrong scene" mark text that must
never reach the chapter payload; the script text does since ADR 0093 (the scene panel lists it)."""
```

and replace `test_chapter_payload_has_the_contract_shape_and_no_text` (92-110) with:

```python
def test_chapter_payload_has_the_contract_shape_and_the_script_text(make_client, data):
    # ADR 0093 amends 0051 (maintainer, 2026-12-07): the scene panel lists each line's script text, so the payload
    # carries it, matched on event and order; heard text stays one line per request
    write_run(data)
    r = make_client(write_table(data / "table")).get("/api/chapter/ch1")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {
        "chapter", "duration", "scenes", "lines", "choices", "acceptance", "notes",
        "leftovers", "skipped",
    }  # fmt: skip
    assert body["leftovers"] == [] and body["skipped"] == []
    assert body["chapter"] == "ch1" and body["duration"] == 50.0 and body["notes"] == []
    assert [s["scene"] for s in body["scenes"]] == ["ch1-s001", "ch1-s002", "ch1-s003"]
    assert set(body["scenes"][1]) == {
        "scene", "kind", "start", "end", "state", "reason", "confidence", "cuts", "events",
    }  # fmt: skip
    assert body["scenes"][1]["cuts"] == [15.0, 20.0]
    assert body["scenes"][1]["events"] == [{"t": 30.0, "code": "Wp__"}]
    assert [set(x) for x in body["lines"]] == [
        {"scene", "event", "order", "t", "end", "score", "text"}
    ] * 3
    assert [x["text"] for x in body["lines"]] == [
        "SECRET script seven",
        "SECRET script eight",
        None,
    ]
    assert "SECRET heard" not in r.text and "SECRET wrong scene" not in r.text


def test_chapter_payload_without_a_table_has_no_text(make_client, data):
    write_run(data)
    body = make_client().get("/api/chapter/ch1").json()
    assert [x["text"] for x in body["lines"]] == [None, None, None]
    assert "SECRET" not in json.dumps(body)
```

(Line 9 is event `e01_008_001`, which `write_table` lacks: `None`. `e01_999_001:8` is the same order in another
event: it must not leak into line 8.)

- [ ] **Step 2: Run it red**

Run: `cd review && uv run pytest tests/test_chapter.py -q -k "contract_shape or without_a_table"`
Expected: FAIL (the line key sets lack `text`; `KeyError: 'text'`).

- [ ] **Step 3: `chapter.py`.** Lines 4-5 of the module docstring become:

```python
The chapter payload carries each line's script text (ADR 0093 amends 0051, the maintainer's yes: the scene panel lists
it), never heard text. Heard text (heard.json, derived text) and the line view's script line are served one line per
request, only on the maintainer's machine. The run files are optional;
```

(keep the rest of the docstring). `chapter_payload` gains a last keyword and fills `text`:

```python
def chapter_payload(
    chapter: str,
    views: list[SceneView],
    borders_items: dict[str, QueueItem],
    run: Run,
    choices: dict[str, dict] | None = None,
    leftovers: Sequence[Leftover] = (),
    skipped: Sequence[Stretch] = (),
    extent_end: float = 0.0,
    texts: dict[tuple[str, int], str] | None = None,
) -> dict:
    """GET /api/chapter/{chapter}: ids, numbers, states and each line's script text (`texts`, keyed by event and
    order; ADR 0093), never heard text. `leftovers` and `skipped` are this chapter's (ADR 0090); `extent_end` is where
    its scenes end, so a leftover there is inside."""
```

and replace the two `lines` lines (172-173) with:

```python
    keys = ("scene", "event", "order", "t", "end", "score")
    lines = [
        {**{k: x[k] for k in keys}, "text": (texts or {}).get((x["event"], x["order"]))}
        for x in run.lines or []
    ]
```

- [ ] **Step 4: `app.py`, `api_chapter` (1504-1520).** After `ext = leftovers.extent(chapter, scenes, views)` add:

```python
        # the script table's text per line (ADR 0093), as the listening room reads it; None without --table
        rows = listen.table_rows(table, {x["event"] for x in run.lines or []})
        texts = {(r["scene"], r["order"]): r["text"] for r in rows or [] if isinstance(r.get("text"), str)}
```

and pass `texts=texts,` after `extent_end=ext[1] if ext else 0.0,` in the `chapter_payload(…)` call.

- [ ] **Step 5: Run it green**

Run: `cd review && uv run pytest tests/test_chapter.py tests/test_pages.py -q`
Expected: all pass (`test_pages.py:598-603`, the sink check, included).

- [ ] **Step 6: Write the failing chapter-check assertion.** In `review/tools/chapter-check.mjs`, after
  `check("Lines N counts the scene's lines", …)` (157-159; `accScene` is d1-s003, `same` and `P` are defined above):

```js
  // ADR 0093 (maintainer, 2026-12-07): each row reads its line's script text, here the demo's invented table
  const rowTexts = await b.js("[...document.querySelectorAll('#panel .plines .s')].map(s => s.textContent)");
  const wantTexts = P.lines.filter(l => l.scene === accScene).sort((x, y) => x.t - y.t || x.order - y.order).map(l => l.text);
  check("the scene's line rows read their script text",
        same(rowTexts, wantTexts) && same(wantTexts, ["The bridge will not hold two carts.", "Ask the ferryman for his price."]),
        JSON.stringify(rowTexts));
```

- [ ] **Step 7: Run it red** (alone; nothing else running a browser)

Run: `set -o pipefail; node review/tools/chapter-check.mjs 2>&1 | grep -E "FAIL|line rows read"`
Expected: `FAIL the scene's line rows read their script text: ["Line 6","Line 7"]` (the payload has the text now; the
panel does not show it yet).

- [ ] **Step 8: `chapter.js` and the CSS.** Header lines 3-4 become:

```js
// anchors; this file does the DOM. The payload carries each line's script text (ADR 0093), never heard text: a line's
// view fetches its script and heard text one line at a time when it opens, and every string is set with textContent,
// never parsed as markup.
```

In `renderPanel`'s rows (line 321) the middle span reads the text, the number only when there is none:

```js
      b.append(el("span", "num", clock(l.t)), el("span", "s", l.text ?? `Line ${l.order}`),
               el("span", "w", l.score < GOOD ? "weak match" : ""));
```

In `review.css`, after `.plines .w { font-size: var(--step--2); }` (935):

```css
.plines .s { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } /* one line; the line view has it all */
```

- [ ] **Step 9: Run it green** (alone)

Run: `set -o pipefail; node review/tools/chapter-check.mjs 2>&1 | tail -15`
Expected: every line `PASS`, "the scene's line rows read their script text" and "no script errors on the page"
included. Then `node review/tools/js-check.mjs` (`# fail 0`).

- [ ] **Step 10: ADR 0093.** Lines 7-8: replace

```
[0051](0051-chapter-view-and-script-table-contract.md) (the chapter view drops the acceptance row and folds the
alignment plot), [0054](0054-listening-room.md) (the room's layout and the speech-rate save),
```

with

```
[0051](0051-chapter-view-and-script-table-contract.md) (the chapter view drops the acceptance row and folds the
alignment plot; its scene panel lists each line's script text, so the chapter payload carries it: the maintainer's
yes, 2026-12-07), [0054](0054-listening-room.md) (the room's layout and the speech-rate save),
```

and add one Trade-offs row after the "Heard per tab" row (line 70):

```
| Script text in the chapter payload, for the scene panel's line rows (maintainer, 2026-12-07) | Text per click only (ADR 0051) | 0051's text-free payload: it now holds derived text, still served only by the local app | The chapter page is served beyond the maintainer's machine |
```

The ADR stays **Proposed**.

- [ ] **Step 11: Commit**

```bash
git add review/src/fleet_review/chapter.py review/src/fleet_review/app.py review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.css review/tests/test_chapter.py review/tools/chapter-check.mjs docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md
git commit -m "feat(chapter): the scene panel's lines show their script text (ADR 0093, amends 0051)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 7: Repair `capture.mjs`; add names and History at 1280/390

`node review/tools/capture.mjs [out dir]` (default `<os temp>/fleet-review-captures`; needs uv, ffmpeg and Edge)
starts `fleet-review demo` (invented data only) and writes `<name>-<light|dark>-<width>.png` plus `-full.png`. At
`dfeaf95` it dies on the chapter page: it waits for `#alignment circle.dot` (lines 55, 84, 207), which the rebuilt page
draws only while **Timing details** (`details#timing`) is open, then clicks a dot that is not there
(`TypeError: Cannot read properties of null (reading 'scrollIntoView')`). `b.until` answers `false` on a timeout
instead of throwing, so the 1440/900 loop would also shoot a page that never got ready. Every other selector it uses
still exists at `dfeaf95` (`#video`, `#listen[data-ready]`, `#script li.text button`, `#script-sec`, `figure.tile`,
`#save-review`, `article.nrow`, `.open-row`, `.sg-measure dd`, `#card img`, `[data-set=end]`, `#timeline`,
`#borders`, `#save`, `.decision video`, `#p-frame`, `#p-heard`). `/names` and `/history/d1-s003` are shot today only
at 1440/900 (the `PAGES` list, 88-91); the controller needs them at 1280/390, light and dark, and History after a
Revert with its toast.

**Files:**
- Modify: `review/tools/capture.mjs` (header 2-5; constants after 14; a helper after `seekTo` 33-37; the chapter shot
  54-58; `PAGES` 84 and the loop 98-100; `queueShots` 192-194 and its first list 203-208; a History Revert loop after
  it)

**Interfaces:**
- Consumes: Task 3 (History's Revert toast and its Undo, `#history-tables`); chapter-check's ready test
  (`chapter-check.mjs:42`: rows drawn and `#p-title` set).

- [ ] **Step 1: Run it red** (alone; nothing else running a browser)

Run: `set -o pipefail; node review/tools/capture.mjs "$(mktemp -d)" 2>&1 | tail -6`
Expected: exit 1 with `TypeError: Cannot read properties of null (reading 'scrollIntoView')` (the click on
`#alignment circle.dot[data-order='4']`).

- [ ] **Step 2: Header, constants, helper.** Lines 2-5 become:

```js
//   node review/tools/capture.mjs [out dir]     (default: <temp>/fleet-review-captures; needs uv, ffmpeg and Edge)
// Writes PNG screenshots (light and dark, the chapter view included; plus every page at 1440 and 900 px wide, named
// <page>-<light|dark>-<width>.png), a short clip of a border being fixed, as GIF and MP4, and last the queue, its list
// view, the leftover page, the leftover card, the chapter view, names (as loaded and with Wren open) and History (as
// loaded, and after a Revert with its toast) at 1280 and 390 px. A page that never gets ready stops the run.
```

After `const V = …` (14):

```js
// the chapter page has its payload: rows drawn and the panel titled (chapter-check.mjs READY)
const CHAPTER = "document.querySelectorAll('li.srow').length > 0 && !!document.getElementById('p-title')";
const WREN = "article.nrow[data-speaker='Wren']";
const WREN_OPEN = `(document.querySelector("${WREN}.open") || document.querySelector("${WREN} .open-row")?.click(),` +
  ` !!document.querySelector("${WREN}.open"))`;
```

After `seekTo` (37):

```js
// b.until answers false on a timeout: a shot of a page that never got ready is worse than none
async function waitReady(b, expr, ms = 90000) {
  if (!(await b.until(expr, ms))) throw new Error(`never ready: ${expr}`);
}
```

- [ ] **Step 3: The chapter shot (54-58).** Replace

```js
    await b.until("document.querySelectorAll('#alignment circle.dot').length > 0", 15000);
    await click(b, "#alignment circle.dot[data-order='4']"); // a weak line: the panel shows why
    await b.until("document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0" +
                  " && document.getElementById('p-heard').textContent !== 'loading…'", 60000);
```

with

```js
    await waitReady(b, CHAPTER, 15000);
    // the rebuilt page draws the alignment plot only while Timing details is open (ADR 0093)
    await b.js("document.getElementById('timing').open = true; true");
    await waitReady(b, "document.querySelectorAll('#alignment circle.dot').length > 0", 15000);
    await click(b, "#alignment circle.dot[data-order='4']"); // a weak line: the panel shows why
    await waitReady(b, "document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0" +
                       " && document.getElementById('p-heard').textContent !== 'loading…'", 60000);
```

- [ ] **Step 4: The lists.** `PAGES` line 84 becomes `["chapter-d1", "/chapter/d1", CHAPTER],`; in its loop (100)
  `await b.until(ready, 90000);` becomes `await waitReady(b, ready);`; in `queueShots` (194) the same change. The
  first `queueShots([…])` list (203-208) becomes:

```js
  await queueShots([
    ["queue", "/", "true"],
    ["queue-all", "/?view=all", "true"],
    ["leftover", left, `${V}.readyState >= 2`],
    ["chapter-d1", "/chapter/d1", CHAPTER],
    ["names", "/names", "document.querySelector('article.nrow') !== null"],
    ["names-wren", "/names", WREN_OPEN],
    ["history-d1-s003", "/history/d1-s003", "!!document.getElementById('history-tables')"],
  ]);
  // History's Revert answered by its toast (ADR 0093), then undone by the toast's Undo, so each shot starts from the
  // same rows (d1-s003's Start is the demo's confirm at 34.0 s: "Start is the machine's again.")
  for (const width of QUEUE_WIDTHS) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    for (const dark of [false, true]) {
      await b.theme(dark);
      await b.go(`${demo.base}/history/d1-s003`);
      await click(b, ".history [data-revert]");
      await waitReady(b, "!!document.querySelector('#toast.show .undo')", 10000);
      await shot(b, `history-revert-${dark ? "dark" : "light"}-${width}`);
      await b.js("document.querySelector('#toast .undo').click(); true");
      await waitReady(b, "/Undone\\./.test(document.getElementById('toast').textContent)", 10000);
    }
  }
```

(Both run before the Disagree card is resolved through the API, so d1-s003's History holds only the demo's rows.)

- [ ] **Step 5: Run it green** (alone)

Run: `OUT="$(mktemp -d)"; set -o pipefail; node review/tools/capture.mjs "$OUT" 2>&1 | tail -4; ls "$OUT" | grep -cE '^(names|names-wren|history-d1-s003|history-revert)-(light|dark)-(1280|390)\.png$'`
Expected: exit 0, the last line `fix-a-border…` then the queue shots; the count is `16`. Open
`names-wren-light-390.png`, `history-d1-s003-dark-1280.png` and `history-revert-light-390.png`: Wren's row open, the
History tables, and the toast with Undo.

- [ ] **Step 6: Commit**

```bash
git add review/tools/capture.mjs
git commit -m "fix(capture): wait for the rebuilt chapter page; names and History at 1280 and 390 px (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

## After the tasks (controller)

1. Final whole-branch review (opus), one fix wave, scoped re-review (subagent-driven-development).
2. `scripts/check.sh` once on the page branch; it must exit 0 (it runs pytest, js-check, the browser checks and
   design-check; nothing else may run a browser meanwhile).
3. Screenshots with `node review/tools/capture.mjs <out dir>` (repaired in Task 7): `names-*`, `names-wren-*`,
   `history-d1-s003-*` (ids off) and `history-revert-*` (after Revert, with the toast), light/dark, 1280/390, plus
   `chapter-d1-*` for Task 6's line text; compare with the boards; at 390 History's table scrolls inside its section,
   the When column is gone, nothing overflows the page.
4. `docs/learning-log.md`: what was built, the undo-by-copy decision and its numbers (test counts, check.sh time),
   any failure worth recording.
5. Merge: in the rebuild worktree, `git merge --no-ff feat/rebuild-names-history -m "rebuild(names-history): saved
   answers pressed, one accent, Revert with Undo by a copy row (ADR 0093)"`, then push `feat/rebuild`.
