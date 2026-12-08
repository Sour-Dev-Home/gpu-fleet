# Listening room in the design system ("The script"): implementation plan

**Read at:** `feat/rebuild` `ee1978097bbbc953155e96cc878db4251b0e0fbf` (queue, bible and borders merged; chapter and
pass 2 not yet). **Pass 2 is built and merged before this page**: rebase your reading on the `feat/rebuild` you branch
from, and do the "Pass 2 and chapter overlap" checks below before Task 1.

## Re-checked at `097a4b2` (chapter and pass 2 merged): read this before any task

These override the task text below where they differ.

**Moved references** (search by name; the numbers are only hints):
- `listen.py`: `_rate_path` 136, `write_rate` 177 (unchanged). `app.py`: `listen_page` route ~609, `GET
  /api/scene/{scene}/listen` ~1578, `speech_rate` ~1679. `demo.py`: `written` ~566, `tuned` loop ~614 (unchanged).
- `pages.py`: `assets()` 24, `frame()` 121, `LISTEN_SCRIPTS` 1135, `LISTEN_WHY` 1144, `listen_page` 1151-1264.
- `review.css`: the listen block starts at `/* The listening room (ADR 0054) */` ~953 and runs to before
  `/* ---- links to the listening room ---- */` ~1090. `review.js`: `padUnderBar` 10-15. `styleguide.py`: D19 ~651,
  D20 ~660.
- Tests: `test_pages.py` listen tests ~625-781 and ~1035-1080 (`test_listen_scripts_set_text_safely_and_are_served`
  ~781); `test_pass2review.py` `_room` ~630 and its three tests after it; `test_demo.py` ~327; `test_listen.py` ~575.
- `js-check.mjs`: the listen parse test ~1179. `capture.mjs`: the `#entries` shot ~68-71.

**Overlap answers (pass 2 and chapter, merged):**
- **U key.** `review.js` has no shared U handler; pass 2's U lives in `pass2.js` (`Pass2Plan.keyAction` → clicks
  `#toast.show .undo`). Keep Task 4 Step 3e's page-local U in `listen.js`, which uses the same selector; do not add a
  global handler to `review.js` (it would fire twice on the pass 2 page).
- **Row kind.** `design-rules.mjs` already has `["row-button", ".rowbtn"]` (44px min, used by pass 2 as
  `button.lrow.rowbtn` and by chapter). **Skip Task 5 Step 1's `list-row` kind and its test.** The script's text
  row's button gets the class `rowbtn` (`li.lrow.text[data-id] > button.rowbtn[aria-expanded]`); the plan's
  `.script .lrow.text > button` CSS stays (it outranks `.rowbtn`'s `all: unset`). Task 6 Step 1: a size finding on a
  row button means `rowbtn` is missing. The ADR build-ruling line on `list-row` becomes: "A script text row is the
  design check's existing `row-button` kind (`.rowbtn`, 44px min), shared with pass 2 and chapter."
- **Importance helpers.** `pass2-plan.js` (global `Pass2Plan`) exports `counter(n, cap)` with the same words and
  thresholds as this plan's (`N left` from 80%, `N over`). `listen-review.js` uses it: `const counter =
  root.Pass2Plan.counter;` (export it unchanged as `ListenReview.counter`). So `LISTEN_SCRIPTS` becomes
  `("pass2join.js", "pass2-plan.js", "listen-plan.js", "listen-review.js", "listen.js", "listen-strip.js",
  "listen-panel.js")` and the js-check load is `load("pass2join.js", "pass2-plan.js", "listen-plan.js",
  "listen-review.js")`. Pass 2's importance rule (`primaryState`, `restAnswers`) works on its own `cur.imp` shape and
  does not export the reason words alone, so `missing`, `missingWhy` and `useSuggested` stay in `listen-review.js`;
  the Task 2 tests pin the shared words. Do not edit `pass2-plan.js` or `pass2.js`.
- **Pill words.** The room's pill today is `texts not reviewed` (`pages.py` ~1245); this plan's `not reviewed` is
  the spec's and matches pass 2's page (`pass2page.py` 233). The queue reason is `The pass 2 texts are waiting for
  you.` (`pass2review.py` ~174).
- **`bar-h`.** Not present yet in `review.js`/`review.css`: Task 3 adds it as planned.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The listening room (`/scene/{scene}/listen`) becomes direction A, "The script": the texts in time order
beside a sticky player, each with a "✓ heard" mark and an editor that opens in place; Voice, Rate and Pacing in one
bar above the work; one **Save edits** plus one header primary that is **Play from start** (or **Keep listening**)
until every text has been heard, then **Mark texts reviewed**; no automatic speech-rate save (a **Use this rate**
secondary after a full play with a voice, with Undo through a new `POST /api/speech-rate/undo`); every undoable save
answers with a toast with Undo; no browser-blue sliders or inputs (ADR 0093, Listening room).

**Architecture:** One new server action (`listen.undo_rate` + route). A new pure script `listen-review.js` (global
`ListenReview`) holds the page rules (script order, place words, what counts as heard, the primary's state, the
counter, the answers and their dirty count), tested in Node by `review/tools/js-check.mjs`. `pages.listen_page`
renders the new shell (no rail); `listen.js` keeps the simulation and gains the heard set (sessionStorage), an
in-memory log and three events; `listen-strip.js` drops "Spoken, in order"; `listen-panel.js` is rewritten to draw
the script, the editor and the saves. The browser check `listen-check.mjs` is updated in two passes.

**Tech Stack:** Python 3.11, FastAPI, plain browser JavaScript (classic scripts, no npm), pytest, Node 22
(`node:test`), headless Edge through `review/tools/cdp.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-07-pages-redesign-design.md`: "Shared pieces" (The player, The toast with
Undo, Pressed values and `data-saved`) and "Listening room (`/scene/{scene}/listen`)" (What changes, Heard, Importance,
Controls old → new, The speech rate, Data and endpoints, Keyboard, Narrow screens), plus the Verification lines for
listen. ADR: `docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md` (stays **Proposed**). Approved
mockup: outside the repo (the controller has `concepts2/listen-a.html`; its closed note at the bottom maps every
control; its "Rate saves when you let go" line is superseded by the spec's "Use this rate"). Design rules:
`.claude/skills/fleet-design/SKILL.md` (load it before Tasks 3 and 5).

## Global Constraints

- Python tests from `review/`: `uv run pytest tests/<file>.py -q`. Node pure checks: `node review/tools/js-check.mjs`
  (check its `# fail 0` line; `set -o pipefail` before any pipe). Browser checks run **only in Tasks 4, 5 and 6, never
  two at once**, and leave no Edge or demo process behind. `scripts/check.sh` runs once, by the controller, at the end.
- Every behaviour change has a test that is red without it (narrow first).
- No change to: the listen simulation (pacing, F, A, PressWait, the pad, `ListenPlan.schedule*`, `speechOf`,
  `simulate`), the corrections log schema, `POST /api/scene/{scene}/pass2v2` (the room keeps sending its `texts`
  action), `/draft`, `/pass2`, `/api/pass2-config`, `/api/correction/{id}/revert`, the chapter page's files
  (`chapter.js`, `pages.chapter_page`), `pages.pass2_page`, `pass2.js`.
- Every string reaches the page through `textContent` (`test_listen_scripts_set_text_safely_and_are_served` forbids
  `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write` in every `LISTEN_SCRIPTS` file).
- Exact copy (no other wording):
  - header: kicker `Scene <id> · m:ss` (scene length, whole seconds rounded); title `Listening room`; back link
    `← Back to borders` above the title; pill `todo` `not reviewed` / `ok` `texts reviewed` / `bad`
    `pass 2 draft unreadable`; with no pass 2 draft no pill, the muted fact `No pass 2 draft`.
  - primary labels `Play from start`, `Keep listening`, `Mark texts reviewed`; reasons `N of M texts heard`,
    `Save your edits first`, `1 text needs an importance` / `N texts need an importance`,
    `Reviewed on this pass 2 draft`, and (room load mismatch) `The room could not load this scene's pass 2 texts:
    reload the page.`
  - bar: `Voice`, `Rate` (output `1.0×`), `Pacing` segment `As recorded` | `Wait at boxes`; movie reason
    `Movies have no text boxes`; button `Use this rate`; note `<b>No voices.</b> Nothing is spoken; add a voice in
    Windows Settings, Time and language, Speech.`
  - script head `The scene, as the mod reads it`; `Hearing` segment `Pass 2` | `Draft`; dirty line `1 change not
    saved` / `N changes not saved`; buttons `Save edits`, `Use suggested for the rest (N)`.
  - rows: places `Scene opening`, `Before playback`, `After the movie`, `At <Speaker>'s line`, `At line N`,
    `At <Speaker>'s choice`, `At the choice at line N`, `Quiet moment after line N`, `Quiet moment at m:ss`,
    `Quiet moment before line 1`; marks `✓ heard`, pill `bad` `over a voice`; an empty brief shows `No text yet`.
  - editor: labels `Brief`, `Full`; counter `N left` (from 80% of the cap) / `N over`; fact `The quiet moment fits
    about N characters`; `Importance` segment `essential` | `detail`; muted `Suggested: <value>`; buttons `Speak`,
    `Play from here`, `Use the draft's text`; quote `Draft: “…”`.
  - toasts: `Draft saved.`, `Pass 2 edits saved.`, `Draft and pass 2 edits saved.`, `Draft saved; pass 2 edits not
    saved: <reason>` (error, with Undo), `Texts marked reviewed.`, `Speech rate saved: 14.2 characters a second.`,
    `T saved: 1.50 s.`, `Draft's text copied in.`, `Suggested importance used for N texts.` (`1 text`),
    `Settings copied.`, `Draft started.`, and every Undo answers `Undone.`
  - tail: `Not placed`, `Keys`, `This scene` (links `Borders`, `History`, `Pass 2 texts` when there is a pass 2
    draft), folds `The mod's open choices`, `Timing and settings`; Save T reason `T is unchanged`.
- Design rules: one enabled `.btn.p`; a disabled control's reason visible and linked with `aria-describedby`, shown
  only while disabled; no line saying what a button will do (the "How this page works" fold may explain); controls
  40px; a list row 44px min; text 4.5:1, edges 3:1, both themes; durations from `--dur` only; nothing pre-selected
  (an importance is pressed on load only from a saved answer, with `data-saved`); stage marks use stage tokens only
  (voice `--fleet-cut`, speech `--fleet-scene`, over a voice `--fleet-conflict`, quiet moment `--fleet-ghost`).
- Invented demo data only; no absolute user paths; never read footage or `D:/fleet-footage`; never view frames.
- No bare `git stash`. Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.

## Rulings on spec gaps (the controller records these in the ledger; Task 6 writes them into ADR 0093)

1. **What counts toward "every text heard".** The count is over the texts the mod says *in place at the current
   switches*: a text with a `summary`, `describe` or `gap` event in the schedule, or a box that only cues as it opens
   (a detail box at verbosity essential: the cue is the mod's in-place speech, F reads it). A text the schedule never
   says (a detail quiet moment at verbosity essential) is outside the count; at verbosity `every` it counts. Without
   this the demo's default (verbosity essential) would block the primary for ever on any detail quiet moment, the
   case the spec's Risks names. F at the open box and A's held description also mark their text heard (they are in
   place); Speak and Play from here never do.
2. **Heard counts on pass 2's texts.** Heard is recorded only while Hearing is the column the primary marks (Pass 2
   when there is one, else the draft); Hearing starts on Pass 2 (as the mockup), and Play from start / Keep listening
   switch to it first. The set is per tab, under `fleet-listen-heard:<scene>:<pass2.json sha or none>`.
3. **Pass 2's importance answers go with the mark.** An unsaved importance answer in the Pass 2 column does not block
   Mark texts reviewed (Mark sends it, as the spec's `texts` action needs every importance); text edits, and any edit
   in the draft column, do ("Save your edits first"). Otherwise a fresh draft could never be marked: answering an
   importance would make the column dirty, and saving it is itself a review.
4. **Save edits with a pass 2 column that misses an importance** is disabled with the same reason
   (`N texts need an importance`), since `/pass2` refuses it; the draft half alone may keep importance unset.
5. **Half-saved Save edits**: the error toast (`role=alert`) carries the draft's Undo, as the spec's data section asks,
   although the shared toast section says an error toast has none.
6. **Pacing on a movie**: `Wait at boxes` is shown disabled with its reason `Movies have no text boxes` (the controls
   table: "the note becomes the disabled option's reason").
7. **The strip's red** stays "cut off or over a voice" (the legend says both); the script's row pill says only
   `over a voice`, and it wins over `✓ heard` on the row (the mockup).
8. **Editing a heard text does not un-hear it** (the spec is silent; the pill and the count stay honest about
   playback, and pass 2's validation runs on save).
9. **The pill after a save or Undo** is the server's: the room re-reads `GET /api/scene/{scene}/listen` and shows
   `texts reviewed` when `corrected` (your correction on this `pass2.json`) is set.
10. **A row that is one button** is a canonical List row (ADR 0091, 44px min); `design-rules.mjs` gets the kind
    `list-row` (`.lrow > button`), not sized against a control, unless pass 2 already added an equivalent.

## Pass 2 and chapter overlap (check before Task 1)

Pass 2 (built first) adds the `review` action and `Store.add_many`, rewrites `pages.pass2_page` and `pass2.js`, and
may add shared pieces this page also needs. Before Task 1, in the page worktree, run and note the answers in the
ledger:

```bash
cd review
grep -n '"u"' src/fleet_review/static/review.js            # a shared U key for the toast's Undo?
grep -n "lrow\|list-row" tools/design-rules.mjs              # a kind for a row that is one button?
grep -rn "need an importance\|Use suggested for the rest" src/fleet_review/static/*.js   # a shared pure helper?
grep -n "pass 2 texts are waiting\|texts not reviewed\|not reviewed" src/fleet_review/*.py tests/test_pass2review.py
grep -n "bar-h" src/fleet_review/static/review.js src/fleet_review/static/review.css
```

- If `review.js` already handles `u`, skip the U key in Task 4 (Step 3e) and do not add a second handler.
- If `design-rules.mjs` already has a row-button kind, use its name and skip Task 5 Step 1's kind; keep the test.
- If pass 2 exports the importance rule (the reason words and the fill), call it from `listen-review.js` instead of
  `missingWhy`/`useSuggested` below, keeping the Task 2 tests (they pin the words both pages share).
- The queue reason for unreviewed pass 2 texts may have changed (the maintainer's answer: one pass 2 card per scene).
  Task 5's queue check reads the reason from `queue.py`/`pass2review.py` as it is then, not from this plan.
- `test_pass2review.py` holds three tests on the listening room's header (`_room(client)`); Task 3 updates only those.
- The chapter page (built in parallel) shares `frame()` and maybe `design-rules.mjs`: keep the `frame()` change to the
  optional `status`/`fact` below; touch nothing in `chapter.js` or `pages.chapter_page`.

## Review Focus

1. **A text the mod never says at these switches** (a detail quiet moment at verbosity essential): it must not block
   the primary for ever. Pinned: Task 2 `hearable` test (the quiet moment is outside the count, inside at `every`).
2. **A reload part-way, and a new pass 2 draft**: heard survives a reload of the same `pass2.json` and resets for a
   new one. Pinned: Task 2 `heardStoreKey` test; Task 4 browser check "[heard] a reload keeps what was heard".
3. **Save edits half-succeeds** (the draft saves, pass 2 is refused): the error toast says which part, offers the
   draft's Undo, and the pass 2 column stays dirty. Pinned: Task 5 browser check "[save] half-saved".
4. **Undo against a changed state**: the speech-rate Undo after another tab or a hand edit changed the file, and a
   second Undo of the same save. Pinned: Task 1 `test_speech_rate_undo_refuses_when_the_file_changed_or_twice`.
5. **Narrow screens (390 px)**: the bar wraps, the player sits above the script and is not sticky, nothing scrolls
   sideways. Pinned: Task 5 browser check "[narrow]" and the controller's screenshots.

## File map

- Modify `review/src/fleet_review/listen.py`: `write_rate` keeps an undo record; new `undo_rate`, `RateChanged`.
- Modify `review/src/fleet_review/app.py`: `POST /api/speech-rate/undo`; `listen_page` passes the `pass2.json` sha.
- Modify `review/src/fleet_review/demo.py`: the demo also resets `speech-rate.prev.json`.
- Create `review/src/fleet_review/static/listen-review.js`: the page rules (pure).
- Modify `review/src/fleet_review/pages.py`: `assets()`, `LISTEN_SCRIPTS`, `frame()` (optional status, a fact),
  `listen_page` and its constants.
- Modify `review/src/fleet_review/static/review.css`: the listen block; the strip's stage tokens; drop dead rules.
- Modify `review/src/fleet_review/static/review.js`: `padUnderBar` also sets `--bar-h`.
- Modify `review/src/fleet_review/styleguide.py`: DRIFT D19 and D20 no longer name listen.
- Modify `review/src/fleet_review/static/listen.js`, `listen-strip.js`; rewrite `listen-panel.js`.
- Modify `review/tools/design-rules.mjs` (the `list-row` kind), `review/tools/js-check.mjs`,
  `review/tools/listen-check.mjs`, `review/tools/capture.mjs`.
- Tests: `review/tests/test_listen.py`, `test_pages.py`, `test_pass2review.py`, `test_demo.py`.
- Docs: `docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md` (build rulings), `docs/learning-log.md`.

---

### Task 1: Speech-rate Undo on the server

**Files:**
- Modify: `review/src/fleet_review/listen.py` (`_rate_path` neighbourhood, `write_rate` at ~177-209)
- Modify: `review/src/fleet_review/app.py` (after `speech_rate`, ~1602-1607)
- Modify: `review/src/fleet_review/demo.py` (`written` list ~566-571 and the `tuned` loop ~614-618)
- Test: `review/tests/test_listen.py`, `review/tests/test_demo.py`

**Interfaces:**
- Produces `listen.undo_rate(data: Path) -> dict | None` (the restored rate, or `None` when there was none and the file
  was deleted); raises `listen.RateChanged` (409) when there is no save to undo or the file is no longer the one the
  last save wrote. `POST /api/speech-rate/undo` (no body) answers `{"rate": <dict or null>}` or 409 with the reason.
- `write_rate` also writes `<data>/review/speech-rate.prev.json` = `{"previous": <old doc or null>, "wrote": <new doc>}`.

- [ ] **Step 1: Write the failing tests** at the end of the speech-rate block in `review/tests/test_listen.py`
  (after `test_speech_rate_refuses_bad_bodies`):

```python
RATE_A = {"voice": "Test voice", "rate_setting": 1.0, "samples": [{"chars": 30, "seconds": 2.0}]}
RATE_B = {"voice": "Test voice", "rate_setting": 1.0, "samples": [{"chars": 12, "seconds": 1.0}]}


def test_speech_rate_undo_deletes_the_file_when_there_was_none(make_client, room):
    c = make_client()
    assert c.post("/api/speech-rate", json=RATE_A).status_code == 200
    r = c.post("/api/speech-rate/undo")
    assert r.status_code == 200 and r.json() == {"rate": None}
    assert not (room / "review" / "speech-rate.json").exists()
    assert c.get("/api/scene/ch1-s002/listen").json()["rate"] is None


def test_speech_rate_undo_restores_the_earlier_file(make_client, room):
    c = make_client()
    first = c.post("/api/speech-rate", json=RATE_A).json()
    assert c.post("/api/speech-rate", json=RATE_B).json()["chars_per_s"] == 12.0
    r = c.post("/api/speech-rate/undo")
    assert r.status_code == 200 and r.json() == {"rate": first}
    path = room / "review" / "speech-rate.json"
    assert json.loads(path.read_text(encoding="utf-8")) == first


def test_speech_rate_undo_refuses_when_the_file_changed_or_twice(make_client, room):
    c = make_client()
    c.post("/api/speech-rate", json=RATE_A)
    path = room / "review" / "speech-rate.json"
    hand = {"voice": "hand", "rate_setting": 1.0, "chars_per_s": 9.0, "samples": 1}
    path.write_text(json.dumps(hand), encoding="utf-8")  # another tab, or a hand edit
    r = c.post("/api/speech-rate/undo")
    assert r.status_code == 409 and "changed" in r.text
    assert json.loads(path.read_text(encoding="utf-8")) == hand  # untouched
    c.post("/api/speech-rate", json=RATE_B)
    assert c.post("/api/speech-rate/undo").json() == {"rate": hand}
    assert c.post("/api/speech-rate/undo").status_code == 409  # one save, one Undo
```

  In `test_speech_rate_refuses_bad_bodies` add after its last line:

```python
    assert not (room / "review" / "speech-rate.prev.json").exists()
```

  In `review/tests/test_demo.py::test_demo_resets_the_tuned_numbers`, write the undo record too and assert it goes:

```python
    (data / "review" / "speech-rate.prev.json").write_text("{}", encoding="utf-8")
    # ... after the second build(...):
    assert not (data / "review" / "speech-rate.prev.json").exists()
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd review && uv run pytest tests/test_listen.py -q -k "speech_rate" && uv run pytest tests/test_demo.py -q -k tuned`
Expected: the three new tests fail with 404/405 on `/api/speech-rate/undo`; the demo test fails on the leftover file.

- [ ] **Step 3: Implement** in `review/src/fleet_review/listen.py`, next to `_rate_path`:

```python
def _rate_undo_path(data: Path) -> Path:
    return data / "review" / "speech-rate.prev.json"


class RateChanged(Exception):
    """No speech-rate save to undo, or the file is no longer the one that save wrote (another tab, a hand edit)."""
```

  In `write_rate`, replace the last two lines (`write_json_atomic(_rate_path(data), doc)` / `return doc`) with:

```python
    try:  # what the Undo puts back; an unreadable file is not kept (the Undo then deletes the new one)
        before = read_rate(data)
    except SourceError:
        before = None
    write_json_atomic(_rate_undo_path(data), {"previous": before, "wrote": doc})
    write_json_atomic(_rate_path(data), doc)
    return doc


def undo_rate(data: Path) -> dict | None:
    """Puts back the speech rate the last write_rate replaced (ADR 0093), or deletes the file when there was none.
    Returns what is in effect now (None: no file). One save, one Undo: the record goes with it."""
    record_path = _rate_undo_path(data)
    if not record_path.is_file():
        raise RateChanged("no speech-rate save to undo")
    record = _read_json(record_path)
    if not isinstance(record, dict) or set(record) != {"previous", "wrote"}:
        raise RateChanged(f"{record_path}: not a speech-rate undo record")
    try:
        now = read_rate(data)
    except SourceError:
        now = None
    if now != record["wrote"]:
        raise RateChanged("the speech rate changed since that save: reload the page")
    if record["previous"] is None:
        _rate_path(data).unlink(missing_ok=True)
    else:
        write_json_atomic(_rate_path(data), record["previous"])
    record_path.unlink(missing_ok=True)
    return record["previous"]
```

  In `review/src/fleet_review/app.py`, after the `speech_rate` route:

```python
    @app.post("/api/speech-rate/undo")
    def speech_rate_undo():
        try:
            return {"rate": listen.undo_rate(data)}
        except (listen.RateChanged, SourceError) as e:
            raise HTTPException(409, str(e)) from e
```

  In `review/src/fleet_review/demo.py`: add `"review/speech-rate.prev.json"` to `written` after
  `"review/speech-rate.json"`, and `"speech-rate.prev.json"` to the `tuned` tuple.

- [ ] **Step 4: Run them and see them pass**

Run: `cd review && uv run pytest tests/test_listen.py tests/test_demo.py -q`
Expected: all pass.

- [ ] **Step 5: Mutation check**

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py 'if now != record["wrote"]:' 'if False:' --pkg review -- tests/test_listen.py -q`
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/listen.py review/src/fleet_review/app.py review/src/fleet_review/demo.py review/tests/test_listen.py review/tests/test_demo.py
git commit -m "feat(listen): undo the last speech-rate save (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 2: `listen-review.js`, the page rules

**Files:**
- Create: `review/src/fleet_review/static/listen-review.js`
- Modify: `review/src/fleet_review/pages.py` (`assets()` ~26-30; `LISTEN_SCRIPTS` ~1120-1126)
- Test: `review/tools/js-check.mjs` (new tests at the end, before any trailing export; the parse test ~1178),
  `review/tests/test_pages.py::test_listen_scripts_set_text_safely_and_are_served` (~680)

**Interfaces:**
- Consumes `ListenPlan` (listen-plan.js, loaded first): `keyOf`, `byTime`, `clipOf`, `entryOf`, `isV2`,
  `historyOf`, `schedule`, `scheduleTyped`.
- Produces global `ListenReview` with:
  - `mss(t: number) -> string` — `m:ss`, whole seconds rounded **down**, negatives as `0:00`.
  - `itemsOf(doc) -> item[]` — v2: `doc.entries` by `seq`, each `{...e, key}` (`key` = `"event:order"` when the entry
    has `event`); v1: `[{id: "summary"}, ...doc.lines.map(e => ({...e, id: keyOf(e)}))]`.
  - `placeOf(item, room) -> string` — the place words (Global Constraints).
  - `scriptRows(room, items) -> row[]` — `{kind: "line", key, t, line}` and `{kind: "text", id, t, item}` in time order
    (clip seconds); a text sorts after the line it belongs to; summary/orientation/card first, recap last.
  - `idOf(entries, key) -> string` — the entry id for a line key or an id (`entryOf(...).id`, else the key).
  - `heardIdOf(ev, entries) -> string | null` — `summary`/`describe`/`gap` → `ev.key`; `open` with `ev.entry` →
    `idOf(entries, ev.key)`; else `null`.
  - `hearable(room, entries, sw) -> Map<id, at>` — the first time each text is said in place at these switches.
  - `firstUnheardAt(hear: Map, heard: Set) -> number | null`; `heardCount(hear, heard) -> number`.
  - `primaryState({hasV2, total, heard, dirty, missing, reviewed}) -> {label, act, disabled, why}` with `act` in
    `"play" | "keep" | "mark"`.
  - `counter(n, cap) -> {text, over}`; `fitFact(item, cps) -> string`; `capsOf(item, cfg) -> [brief, full]`.
  - `answersOf(doc, corrected, col) -> {id: {brief, full, importance?}}` (`col` is `"machine"` or `"draft"`).
  - `suggestionsOf(doc) -> {id: value}`; `missing(answers, doc) -> number`; `missingWhy(n) -> string`;
    `useSuggested(answers, doc) -> {answers, n}` (a copy).
  - `dirtyCount(a, b, fields = ["brief", "full", "importance"]) -> number`.
  - `bodyOf(doc, answers) -> {entries} | {summary, lines}` (the routes' body).
  - `saveMessage(cols: string[]) -> string`; `heardStoreKey(scene, sha) -> string`; `overVoiceIds(spans) -> Set`.

- [ ] **Step 1: Write the failing tests** at the end of `review/tools/js-check.mjs` (`ROOM`, `TYPED`, `SWT`, `EVT`,
  `ENTRIES`, `MOVIE`, `DEFAULTS`, `LP`, `load`, `plain` are already defined above):

```js
// listen-review.js: the listening room's page rules (ADR 0093)
const LR = load("pass2join.js", "listen-plan.js", "listen-review.js").ListenReview;
const DOC_V2 = { schema: "pass2-v2", kind: "evt", entries: [
  { id: "orientation", seq: 1, type: "orientation", importance: "essential", brief: "Morning.", full: "Morning in a square.", shots: [1] },
  { id: "box:demo_002:3", seq: 2, type: "box", event: "demo_002", order: 3, importance: "essential", brief: "A satchel.", full: "A satchel on the cobbles.", shots: [2] },
  { id: "silent:1", seq: 3, type: "silent", importance: "detail", after: "demo_002:3", offset: 0, room: 2.5, fits_chars: 37, brief: "Pigeons.", full: "Pigeons circle.", shots: [3] },
  { id: "box:demo_002:4", seq: 4, type: "box", event: "demo_002", order: 4, importance: "detail", brief: "A bell.", full: "A bell rings.", shots: [4] },
] };
const ROOM_B = { ...ROOM, lines: [{ ...ROOM.lines[0], speaker: "Bram" }, ROOM.lines[1]] };
const V1_DOC = { summary: ENTRIES.summary, lines: ENTRIES.lines };

test("mss: whole seconds rounded down, never 0:60", () => {
  for (const [t, want] of [[0, "0:00"], [4.9, "0:04"], [59.99, "0:59"], [60, "1:00"], [754.2, "12:34"], [-1, "0:00"]])
    assert.equal(LR.mss(t), want, String(t));
});

test("placeOf says where a text sits in words, never an id", () => {
  const items = LR.itemsOf(DOC_V2);
  assert.deepEqual(items.map(i => LR.placeOf(i, ROOM_B)),
    ["Scene opening", "At Bram's line", "Quiet moment after line 3", "At line 4"]);
  assert.equal(LR.placeOf({ id: "c", type: "choice", key: "demo_002:3" }, ROOM_B), "At Bram's choice");
  assert.equal(LR.placeOf({ id: "c", type: "choice", key: "demo_002:4" }, ROOM_B), "At the choice at line 4");
  assert.equal(LR.placeOf({ id: "card", type: "card" }, ROOM_B), "Before playback");
  assert.equal(LR.placeOf({ id: "recap", type: "recap" }, MOVIE), "After the movie");
  assert.equal(LR.placeOf({ id: "silent:2", type: "silent", at: 6.2 }, MOVIE), "Quiet moment at 0:06");
  assert.equal(LR.placeOf({ id: "silent:3", type: "silent" }, ROOM_B), "Quiet moment before line 1");
  assert.equal(LR.placeOf({ id: "summary" }, EVT), "Scene opening");
  assert.equal(LR.placeOf({ id: "demo_002:4", event: "demo_002", order: 4 }, EVT), "At Bram's line");
  assert.equal(LR.placeOf({ id: "demo_001:1", event: "demo_001", order: 1, at: 6.2, gap: 1.3 }, MOVIE), "Quiet moment after line 1");
  for (const i of items) assert.ok(!/demo_|box:|silent:/.test(LR.placeOf(i, ROOM_B)));
});

test("scriptRows: the lines and the texts in time order, a text after its line", () => {
  const ids = rows => plain(rows.map(r => (r.kind === "line" ? `line ${r.key}` : r.id)));
  assert.deepEqual(ids(LR.scriptRows(ROOM_B, LR.itemsOf(DOC_V2))),
    ["orientation", "line demo_002:3", "box:demo_002:3", "silent:1", "line demo_002:4", "box:demo_002:4"]);
  assert.deepEqual(ids(LR.scriptRows(EVT, LR.itemsOf(V1_DOC))),
    ["summary", "line demo_002:3", "demo_002:3", "line demo_002:4", "demo_002:4", "line demo_002:5"]);
});

test("heard: the events that say a text in place, and the texts the mod says at these switches", () => {
  const ent = LP.sourceOf(DOC_V2, null);
  assert.equal(LR.heardIdOf({ kind: "describe", key: "box:demo_002:3" }, ent), "box:demo_002:3");
  assert.equal(LR.heardIdOf({ kind: "summary", key: "orientation" }, ent), "orientation");
  assert.equal(LR.heardIdOf({ kind: "gap", key: "silent:1" }, ent), "silent:1");
  assert.equal(LR.heardIdOf({ kind: "open", key: "demo_002:4", entry: true }, ent), "box:demo_002:4");
  assert.equal(LR.heardIdOf({ kind: "open", key: "demo_002:3", entry: false }, ent), null);
  assert.equal(LR.heardIdOf({ kind: "voice-end", key: "demo_002:3" }, ent), null);
  assert.equal(LR.idOf(ent, "demo_002:3"), "box:demo_002:3");
  assert.equal(LR.idOf(LP.sourceOf(V1_DOC, null), "demo_002:3"), "demo_002:3");
  // at verbosity essential the detail quiet moment is never said: it is not counted (spec Risks)
  assert.deepEqual(plain([...LR.hearable(ROOM_B, ent, SWT)]),
    [["orientation", 0], ["box:demo_002:3", 4], ["box:demo_002:4", 11]]);
  assert.ok(LR.hearable(ROOM_B, ent, { ...SWT, verbosity: "every" }).has("silent:1"));
  const hear = new Map([["a", 0], ["b", 4], ["c", 11]]);
  assert.equal(LR.firstUnheardAt(hear, new Set(["a"])), 4);
  assert.equal(LR.firstUnheardAt(hear, new Set(["a", "b", "c"])), null);
  assert.equal(LR.heardCount(hear, new Set(["a", "gone"])), 1); // a text no longer said here does not count
  assert.equal(LR.heardStoreKey("d1-s003", "ab12"), "fleet-listen-heard:d1-s003:ab12");
  assert.equal(LR.heardStoreKey("d1-s003", ""), "fleet-listen-heard:d1-s003:none");
});

test("primaryState: listen first, then mark; edits, a missing importance and a done review block marking", () => {
  const S = { hasV2: true, total: 3, heard: 0, dirty: 0, missing: 0, reviewed: false };
  const p = s => plain(LR.primaryState({ ...S, ...s }));
  const mark = (disabled, why) => ({ label: "Mark texts reviewed", act: "mark", disabled, why });
  assert.deepEqual(p({ hasV2: false, heard: 1 }), { label: "Play from start", act: "play", disabled: false, why: "" });
  assert.deepEqual(p({}), { label: "Play from start", act: "play", disabled: false, why: "0 of 3 texts heard" });
  assert.deepEqual(p({ heard: 2 }), { label: "Keep listening", act: "keep", disabled: false, why: "2 of 3 texts heard" });
  assert.deepEqual(p({ heard: 3, dirty: 2, missing: 1 }), mark(true, "Save your edits first"));
  assert.deepEqual(p({ heard: 3, missing: 2 }), mark(true, "2 texts need an importance"));
  assert.deepEqual(p({ heard: 3, missing: 1 }), mark(true, "1 text needs an importance"));
  assert.deepEqual(p({ heard: 3, reviewed: true }), mark(true, "Reviewed on this pass 2 draft"));
  assert.deepEqual(p({ heard: 3 }), mark(false, ""));
  assert.equal(p({ total: 0 }).act, "mark"); // nothing said in place at these switches: nothing to wait for
});

test("the editor's counter shows only near the cap; the fit is a fact; caps by type", () => {
  assert.deepEqual(plain(LR.counter(79, 100)), { text: "", over: false });
  assert.deepEqual(plain(LR.counter(80, 100)), { text: "20 left", over: false });
  assert.deepEqual(plain(LR.counter(100, 100)), { text: "0 left", over: false });
  assert.deepEqual(plain(LR.counter(103, 100)), { text: "3 over", over: true });
  assert.equal(LR.fitFact(DOC_V2.entries[2], 15), "The quiet moment fits about 37 characters");
  assert.equal(LR.fitFact(DOC_V2.entries[1], 15), "");
  assert.equal(LR.fitFact({ id: "demo_001:1", event: "demo_001", order: 1, at: 6.2, gap: 1.3 }, 15),
    "The quiet moment fits about 19 characters");
  assert.deepEqual(plain(LR.capsOf(DOC_V2.entries[2], DEFAULTS)), [100, 200]);
  assert.deepEqual(plain(LR.capsOf({ id: "summary" }, DEFAULTS)), [120, 400]);
  assert.deepEqual(plain(LR.capsOf({ id: "demo_002:3", event: "demo_002", order: 3 }, DEFAULTS)), [120, 200]);
});

test("answers: pass 2's importance is yours or empty (the model's is a suggestion); the draft's is its own", () => {
  const corr = { entries: [
    { id: "orientation", brief: "Dawn.", full: "Dawn in a square." },
    { id: "box:demo_002:3", brief: "A satchel.", full: "A satchel on the cobbles.", importance: "detail" },
    { id: "silent:1", brief: "Pigeons.", full: "Pigeons circle.", importance: "essential" },
    { id: "box:demo_002:4", brief: "A bell.", full: "A bell rings.", importance: "detail" } ] };
  const fresh = plain(LR.answersOf(DOC_V2, null, "machine"));
  assert.deepEqual(fresh["box:demo_002:3"], { brief: "A satchel.", full: "A satchel on the cobbles.", importance: null });
  assert.deepEqual(fresh.orientation, { brief: "Morning.", full: "Morning in a square." });
  const saved = plain(LR.answersOf(DOC_V2, corr, "machine"));
  assert.equal(saved.orientation.brief, "Dawn.");
  assert.equal(saved["silent:1"].importance, "essential");
  assert.equal(plain(LR.answersOf(DOC_V2, null, "draft"))["box:demo_002:3"].importance, "essential");
  assert.deepEqual(plain(LR.suggestionsOf(DOC_V2)), { "box:demo_002:3": "essential", "silent:1": "detail", "box:demo_002:4": "detail" });
  assert.equal(LR.missing(fresh, DOC_V2), 3);
  assert.equal(LR.missingWhy(1), "1 text needs an importance");
  const filled = LR.useSuggested(fresh, DOC_V2);
  assert.equal(filled.n, 3);
  assert.equal(plain(filled.answers)["silent:1"].importance, "detail");
  assert.equal(fresh["silent:1"].importance, null); // a copy: the old answers stay for Undo
  const one = { ...fresh, "silent:1": { ...fresh["silent:1"], importance: "essential" } };
  assert.equal(LR.useSuggested(one, DOC_V2).n, 2);
  assert.equal(plain(LR.useSuggested(one, DOC_V2).answers)["silent:1"].importance, "essential"); // an answer stays
  assert.equal(LR.dirtyCount(fresh, fresh), 0);
  const ed = { ...fresh, orientation: { ...fresh.orientation, brief: "Noon." }, "silent:1": { ...fresh["silent:1"], importance: "detail" } };
  assert.equal(LR.dirtyCount(ed, fresh), 2);
  assert.equal(LR.dirtyCount(ed, fresh, ["brief", "full"]), 1);
  assert.deepEqual(plain(LR.bodyOf(DOC_V2, saved)).entries[0], { id: "orientation", brief: "Dawn.", full: "Dawn in a square." });
  assert.deepEqual(plain(LR.bodyOf(DOC_V2, fresh)).entries[1],
    { id: "box:demo_002:3", brief: "A satchel.", full: "A satchel on the cobbles.", importance: null });
  assert.deepEqual(plain(LR.bodyOf(V1_DOC, LR.answersOf(V1_DOC, null, "draft"))), { summary: { brief: "Summary.", full: "Summary, in full." },
    lines: [{ event: "demo_002", order: 3, brief: "Three.", full: "Three, in full." }, { event: "demo_002", order: 4, brief: "Four.", full: "Four, in full." }] });
});

test("save words, and the texts over a voice", () => {
  assert.equal(LR.saveMessage(["draft", "machine"]), "Draft and pass 2 edits saved.");
  assert.equal(LR.saveMessage(["draft"]), "Draft saved.");
  assert.equal(LR.saveMessage(["machine"]), "Pass 2 edits saved.");
  assert.deepEqual(plain([...LR.overVoiceIds([{ key: "a", overVoice: true }, { key: "b", overVoice: false }, { key: "", overVoice: true }])]), ["a"]);
});
```

  Add `"listen-review.js"` to the list in "every static script of the room parses". In
  `review/tests/test_pages.py::test_listen_scripts_set_text_safely_and_are_served` change the tuple to
  `("pass2join.js", "listen-plan.js", "listen-review.js", "listen.js", "listen-strip.js", "listen-panel.js")`.

- [ ] **Step 2: Run them and see them fail**

Run: `set -o pipefail; node review/tools/js-check.mjs 2>&1 | tail -8` and
`cd review && uv run pytest tests/test_pages.py -q -k listen_scripts`
Expected: the new js tests fail (file missing); the pytest fails on the tuple.

- [ ] **Step 3: Write `review/src/fleet_review/static/listen-review.js`**

```js
// The listening room's page rules (ADR 0093): the script's order and its words, what counts as heard, the header
// primary's state, the editor's counter and fit, and the answers with their dirty count. Pure, so
// review/tools/js-check.mjs tests them in Node; listen.js and listen-panel.js do the DOM. Needs ListenPlan.
"use strict";
(function (root) {
  const P = () => root.ListenPlan;
  const PROPOSES = new Set(["box", "silent"]); // the types whose importance the maintainer answers
  const SPEAKS = new Set(["summary", "describe", "gap"]);
  const FIELDS = ["brief", "full", "importance"];

  // m:ss, whole seconds rounded down: a clock never shows 0:60
  function mss(t) {
    const s = Math.max(0, Math.floor(Number(t) || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  const orderOf = key => String(key).split(":").pop();
  const lineOf = (room, key) => room.lines.find(l => P().keyOf(l) === key) || null;

  // a column's texts as the script lists them: pass2-v2 entries (with their line key) or a v1 summary and lines
  function itemsOf(doc) {
    if (P().isV2(doc))
      return P().historyOf(doc.entries).map(e => ({ ...e, key: e.event !== undefined ? `${e.event}:${e.order}` : undefined }));
    return [{ id: "summary" }, ...doc.lines.map(e => ({ ...e, id: P().keyOf(e) }))];
  }

  // where a text sits, in words (no ids): "Scene opening", "At Bram's line", "Quiet moment after line 3"
  function placeOf(it, room) {
    if (it.id === "summary" || it.type === "orientation") return "Scene opening";
    if (it.type === "card") return "Before playback";
    if (it.type === "recap") return "After the movie";
    if (it.type === "silent") {
      if (it.after) return `Quiet moment after line ${orderOf(it.after)}`;
      if (it.at !== undefined) return `Quiet moment at ${mss(P().clipOf(room, room.start) + it.at)}`;
      return "Quiet moment before line 1";
    }
    if (!it.type && it.at !== undefined) return `Quiet moment after line ${it.order}`; // a v1 movie gap
    const key = it.key || `${it.event}:${it.order}`, l = lineOf(room, key), what = it.type === "choice" ? "choice" : "line";
    if (l && l.speaker) return `At ${l.speaker}'s ${what}`;
    return what === "choice" ? `At the choice at line ${orderOf(key)}` : `At line ${orderOf(key)}`;
  }

  // the placed lines and the texts in time order (clip seconds): a text after the line it belongs to
  function scriptRows(room, items) {
    const c = abs => P().clipOf(room, abs), zero = c(room.start), rows = [];
    const lines = P().byTime(room.lines), byKey = new Map(lines.map(l => [P().keyOf(l), l]));
    lines.forEach(l => rows.push({ kind: "line", key: P().keyOf(l), t: c(l.t), rank: 0, seq: 0, line: l }));
    items.forEach((it, i) => {
      let t;
      if (it.id === "summary" || it.type === "orientation" || it.type === "card") t = -Infinity;
      else if (it.type === "recap") t = Infinity;
      else if (it.type === "silent")
        t = it.after && byKey.has(it.after) ? c(byKey.get(it.after).end) + (it.offset || 0)
          : it.at !== undefined ? zero + it.at : zero + (it.offset || 0);
      else if (it.at !== undefined) t = zero + it.at; // a v1 movie gap
      else { const l = byKey.get(it.key || `${it.event}:${it.order}`); t = l ? c(l.t) : c(room.end); }
      rows.push({ kind: "text", id: it.id, t, rank: 1, seq: i, item: it });
    });
    const cmp = (a, b) => (a.t === b.t ? 0 : a.t < b.t ? -1 : 1);
    return rows.sort((a, b) => cmp(a, b) || a.rank - b.rank || a.seq - b.seq);
  }

  // ---- heard (ADR 0093): a text's speech event fired in place; Speak and Play from here never count ----
  const idOf = (entries, key) => (P().entryOf(entries, key) || {}).id || key;
  function heardIdOf(ev, entries) {
    if (SPEAKS.has(ev.kind)) return ev.key;
    if (ev.kind === "open" && ev.entry) return idOf(entries, ev.key); // a detail box: its cue is its in-place speech
    return null;
  }
  // the texts the mod says in place at these switches, each at its first event; one it never says is not counted
  function hearable(room, entries, sw) {
    const ev = entries.typed ? P().scheduleTyped(room, entries.typed, sw) : P().schedule(room, entries, sw);
    const at = new Map();
    for (const e of ev) { const id = heardIdOf(e, entries); if (id && !at.has(id)) at.set(id, e.at); }
    return at;
  }
  function firstUnheardAt(hear, heard) {
    let t = null;
    for (const [id, at] of hear) if (!heard.has(id) && (t === null || at < t)) t = at;
    return t;
  }
  const heardCount = (hear, heard) => [...hear.keys()].filter(id => heard.has(id)).length;
  const heardStoreKey = (scene, sha) => `fleet-listen-heard:${scene}:${sha || "none"}`;

  // ---- the header's one primary: listen first, then mark ----
  const missingWhy = n => `${n} ${n === 1 ? "text needs" : "texts need"} an importance`;
  function primaryState(s) {
    if (!s.hasV2) return { label: "Play from start", act: "play", disabled: false, why: "" };
    if (s.heard < s.total)
      return { label: s.heard ? "Keep listening" : "Play from start", act: s.heard ? "keep" : "play", disabled: false,
               why: `${s.heard} of ${s.total} texts heard` };
    const mark = why => ({ label: "Mark texts reviewed", act: "mark", disabled: !!why, why });
    if (s.dirty) return mark("Save your edits first");
    if (s.missing) return mark(missingWhy(s.missing));
    if (s.reviewed) return mark("Reviewed on this pass 2 draft");
    return mark("");
  }

  // ---- the editor ----
  function counter(n, cap) {
    if (n > cap) return { text: `${n - cap} over`, over: true };
    if (n >= 0.8 * cap) return { text: `${cap - n} left`, over: false };
    return { text: "", over: false };
  }
  function fitFact(it, cps) {
    if (it.type === "silent" && Number.isFinite(it.fits_chars)) return `The quiet moment fits about ${it.fits_chars} characters`;
    if (!it.type && it.at !== undefined && Number.isFinite(it.gap) && cps > 0)
      return `The quiet moment fits about ${Math.floor(it.gap * cps)} characters`;
    return "";
  }
  const capKind = it => it.type || (it.id === "summary" ? "summary" : "line");
  const capsOf = (it, cfg) => [cfg[`${capKind(it)}_brief_cap`], cfg[`${capKind(it)}_full_cap`]];

  // ---- answers: what each column's fields hold, compared with the saved copy ----
  // pass 2's: from your correction on this draft, importance only when you gave it (the model's is a suggestion);
  // the draft's: as written (a hand draft's importance is the maintainer's own)
  function answersOf(doc, corrected, col) {
    const out = {};
    if (!P().isV2(doc)) {
      const t = corrected || doc, by = new Map(t.lines.map(e => [P().keyOf(e), e]));
      out.summary = { brief: t.summary.brief, full: t.summary.full };
      for (const e of doc.lines) { const x = by.get(P().keyOf(e)) || e; out[P().keyOf(e)] = { brief: x.brief, full: x.full }; }
      return out;
    }
    const by = new Map(((corrected && corrected.entries) || []).map(e => [e.id, e]));
    for (const e of doc.entries) {
      const mine = by.get(e.id), x = mine || e, a = { brief: x.brief, full: x.full };
      if (PROPOSES.has(e.type)) a.importance = col === "machine" ? (mine && mine.importance) || null : e.importance || null;
      out[e.id] = a;
    }
    return out;
  }
  function suggestionsOf(doc) {
    const out = {};
    for (const e of doc.entries || []) if (PROPOSES.has(e.type) && e.importance) out[e.id] = e.importance;
    return out;
  }
  const missing = (answers, doc) => (doc.entries || []).filter(e => PROPOSES.has(e.type) && !answers[e.id].importance).length;
  function useSuggested(answers, doc) {
    const sug = suggestionsOf(doc), out = {};
    let n = 0;
    for (const [id, a] of Object.entries(answers)) {
      out[id] = { ...a };
      if ("importance" in a && !a.importance && sug[id]) { out[id].importance = sug[id]; n++; }
    }
    return { answers: out, n };
  }
  function dirtyCount(a, b, fields = FIELDS) {
    let n = 0;
    for (const id of Object.keys(a)) for (const k of fields) if ((a[id] || {})[k] !== (b[id] || {})[k]) n++;
    return n;
  }
  // the routes' body: {entries} for pass2-v2 (importance on box and quiet-moment texts), {summary, lines} for v1
  function bodyOf(doc, answers) {
    if (!P().isV2(doc))
      return { summary: { brief: answers.summary.brief, full: answers.summary.full },
               lines: doc.lines.map(e => { const a = answers[P().keyOf(e)]; return { event: e.event, order: e.order, brief: a.brief, full: a.full }; }) };
    return { entries: doc.entries.map(e => {
      const a = answers[e.id], o = { id: e.id, brief: a.brief, full: a.full };
      if (PROPOSES.has(e.type)) o.importance = a.importance;
      return o;
    }) };
  }
  const saveMessage = cols => (cols.length === 2 ? "Draft and pass 2 edits saved."
    : cols[0] === "draft" ? "Draft saved." : "Pass 2 edits saved.");
  const overVoiceIds = spans => new Set(spans.filter(s => s.overVoice && s.key).map(s => s.key));

  root.ListenReview = {
    mss, itemsOf, placeOf, scriptRows, idOf, heardIdOf, hearable, firstUnheardAt, heardCount, heardStoreKey,
    primaryState, missingWhy, counter, fitFact, capsOf, answersOf, suggestionsOf, missing, useSuggested, dirtyCount,
    bodyOf, saveMessage, overVoiceIds,
  };
})(globalThis);
```

  In `pages.py`: `names += ["leftover.js", "borders-plan.js", "listen-review.js"]` (or the line pass 2 left), and
  `LISTEN_SCRIPTS = ("pass2join.js", "listen-plan.js", "listen-review.js", "listen.js", "listen-strip.js", "listen-panel.js")`.

- [ ] **Step 4: Run them and see them pass**

Run: `set -o pipefail; node review/tools/js-check.mjs 2>&1 | tail -8` (`# fail 0`) and
`cd review && uv run pytest tests/test_pages.py tests/test_js.py -q`
Expected: pass.

- [ ] **Step 5: Mutation check** (the heard rule's cue case, and the importance "not a pre-selection" rule)

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/static/listen-review.js 'if (ev.kind === "open" && ev.entry)' 'if (ev.kind === "open")' --pkg review -- tests/test_js.py -q`
and `uv run --no-project scripts/mutate.py review/src/fleet_review/static/listen-review.js '(mine && mine.importance) || null' 'e.importance || null' --pkg review -- tests/test_js.py -q`
Expected: `CAUGHT` both.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/listen-review.js review/src/fleet_review/pages.py review/tools/js-check.mjs review/tests/test_pages.py
git commit -m "feat(listen): the script's rules in listen-review.js (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 3: The shell: header, Listen with bar, player beside the script, tail; CSS; drift

Load the `fleet-design` skill first.

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`frame()` ~114-145; listen constants and `listen_page` ~1106-1247)
- Modify: `review/src/fleet_review/app.py` (`listen_page` route ~596-610)
- Modify: `review/src/fleet_review/static/review.css` (listen block ~961-1077; legend/overlap tokens)
- Modify: `review/src/fleet_review/static/review.js` (`padUnderBar` ~10-13)
- Modify: `review/src/fleet_review/styleguide.py` (DRIFT D19 ~659-667, D20 ~668-676)
- Test: `review/tests/test_pages.py` (listen tests ~557-678, 945-991), `review/tests/test_pass2review.py` (the
  three `_room` tests ~544-585), `review/tests/test_demo.py` (~339), `review/tests/test_listen.py` (~578)

**Interfaces:**
- `frame(..., status: tuple[str, str] | None, summary: str, ..., fact: str = "")`: `status=None` draws no pill; an empty
  `summary` draws no span; `fact` draws `<span class=dim>fact</span>`.
- `pages.listen_page(view, has_v2=False, reviewed=False, unreadable=False, sha="") -> str`.
- Element ids the scripts rely on (Tasks 4-5): `listen` (with `data-scene`, `data-kind`, `data-start`,
  `data-clip-start`, `data-end`, `data-has-v2`, `data-pass2-sha`), `back-borders`, `primary` (`data-act`),
  `primary-why`, `notes`, `withbar`, `voice`, `rate`, `rate-value`, `pace-recorded`, `pace-wait`, `pace-why` (movie
  only), `use-rate`, `no-voices`, `video`, `box`, `clock`, `strip-title`, `strip-mode`, `strip`, `script-sec`,
  `hearing`, `hear-seg`, `dirty`, `use-suggested`, `save-edits`, `save-why`, `script`, `script-empty`, `draft-create`,
  `unplaced-title`, `unplaced`, `switches`, `t-slider`, `t-out`, `t-note`, `t-new`, `save-t`, `t-why`,
  `copy-settings`, `settings-text`, `run-pass2`, `run-pass2-why`, `close-note`, `presswait-note`, `said`.

- [ ] **Step 1: Write the failing tests.** In `review/tests/test_pages.py` replace `LISTEN_IDS` and the listen tests
  that assert the old markup (`test_listen_page_waits_at_boxes_by_default...`, `test_listen_saves_name_their_visible_
  reasons`, `test_listen_page_carries_the_room`, `test_listen_page_links_back_to_review`,
  `test_listen_page_has_mark_reviewed_as_its_one_primary`, `test_mark_reviewed_is_disabled_without_a_pass2_draft`,
  `test_listen_page_rail_folds_the_open_choices_and_how_it_works`, `test_listen_page_rail_is_built_like_every_other_
  rail`, `test_listen_page_has_a_static_spoken_order_list_beside_the_live_log`) with:

```python
LISTEN_IDS = (
    "listen", "back-borders", "primary", "primary-why", "notes", "withbar", "voice", "rate", "rate-value",
    "pace-recorded", "pace-wait", "use-rate", "no-voices", "video", "box", "clock", "strip-title", "strip-mode",
    "strip", "script-sec", "hearing", "hear-seg", "dirty", "use-suggested", "save-edits", "save-why", "script",
    "script-empty", "draft-create", "unplaced-title", "unplaced", "switches", "t-slider", "t-out", "t-note", "t-new",
    "save-t", "t-why", "copy-settings", "settings-text", "run-pass2", "run-pass2-why", "close-note",
    "presswait-note", "said",
)  # fmt: skip


def test_listen_page_carries_the_room(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store))
    assert "src='/media/ch1-s002/preview?from=10.000&to=30.000'" in html, (
        "the clip is the scene, start to end"
    )
    for name in LISTEN_IDS:
        assert f"id={name} " in html or f"id={name}>" in html, name
    assert (
        "data-scene='ch1-s002' data-kind='evt' data-start='10.000' data-clip-start='10.000' "
        "data-end='30.000' data-has-v2='0' data-pass2-sha=''" in html
    )
    assert "<div id=said class=sr-only aria-live=polite></div>" in html
    assert "<button type=button id=run-pass2 disabled aria-describedby=run-pass2-why>" in html
    for text in (
        pages.RUN_PASS2_WHY,
        pages.CLOSE_NOTE,
        pages.NO_VOICES,
        pages.T_NOTE,
        pages.PRESSWAIT_NOTE,
    ):
        assert text in html
    assert "pass2join.js" in html and "listen-review.js" in html


def test_listen_page_carries_the_pass2_sha(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store), has_v2=True, sha="ab" * 32)
    assert f"data-has-v2='1' data-pass2-sha='{'ab' * 32}'" in html


def test_listen_page_has_one_primary_play_from_start_and_no_rail_or_log(data, store):
    html = _listen_html(data, store, True)
    assert html.count("class='btn p'") == 1
    assert (
        "<button type=button id=primary class='btn p' data-act=play aria-describedby=primary-why>Play from start</button>"
        in html
    )
    for gone in (
        "id=mark-reviewed",
        "id=play-start",
        "id=speech-plan",
        "id=speech-log",
        "<aside class=rail",
        "Spoken, in order",
        "Heard so far",
        "id=save-rate",
        "id=rate-out",
        "id=entries",
    ):
        assert gone not in html, gone


def test_listen_page_header_kicker_back_link_and_pill(data, store):
    from fleet_review import pages

    html = _listen_html(data, store, True)
    assert "<p class=kick>Scene ch1-s002 · 0:20</p><h1>Listening room</h1>" in html
    back = html.index("id=back-borders")
    assert back < html.index("<h1>") and "&larr; Back to borders" in html[back : back + 80]
    assert "href='/scene/ch1-s002'" in html[back - 40 : back + 80]
    assert "<span class='pill todo'>not reviewed</span>" in html
    reviewed = pages.listen_page(_view(data, store), has_v2=True, reviewed=True)
    assert "<span class='pill ok'>texts reviewed</span>" in reviewed
    none = _listen_html(data, store, False)
    pstat = none[none.index("<div class=pstat>") :].split("</div>")[0]
    assert "pill" not in pstat and "<span class=dim>No pass 2 draft</span>" in pstat
    bad = pages.listen_page(_view(data, store), unreadable=True)
    assert (
        "<span class='pill bad'>pass 2 draft unreadable</span>" in bad
        and "No pass 2 draft" not in bad
    )


def test_listen_page_bar_how_fold_and_order(data, store):
    html = _listen_html(data, store, True)
    assert "<details class=how><summary>How this page works</summary>" in html
    assert (
        html.index("class=how>")
        < html.index("id=withbar")
        < html.index("class=player")
        < html.index("id=script ")
    )
    assert "<output id=rate-value for=rate>1.0&times;</output>" in html
    assert "<button type=button id=use-rate hidden>Use this rate</button>" in html
    assert "<button type=button id=pace-wait aria-pressed=true>Wait at boxes</button>" in html
    assert "<button type=button id=pace-recorded aria-pressed=false>As recorded</button>" in html
    assert "<p id=no-voices class=note hidden><b>No voices.</b>" in html
    tail = html[html.index("id=script ") :]
    for heading in (
        ">Not placed</h2>",
        "<h2>Keys</h2>",
        "<h2>This scene</h2>",
        "<summary>The mod&#x27;s open choices</summary>",
        "<summary>Timing and settings</summary>",
    ):
        assert heading in tail, heading
    assert "href='/scene/ch1-s002/pass2'>Pass 2 texts</a>" in tail
    assert "Pass 2 texts" not in _listen_html(data, store, False)


def test_listen_page_movie_pacing_is_as_recorded_with_the_reason(data, store):
    from dataclasses import replace

    from fleet_review import pages

    view = _view(data, store)
    html = pages.listen_page(replace(view, borders=replace(view.borders, kind="movie")))
    assert "<button type=button id=pace-recorded aria-pressed=true>As recorded</button>" in html
    assert (
        "<button type=button id=pace-wait aria-pressed=false disabled aria-describedby=pace-why>Wait at boxes</button>"
        in html
    )
    assert "<span id=pace-why class=reason>Movies have no text boxes</span>" in html


def test_listen_page_save_t_starts_disabled_with_its_reason(data, store):
    from fleet_review import pages

    html = _listen_html(data, store, True)
    assert "<button type=button id=save-t disabled aria-describedby=t-why>Save T</button>" in html
    assert f"<span id=t-why class=reason>{pages.T_UNCHANGED}</span>" in html


def test_frame_draws_no_pill_without_a_status_and_a_muted_fact():
    from fleet_review.pages import frame

    html = frame(kicker="k", title="t", status=None, summary="", fact="Nothing yet", work="")
    assert (
        "<div class=pstat><span class=dim>Nothing yet</span></div>" in html and "pill" not in html
    )
```

  Keep `test_listen_page_cuts_the_clip_from_the_snapped_start` and `test_listen_page_escapes_the_scene` as they are.
  In `review/tests/test_pass2review.py`, in the three room tests only: `"class='pill todo'>texts not reviewed<"` →
  `"class='pill todo'>not reviewed<"`; `"texts not reviewed" not in html` → `">not reviewed<" not in html`;
  `"id=mark-reviewed class='btn p'>" in html` → `"id=primary class='btn p'" in html`; in the unreadable test
  `"id=mark-reviewed class='btn p' disabled" in html` → `"id=primary class='btn p' data-act=play aria-describedby" in html`.
  Add to `test_the_room_header_reads_the_reviewed_state_from_the_store`, after its first `_room(client)`:

```python
    sha = hashlib.sha256((scene / "pass2.json").read_bytes()).hexdigest()
    assert f"data-has-v2='1' data-pass2-sha='{sha}'" in html
```

  (import `hashlib` at the top if it is not there). In `review/tests/test_demo.py` line ~339:
  `assert "id=primary class='btn p'" in html and ">not reviewed<" in html`. In `review/tests/test_listen.py` ~578:
  `assert r.status_code == 200 and "<ol id=script class=script>" in r.text`.

- [ ] **Step 2: Run them and see them fail**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_pass2review.py tests/test_demo.py tests/test_listen.py -q -k "listen or room or frame or demo_d1_s003"`
Expected: the new and changed tests fail on the old markup.

- [ ] **Step 3: `frame()`** in `pages.py`: change the `status` annotation to `tuple[str, str] | None`, add the keyword
  `fact: str = ""` (after `how`), document both in the docstring ("status None: no pill; fact: a muted fact in the
  status line"), and replace the `pstat` line with:

```python
    stat = (pill(*status) if status else "") + (f"<span>{esc(summary)}</span>" if summary else "")
    stat += f"<span class=dim>{esc(fact)}</span>" if fact else ""
    head = (
        "<div class=phead><div>"
        f"<p class=kick>{esc(kicker)}</p><h1>{esc(title)}</h1>"
        f"<div class=pstat>{stat}</div></div>"
        f"<div class=primary>{primary}{why}</div></div>"
    )
```

- [ ] **Step 4: The shell.** In `pages.py` replace `NO_VOICES`, `LISTEN_WHY`, `NO_V2_WHY` and the body of
  `listen_page` (keep `CLOSE_NOTE`, `PRESSWAIT_NOTE`, `RUN_PASS2_WHY`, `T_NOTE`, `UNREADABLE_WHY`, `LISTEN_SCRIPTS`):

```python
NO_VOICES = "Nothing is spoken; add a voice in Windows Settings, Time and language, Speech."
MOVIE_PACING_WHY = "Movies have no text boxes"
T_UNCHANGED = "T is unchanged"
LISTEN_HOW = (
    "Play the scene with a voice. Each text counts as heard once it has played in place; when all are heard, mark "
    "them reviewed.",
    "Click a text to edit it. Edits to pass 2 and to the draft are saved together with Save edits.",
)


def _mss(seconds: float) -> str:
    """m:ss, whole seconds rounded (the kicker's scene length)."""
    s = max(0, round(seconds))
    return f"{s // 60}:{s % 60:02d}"


def listen_page(
    view: SceneView,
    has_v2: bool = False,
    reviewed: bool = False,
    unreadable: bool = False,
    sha: str = "",
) -> str:
    """The listening room's shell, direction A "The script" (ADR 0093): the Listen with bar, the sticky player
    beside the script, and the tail; listen.js and listen-panel.js fill it from /api/scene/{scene}/listen.
    The clip runs from the scene's start snapped down to the proxy's 0.5 s grid (ADR 0056) to its end, so the
    video's time is source seconds minus that clip start. has_v2: a pass2-v2 pass2.json the texts can be marked
    reviewed on; sha: its SHA-256 (the heard set's key); reviewed: a review made on it; unreadable: pass2.json is
    there but cannot be read."""
    s = view.borders
    start, hi = view.start.value, view.end.value
    lo = snap(start)
    scene = esc(s.scene)
    movie = s.kind != "evt"
    has_v2 = has_v2 and not unreadable
    wait = (
        " aria-pressed=false disabled aria-describedby=pace-why" if movie else " aria-pressed=true"
    )
    withbar = (
        "<section id=withbar class=withbar aria-label='Listen with'>"
        "<label class=vfield>Voice <select id=voice></select></label>"
        "<div class=vfield><label for=rate>Rate</label><span class=rate>"
        "<input type=range id=rate min=0.5 max=2 step=0.1 value=1>"
        "<output id=rate-value for=rate>1.0&times;</output></span></div>"
        "<div class=vfield><span id=pace-lab>Pacing</span><span class=seg role=group aria-labelledby=pace-lab>"
        f"<button type=button id=pace-recorded aria-pressed={'true' if movie else 'false'}>As recorded</button>"
        f"<button type=button id=pace-wait{wait}>Wait at boxes</button></span>"
        + (f"<span id=pace-why class=reason>{esc(MOVIE_PACING_WHY)}</span>" if movie else "")
        + "</div><button type=button id=use-rate hidden>Use this rate</button></section>"
        f"<p id=no-voices class=note hidden><b>No voices.</b> {esc(NO_VOICES)}</p>"
    )  # fmt: skip
    player = (
        "<div class=player><div class=stage><div class=screen>"
        f"<video id=video controls preload=auto src='/media/{scene}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        "<p id=box class=caption></p></div>"
        "<p class=transport><span id=clock class='num dim'></span></p>"
        "<h2 class=row-title id=strip-title>Overlap <span id=strip-mode class=dim></span></h2>"
        "<div id=strip class=overlap role=img aria-labelledby=strip-title></div>"
        "<p class=legend><span class=k-voice>voice</span><span class=k-speech>the mod's speech</span>"
        "<span class=k-warn>over a voice or cut off</span><span class=k-gap>quiet moment</span></p>"
        "</div></div>"
    )  # fmt: skip
    keys = (
        f"<p class=keys>{kbd('F')} detail &middot; {kbd('A')} or {kbd('Enter')} next box &middot; "
        f"{kbd('Space')} play or pause &middot; {kbd('U')} undo &middot; {kbd('Esc')} closes a text &middot; "
        "on a pad, R3 and A</p>"
    )
    links = (
        f"<li><a href='/scene/{scene}'>Borders</a></li><li><a href='/history/{scene}'>History</a></li>"
        + (f"<li><a href='/scene/{scene}/pass2'>Pass 2 texts</a></li>" if has_v2 else "")
    )
    timing = (
        "<div class=timing><label for=t-slider class=tlab>T, snap forward <output id=t-out for=t-slider></output></label>"
        "<input type=range id=t-slider min=0 max=3 step=0.05 aria-describedby=t-note>"
        f"<p id=t-note class=dim>{esc(T_NOTE)}</p><p id=t-new class=dim></p>"
        "<div class=btns><button type=button id=save-t disabled aria-describedby=t-why>Save T</button>"
        f"<span id=t-why class=reason>{esc(T_UNCHANGED)}</span></div>"
        "<div class=btns><button type=button id=copy-settings>Copy settings</button></div>"
        "<output id=settings-text class=settings-text></output>"
        "<div class=btns><button type=button id=run-pass2 disabled aria-describedby=run-pass2-why>Run pass 2 again</button>"
        f"<span id=run-pass2-why class=reason>{esc(RUN_PASS2_WHY)}</span></div></div>"
    )  # fmt: skip
    script = (
        "<section id=script-sec class=script-sec aria-labelledby=script-title>"
        "<div class=script-head><h2 id=script-title>The scene, as the mod reads it</h2><div class=script-tools>"
        "<span id=hearing class=vfield hidden><span id=hear-lab>Hearing</span>"
        "<span id=hear-seg class=seg role=group aria-labelledby=hear-lab></span></span>"
        "<span id=dirty class=dirty aria-live=polite></span>"
        "<button type=button id=use-suggested hidden></button>"
        "<button type=button id=save-edits hidden>Save edits</button>"
        "<span id=save-why class=reason hidden></span></div></div>"
        "<ol id=script class=script></ol>"
        "<div id=script-empty hidden><p class=empty>No draft and no pass 2 output yet.</p>"
        "<button type=button id=draft-create>Start a draft</button></div>"
        "<div class=tail>"
        "<section><h2 id=unplaced-title>Not placed</h2><ul id=unplaced class=unplaced></ul></section>"
        f"<section><h2>Keys</h2>{keys}</section>"
        f"<section><h2>This scene</h2><ul class=rail-links>{links}</ul></section>"
        + fold("The mod's open choices", "<div id=switches class=switches></div>")
        + fold("Timing and settings", timing)
        + "</div></section>"
    )  # fmt: skip
    work = (
        f"<div id=notes></div>{withbar}<div class=split>{player}{script}</div>"
        "<div id=said class=sr-only aria-live=polite></div>"
    )
    how = (
        "".join(f"<p>{esc(p)}</p>" for p in LISTEN_HOW)
        + f"<p id=close-note>{esc(CLOSE_NOTE)}</p><p id=presswait-note>{esc(PRESSWAIT_NOTE)}</p>"
    )
    if unreadable:
        status, fact = ("bad", UNREADABLE_WHY), ""
    elif not has_v2:
        status, fact = None, "No pass 2 draft"
    else:  # the pass 2 page's words for the same stored review
        status, fact = (("ok", "texts reviewed") if reviewed else ("todo", "not reviewed")), ""
    primary = (
        "<button type=button id=primary class='btn p' data-act=play aria-describedby=primary-why>Play from start</button>"
        "<span id=primary-why class=why></span>"
    )
    body = frame(
        kicker=f"Scene {s.scene} · {_mss(hi - start)}",
        title="Listening room",
        status=status,
        summary="",
        fact=fact,
        primary=primary,
        work=work,
        how=how,
    )
    body = (
        f"<section id=listen data-scene='{scene}' data-kind='{esc(s.kind)}' "
        f"data-start='{start:.3f}' data-clip-start='{lo:.3f}' data-end='{hi:.3f}' "
        f"data-has-v2='{int(has_v2)}' data-pass2-sha='{esc(sha)}'>"
        f"<p class=backline><a id=back-borders class=back href='/scene/{scene}'>&larr; Back to borders</a></p>"
        f"{body}</section>"
    )
    return _page(f"Listen {s.scene}", body, crumb=scene, scripts=LISTEN_SCRIPTS)
```

  Delete `LISTEN_WHY` and `NO_V2_WHY` if nothing else uses them (`grep -rn "LISTEN_WHY\|NO_V2_WHY" review/`).

- [ ] **Step 5: The route** in `app.py` `listen_page`:

```python
        has_v2 = reviewed = unreadable = False
        sha = ""
        try:  # an unreadable pass2.json must not break the room: it just cannot mark texts reviewed
            got = load_v2(scene)
        except HTTPException:
            got, unreadable = None, True
        if got is not None:
            has_v2, sha = True, got[1]
            # the same reading as the queue's "pass 2 not reviewed": a review made on this pass2.json
            reviewed = pass2review.effective_on(store, scene, pass2review.TEXTS, sha)[0] is not None
        return pages.listen_page(view, has_v2=has_v2, reviewed=reviewed, unreadable=unreadable, sha=sha)
```

- [ ] **Step 6: CSS** in `review.css`. Replace the `.speech-log`, `.unplaced` (keep `.unplaced` alone), `.entries`,
  `.entry-grid`, `.entry-row*`, `.entry-cell textarea` rules (grep each selector in `pages.py`, `static/*.js` and
  `styleguide.py` first; delete only rules nothing else uses), change the strip's problem and gap colours to stage
  tokens, and add the room's block after `/* The listening room (ADR 0054) */`:

```css
.overlap-svg rect.speech.warn,
.overlap-svg rect.overrun { fill: var(--fleet-conflict); }
.overlap-svg rect.gap { fill: none; stroke: var(--fleet-ghost); stroke-width: 1.5; vector-effect: non-scaling-stroke; }
.overlap-svg rect.speech[data-key] { cursor: pointer; }
.legend .k-warn::before { background: var(--fleet-conflict); }
.legend .k-gap::before { border: 1px solid var(--fleet-ghost); }

/* the listening room, "The script" (ADR 0093): the Listen with bar, the sticky player beside the script */
.backline { margin: 0 0 var(--space-2); }
.withbar { display: flex; flex-wrap: wrap; gap: var(--space-3) var(--space-5); align-items: end;
  padding: 0 0 var(--space-4); border-bottom: 1px solid var(--rule-soft); margin-bottom: var(--space-5); }
.vfield { display: grid; gap: var(--space-1); font-size: var(--step--1); font-weight: 600; }
.withbar select { min-width: 14rem; max-width: 100%; }
.withbar .rate { display: flex; align-items: center; gap: var(--space-2); }
.withbar input[type=range], .timing input[type=range] { min-height: 40px; }
.withbar output { min-width: 2.5rem; }
.split { display: grid; gap: var(--space-5); }
.player .screen { position: relative; }
.player .caption { position: absolute; top: var(--space-2); left: var(--space-2); right: var(--space-2); margin: 0;
  padding: var(--space-1) var(--space-2); border-radius: 4px; background: var(--fleet-stage); color: var(--fleet-ink);
  font-size: var(--step--1); pointer-events: none; }
.player .caption:empty { display: none; }
.player .transport { margin: var(--space-2) 0 0; text-align: right; }
@media (min-width: 62rem) {
  .split { grid-template-columns: minmax(0, 27rem) minmax(0, 1fr); align-items: start; }
  .player { position: sticky; top: calc(var(--bar-h, 3.5rem) + var(--space-3)); }
}
.script-head { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); align-items: center;
  justify-content: space-between; position: sticky; top: var(--bar-h, 3.5rem); z-index: 3; background: var(--paper);
  padding: var(--space-2) 0; border-bottom: 1px solid var(--rule); }
.script-head h2 { margin: 0; padding: 0; border: 0; font-size: var(--step-1); }
.script-tools { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-3); align-items: center; }
.script-tools .dirty { flex-basis: auto; }
.script { list-style: none; margin: 0; padding: 0; }
.script .lrow.line { display: grid; grid-template-columns: 6rem minmax(0, 1fr); gap: var(--space-3);
  padding-inline: var(--space-3); color: var(--muted); font-size: var(--step--1); }
.script .lrow.line.on { color: var(--ink); }
.script .lrow.text { padding: 0; }
.script .lrow.text > button { display: grid; grid-template-columns: 6rem minmax(0, 1fr) auto; gap: var(--space-3);
  align-items: baseline; width: 100%; min-height: 44px; padding: var(--space-3); border: 0; border-radius: 0;
  background: none; text-align: left; font-weight: 400; }
.script .k { font-size: var(--step--1); font-weight: 600; color: var(--ink-soft); }
.script .txt { font-family: var(--font-display); font-variation-settings: var(--display-axes); font-size: var(--step-0); }
.script .txt.dim { font-family: var(--font-text); color: var(--muted); }
.script .st { font-size: var(--step--1); color: var(--muted); white-space: nowrap; }
.script .st.heard { color: var(--done); font-weight: 600; }
.script .editor { display: grid; gap: var(--space-3); padding: 0 var(--space-3) var(--space-4) calc(6rem + var(--space-6));
  animation: editor-in var(--dur) var(--ease-out); }
@keyframes editor-in { from { opacity: 0; transform: translateY(-6px); } }
.editor .lab { display: flex; justify-content: space-between; gap: var(--space-2); font-size: var(--step--1); font-weight: 600; }
.editor .count.over { color: var(--conflict); }
.editor .imp { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); font-size: var(--step--1); font-weight: 600; }
.editor .imp .dim { font-weight: 400; }
.editor .btns, .timing .btns { display: flex; flex-wrap: wrap; gap: var(--space-2); align-items: center; }
.tail { margin-top: var(--space-5); display: grid; gap: var(--space-4); }
.tail h2 { font-size: var(--step-0); margin: 0 0 var(--space-2); }
.timing { display: grid; gap: var(--space-3); max-width: 30rem; padding: var(--space-2) 0; }
.tlab { display: flex; justify-content: space-between; font-weight: 600; }
@media (max-width: 40rem) {
  .script .lrow.line, .script .lrow.text > button { grid-template-columns: minmax(0, 1fr) auto; }
  .script .lrow.line .t, .script .k { grid-column: 1 / -1; }
  .script .editor { padding-left: var(--space-3); }
}
```

  Check every token used exists (`grep -n -- "--ease-out\|--dur:\|--space-6\|--step-1:" review.css`); use the
  existing ones only. In `review.js` `padUnderBar`, also set the bar's height for sticky offsets:

```js
function padUnderBar() {
  const bar = document.querySelector("header.bar");
  if (!bar) return;
  const h = Math.ceil(bar.getBoundingClientRect().height);
  document.documentElement.style.scrollPaddingTop = `${h + 8}px`;
  document.documentElement.style.setProperty("--bar-h", `${h}px`); // the room's sticky player and script head
}
```

- [ ] **Step 7: Drift.** In `styleguide.py`: D19 becomes page `"history"`, selectors
  `(".history tr.live td:first-child",)`, today `"<table class=history><tr class=live><td>Line 4</td></tr></table>"`;
  D20 becomes page `"names, history"`. Run `cd review && uv run pytest tests/test_styleguide.py -q`.

- [ ] **Step 8: Run the tests and see them pass**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_pass2review.py tests/test_demo.py tests/test_listen.py tests/test_styleguide.py tests/test_frame.py -q`
Expected: pass. (The page's scripts still reference old ids until Tasks 4-5: no browser check in this task.)

- [ ] **Step 9: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/review.css review/src/fleet_review/static/review.js review/src/fleet_review/styleguide.py review/tests
git commit -m "rebuild(listen): the script layout's shell, one primary, the Listen with bar (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 4: The room core: heard, the log off the page, the bar, the clock; the strip

**Files:**
- Modify: `review/src/fleet_review/static/listen.js`
- Modify: `review/src/fleet_review/static/listen-strip.js`
- Test: `review/tools/listen-check.mjs` (helpers, the core checks, a stop before the panel part)

**Interfaces:**
- Consumes `ListenReview.heardIdOf`, `idOf`, `heardStoreKey`, `mss` (Task 2); the shell ids (Task 3).
- Produces on `window.ListenRoom` (besides what it has): `heard() -> Set<id>` (a copy), `countCol() -> col | null`,
  `setCountCol(col)`, `log() -> [{source, key, at, state, text}]`; events (`room.on(name, f)`): `"heard"` (id),
  `"speak"` (the key being said, or `null`), `"hearing"` (after `speakFrom`). `speakFrom` emits `"hearing"`.
  `pacing()` reads `#pace-wait`'s `aria-pressed`.

- [ ] **Step 1: Write the failing browser checks** in `review/tools/listen-check.mjs`:
  - After the imports add `existsSync` to the `node:fs` import, and before `let demo, b;`:

```js
class Stop extends Error {} // LISTEN_CHECK_PART=room ends the run before the panel's checks (Task 4 of ADR 0093's plan)
const PART = process.env.LISTEN_CHECK_PART || "all";
```

  - Replace the `open` helper and the `log`, `unfold` helpers:

```js
  // ADR 0093: the room hears pass 2 first; the speech checks below were written against the draft's texts
  const open = async (scene, hear = "draft") => {
    await b.go(`${demo.base}/scene/${scene}/listen`);
    const ready = await b.until(READY, 90000);
    if (hear) await b.js(`(ListenRoom.sources[${JSON.stringify(hear)}] && ListenRoom.speakFrom(${JSON.stringify(hear)}), 0)`);
    return ready;
  };
  const log = () => b.js("ListenRoom.log()"); // ADR 0093 drops the on-page log; the room keeps it for the checks
  const unfold = () => b.js("[...document.querySelectorAll('#listen details')].forEach(d => { d.open = true; }), 0");
```

  - The default pacing check becomes:

```js
  check("[default] wait at boxes is the default pacing", await b.js(
    "document.getElementById('pace-wait').getAttribute('aria-pressed') === 'true' && ListenRoom.pacing() === 'wait'"), "");
```

  - Before `// -- Task 6: the room's behaviour --` insert the heard and clock checks:

```js
  // -- ADR 0093 "Heard": a text counts once its speech event fires in place, on pass 2's texts; a reload keeps it
  await open("d1-s003", null);
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s003", null);
  check("[heard] the room hears pass 2 by default", await b.js("ListenRoom.speaking()") === "machine",
        await b.js("ListenRoom.speaking()"));
  check("[log] the page has no Spoken, in order and no Heard so far", await b.js(
    "!document.getElementById('speech-plan') && !document.getElementById('speech-log')"), "");
  await b.js("ListenRoom.say('A cart wheel wobbles.', 'description', 'box:demo_003:6'), 0");
  await sleep(300);
  check("[heard] Speak does not count as heard", await b.js("ListenRoom.heard().size") === 0,
        await b.js("[...ListenRoom.heard()].join()"));
  await b.js("document.getElementById('pace-recorded').click()");
  await pauseAt(0);
  await b.js(`${V}.playbackRate = 4; ${V}.play().then(() => 0)`);
  await b.until(`${V}.ended`, 30000);
  await b.js(`${V}.playbackRate = 1; 0`);
  const hearWant = await b.js("[...ListenReview.hearable(ListenRoom.data, ListenRoom.sources.machine, ListenRoom.sw).keys()].sort().join()");
  const hearGot = await b.js("[...ListenRoom.heard()].sort().join()");
  check("[heard] a full play hears every text the mod says in place", hearWant.split(",").length === 3 && hearGot === hearWant,
        `${hearGot} (wanted ${hearWant})`);
  await open("d1-s003", null);
  check("[heard] a reload keeps what was heard", await b.js("[...ListenRoom.heard()].sort().join()") === hearWant, "");
  await b.js("ListenRoom.speakFrom('draft'), 0");
  await pauseAt(0);
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s003", "draft");
  await b.js(`${V}.playbackRate = 4; ${V}.play().then(() => 0)`);
  await b.until(`${V}.ended`, 30000);
  await b.js(`${V}.playbackRate = 1; 0`);
  check("[heard] hearing the draft does not mark pass 2's texts", await b.js("ListenRoom.heard().size") === 0, "");
  await pauseAt(3.0);
  const clock = await b.js("document.getElementById('clock').textContent");
  check("[clock] the clock reads m:ss / m:ss", clock === await b.js(
    "'0:03 / ' + ListenReview.mss(ListenPlan.clipOf(ListenRoom.data, ListenRoom.data.end))"), clock);
  await b.js("sessionStorage.clear(), 0");
```

  - Immediately before `// the speech rate and copy settings` insert `if (PART === "room") throw new Stop();`, and in
    the final `catch (e)` write `if (!(e instanceof Stop)) check("harness", false, e.stack);`.

- [ ] **Step 2: Run the room part and see it fail**

Run: `set -o pipefail; LISTEN_CHECK_PART=room node review/tools/listen-check.mjs 2>&1 | tail -25`
Expected: `SOME FAILED`: the `[heard]`, `[log]` (it may pass: Task 3 removed the lists), `[clock]` and `[default]`
pacing checks fail, or the run stops in the harness on a missing id.

- [ ] **Step 3: Change `listen.js`** (keep everything not named here):
  - a. Near the top of `listenRoom()`: `const R = window.ListenReview;` and add `heard: [], speak: [], hearing: []` to
    `listeners`.
  - b. The default column and the heard set, replacing `let speaking = sources.draft ? "draft" : ...`:

```js
  // ADR 0093: the room hears pass 2 first (the texts the primary marks), else the draft
  let speaking = sources.machine ? "machine" : sources.draft ? "draft" : null;
  let countCol = speaking; // the column whose texts count as heard (listen-panel.js may set it)
  const heardKey = R.heardStoreKey(data.scene, sec.dataset.pass2Sha || "");
  const heard = new Set();
  try { for (const id of JSON.parse(sessionStorage.getItem(heardKey) || "[]")) if (typeof id === "string") heard.add(id); }
  catch { /* nothing kept */ }
  // heard means heard in place (ADR 0093): only the schedule's events, F at the box and A's hold call this
  function hear(id) {
    if (!id || speaking !== countCol || heard.has(id)) return;
    heard.add(id);
    try { sessionStorage.setItem(heardKey, JSON.stringify([...heard])); } catch { /* storage refused: this visit only */ }
    emit("heard", id);
  }
```

  - c. Notes become plain notes: `p.className = "note";`.
  - d. The log stays in memory (replace `logEl` and `logItem`):

```js
  // what was said, for the checks (ListenRoom.log()); the page shows ✓ heard instead (ADR 0093)
  const logged = [];
  function logItem(it, state) {
    if (!it.rec) { it.rec = {}; logged.push(it.rec); if (logged.length > 200) logged.shift(); }
    const tail = state === "cut" ? " (cut)" : state === "unspoken" ? " (not spoken: no voice)" : "";
    Object.assign(it.rec, { source: it.source, key: it.key || "", at: it.from.toFixed(2), state,
      text: `${it.from.toFixed(2)} s · ${it.source} · ${it.source === "cue" ? "(cue)" : it.text}${tail}` });
  }
```

    and in `spans:` replace `({ li, ...s }) => s` with `({ rec, ...s }) => s`.
  - e. In `startNext`, after `$("said").textContent = it.text;` add
    `if (DESCRIBES.includes(it.source)) emit("speak", it.key);`; in `finish` and in `cut` (after `cur = null;`) add
    `if (DESCRIBES.includes(it.source)) emit("speak", null);`.
  - f. In `fire(e)`, as its first line: `hear(R.heardIdOf(e, entries));`.
  - g. In `detail()`: in the recap branch before `cut(...)`: `hear(R.idOf(entries, recap.key));`; in the movie branch
    after `if (!g) {...}`: `hear(g.id || P.keyOf(g));`; after `if (!d) {...}`: `hear(R.idOf(entries, d.key));`.
    In `nextBox()`, after `described.add(h.key);`: `hear(R.idOf(entries, h.key));`.
  - h. The rate output: `$("rate-value").textContent = \`${rate.toFixed(1)}×\`;`.
  - i. Pacing is a segment (replace the `pacing` const and the movie block under it):

```js
  const pacing = () => ($("pace-wait").getAttribute("aria-pressed") === "true" && data.kind === "evt" ? "wait" : "recorded");
  for (const b of [$("pace-recorded"), $("pace-wait")]) b.addEventListener("click", () => {
    if (b.disabled) return; // a movie: Wait at boxes is off, with its reason
    for (const x of [$("pace-recorded"), $("pace-wait")]) x.setAttribute("aria-pressed", String(x === b));
  });
```

  - j. In `tick()`: the clock and the caption

```js
    $("clock").textContent = `${R.mss(now)} / ${R.mss(P.clipOf(data, data.end))}`;
    if (!waiting && !opening) {
      const open = P.openLine(data, now);
      $("box").textContent = open ? `box open: line ${open.order}${open.speaker ? `, ${open.speaker}` : ""}` : "";
    }
```

  - k. The U key (skip if `review.js` already has it): in the `keydown` handler add before the closing `}`:
    `else if (k === "u") { const u = document.querySelector("#toast.show .undo"); if (u) { e.preventDefault(); u.click(); } }`.
  - l. `window.ListenRoom` gains:

```js
    speakFrom(which) { if (sources[which]) { speaking = which; entries = sources[which]; rebuild(); emit("hearing", which); } },
    heard: () => new Set(heard),
    countCol: () => countCol,
    setCountCol(c) { countCol = c; },
    log: () => logged.map(r => ({ ...r })),
```

    (replacing the old `speakFrom`).
- [ ] **Step 4: Change `listen-strip.js`:** delete the `#speech-plan` block in `draw()` (from
  `const plan = document.getElementById("speech-plan");` to its closing `}));`), and give a text's speech span its key
  so a click opens that text: replace the speech `rect(...)` call with

```js
      const key = s.key && !["cue", "reading"].includes(s.source) ? { "data-key": s.key } : {};
      rect(s.warn ? "speech warn" : "speech", s.from, s.to, 15, 10, `${s.source}${why}: ${s.text || "cue"}`, key);
```

- [ ] **Step 5: Run the room part and see it pass**

Run: `set -o pipefail; node review/tools/js-check.mjs 2>&1 | tail -3` then
`LISTEN_CHECK_PART=room node review/tools/listen-check.mjs 2>&1 | tail -25`
Expected: `# fail 0`; `ALL PASS (N)` for the room part. Confirm no Edge or demo process is left.

- [ ] **Step 6: Mutation by hand (the spec's "a Speak counting as heard")**: in `listen.js` `say()`, add
  `hear(key);` as its first line; run the room part; expect `[heard] Speak does not count as heard` to FAIL; then
  `git checkout -- review/src/fleet_review/static/listen.js` is **not** safe here (uncommitted work): remove the line
  by hand with Edit and re-run until it passes again. Record the result in the ledger.

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/static/listen.js review/src/fleet_review/static/listen-strip.js review/tools/listen-check.mjs
git commit -m "rebuild(listen): heard in place, the log off the page, the pacing segment, m:ss clock (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 5: The script, the editor, Save edits, the primary, Use this rate

Load the `fleet-design` skill first.

**Files:**
- Rewrite: `review/src/fleet_review/static/listen-panel.js`
- Modify: `review/tools/design-rules.mjs` (`KINDS`), `review/tools/js-check.mjs` (one test)
- Test: `review/tools/listen-check.mjs` (from `// the speech rate and copy settings` to the end of the
  `-- Mark texts reviewed` and `-- Spoken, in order` parts)

**Interfaces:**
- Consumes `ListenRoom` (Task 4: `data`, `sw`, `sources`, `entries()`, `speaking()`, `speakFrom`, `setSource`,
  `heard()`, `countCol()`, `setCountCol`, `cut`, `say`, `openLine`, `spans`, `passDone`, `samples`, `cps`,
  `voiceName`, `rate`, `pacing`, `hasVoices`, `on`), `ListenReview` (Task 2), the shell ids (Task 3), `post` and
  `toast(message, error, undo)` from `review.js`.
- Produces: row markup `li.lrow.line[data-line]` and `li.lrow.text[data-id] > button[aria-expanded]` with `.k`,
  `.txt`, `.st`; the editor `div.editor` with `textarea[data-col][data-key][data-field]`, `.count`, the importance
  `.seg[data-decision]` with `button[data-imp]`, buttons `[data-act=speak|from|use]`.

- [ ] **Step 1: The `list-row` kind** (skip if pass 2 added one; keep the test with its name). In
  `review/tools/design-rules.mjs` `KINDS`, after the `image-button` line:

```js
  ["list-row", ".lrow > button"], // a list row that is one button (ADR 0091 List row, 44px min): no control size
```

  and in `js-check.mjs`:

```js
test("a list row that is one button is its own kind, not a sized secondary (ADR 0093)", () => {
  const i = DR.KINDS.findIndex(([k]) => k === "list-row");
  assert.equal(DR.KINDS[i][1], ".lrow > button");
  assert.ok(i < DR.KINDS.findIndex(([k]) => k === "secondary") && i < DR.KINDS.findIndex(([k]) => k === "stage-button"));
  assert.ok(!DR.SIZED.includes("list-row"));
});
```

  Run `node review/tools/js-check.mjs` (fails, then passes after the edit).

- [ ] **Step 2: Write the failing browser checks.** In `listen-check.mjs`:
  - Replace the `type` helper and add the script helpers (after `const J = JSON.stringify, ...` so `J` exists; delete
    the old `type`):

```js
  const row = id => `[...document.querySelectorAll('#script li.text')].find(li => li.dataset.id === ${J(id)})`;
  const openText = id => b.js(`(() => { const li = ${row(id)}; if (!li.querySelector('.editor')) li.querySelector('button').click(); return 0; })()`);
  const hearCol = col => b.js(`(document.querySelector('#hear-seg [data-col=${col}]')?.click(), 0)`);
  const type = async (col, key, field, text) => {
    if (await b.js(`ListenRoom.speaking() !== ${J(col)}`)) await hearCol(col);
    await openText(key);
    return b.js(`(() => { const t = ${ta(col, key, field)}; t.value = ${J(text)}; t.dispatchEvent(new Event('input')); return 0; })()`);
  };
  const prim = () => b.js(`(() => { const p = document.getElementById('primary');
    return { label: p.textContent, act: p.dataset.act, off: p.disabled, why: document.getElementById('primary-why').textContent }; })()`);
  const pillOf = () => b.js("document.querySelector('.phead .pstat .pill')?.className + ' ' + document.querySelector('.phead .pstat .pill')?.textContent");
```

  - Replace the rate checks from `// the speech rate and copy settings` through the `[rate] the rate is saved` check:

```js
  // the speech rate (ADR 0093): nothing saves by itself; after a full play with a voice, Use this rate, with Undo
  const rateFile = join(demoFolder("fleet-review-listen-check"), "review", "speech-rate.json");
  check("[rate] after a full play with a voice, Use this rate shows", await b.until("!document.getElementById('use-rate').hidden", 3000), "");
  check("[rate] nothing was saved by itself", !existsSync(rateFile), "");
  await click(b, "#use-rate");
  await b.until("document.getElementById('toast').textContent.startsWith('Speech rate saved')", 5000);
  check("[rate] the rate is saved, with Undo", /^Speech rate saved: \d+\.\d characters a second\. Undo$/.test(await toastText())
        && existsSync(rateFile), await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[rate] U undoes it: there was no rate before, so the file is gone", !existsSync(rateFile), "");
  check("[style] the Rate and T sliders are ink, not the browser's blue", (await b.js(`(() => {
    const p = document.createElement('span'); p.style.color = 'var(--ink)'; document.body.append(p);
    const ink = getComputedStyle(p).color; p.remove();
    return ['rate', 't-slider'].every(id => getComputedStyle(document.getElementById(id)).accentColor === ink); })()`)), "");
```

    Keep the voice/rate-setting checks after it as they are; the copy-settings check's expected toast is now
    `Settings copied.` if it checks the toast.
  - Replace everything from `// the panel: side by side, ...` through `check("[T] the T preview is off for a movie", ...)`
    with:

```js
  // the script (ADR 0093): lines and texts in time order beside the player; an editor in place, one at a time
  await open("d1-s002", null);
  const order = await b.js("[...document.querySelectorAll('#script > li')].map(li => li.dataset.id || 'line ' + li.dataset.line).join()");
  check("[script] the lines and the texts in time order", order === await b.js(
    "ListenReview.scriptRows(ListenRoom.data, ListenReview.itemsOf(ListenRoom.data.machine)).map(r => r.kind === 'line' ? 'line ' + r.key : r.id).join()")
    && order.startsWith("summary,line "), order);
  check("[script] a text's place is in words", await b.js(`${row("demo_002:4")}.querySelector('.k').textContent`) === "At Bram's line",
        await b.js(`${row("demo_002:4")}.querySelector('.k').textContent`));
  check("[script] Hearing starts on Pass 2", await b.js("document.querySelector('#hear-seg [data-col=machine]').getAttribute('aria-pressed')") === "true", "");
  await openText("demo_002:3");
  await openText("demo_002:4");
  check("[script] one editor at a time, aria-expanded on its row", await b.js(`document.querySelectorAll('#script .editor').length === 1
    && ${row("demo_002:4")}.querySelector('button').getAttribute('aria-expanded') === 'true'
    && ${row("demo_002:3")}.querySelector('button').getAttribute('aria-expanded') === 'false'`), "");
  await press(b, "Escape");
  check("[script] Esc closes the editor and returns focus to its row", await b.js(
    `document.querySelectorAll('#script .editor').length === 0 && document.activeElement === ${row("demo_002:4")}.querySelector('button')`), "");
  await b.js("(document.querySelector('#strip rect.speech[data-key]')?.dispatchEvent(new MouseEvent('click', { bubbles: true })), 0)");
  check("[strip] a speech block opens its text", await b.js("document.querySelectorAll('#script .editor').length") === 1, "");

  // an edit: counter near the cap, Save edits appears; a refused save; a saved one with Undo
  await open("d1-s002"); // hearing the draft
  await pauseAt(3.0);
  await type("draft", "demo_002:3", "brief", "x".repeat(121));
  check("[editor] the counter says how far over the cap", await b.js(
    `${ta("draft", "demo_002:3", "brief")}.closest('.field').querySelector('.count').textContent`) === "1 over", "");
  check("[editor] an edit shows Save edits and the count", await b.js(
    "!document.getElementById('save-edits').hidden && document.getElementById('dirty').textContent === '1 change not saved'"), "");
  await click(b, "#save-edits");
  const CAP = "line demo_002:3 brief is 121 characters; the cap is 120";
  await b.until(`document.getElementById('toast').textContent.includes(${J(CAP)})`, 5000);
  check("[editor] an edit over its cap is refused", (await toastText()).includes(CAP)
        && await b.js("document.getElementById('toast').classList.contains('error')"), await toastText());
  const edited = "The courier lifts a satchel from the cobbles.";
  await type("draft", "demo_002:3", "brief", edited);
  await press(b, "f");
  check("[editor] an edit is spoken before it is saved",
        await b.until(`window.__said.some(x => x.text === ${J(edited)})`, 3000), JSON.stringify(await said()));
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved.')", 5000);
  check("[save] Save edits says what it saved, with Undo", await toastText() === "Draft saved. Undo", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[save] Undo puts the earlier draft back", await b.js("ListenRoom.data.draft.lines.find(e => e.order === 3).brief") === brief3,
        await b.js("ListenRoom.data.draft.lines.find(e => e.order === 3).brief"));
  await type("draft", "demo_002:3", "brief", edited);
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved.')", 5000);
  await open("d1-s002");
  await openText("demo_002:3");
  check("[save] the saved draft is read back", await b.js(`${ta("draft", "demo_002:3", "brief")}.value`) === edited, "");
  await hearCol("machine");
  await openText("demo_002:3");
  await click(b, "#script .editor [data-act=use]");
  check("[editor] Use the draft's text copies it in, nothing saved", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited
        && (await toastText()).startsWith("Draft's text copied in."), await toastText());
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Pass 2 edits saved.')", 5000);
  await open("d1-s002", null);
  await openText("demo_002:3");
  check("[save] a pass 2 edit is shown from the corrections log", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");

  // half-saved (Review Focus 3): the draft saves, pass 2 is refused; the error toast keeps the draft's Undo
  await type("draft", "demo_002:4", "brief", "The bell rings once.");
  await type("machine", "demo_002:4", "brief", "As in line 12.");
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved; pass 2 edits not saved:')", 5000);
  check("[save] half-saved: says which part, keeps the draft's Undo, pass 2 stays unsaved", await b.js(
    "document.getElementById('toast').classList.contains('error') && !!document.querySelector('#toast .undo')"
    + " && document.getElementById('dirty').textContent !== ''"), await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);

  // Speak and Play from here, in the open editor only
  await open("d1-s002", null);
  await openText("demo_002:4");
  const m4 = { brief: await b.js(`${ta("machine", "demo_002:4", "brief")}.value`), full: await b.js(`${ta("machine", "demo_002:4", "full")}.value`) };
  check("[editor] Speak and Play from here live in the open editor only", await b.js(
    "document.querySelectorAll('#script [data-act=speak]').length === 1 && document.querySelectorAll('#script [data-act=from]').length === 1"), "");
  await pauseAt(3.0);
  await click(b, "#script .editor [data-act=speak]");
  await b.until("window.__said.length === 2", 10000);
  check("[editor] Speak says that text's brief and full text", (await said()).map(x => x.text).join("|") === `${m4.brief}|${m4.full}`,
        JSON.stringify(await said()));
  await pauseAt(0.5);
  const want = await b.js("ListenRoom.data.lines.find(l => l.order === 4).t - ListenRoom.data.clip_start - ListenRoom.data.model.next_line_lead_s.value");
  await b.js(`${V}.playbackRate = 0.25; 0`);
  await click(b, "#script .editor [data-act=from]");
  const at = await b.js(`${V}.currentTime`);
  await b.js(`${V}.pause(); ${V}.playbackRate = 1; ListenRoom.cut(ListenPlan.ALL); 0`);
  check("[editor] Play from here starts at the line's start minus the lead", at >= want - 0.05 && at < want + 0.2, `${at} (wanted ${want})`);
  const typed = "A satchel rests by the courier.";
  await type("machine", "demo_002:3", "brief", typed);
  await pauseAt(3.0);
  await press(b, "f");
  check("[script] F reads the column being heard", await b.until(`window.__said[0]?.text === ${J(typed)}`, 3000), JSON.stringify(await said()));

  // T: the preview's sentence names the moved shots and entries; Save T with Undo; its reason while unchanged
  await open("d1-s002");
  await unfold();
  check("[T] Save T starts disabled, T is unchanged", await b.js(
    "document.getElementById('save-t').disabled && document.getElementById('t-why').textContent === 'T is unchanged'"
    + " && document.getElementById('save-t').getAttribute('aria-describedby') === 't-why'"), "");
  await b.js("ListenRoom.data.draft.lines.find(l => l.order === 3).shots.push(1); 0");
  await setT(1.0);
  check("[T] a shot that falls back to the summary is named", (await b.js("document.getElementById('t-new').textContent"))
        .includes("shot 1 moves to the summary"), await b.js("document.getElementById('t-new').textContent"));
  await setT(1.5);
  const tNew = await b.js("document.getElementById('t-new').textContent");
  check("[T] the slider names a moved shot and new and lost entries", tNew.startsWith("At T = 1.50 s, ")
        && tNew.includes("shot 3 moves to line 5") && tNew.includes("would get an entry: line 5")
        && tNew.includes("would lose its entry: line 4"), tNew);
  const tBefore = await b.js("ListenRoom.data.config.snap_t");
  check("[T] an enabled Save T has no aria-describedby link",
        await b.js("!document.getElementById('save-t').disabled && document.getElementById('save-t').getAttribute('aria-describedby') === null"), "");
  await click(b, "#save-t");
  await b.until("document.getElementById('toast').textContent.startsWith('T saved')", 5000);
  check("[T] Save T, with Undo", await toastText() === "T saved: 1.50 s. Undo", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[T] Undo puts the earlier T back", await b.js("ListenRoom.data.config.snap_t") === tBefore, "");

  // a scene with no draft: the empty state's one button
  const draftFile = join(demoFolder("fleet-review-listen-check"), "d1-s001", "pass2-draft.json");
  const original = readFileSync(draftFile);
  try {
    unlinkSync(draftFile);
    await open("d1-s001");
    check("[empty] with no draft and no pass 2 output, Start a draft", await b.js(
      "!document.getElementById('script-empty').hidden && document.getElementById('draft-create') !== null"), "");
    await click(b, "#draft-create");
    check("[empty] Start a draft says so and shows the draft's texts",
          await b.until("document.getElementById('toast').textContent === 'Draft started.'", 5000)
          && await b.js("document.querySelectorAll('#script li.text').length === 4"), await toastText());
  } finally {
    writeFileSync(draftFile, original);
  }

  // the movie
  await open("d1-s001");
  check("[strip] a gap per movie entry", await b.js("document.querySelectorAll('#strip rect.gap').length") === 2, "");
  check("[strip] the overrunning brief is marked", await b.js(
    "[...document.querySelectorAll('#strip rect.overrun')].map(r => r.dataset.key).join()") === "demo_001:1"
    && await b.js("document.querySelector('#strip rect.gap[data-overrun]')?.dataset.key") === "demo_001:1", "");
  await openText("demo_001:1");
  check("[editor] a quiet moment's fit is a fact", (await b.js("document.querySelector('#script .editor p.dim')?.textContent || ''"))
        .startsWith("The quiet moment fits about "), "");
  check("[pacing] a movie offers As recorded only, with the reason", await b.js(
    "document.getElementById('pace-wait').disabled && document.getElementById('pace-why').textContent === 'Movies have no text boxes'"), "");
  check("[T] the T preview is off for a movie", await b.js("document.getElementById('t-slider').disabled"), "");
```

  - In the off-grid part: replace the `row16` read and the `.play[data-key$=":16"]` click with:

```js
    const row16 = await b.js("[...document.querySelectorAll('#script li.line')].find(li => li.dataset.line.endsWith(':16'))?.querySelector('.t').textContent");
    check("[off grid] a line's time is clip time (line 16 at 0:03)", row16 === "0:03", `${row16} (${await toastText()})`);
    await pauseAt(0.5);
    await b.js(`${V}.playbackRate = 0.1; 0`);
    await openText(await b.js("ListenRoom.data.draft.entries.find(e => e.order === 16).id"));
    await click(b, "#script .editor [data-act=from]");
```

    (toast waits there: `'Draft started.'`), and delete the gap-line check (`gapLine`, its `type(...)` and its
    `check`): the raw seconds are dropped by the spec.
  - In the v2 part: the typed rows check becomes
    `"[...document.querySelectorAll('#script li.text')].map(li => li.dataset.id).join()"` equal to the
    `scriptRows(...)` order of `ListenRoom.data.draft` (as in the d1-s002 order check); `v2Time` becomes line 6's `.t`
    text `"0:03"`; `#draft-save` becomes `#save-edits`.
  - Replace the `-- Mark texts reviewed` and `-- Spoken, in order` parts (up to the `offsite` check) with:

```js
  // -- the primary (ADR 0093): Play from start until every text is heard, then Mark texts reviewed; Undo reverts it
  await open("d1-s001", null);
  const noV2 = await b.js(`(() => ({ p: document.getElementById('primary').textContent, off: document.getElementById('primary').disabled,
    fact: document.querySelector('.phead .pstat .dim')?.textContent, pill: !!document.querySelector('.phead .pstat .pill') }))()`);
  check("[primary] no pass 2 draft: Play from start, and a muted fact instead of a pill",
        noV2.p === "Play from start" && !noV2.off && noV2.fact === "No pass 2 draft" && !noV2.pill, J(noV2));
  const noMachine = await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
    const real = window.fetch;
    window.fetch = (u, o) => real(u, o).then(r => !/\\/api\\/scene\\/d1-s003\\/listen$/.test(String(u)) ? r
      : r.json().then(d => new Response(JSON.stringify({ ...d, machine: null }), { status: 200,
          headers: { "content-type": "application/json" } })));
  })()` });
  await open("d1-s003", null);
  check("[primary] a pass 2 draft the room could not load: disabled, with the reason", (p => p.off
    && /could not load this scene's pass 2 texts: reload/.test(p.why))(await prim()), J(await prim()));
  await b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: noMachine.result.identifier });
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s003", null);
  // the queue's reason for unreviewed pass 2 texts: read it from the current queue code (pass 2 may have changed it)
  const WAITING = "The pass 2 texts are waiting for you.";
  const queueOf = () => b.js(`fetch('/api/queue').then(r => r.json()).then(q => q.filter(i => i.scene === 'd1-s003').map(i => i.reason))`);
  check("[primary] before anything is heard: Play from start, the count, the pill says not reviewed", (p => p.p === undefined
    && p.label === "Play from start" && !p.off && p.why === "0 of 3 texts heard")(await prim()) && (await pillOf()) === "pill todo not reviewed"
    && (await queueOf()).includes(WAITING), J(await prim()));
  await b.js("document.getElementById('pace-recorded').click()");
  await click(b, "#primary");
  await b.until("ListenRoom.heard().size >= 1", 15000);
  await b.js(`${V}.pause(); ListenRoom.cut(ListenPlan.ALL); 0`);
  check("[primary] part way: Keep listening, with the count", (p => p.label === "Keep listening" && /^[12] of 3 texts heard$/.test(p.why))(await prim()),
        J(await prim()));
  const keepAt = await b.js("Math.max(0, ListenReview.firstUnheardAt(ListenReview.hearable(ListenRoom.data, ListenRoom.sources.machine, ListenRoom.sw), ListenRoom.heard()) - ListenRoom.data.model.next_line_lead_s.value)");
  await b.js(`${V}.playbackRate = 0.1; 0`);
  await click(b, "#primary");
  const keptAt = await b.js(`${V}.currentTime`);
  check("[primary] Keep listening starts at the first unheard text, less the lead", Math.abs(keptAt - keepAt) < 0.2, `${keptAt} (wanted ${keepAt})`);
  await b.js(`${V}.playbackRate = 4; 0`);
  await b.until(`${V}.ended`, 30000);
  await b.js(`${V}.playbackRate = 1; 0`);
  check("[script] every text says ✓ heard (or over a voice)", await b.js(
    "[...document.querySelectorAll('#script li.text .st')].every(s => s.textContent === '✓ heard' || !!s.querySelector('.pill.bad'))"), "");
  // nothing pressed on load: the model's importance is a suggestion; Mark waits for every importance
  check("[importance] all heard: Mark texts reviewed waits for 2 importances", (p => p.label === "Mark texts reviewed" && p.off
    && p.why === "2 texts need an importance")(await prim()), J(await prim()));
  await openText("box:demo_003:6");
  check("[importance] nothing pressed on load, the suggestion is a fact", await b.js(
    "!document.querySelector('#script .editor [data-decision] [aria-pressed=true]')"
    + " && document.querySelector('#script .editor .imp .dim').textContent === 'Suggested: detail'"), "");
  const m1 = await b.js(`${ta("machine", "box:demo_003:6", "brief")}.value`);
  await type("machine", "box:demo_003:6", "brief", `${m1} Again.`);
  check("[save] Save edits waits for every importance in pass 2", await b.js(
    "document.getElementById('save-edits').disabled && document.getElementById('save-why').textContent === '2 texts need an importance'"
    + " && document.getElementById('save-edits').getAttribute('aria-describedby') === 'save-why'"), "");
  check("[primary] a text edit blocks marking: Save your edits first", (await prim()).why === "Save your edits first", J(await prim()));
  await type("machine", "box:demo_003:6", "brief", m1);
  await click(b, "#use-suggested");
  check("[importance] Use suggested for the rest, with Undo", (await toastText()) === "Suggested importance used for 2 texts. Undo", await toastText());
  check("[primary] importance answers go with the mark: Mark texts reviewed is enabled", (p => p.label === "Mark texts reviewed" && !p.off)(await prim()),
        J(await prim()));
  await click(b, "#primary");
  await b.until("document.getElementById('toast').textContent.startsWith('Texts marked reviewed.')", 5000);
  check("[mark] the toast, the pill and the primary", (await pillOf()) === "pill ok texts reviewed"
        && (await prim()).why === "Reviewed on this pass 2 draft" && !(await queueOf()).includes(WAITING), await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[mark] U reverts the mark: not reviewed, the importances empty again", (await pillOf()) === "pill todo not reviewed"
        && (await prim()).why === "2 texts need an importance" && (await queueOf()).includes(WAITING), J(await prim()));
  await b.js("sessionStorage.clear(), 0");

  // over a voice: the row's pill follows the plan
  await open("d1-s002", null);
  check("[script] a text over a voice carries the bad pill", await b.js(`(() => {
    const want = [...ListenReview.overVoiceIds(ListenPlan.simulate(ListenRoom.data, ListenRoom.entries(), ListenRoom.sw, ListenRoom.cps()))].sort().join();
    const got = [...document.querySelectorAll('#script li.text')].filter(li => li.querySelector('.st .pill.bad')).map(li => li.dataset.id).sort().join();
    return want === got; })()`), "");

  // narrow screens (Review Focus 5): the player above the script, not sticky, nothing sideways
  await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await open("d1-s003", null);
  check("[narrow] the player is above the script and not sticky; no sideways scroll", await b.js(`(() => {
    const pl = document.querySelector('.player'), sc = document.getElementById('script');
    return getComputedStyle(pl).position !== 'sticky' && pl.getBoundingClientRect().bottom <= sc.getBoundingClientRect().top + 1
      && document.documentElement.scrollWidth <= window.innerWidth; })()`), "");
  await b.send("Emulation.clearDeviceMetricsOverride");
```

    Fix `WAITING` to the reason the queue gives for unreviewed pass 2 texts at that time (grep `queue.py` and
    `pass2review.py`). The `p.p === undefined` term guards against `prim()` changing shape: drop it if it reads oddly.

- [ ] **Step 3: Run the full browser check and see the panel's checks fail**

Run: `set -o pipefail; node review/tools/listen-check.mjs 2>&1 | tail -40`
Expected: `SOME FAILED` from `[rate]` on (no `#use-rate` handler, no script rows).

- [ ] **Step 4: Rewrite `review/src/fleet_review/static/listen-panel.js`**

```js
// The listening room's script (ADR 0093): the placed lines and the texts in time order beside the player, each
// text with ✓ heard and an editor that opens in place; the Hearing segment; Save edits; importance; the header's
// one primary and its pill; Use this rate; the Timing and settings fold. The rules are listen-review.js's; this
// file does the DOM. Every string goes in with textContent.
"use strict";

function listenPanel(room) {
  const P = window.ListenPlan, J = window.Pass2Join, R = window.ListenReview, data = room.data;
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  };
  const button = (text, on, act) => {
    const b = el("button", "", text);
    b.type = "button";
    if (act) b.dataset.act = act;
    b.addEventListener("click", on);
    return b;
  };
  const clone = x => JSON.parse(JSON.stringify(x));
  const sec = $("listen"), list = $("script"), url = `/api/scene/${encodeURIComponent(data.scene)}`;
  const LABEL = { machine: "Pass 2", draft: "Draft" };
  const TEXT = ["brief", "full"];
  const LOST = "The room could not load this scene's pass 2 texts: reload the page.";
  const docOf = col => (col === "draft" ? data.draft : data.machine);
  const serverV2 = sec.dataset.hasV2 === "1";
  const hasV2 = serverV2 && P.isV2(data.machine);
  const lost = serverV2 && !hasV2; // final review M2: the server saw a pass 2 draft the room's own load lacks
  const suggestions = hasV2 ? R.suggestionsOf(data.machine) : {};
  const revert = async ids => { for (const id of [...ids].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`); };

  // ---- state: each column's answers and the saved copy they are compared with ----
  let cols = [], answers = {}, saved = {}, open = null, busy = false, lastLine = null, seq = 0, rateSaved = false;
  let hear = new Map(), over = new Set();
  let reviewed = !!document.querySelector(".phead .pstat .pill.ok");
  const savedOf = col => R.answersOf(docOf(col), col === "machine" ? data.corrected : null, col);
  const count = (col, fields) => (answers[col] ? R.dirtyCount(answers[col], saved[col], fields) : 0);
  const feed = col => room.setSource(col, P.sourceOf(docOf(col), R.bodyOf(docOf(col), answers[col])));
  const itemsOf = col => R.itemsOf(docOf(col));
  const rowOf = id => [...list.querySelectorAll("li.text")].find(li => li.dataset.id === id) || null;

  const both = ["machine", "draft"].filter(c => docOf(c));
  if (both.some(c => P.isV2(docOf(c))))
    for (const c of both.filter(c => !P.isV2(docOf(c))))
      $("notes").appendChild(el("p", "note", `The ${LABEL[c].toLowerCase()} is a v1 document and is not shown here: run fleet-review migrate-drafts`));

  function setup() {
    const all = ["machine", "draft"].filter(c => docOf(c)), typed = all.filter(c => P.isV2(docOf(c)));
    cols = typed.length ? typed : all;
    saved = {};
    answers = {};
    for (const c of cols) { saved[c] = savedOf(c); answers[c] = clone(saved[c]); }
    room.setCountCol(cols.includes("machine") ? "machine" : cols[0] || null);
    if (cols.length && !cols.includes(room.speaking())) room.speakFrom(cols[0]);
    $("hearing").hidden = cols.length < 2;
    $("hear-seg").replaceChildren(...cols.map(c => { const b = button(LABEL[c], () => room.speakFrom(c)); b.dataset.col = c; return b; }));
    $("script-empty").hidden = cols.length > 0;
    recount();
    overlaps();
    paintHearing();
    draw();
    sync();
  }

  // ---- the script ----
  function draw() {
    const col = room.speaking();
    lastLine = null;
    if (!col || !cols.includes(col)) { list.replaceChildren(); return; }
    list.replaceChildren(...R.scriptRows(data, itemsOf(col)).map(r => (r.kind === "line" ? lineRow(r) : textRow(col, r))));
    marks();
    const keep = open;
    open = null;
    const li = keep && rowOf(keep);
    if (li) openEditor(li);
  }
  function lineRow(r) {
    const li = el("li", "lrow line");
    li.dataset.line = r.key;
    li.append(el("span", "t num", R.mss(r.t)), el("span", "", r.line.speaker || `line ${r.line.order}`));
    return li;
  }
  function textRow(col, r) {
    const li = el("li", "lrow text");
    const b = button("", () => (open === r.id ? closeEditor(true) : openEditor(li)));
    li.dataset.id = r.id;
    b.setAttribute("aria-expanded", "false");
    const brief = answers[col][r.id].brief;
    b.append(el("span", "k", R.placeOf(r.item, data)), el("span", brief ? "txt" : "txt dim", brief || "No text yet"), el("span", "st"));
    li.appendChild(b);
    return li;
  }
  // a row's state at its end: over a voice (the plan says so), else ✓ heard, else nothing
  function marks() {
    const heard = room.heard();
    for (const li of list.querySelectorAll("li.text")) {
      const st = li.querySelector(".st"), id = li.dataset.id;
      st.replaceChildren();
      st.className = "st";
      if (over.has(id)) st.appendChild(el("span", "pill bad", "over a voice"));
      else if (heard.has(id)) { st.classList.add("heard"); st.textContent = "✓ heard"; }
    }
  }
  function recount() {
    const c = room.countCol();
    hear = c && room.sources[c] ? R.hearable(data, room.sources[c], room.sw) : new Map();
  }
  function overlaps() {
    if (!room.speaking()) { over = new Set(); return; }
    const measured = room.passDone() && room.spans().length > 0;
    const spans = measured ? P.warn(room.spans(), P.voiceSpans(data)) : P.simulate(data, room.entries(), room.sw, room.cps());
    over = R.overVoiceIds(spans);
  }
  const paintHearing = () => $("hear-seg").querySelectorAll("button").forEach(b =>
    b.setAttribute("aria-pressed", String(b.dataset.col === room.speaking())));

  // ---- the editor: one open at a time, under its row ----
  function closeEditor(focusRow) {
    const li = open ? rowOf(open) : null;
    open = null;
    list.querySelectorAll(".editor").forEach(x => x.remove());
    list.querySelectorAll("li.text > button").forEach(x => x.setAttribute("aria-expanded", "false"));
    if (focusRow && li) li.querySelector("button").focus();
  }
  function openEditor(li) {
    closeEditor(false);
    open = li.dataset.id;
    const ed = editor(room.speaking(), open), b = li.querySelector("button");
    ed.id = `editor-${++seq}`;
    b.setAttribute("aria-expanded", "true");
    b.setAttribute("aria-controls", ed.id);
    li.appendChild(ed);
  }
  function editor(col, id) {
    const item = itemsOf(col).find(x => x.id === id), ed = el("div", "editor"), n = ++seq;
    const [bcap, fcap] = R.capsOf(item, data.config);
    for (const [field, label, cap] of [["brief", "Brief", bcap], ["full", "Full", fcap]]) {
      const f = el("div", "field"), lab = el("label", "lab"), shown = el("span", "count");
      const ta = document.createElement("textarea");
      ta.id = `ta-${n}-${field}`;
      lab.htmlFor = ta.id;
      lab.append(el("span", "", label), shown);
      ta.rows = field === "brief" ? 2 : 3;
      ta.value = answers[col][id][field];
      Object.assign(ta.dataset, { col, key: id, field });
      const show = () => { const c = R.counter(J.chars(ta.value), cap); shown.textContent = c.text; shown.classList.toggle("over", c.over); };
      ta.addEventListener("input", () => {
        answers[col][id][field] = ta.value;
        show();
        const t = field === "brief" ? rowOf(id)?.querySelector(".txt") : null;
        if (t) { t.textContent = ta.value || "No text yet"; t.classList.toggle("dim", !ta.value); }
        feed(col);
      });
      show();
      f.append(lab, ta);
      ed.appendChild(f);
    }
    const fit = R.fitFact(item, room.cps());
    if (fit) ed.appendChild(el("p", "dim", fit));
    if ("importance" in answers[col][id]) ed.appendChild(importance(col, id));
    const btns = el("div", "btns");
    btns.appendChild(button("Speak", () => {
      room.cut(P.ALL);
      const a = answers[col][id];
      for (const t of [a.brief, a.full]) room.say(t, "description", id);
    }, "speak"));
    const key = item.key || (item.event !== undefined ? P.keyOf(item) : null);
    const line = key && data.lines.find(l => P.keyOf(l) === key);
    if (line) btns.appendChild(button("Play from here", () => {
      room.cut(P.ALL);
      const v = $("video");
      v.currentTime = Math.max(0, P.clipOf(data, line.t) - data.model.next_line_lead_s.value);
      v.play().catch(() => {});
    }, "from"));
    ed.appendChild(btns);
    const d = col === "machine" && answers.draft ? answers.draft[id] : null, m = answers[col][id];
    if (d && (d.brief !== m.brief || d.full !== m.full)) {
      btns.appendChild(button("Use the draft's text", () => useDraft(id), "use"));
      ed.appendChild(el("p", "dim draftsays", `Draft: “${d.full !== m.full ? d.full : d.brief}”`));
    }
    return ed;
  }
  function importance(col, id) {
    const wrap = el("div", "imp"), lab = el("span", "", "Importance"), seg = el("span", "seg");
    lab.id = `imp-${++seq}`;
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-labelledby", lab.id);
    seg.dataset.decision = "";
    const paint = () => seg.querySelectorAll("button").forEach(b => {
      const on = answers[col][id].importance === b.dataset.imp;
      b.setAttribute("aria-pressed", String(on));
      b.toggleAttribute("data-saved", on && saved[col][id].importance === b.dataset.imp); // a saved answer, never the model's
    });
    for (const v of ["essential", "detail"]) {
      const b = button(v, () => {
        answers[col][id].importance = answers[col][id].importance === v ? null : v; // pressing the pressed value clears it
        paint();
        feed(col);
      });
      b.dataset.imp = v;
      seg.appendChild(b);
    }
    paint();
    wrap.append(lab, seg);
    if (col === "machine" && suggestions[id]) wrap.appendChild(el("span", "dim", `Suggested: ${suggestions[id]}`));
    return wrap;
  }

  // ---- toasts with Undo: one Undo at a time (a second click would revert a revert); Undo answers "Undone." ----
  function undoable(message, undo, error = false) {
    let undoing = false;
    toast(message, error, async () => {
      if (undoing) return;
      undoing = true;
      try { await undo(); toast("Undone."); } catch (e) { toast(e.message, true); }
    });
  }
  function useDraft(id) {
    const before = clone(answers.machine), d = answers.draft[id];
    answers.machine[id] = { ...answers.machine[id], brief: d.brief, full: d.full };
    feed("machine");
    draw();
    undoable("Draft's text copied in.", () => { answers.machine = before; feed("machine"); draw(); });
  }
  // the server's state after a save or an Undo (ADR 0093: the pill tells the server's truth); `reset`: the columns
  // whose fields go back to what the server holds
  async function refresh(reset = []) {
    const r = await fetch(`${url}/listen`);
    if (!r.ok) throw new Error(`could not reload the room's texts (${r.status})`);
    const p = await r.json();
    Object.assign(data, { corrected: p.corrected, draft: p.draft, rate: p.rate });
    for (const c of cols) {
      saved[c] = savedOf(c);
      if (reset.includes(c)) { answers[c] = clone(saved[c]); feed(c); }
    }
    reviewed = hasV2 && !!data.corrected;
    const pill = document.querySelector(".phead .pstat .pill");
    if (pill && hasV2) { pill.className = `pill ${reviewed ? "ok" : "todo"}`; pill.textContent = reviewed ? "texts reviewed" : "not reviewed"; }
    if (reset.length) draw();
    sync();
  }

  // ---- the header, the dirty line and the script head's buttons follow the state ----
  function sync() {
    const all = cols.reduce((k, c) => k + count(c), 0);
    // what blocks marking: text edits, and the draft's importance (pass 2's importance answers go with the mark)
    const blocking = cols.reduce((k, c) => k + count(c, c === "machine" ? TEXT : undefined), 0);
    const miss = hasV2 ? R.missing(answers.machine, data.machine) : 0;
    $("dirty").textContent = all ? `${all} ${all === 1 ? "change" : "changes"} not saved` : "";
    const save = $("save-edits"), why = $("save-why"), blocked = count("machine") > 0 && miss > 0;
    save.hidden = !all;
    save.disabled = busy || blocked;
    why.textContent = blocked ? R.missingWhy(miss) : "";
    why.hidden = !blocked || !all;
    if (blocked) save.setAttribute("aria-describedby", "save-why"); else save.removeAttribute("aria-describedby");
    const use = $("use-suggested");
    use.hidden = !(hasV2 && room.speaking() === "machine" && miss > 0);
    use.textContent = `Use suggested for the rest (${miss})`;
    const s = lost ? { label: "Mark texts reviewed", act: "none", disabled: true, why: LOST }
      : R.primaryState({ hasV2, total: hear.size, heard: R.heardCount(hear, room.heard()), dirty: blocking, missing: miss, reviewed });
    const btn = $("primary");
    btn.textContent = s.label;
    btn.dataset.act = s.act;
    btn.disabled = s.disabled || busy;
    $("primary-why").textContent = s.why;
  }

  $("primary").addEventListener("click", () => {
    const btn = $("primary");
    if (btn.disabled || busy || btn.dataset.act === "none") return;
    if (btn.dataset.act === "mark") { markReviewed(); return; }
    const c = room.countCol();
    if (c && room.speaking() !== c) room.speakFrom(c); // heard counts on the texts the primary marks
    const at = btn.dataset.act === "keep" ? R.firstUnheardAt(hear, room.heard()) : null;
    const v = $("video");
    room.cut(P.ALL);
    v.currentTime = at === null ? 0 : Math.max(0, at - data.model.next_line_lead_s.value);
    v.play().catch(() => {}); // a refused play (no gesture, a failed load) leaves the clip paused
  });
  async function markReviewed() {
    busy = true;
    sync();
    try {
      const r = await post(`${url}/pass2v2`, { action: "texts", ...R.bodyOf(data.machine, answers.machine) });
      await refresh(["machine"]);
      undoable("Texts marked reviewed.", async () => { await revert(r.recorded); await refresh(["machine"]); });
    } catch (e) { toast(e.message, true); } finally { busy = false; sync(); }
  }
  $("save-edits").addEventListener("click", async () => {
    const todo = cols.filter(c => count(c) > 0);
    if (!todo.length || busy) return;
    busy = true;
    sync();
    const done = [], undos = [];
    const undoAll = async () => { for (const u of [...undos].reverse()) await u(); await refresh(done); };
    try {
      if (todo.includes("draft")) {
        const before = R.bodyOf(data.draft, saved.draft);
        const r = await post(`${url}/draft`, { action: "save", ...R.bodyOf(data.draft, answers.draft) });
        data.draft = r.draft;
        done.push("draft");
        undos.push(() => post(`${url}/draft`, { action: "save", ...before }));
      }
      if (todo.includes("machine")) {
        const r = await post(`${url}/pass2`, { action: "save", ...R.bodyOf(data.machine, answers.machine) });
        done.push("machine");
        undos.push(() => revert(r.recorded));
      }
      await refresh();
      undoable(R.saveMessage(done), undoAll);
    } catch (e) {
      if (!done.length) toast(e.message, true);
      else { // two requests, not atomic (ADR 0093): say which part is still unsaved; the draft's Undo stays
        await refresh().catch(() => {});
        undoable(`Draft saved; pass 2 edits not saved: ${e.message}`, undoAll, true);
      }
    } finally { busy = false; sync(); }
  });
  $("use-suggested").addEventListener("click", () => {
    const before = clone(answers.machine), r = R.useSuggested(answers.machine, data.machine);
    if (!r.n) return;
    answers.machine = r.answers;
    feed("machine");
    draw();
    undoable(`Suggested importance used for ${r.n} ${r.n === 1 ? "text" : "texts"}.`, () => { answers.machine = before; feed("machine"); draw(); });
  });
  $("draft-create").addEventListener("click", () =>
    post(`${url}/draft`, { action: "create" })
      .then(r => { data.draft = r.draft; room.setSource("draft", P.sourceOf(r.draft, null)); room.speakFrom("draft"); setup(); toast("Draft started."); })
      .catch(e => toast(e.message, true)));

  // ---- Esc closes the open text; a speech block in the strip opens its text ----
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || !open || e.ctrlKey || e.altKey || e.metaKey) return;
    e.preventDefault();
    closeEditor(true);
  });
  $("strip").addEventListener("click", e => {
    const r = e.target.closest("[data-key]");
    const li = r && rowOf(R.idOf(room.entries(), r.dataset.key));
    if (!li) return;
    if (open !== li.dataset.id) openEditor(li);
    li.scrollIntoView({ block: "nearest" });
  });

  // ---- the room's events ----
  room.on("change", () => { recount(); overlaps(); marks(); sync(); });
  room.on("pass", () => { overlaps(); marks(); rateSaved = false; syncRate(); });
  room.on("heard", () => { marks(); sync(); });
  room.on("hearing", () => { paintHearing(); draw(); sync(); });
  room.on("speak", key => {
    const id = key ? R.idOf(room.entries(), key) : null;
    for (const li of list.querySelectorAll("li.text")) {
      if (li.dataset.id === id) li.setAttribute("aria-current", "true"); else li.removeAttribute("aria-current");
    }
  });
  room.on("tick", () => {
    const l = room.openLine(), key = l ? P.keyOf(l) : null;
    if (key === lastLine) return;
    lastLine = key;
    for (const li of list.querySelectorAll("li.line")) li.classList.toggle("on", li.dataset.line === key);
  });

  // ---- the speech rate: nothing saves by itself; Use this rate after a full play with a voice, with Undo ----
  const useRate = $("use-rate");
  function syncRate() { useRate.hidden = rateSaved || !(room.passDone() && room.hasVoices() && room.samples().length > 0); }
  setInterval(syncRate, 1000);
  useRate.addEventListener("click", () => {
    const samples = room.samples().slice(-500).map(s => ({ chars: s.chars, seconds: Math.max(0.001, s.seconds) }));
    post("/api/speech-rate", { voice: room.voiceName(), rate_setting: room.rate(), samples })
      .then(r => {
        data.rate = r;
        rateSaved = true;
        syncRate();
        undoable(`Speech rate saved: ${Number(r.chars_per_s).toFixed(1)} characters a second.`, () =>
          post("/api/speech-rate/undo").then(u => { data.rate = u.rate; rateSaved = false; syncRate(); }));
      })
      .catch(e => toast(e.message, true));
  });

  // ---- Timing and settings: T's preview in one sentence; Save T with Undo; copy settings ----
  const slider = $("t-slider");
  slider.value = data.config.snap_t;
  function preview() {
    const T = Number(slider.value), same = Math.abs(T - data.config.snap_t) < 1e-9, save = $("save-t");
    $("t-out").textContent = `${T.toFixed(2)} s`;
    save.disabled = same;
    $("t-why").hidden = !same;
    if (same) save.setAttribute("aria-describedby", "t-why"); else save.removeAttribute("aria-describedby");
    const doc = data.draft || data.machine;
    if (data.kind !== "evt" || !data.shots || !data.lines.length || !doc || P.isV2(doc)) {
      slider.disabled = true;
      $("t-new").textContent = P.isV2(doc)
        ? "The T preview does not read pass2-v2 entries yet: code builds their skeleton (change T in pass2-config)."
        : "The T preview needs an in-engine scene with shots, lines and a draft or pass 2 output.";
      return;
    }
    const now = new Map(), later = new Map(), parts = [];
    for (const e of doc.lines) for (const s of e.shots || []) now.set(s, J.keyOf(e));
    const j = J.join(data.kind, data.start, data.end, data.lines, data.shots, { ...data.config, snap_t: T });
    for (const g of j.lines) for (const s of g.shots) later.set(s, J.keyOf(g));
    for (const s of data.shots.map(x => x.shot)) {
      const a = now.get(s) || "summary", b = later.get(s) || "summary";
      if (a !== b) parts.push(`shot ${s} moves ${b === "summary" ? "to the summary" : `to line ${b.split(":").pop()}`}`);
    }
    const had = new Set(doc.lines.map(J.keyOf)), will = new Set(j.lines.map(J.keyOf)), order = k => `line ${k.split(":").pop()}`;
    const gain = [...will].filter(k => !had.has(k)).map(order), lose = [...had].filter(k => !will.has(k)).map(order);
    if (gain.length) parts.push(`would get an entry: ${gain.join(", ")}`);
    if (lose.length) parts.push(`would lose its entry: ${lose.join(", ")}`);
    $("t-new").textContent = parts.length ? `At T = ${T.toFixed(2)} s, ${parts.join("; ")}` : "";
  }
  slider.addEventListener("input", preview);
  $("save-t").addEventListener("click", () => {
    const prev = data.config.snap_t;
    post("/api/pass2-config", { snap_t: Number(slider.value) })
      .then(cfg => {
        data.config = cfg;
        preview();
        undoable(`T saved: ${cfg.snap_t.toFixed(2)} s.`, () =>
          post("/api/pass2-config", { snap_t: prev }).then(c => { data.config = c; slider.value = c.snap_t; preview(); }));
      })
      .catch(e => toast(e.message, true));
  });
  $("copy-settings").addEventListener("click", () => {
    const cps = P.rateOf(room.samples());
    const text = P.settingsText(data.model, room.sw, {
      pacing: room.pacing(), voice: room.voiceName(), rate: room.rate(),
      measured: cps ? `measured ${cps.toFixed(1)} characters a second` : "not measured",
    });
    $("settings-text").textContent = text;
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error("no clipboard")))
      .then(() => toast("Settings copied."), () => toast("Copy failed: select the text below and copy it", true));
  });

  setup();
  preview();
  syncRate();
}

if (window.ListenRoom) listenPanel(window.ListenRoom);
else document.addEventListener("listen-ready", () => listenPanel(window.ListenRoom), { once: true });
```

- [ ] **Step 5: Run the checks and see them pass**

Run: `set -o pipefail; node review/tools/js-check.mjs 2>&1 | tail -3`,
`cd review && uv run pytest tests/test_pages.py tests/test_js.py -q`, then
`node review/tools/listen-check.mjs 2>&1 | tail -40`
Expected: `# fail 0`; pytest pass; `ALL PASS (N)`. A failing expected string that follows from the code above (the
T sentence, the script order on a demo scene) is fixed in the check only after reading what the page shows and
confirming it matches the spec's words; record each such fix in the ledger.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/listen-panel.js review/tools/design-rules.mjs review/tools/js-check.mjs review/tools/listen-check.mjs
git commit -m "rebuild(listen): the script, the editor in place, Save edits, the primary that follows heard, Use this rate (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 6: design-check, screenshots tooling, rulings and the learning log

**Files:**
- Modify: `review/tools/capture.mjs` (~64-73)
- Modify: `docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md` (a short build-rulings section)
- Modify: `docs/learning-log.md` (an entry)
- Test: `node review/tools/design-check.mjs`

- [ ] **Step 1: Run design-check and read it**

Run: `set -o pipefail; node review/tools/design-check.mjs 2>&1 | tail -30`
Expected: the listen route passes all seven rules and no drift case is reported stale. Fix what it reports in the
page (never by adding a drift entry): a size finding on a row button means the `list-row` kind is not matching
(`.lrow > button`); a disabled control without a visible reason means a missing `aria-describedby`; a colour finding
on the strip means a page token on the stage.

- [ ] **Step 2: capture.mjs.** Replace the `#entries` shot with the script and an open text:

```js
    // the script with a text's editor open, scrolled to it (ADR 0093)
    await b.js("document.querySelector('#script li.text button')?.click(); document.getElementById('script-sec').scrollIntoView({block: 'start', behavior: 'instant'}); 0");
    await shot(b, `listen-script-${t}`);
```

  (keep the taller viewport lines around it). Do not run capture here; the controller takes the screenshots before
  the merge (BRIEF step 3: light and dark, 1280 and 390).

- [ ] **Step 3: ADR 0093.** Append, keeping the status Proposed:

```markdown
## Build rulings: the listening room (2026-12-07)
Made while building, for the maintainer to accept with this ADR:
- "Every text heard" counts the texts the mod says in place at the current switches (a summary, describe or gap
  event, or a detail box's cue as its box opens); F at the box and A's hold count, Speak and Play from here never do.
  A text never said at these switches (a detail quiet moment at verbosity essential) is not counted.
- Heard counts only while hearing Pass 2 (the texts Mark texts reviewed marks); the room starts on Pass 2.
- Pass 2's unsaved importance answers go with Mark texts reviewed; text edits and draft edits block it.
- Save edits with a pass 2 importance missing is disabled with the same reason; a half-saved Save edits shows an
  error toast that keeps the draft's Undo.
- On a movie, Wait at boxes is shown disabled with "Movies have no text boxes".
- A list row that is one button is the design check's `list-row` kind (ADR 0091's List row, 44px min).
```

- [ ] **Step 4: Learning log.** Append to `docs/learning-log.md` an entry in the log's own format: what was built
  (the script view, heard, one primary, Use this rate with a server Undo), what was learned (a pure rules file keeps
  a 450-line DOM script testable; a heard rule must be defined over what the schedule actually says, or a default
  verbosity blocks the primary), the numbers (js-check, listen-check and design-check counts, the time the build
  took), and any failed attempt from the ledger with what it taught.

- [ ] **Step 5: Commit**

```bash
git add review/tools/capture.mjs docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md docs/learning-log.md
git commit -m "docs(listen): build rulings in ADR 0093, the learning log, the script's screenshot (ADR 0093)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

- [ ] **Step 6 (controller):** `scripts/check.sh` once, alone; screenshots with `review/tools/capture.mjs` at
  light/dark, 1280/390, looked at against `listen-a.html`; then the final review and the merge per BRIEF.

---

## Self-review (done while writing)

- **Spec coverage:** header (kicker, title, pill, fact, back link) T3; primary states T2 (rules) + T5 (wiring, Keep
  listening seek); Listen with bar T3 + T4 (pacing segment, rate ×) + T5 (Use this rate); no-voices note T3/T4; the
  split and sticky player T3; the script, rows, ✓ heard, over-a-voice pill, current-row bar, line rows turning ink T2
  + T5; the editor (labels, counter near the cap, fit fact, importance with `data-saved`, Speak, Play from here, Use
  the draft's text with the quote) T5; script head (Hearing, dirty line, Save edits) T3 + T5; the tail (Not placed,
  Keys, This scene + Pass 2 texts, two folds) T3; How this page works T3; dropped elements T3 (tests) + T4; Heard
  (in place, sessionStorage per sha, voices not needed) T2 + T4; Importance (suggested as a fact, Use suggested with
  Undo, pressing clears, draft unset allowed) T2 + T5; controls table: every row placed (Save T disabled with "T is
  unchanged" and Undo, Copy settings toast, Run pass 2 again with its reason, `#said` kept, switches in localStorage
  untouched) T3 + T5; speech rate (no automatic save, Use this rate, toast words, Undo via the new route, 409) T1 +
  T5; data and endpoints (shell's `data-pass2-sha`; payload unchanged; Save edits two requests, draft first) T3 + T5;
  keyboard (U, Esc) T4 + T5; narrow screens T3 (CSS) + T5 (check); toast with Undo rules T5; DRIFT D19/D20 T3;
  design-check T6; verification lines (pytest for speech-rate undo and the shell; listen-check play-through, mark,
  Undo, edit blocks with reason, reload keeps heard) T1, T3, T4, T5; mutation on the heard rule T2 (cue case) + T4
  (Speak, by hand).
- **The spec's "the shell gains the saved importances"** is met by the payload's `corrected` (your `pass2`
  correction on this draft), which `answersOf` reads; no second copy in the shell.
- **Placeholder scan:** each step carries its code or exact command; strings that depend on the demo's data (the
  script order, the T sentence) are compared with the page's own rules (`scriptRows`) or checked by parts.
- **Type consistency:** `ListenReview` names in Task 2's Interfaces match their uses in Tasks 4 and 5
  (`heardIdOf`, `idOf`, `hearable`, `firstUnheardAt`, `heardCount`, `heardStoreKey`, `primaryState`, `missingWhy`,
  `counter`, `fitFact`, `capsOf`, `answersOf`, `suggestionsOf`, `missing`, `useSuggested`, `dirtyCount`, `bodyOf`,
  `saveMessage`, `overVoiceIds`, `itemsOf`, `placeOf`, `scriptRows`, `mss`); `ListenRoom` additions in Task 4 match
  Task 5 (`heard()`, `countCol()`, `setCountCol`, `log()`, events `heard`, `speak`, `hearing`).
