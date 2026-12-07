# Pass 2 page in the design system, one text at a time: implementation plan

> Written against `feat/rebuild` at **ee1978097bbbc953155e96cc878db4251b0e0fbf** (`ee19780 rebuild(borders): ...`).
> **Re-checked against `30f12f7`** (after the chapter page merged): every file and line reference below was updated
> to that tip. Moved: `app.py` (`stage_done` 382, the page route 1346-1365, `save_pass2v2` 1366-1433), `pages.py`
> (line 30 now serves `chapter-plan.js`; `FIXED_ANCHOR`..`pass2_page` 1265-1349), `styleguide.py` (D8 611, T1 687,
> R2 696), `test_pages.py` (the pass 2 summary test 1006-1014), `test_styleguide.py` (R2 line 390), `check.sh:40`
> (the loop now has `chapter-check`), `review.css` (canonical `.lrow` at 1816). Unchanged: `store.py`, `capture.mjs`,
> `listen-check.mjs`, `design-check.mjs:39`, `cdp.mjs` KEYS, the `/* ---- queue ---- */` comment at 289.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The pass 2 page (`/scene/{scene}/pass2`) follows the approved board `pass2-b` ("One text at a time"): a list
beside one large text, a verdict moves on to the next text without one, keys J/K, 1/2/3, E/D, U and Esc, one atomic
**Save review** (a new `review` action written in one SQLite transaction) with an Undo toast, importance shown as a
muted "Suggested: <level>" with nothing pre-selected plus "Use suggested for the rest (N)" with Undo, labelled fields
and no browser radios. And, decided by the maintainer on 2026-12-07: **the queue shows one pass 2 card per scene**, not
one per reason, so the open and done counts count the same units.

**Architecture:** Server: `Store.add_many` (one transaction), a `review` action on `POST /api/scene/{scene}/pass2v2`
that validates all three parts before writing, and `pass2review.scene_cards` folding a scene's pass 2 items into one
card. Markup moves out of the 2305-line `pages.py` into a new focused `pass2page.py` (place words, flag notes, the
server-rendered texts). Browser: a pure `pass2-plan.js` (global `Pass2Plan`, tested in Node by `js-check.mjs`) holds
every rule; `pass2.js` is rewritten to draw from it. A new `pass2-check.mjs` drives the page in Edge.

**Tech Stack:** Python 3.11, FastAPI, SQLite (`sqlite3`, autocommit connection), plain browser JavaScript (no npm),
pytest, Node 22 (`node:test`), headless Edge through `review/tools/cdp.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-07-pages-redesign-design.md`, sections "Shared pieces" (the toast with Undo,
`data-saved`), "Pass 2 (`/scene/{scene}/pass2`)" (all subsections), "Listening room → Importance" (the shared
importance rule), "Verification" (the pass 2 bullets). ADR `docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md`
(Proposed). The approved board is outside the repo (`tmp\concepts2\pass2-b.html` with `pass2-kit.js`; the controller
has it; never commit that path). Design rules: `.claude/skills/fleet-design/SKILL.md` (load it before Task 5 and 6).

## Rulings on spec gaps (the controller records these in the ledger)

1. **"Answered" means importance.** Save review is disabled until every box and quiet-moment text has an importance
   (the spec's rule); verdicts are not required (only sampled ones are queued, and a partial verdict set is valid).
2. **The review action's verdicts replace the saved map** (the page holds every verdict, so pressing a pressed verdict
   to clear it must clear it on save). The `verdicts` action keeps merging, unchanged, for the room and scripts.
3. **The texts' importance and the `importance` map must agree** when both are sent; otherwise 400, nothing written.
4. **Importance is pressed only from the effective `pass2.importance` row on this hash** (spec, "Nothing
   pre-selected"), never from the texts row (today's texts rows may hold the model's value sent unchanged).
5. **Place in words without the script table:** a box text is "At <Label>'s line" from the entry's own `label`
   (through `pass2rules.TOKEN_FALLBACKS`), else "At line N" (N = the line's place in the scene); a quiet moment is
   "After line N", "At the start" or "At m:ss" (movie); fixed texts "Before the first line", "Before playback",
   "After the movie". The type goes to the muted fact line ("Quiet moment · in the sample · room for 90 characters").
6. **`maxlength` is dropped** from the textareas, so an over-cap text can be seen and fixed (the counter and the
   disabled reason say so). The full text's reason says "the full text is N over".
7. **The queue card's reason is every sentence of the scene's pass 2 items, in order** (several flags become one
   sentence: "Pass 2 flagged this scene: join-low, silent-unsure."). File problems stay separate notes.
8. **The page opens on the first text without a verdict** (the first text when all have one).
9. **Toast copy:** "Review saved: 2 texts, 1 importance, 5 verdicts." (parts with a zero left out; "Review saved." when
   nothing changed, i.e. a first confirm); "Used the suggestion for 2 texts." for the rest button; "Undone." after
   either Undo. "Use suggested for the rest (N)" is hidden when N is 0.
10. **No cross-fade:** the pane swaps instantly (calm motion; nothing to turn off under reduced motion).
11. **Undo of Save review** reverts the recorded ids newest first and restores the page's saved copy and pill; the
    answers on screen stay as they are and so count as unsaved again.
12. The spec's `toast(message, {undo})` is `toast(message, false, undo)` in `review.js` (it already exists); the page
    uses that.

## Global Constraints

- Python tests from `review/`: `uv run pytest tests/<file>.py -q`. Node pure checks: `node review/tools/js-check.mjs`
  (from the repo root). Browser checks (`pass2-check.mjs`, `design-check.mjs`, `listen-check.mjs`) only where a task
  says so, and **never two browser runs at once**. `scripts/check.sh` runs once, by the controller, at the end.
- Every behaviour change has a test that is red without it (run it red first; say so in the report).
- Exact copy: title `Pass 2 texts`; kicker `Scene d1-s003`; pills `not reviewed` (`todo`) / `texts reviewed` (`ok`);
  summary `4 of 7 have a verdict.` / `Every text has a verdict.` / `No texts in this draft.`; primary `Save review`;
  reasons `<place>: the brief is 12 over`, `<place>: the full text is 1 over`, `1 text needs an importance`,
  `2 texts need an importance`, `Saved; nothing new`; list marks `✓ judged`, pill `too long`, `to check`; segments
  `Essential` `Detail` (kbd E, D), `Correct` `Wrong` `Unsure` (kbd 1 2 3); `Suggested: essential`;
  `Use suggested for the rest (N)`; dirty `1 change not saved` / `3 changes not saved`; note `Check.` + flag words;
  folds `How this page works`, `About this draft`; links `Listen to the scene`, `Borders`, `History`.
- Endpoints: `POST /api/scene/{scene}/pass2v2` keeps `texts`, `importance`, `verdicts` exactly as today (the listening
  room and `listen-check.mjs` use them) and gains `review`. Undo uses `POST /api/correction/{id}/revert`.
- Design rules: one enabled `.btn.p`; a disabled control's reason visible, linked by `aria-describedby`, shown only
  while disabled; no line saying what a button will do; nothing pre-selected (a pressed option in a `[data-decision]`
  group carries `data-saved` only when it came from the corrections log); controls 40px; text 4.5:1, edges 3:1;
  canonical kinds only (`.seg`, `.lrow`, `.btn`, `.btn.p`, `.pill`, `.note`, `.dim`, `.dirty`, `kbd`, `details`).
- Never read footage or `D:/fleet-footage`; invented demo data only; no absolute user paths in the repo.
- CSS for this page goes in **one block inserted immediately before the `/* ---- queue ---- */` comment** in
  `review.css` (around line 289), not at the end of the file (the chapter page appends there in parallel).
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- ADR 0093 stays **Proposed**. Do not touch chapter-only files (`chapter.py`, `static/chapter.js`, the chapter tests).

## Review Focus

1. **A pass2.json with no entries** (the queue tests write one): the page renders "No texts in this draft.", the
   script throws nothing, the list is empty, Save review is enabled when not yet reviewed (pinned: Task 5 HTTP test,
   Task 4 `progressLine([])`, Task 6 guards `sections.length`).
2. **Save review clicked twice quickly:** one request, not two (a second set of rows would make the first Undo revert
   the wrong rows). Pinned in Task 6: `pass2-check.mjs` counts POSTs after a double click.
3. **A flag reason naming a line whose key is a prefix of another** (`demo:1` and `demo:12`): the note lands only on
   the text it concerns. Pinned in Task 5 `test_flag_notes_match_whole_line_keys`.
4. **A label or id carrying HTML or quotes** in pass2.json: escaped in the heading, the list and `data-*` attributes.
   Pinned in Task 5 `test_labels_and_ids_are_escaped`.
5. **Answers saved on an older pass2.json** (pass 2 ran again): nothing pressed, nothing `data-saved`, pill
   `not reviewed`. Pinned in Task 5 `test_answers_on_an_older_pass2_are_not_pressed`.

---

## File map

| File | Change | Responsibility |
|---|---|---|
| `review/src/fleet_review/store.py` | modify | `add_many` (one transaction); `add` delegates to it |
| `review/src/fleet_review/app.py` | modify | `texts_answer`, `verdicts_ok`, `review_rows`; the `review` action; `scene_cards` in `extra_items`; route calls `pass2page.render` |
| `review/src/fleet_review/pass2review.py` | modify | `scene_cards`; flags as one sentence |
| `review/src/fleet_review/pass2page.py` | **create** | the page's markup: place words, flag notes, texts, list, header |
| `review/src/fleet_review/pages.py` | modify | drop `pass2_page`, `_anchor`, `FIXED_ANCHOR`; serve `pass2-plan.js` |
| `review/src/fleet_review/static/pass2-plan.js` | **create** | pure rules (`Pass2Plan`) |
| `review/src/fleet_review/static/pass2.js` | rewrite | the DOM: one text at a time, keys, save, Undo |
| `review/src/fleet_review/static/review.css` | modify | the `/* ---- pass 2 ---- */` block |
| `review/src/fleet_review/styleguide.py` | modify | delete drift D8 and R2; T1 no longer lists pass 2 |
| `review/tools/pass2-check.mjs` | **create** | the browser check |
| `review/tools/cdp.mjs` | modify | `press` knows 1 2 3 j k e d |
| `review/tools/js-check.mjs`, `design-check.mjs`, `capture.mjs`, `listen-check.mjs` | modify | Pass2Plan tests; `save-review` ready selector; the queue reason join |
| `scripts/check.sh` | modify | `pass2-check` in the `review_js` loop |
| tests: `test_store.py`, `test_pass2review.py`, `test_queue_app.py`, `test_pass2page.py` (**create**), `test_pages.py`, `test_styleguide.py` | modify | below |
| `docs/superpowers/specs/2026-12-07-pages-redesign-design.md`, `docs/adr/0093-...md`, `docs/learning-log.md` | modify | the one-card decision; the log |

---

### Task 1: `Store.add_many`, all rows or none

**Files:**
- Modify: `review/src/fleet_review/store.py:74-106` (`add`)
- Test: `review/tests/test_store.py`

**Interfaces:**
- Produces: `Store.add_many(rows: list[dict]) -> list[Correction]`. Each dict has `scene`, `target`, `kind`, `value`
  and optional `based_on`, `producer`, `reason`, `supersedes` (default None). All rows share one `made_at`. Raises
  `ValueError` for an unknown kind before writing anything; any other exception rolls back and is re-raised.
  `Store.add(...)` keeps its signature and returns `self.add_many([...])[0]`.

- [ ] **Step 1: Write the failing tests** (append to `review/tests/test_store.py`)

```python
def test_add_many_writes_every_row_in_order_with_one_time(store):
    got = store.add_many(
        [
            {
                "scene": "s",
                "target": "pass2",
                "kind": "set",
                "value": {"a": 1},
                "based_on": "h",
                "producer": "m",
            },
            {
                "scene": "s",
                "target": "pass2.verdict",
                "kind": "set",
                "value": {"b": 2},
                "based_on": "h",
            },
        ]
    )
    assert [c.target for c in got] == ["pass2", "pass2.verdict"] and got[0].id < got[1].id
    assert got[0].made_at == got[1].made_at and got[0].producer == "m" and got[1].producer is None
    assert store.history("s") == got


def test_add_many_leaves_no_row_when_one_fails_mid_list(store):
    # the second row breaks the table's CHECK (only a revert supersedes): the first must not stay
    with pytest.raises(sqlite3.IntegrityError):
        store.add_many(
            [
                {"scene": "s", "target": "pass2", "kind": "set", "value": 1},
                {
                    "scene": "s",
                    "target": "pass2.verdict",
                    "kind": "set",
                    "value": 2,
                    "supersedes": 1,
                },
            ]
        )
    assert store.history() == []
    store.add("s", "pass2", "set", 1)  # the connection still works after the rollback
    assert len(store.history()) == 1


def test_add_many_leaves_no_row_when_a_value_cannot_be_stored(store):
    with pytest.raises(TypeError):
        store.add_many(
            [
                {"scene": "s", "target": "a", "kind": "set", "value": 1},
                {"scene": "s", "target": "b", "kind": "set", "value": object()},
            ]
        )
    assert store.history() == []


def test_add_many_refuses_an_unknown_kind_before_writing(store):
    with pytest.raises(ValueError):
        store.add_many(
            [
                {"scene": "s", "target": "a", "kind": "set", "value": 1},
                {"scene": "s", "target": "b", "kind": "edit", "value": 2},
            ]
        )
    assert store.history() == []
```

- [ ] **Step 2: Run them red**

Run: `cd review && uv run pytest tests/test_store.py -q`
Expected: the four new tests FAIL with `AttributeError: 'Store' object has no attribute 'add_many'`.

- [ ] **Step 3: Implement** (replace `add` in `store.py`)

```python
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
    return self.add_many([{"scene": scene, "target": target, "kind": kind, "value": value, "based_on": based_on,
                           "producer": producer, "reason": reason, "supersedes": supersedes}])[0]  # fmt: skip


def add_many(self, rows: list[dict]) -> list[Correction]:
    """Several rows in one transaction, all or none (the pass 2 page's Save review, ADR 0093): three separate
    INSERTs could leave the texts reviewed with the verdicts lost. Every row shares one made_at."""
    for r in rows:
        if r["kind"] not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, not {r['kind']!r}")
    made_at = datetime.now(UTC).isoformat(timespec="seconds")
    ids = []
    with self._lock:
        self._db.execute("BEGIN")
        try:
            for r in rows:
                cur = self._db.execute(
                    "INSERT INTO correction (made_at, scene, target, kind, value, based_on, producer, reason,"
                    " supersedes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (made_at, r["scene"], r["target"], r["kind"], json.dumps(r["value"]), r.get("based_on"),
                     r.get("producer"), r.get("reason"), r.get("supersedes")),
                )  # fmt: skip
                ids.append(cur.lastrowid)
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")
    return [self.get(i) for i in ids]
```

Also update the comment at `store.py:63-64`: "isolation_level=None: autocommit; `add_many` opens its own transaction
with BEGIN ... COMMIT."

- [ ] **Step 4: Run them green, then the store's neighbours**

Run: `cd review && uv run pytest tests/test_store.py tests/test_pass2review.py tests/test_history.py -q`
(skip any file that does not exist). Expected: PASS.

- [ ] **Step 5: Mutation check.** Temporarily delete the `BEGIN`/`ROLLBACK`/`COMMIT` lines (each INSERT then
  autocommits); `test_add_many_leaves_no_row_when_one_fails_mid_list` and `..._a_value_cannot_be_stored` must FAIL.
  Restore. (Or run `scripts/mutate.py` on that span if it supports it; report which.)

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/store.py review/tests/test_store.py
git commit -m "feat(store): add_many writes several corrections in one transaction (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 2: the `review` action on `POST /api/scene/{scene}/pass2v2`

**Files:**
- Modify: `review/src/fleet_review/app.py:1366-1433` (`save_pass2v2`)
- Test: `review/tests/test_pass2review.py`

**Interfaces:**
- Consumes: `Store.add_many` (Task 1); `pass2review.importance_value(doc, confirmed) -> dict` (raises ValueError);
  `pass2review.VERDICTS == ("correct", "wrong", "unsure")`.
- Produces: `POST /api/scene/{scene}/pass2v2` with body
  `{"action": "review", "texts": [{"id", "brief", "full", "importance"?}], "importance"?: {id: level}, "verdicts"?: {id: verdict}}`
  answers `{"recorded": [texts_id, importance_id?, verdict_id?]}` (in that order); 400 with every problem joined by
  `"; "` and nothing written. Verdicts **replace** the saved map (ruling 2).

- [ ] **Step 1: Write the failing tests** (append to `review/tests/test_pass2review.py`)

```python
REVIEW_TEXTS = [
    {"id": "orientation", "brief": "Morning.", "full": "Morning in a square."},
    {
        "id": "box:demo_002:3",
        "brief": "A satchel.",
        "full": "A satchel on the cobbles.",
        "importance": "essential",
    },
]


def review(client, texts=REVIEW_TEXTS, **extra):
    return client.post(
        "/api/scene/ch1-s002/pass2v2", json={"action": "review", "texts": texts, **extra}
    )


def test_review_writes_texts_importance_and_verdicts_in_that_order(scene, store, client):
    r = review(client, importance={"box:demo_002:3": "essential"},
               verdicts={"orientation": "correct", "box:demo_002:3": "unsure"})  # fmt: skip
    assert r.status_code == 200, r.text
    rows = [store.get(i) for i in r.json()["recorded"]]
    assert [c.target for c in rows] == [pr.TEXTS, pr.IMPORTANCE_T, pr.VERDICT_T]
    sha = pr.load_v2(scene)[1]
    assert all(c.based_on == sha for c in rows) and rows[0].made_at == rows[2].made_at
    assert rows[0].kind == "set" and rows[0].value == {
        "entries": REVIEW_TEXTS
    }  # essential differs from the model
    assert rows[1].kind == "set" and rows[1].value["entries"] == {
        "box:demo_002:3": {"model": "detail", "confirmed": "essential"}
    }
    assert rows[2].value == {"model": "m:1", "prompt_version": "pass2-v2",
                             "entries": {"orientation": "correct", "box:demo_002:3": "unsure"}}  # fmt: skip


def test_review_without_importance_or_verdicts_writes_the_texts_row_only(scene, store, client):
    texts = [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "importance": "detail"}]
    r = review(client, texts=texts)
    assert r.status_code == 200, r.text
    (c,) = [store.get(i) for i in r.json()["recorded"]]
    assert (
        c.target == pr.TEXTS and c.kind == "confirm"
    )  # unchanged texts confirm, as the texts action does


def test_review_writes_through_add_many_once(scene, store, client, monkeypatch):
    sizes, real = [], store.add_many
    monkeypatch.setattr(store, "add_many", lambda rows: sizes.append(len(rows)) or real(rows))
    monkeypatch.setattr(
        store, "add", lambda *a, **k: pytest.fail("Save review writes through add_many only")
    )
    assert (
        review(
            client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "wrong"}
        ).status_code
        == 200
    )
    assert sizes == [3]


@pytest.mark.parametrize(
    "extra",
    [
        {"verdicts": {"orientation": "maybe"}},
        {"verdicts": {"nobody": "correct"}},
        {"verdicts": ["correct"]},
        {"importance": {"orientation": "essential"}},  # not a box or quiet-moment text
        {"importance": {"box:demo_002:3": "detail"}},  # disagrees with the texts' essential
        {"importance": "essential"},
        {
            "texts": [
                {"id": "orientation", "brief": "Morning at box:demo_002:3.", "full": "x"},
                REVIEW_TEXTS[1],
            ]
        },
        {"texts": "x"},
    ],
)
def test_a_bad_part_writes_nothing_not_even_the_texts(scene, store, client, extra):
    body = {
        "action": "review",
        "texts": REVIEW_TEXTS,
        "verdicts": {"orientation": "correct"},
        **extra,
    }
    r = client.post("/api/scene/ch1-s002/pass2v2", json=body)
    assert r.status_code == 400, r.text
    assert store.history("ch1-s002") == []


def test_a_review_with_two_bad_parts_names_both(scene, client):
    r = review(client, importance={"orientation": "essential"}, verdicts={"orientation": "maybe"})
    assert r.status_code == 400
    assert (
        "a verdict is correct, wrong or unsure" in r.text and "every box and silent entry" in r.text
    )


def test_review_verdicts_replace_the_saved_map_so_a_cleared_verdict_clears(scene, store, client):
    review(client, importance={"box:demo_002:3": "essential"},
           verdicts={"orientation": "correct", "box:demo_002:3": "wrong"})  # fmt: skip
    assert review(client, verdicts={"orientation": "correct"}).status_code == 200
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {"orientation": "correct"}


def test_the_single_actions_still_work(scene, store, client):
    # the listening room and scripts keep texts, importance and verdicts (merging) as before
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"orientation": "correct"}},
    )
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"box:demo_002:3": "wrong"}},
    )
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {
        "orientation": "correct",
        "box:demo_002:3": "wrong",
    }
```

- [ ] **Step 2: Run them red**

Run: `cd review && uv run pytest tests/test_pass2review.py -q -k "review or single_actions"`
Expected: the `review` tests FAIL (400 "action must be texts, importance or verdicts", or the `add_many` spy never
called); `test_the_single_actions_still_work` PASSES (it guards the refactor).

- [ ] **Step 3: Implement.** In `app.py`, replace the body of `save_pass2v2` (lines 1358-1424) and add three helpers
  just above it (inside `create_app`, so they see `data`, `store`, `listen`):

```python
VERDICT_WHY = "a verdict is correct, wrong or unsure, on an entry of this scene"
IMPORTANCE_WHY = "entries must map entry ids to essential or detail"


def texts_answer(doc: dict, entries) -> tuple[str, dict]:
    """The texts row (kind, value) as the texts action writes it, checked with pass 2's own rules; ValueError
    naming every problem."""
    if not isinstance(entries, list) or not all(
        isinstance(e, dict) and isinstance(e.get("id"), str) for e in entries
    ):
        raise ValueError("entries must be a list of {id, brief, full} objects")
    answer = {"entries": entries}
    skeleton = [{k: v for k, v in e.items() if k not in ("brief", "full")} for e in doc["entries"]]
    for e in skeleton:  # pass 2's skeleton, with importance only where it is fixed
        if e["type"] in pass2rules.PROPOSES:
            e.pop("importance", None)
    found = pass2rules.validate_answer(answer, doc["kind"], skeleton, pass2rules.Checks(**doc["checks"]),
                                       listen.load_config(data))  # fmt: skip
    if found:
        raise ValueError("; ".join(p["message"] for p in found))
    mine = {e["id"]: e for e in entries}

    def unchanged(e: dict) -> bool:
        m = mine[e["id"]]
        same_imp = e["type"] not in pass2rules.PROPOSES or m.get("importance") == e.get(
            "importance"
        )
        return m["brief"] == e["brief"] and m["full"] == e["full"] and same_imp

    return ("confirm" if all(unchanged(e) for e in doc["entries"]) else "set"), answer


def verdicts_ok(doc: dict, entries) -> bool:
    ids = {e["id"] for e in doc["entries"]}
    return (
        isinstance(entries, dict)
        and set(entries) <= ids
        and all(isinstance(v, str) and v in pass2review.VERDICTS for v in entries.values())
    )


def review_rows(scene: str, doc: dict, sha: str, body: dict) -> list[dict]:
    """Save review (ADR 0093): the texts row, then the importance and verdict rows when sent, with the values the
    single actions write; every check runs first and HTTPException(400) names every problem, nothing written.
    The verdicts replace the saved map: the page holds every verdict, so a cleared one must clear."""
    problems: list[str] = []
    rows: list[dict] = []
    texts, imp, ver = body.get("texts"), body.get("importance"), body.get("verdicts")
    try:
        kind, answer = texts_answer(doc, texts)
        rows.append({"scene": scene, "target": pass2review.TEXTS, "kind": kind, "value": answer,
                     "based_on": sha, "producer": doc["model"]})  # fmt: skip
    except ValueError as e:
        problems.append(str(e))
    if imp is not None:
        if not isinstance(imp, dict) or not all(isinstance(v, str) for v in imp.values()):
            problems.append(IMPORTANCE_WHY)
        else:
            try:
                value = pass2review.importance_value(doc, imp)
            except ValueError as e:
                problems.append(str(e))
            else:
                said = {e.get("id"): e.get("importance") for e in texts if isinstance(e, dict)} if isinstance(
                    texts, list) else {}  # fmt: skip
                if any(said.get(i) != v for i, v in imp.items()):
                    problems.append("the texts and the importance answers disagree")
                agree = all(x["model"] == x["confirmed"] for x in value["entries"].values())
                rows.append({"scene": scene, "target": pass2review.IMPORTANCE_T,
                             "kind": "confirm" if agree else "set", "value": value, "based_on": sha,
                             "producer": doc["model"]})  # fmt: skip
    if ver is not None:
        if not verdicts_ok(doc, ver):
            problems.append(VERDICT_WHY)
        else:
            rows.append({"scene": scene, "target": pass2review.VERDICT_T, "kind": "set", "based_on": sha,
                         "value": {"model": doc["model"], "prompt_version": doc["prompt_version"],
                                   "entries": ver}})  # fmt: skip
    if problems:
        raise HTTPException(400, "; ".join(problems))
    return rows


@app.post("/api/scene/{scene}/pass2v2")
def save_pass2v2(scene: str, body: dict):
    view_of(scene)
    got = load_v2(scene)
    if got is None:
        raise HTTPException(404, "no pass2.json (pass2-v2) for this scene")
    doc, sha = got
    action = body.get("action")
    entries = body.get("entries")
    if action == "review":
        return {"recorded": [c.id for c in store.add_many(review_rows(scene, doc, sha, body))]}
    if action == "texts":
        try:
            kind, answer = texts_answer(doc, entries)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        c = store.add(scene, pass2review.TEXTS, kind, answer, based_on=sha, producer=doc["model"])
    elif action == "importance":
        if not isinstance(entries, dict) or not all(isinstance(v, str) for v in entries.values()):
            raise HTTPException(400, IMPORTANCE_WHY)
        try:
            value = pass2review.importance_value(doc, entries)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        agree = all(x["model"] == x["confirmed"] for x in value["entries"].values())
        c = store.add(scene, pass2review.IMPORTANCE_T, "confirm" if agree else "set", value, based_on=sha,
                      producer=doc["model"])  # fmt: skip
    elif action == "verdicts":
        if not verdicts_ok(doc, entries):
            raise HTTPException(400, VERDICT_WHY)
        prev, _ = pass2review.effective_on(store, scene, pass2review.VERDICT_T, sha)
        merged = {**(prev.value["entries"] if prev else {}), **entries}
        c = store.add(scene, pass2review.VERDICT_T, "set", {"model": doc["model"],
                      "prompt_version": doc["prompt_version"], "entries": merged}, based_on=sha)  # fmt: skip
    else:
        raise HTTPException(400, "action must be texts, importance, verdicts or review")
    return {"recorded": [c.id]}
```

- [ ] **Step 4: Run green, then the whole file**

Run: `cd review && uv run pytest tests/test_pass2review.py -q`
Expected: PASS (including `test_malformed_bodies_are_400_never_500`).

- [ ] **Step 5: Mutation check.** Make `review_rows` append the verdict row even when `verdicts_ok` fails (move the
  `rows.append` out of the `else`) and confirm the `{"verdicts": {"orientation": "maybe"}}` case still fails only on
  the status, then revert; make `save_pass2v2` call `store.add` per row instead of `add_many` and confirm
  `test_review_writes_through_add_many_once` FAILS. Restore.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/app.py review/tests/test_pass2review.py
git commit -m "feat(pass2): one review action writes texts, importance and verdicts atomically (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 3: one pass 2 card per scene in the queue

The maintainer's decision (2026-12-07): `stage_done` (`app.py:382-400`) counts one done unit per pass 2 scene, but
`pass2review.queue_items` and `verdict_items` emit one open item per reason (texts, importance, each flag, ran again,
sampled verdicts, unsure, full review), so a scene could add 4 to "open" and 1 to "done".

**Files:**
- Modify: `review/src/fleet_review/pass2review.py` (imports at line 7; flags at lines 175-176; new `scene_cards`)
- Modify: `review/src/fleet_review/app.py:269-276` (`extra_items`)
- Modify: `review/tools/listen-check.mjs:835` (the queue reasons are now one sentence per card)
- Test: `review/tests/test_pass2review.py`, `review/tests/test_queue_app.py`

**Interfaces:**
- Produces: `pass2review.scene_cards(items: list[QueueItem]) -> list[QueueItem]`: stage-0 items and non-`pass2`
  panels pass through in order; the stage > 0 `pass2` items of each scene become one item (the first one's fields)
  whose `reason` is every distinct reason joined by a space, appended after the pass-through items.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_pass2review.py`:

```python
def test_the_queue_shows_one_pass2_card_per_scene_with_every_reason(scene, data, store):
    from fleet_review.sources import load_scenes

    scenes = load_scenes(data)
    items = pr.scene_cards(
        pr.queue_items(data, scenes, store) + pr.verdict_items(data, scenes, store)
    )
    (card,) = [i for i in items if i.scene == "ch1-s002"]
    assert (card.stage, card.panel, card.kind, card.url) == (
        5,
        "pass2",
        "pass2",
        "/scene/ch1-s002/pass2",
    )
    for said in (IMPORTANCE, TEXTS_WAIT, "Pass 2 flagged this scene: silent-unsure.",
                 "2 sampled entries need a verdict."):  # fmt: skip
        assert said in card.reason


def test_a_file_problem_stays_a_note_beside_the_card():
    from fleet_review.state import QueueItem

    note = QueueItem("s1", "pass2", 0, "Can't read: x", url="/scene/s1", kind="problem")
    a = QueueItem("s1", "pass2", 5, "A.", url="/scene/s1/pass2", kind="pass2")
    b = QueueItem("s1", "pass2", 5, "B.", url="/scene/s1/pass2", kind="pass2")
    other = QueueItem("s2", "bible", 5, "C.", url="/chapter/ch1/bible", kind="bible")
    got = pr.scene_cards([note, a, b, a, other])
    assert [(i.scene, i.stage, i.reason) for i in got] == [
        ("s1", 0, "Can't read: x"),
        ("s2", 5, "C."),
        ("s1", 5, "A. B."),
    ]


def test_several_flags_are_one_sentence(scene, data, store):
    doc = {
        **DOC,
        "flags": [{"flag": "join-low", "reasons": []}, {"flag": "silent-unsure", "reasons": []}],
    }
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    assert "Pass 2 flagged this scene: join-low, silent-unsure." in reasons_of(
        scene, data, store, "ch1-s002"
    )
```

Append to `review/tests/test_queue_app.py`:

```python
def test_a_pass2_scene_is_one_card_so_open_and_done_count_the_same_units(client, data, store):
    # maintainer, 2026-12-07: one card per scene, not one per reason. stage_done counts a pass 2 scene once, so the
    # open count must too, or "done of total" drifts by the number of reasons
    import json

    from test_pass2review import DOC, TEXTS_WAIT

    before = progress_of(client).stage_open[5]
    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(
        json.dumps(DOC), encoding="utf-8"
    )  # texts, importance, a flag, verdicts all wait
    cards = [i for i in queue(client) if i["panel"] == "pass2" and i["scene"] == "ch1-s002"]
    assert len(cards) == 1 and TEXTS_WAIT in cards[0]["reason"]
    assert progress_of(client).stage_open[5] == before + 1
```

- [ ] **Step 2: Run them red**

Run: `cd review && uv run pytest tests/test_pass2review.py tests/test_queue_app.py -q -k "card or flags_are_one"`
Expected: FAIL (`AttributeError: ... has no attribute 'scene_cards'`; the queue test sees 4 cards, open + 4).

- [ ] **Step 3: Implement**

`pass2review.py` line 7: `from dataclasses import dataclass, replace`.

Replace lines 175-176 (the per-flag loop) with:

```python
names = [
    f["flag"]
    for f in doc.get("flags", [])
    if isinstance(f, dict) and isinstance(f.get("flag"), str)
]
if names:  # one sentence for every flag: the card lists reasons, not one per flag
    out.append(item(f"Pass 2 flagged this scene: {', '.join(names)}."))
```

Add after `_problem`:

```python
def scene_cards(items: list[QueueItem]) -> list[QueueItem]:
    """One Check card per pass 2 scene (maintainer, 2026-12-07): stage_done counts a pass 2 scene once, so the open
    count must count scenes too. The card's reason is every distinct sentence of the scene's items, in order; a file
    problem (stage 0) stays a note of its own."""
    cards: dict[str, QueueItem] = {}
    out: list[QueueItem] = []
    for i in items:
        if i.stage == 0 or i.panel != "pass2":
            out.append(i)
        elif i.scene not in cards:
            cards[i.scene] = i
        elif i.reason not in cards[i.scene].reason:
            cards[i.scene] = replace(cards[i.scene], reason=f"{cards[i.scene].reason} {i.reason}")
    return out + list(cards.values())
```

`app.py` `extra_items` (lines 271-276):

```python
return (
    bible.queue_items(chapter_dirs(data, scenes), first, store)
    + names_items(scenes, first)
    + pass2review.scene_cards(
        pass2review.queue_items(data, scenes, store)
        + pass2review.verdict_items(data, scenes, store)
    )
)
```

`listen-check.mjs` line 835: change `.map(i => i.reason))` to `.map(i => i.reason).join(" "))` so `queueBefore` and
`queue` are strings and the two `includes(...)` checks (lines 838 and 862) read the card's sentence. Do not run
listen-check here (the controller's final `check.sh` runs it).

- [ ] **Step 4: Run green, then the queue's files**

Run: `cd review && uv run pytest tests/test_pass2review.py tests/test_queue_app.py tests/test_state.py tests/test_pages.py -q`
Expected: PASS (`test_a_pass2_scene_with_an_open_item_is_not_also_counted_done` still passes).

- [ ] **Step 5: Mutation check.** Return `items` unchanged from `scene_cards`; the queue test must FAIL. Restore.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/pass2review.py review/src/fleet_review/app.py review/tools/listen-check.mjs \
  review/tests/test_pass2review.py review/tests/test_queue_app.py
git commit -m "feat(queue): one pass 2 card per scene, so open and done count the same units (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 4: `pass2-plan.js`, the page's rules in Node

**Files:**
- Create: `review/src/fleet_review/static/pass2-plan.js`
- Modify: `review/src/fleet_review/pages.py:30` (serve it: `names += ["leftover.js", "borders-plan.js", "chapter-plan.js", "pass2-plan.js"]`)
- Test: `review/tools/js-check.mjs` (append), `review/tests/test_pages.py::test_every_script_in_static_is_served`
  (already fails without the `assets()` line once the file exists)

**Interfaces:**
- Produces global `Pass2Plan` with:
  - a *text* is `{id, place, proposes: bool, suggested: "essential"|"detail"|null, bcap: number, fcap: number}`;
  - a *state* is `{texts: {id: {brief, full}}, imp: {id: level|null}, ver: {id: verdict|null}}`;
  - `VERDICTS = ["correct", "wrong", "unsure"]`
  - `nextOpen(ids: string[], ver: object, i: number) -> number`
  - `toggle(now: string|null, v: string) -> string|null`
  - `counter(n: number, cap: number) -> {text: string, over: boolean}`
  - `overOf(text, state) -> string` (the reason, or "")
  - `changes(texts, cur, saved) -> {t, i, v, n}`
  - `primaryState(texts, cur, saved, reviewed: boolean) -> {disabled: boolean, why: string}`
  - `restAnswers(texts, cur) -> {id: level}`
  - `reviewBody(texts, cur, saved) -> object` (the POST body)
  - `savedMessage({t, i, v}) -> string`
  - `progressLine(texts, ver) -> string`
  - `rowStatus(text, cur) -> "judged" | "over" | "todo"`
  - `keyAction(key: string, {typing, mods, proposes}) -> "next"|"prev"|"undo"|"verdict:<v>"|"importance:<v>"|null`

- [ ] **Step 1: Write the failing tests** (append to `review/tools/js-check.mjs`)

```js
// pass2-plan.js: the pass 2 page's rules, one text at a time (ADR 0093)
const P2 = load("pass2-plan.js").Pass2Plan;
const P2T = [
  { id: "orientation", place: "Before the first line", proposes: false, suggested: null, bcap: 10, fcap: 20 },
  { id: "box:e:3", place: "At Bram's line", proposes: true, suggested: "detail", bcap: 10, fcap: 20 },
  { id: "silent:1", place: "After line 1", proposes: true, suggested: "essential", bcap: 10, fcap: 20 },
];
const p2state = () => ({
  texts: { orientation: { brief: "a", full: "b" }, "box:e:3": { brief: "c", full: "d" }, "silent:1": { brief: "e", full: "f" } },
  imp: { orientation: null, "box:e:3": null, "silent:1": null },
  ver: { orientation: null, "box:e:3": null, "silent:1": null },
});
const p2clone = o => JSON.parse(JSON.stringify(o));
const P2IDS = P2T.map(t => t.id);

test("pass2 nextOpen: the next text after this one without a verdict, wrapping; it stays when all have one", () => {
  assert.equal(P2.nextOpen(P2IDS, { orientation: "correct" }, 0), 1);
  assert.equal(P2.nextOpen(P2IDS, { orientation: "correct", "box:e:3": "wrong" }, 0), 2); // skips a judged one
  assert.equal(P2.nextOpen(P2IDS, { "silent:1": "unsure" }, 2), 0); // wraps to the first
  assert.equal(P2.nextOpen(P2IDS, { orientation: "correct", "box:e:3": "wrong", "silent:1": "unsure" }, 1), 1);
  assert.equal(P2.nextOpen([], {}, 0), 0);
});
test("pass2 toggle: pressing the pressed value clears it", () => {
  assert.equal(P2.toggle(null, "correct"), "correct");
  assert.equal(P2.toggle("correct", "correct"), null);
  assert.equal(P2.toggle("correct", "wrong"), "wrong");
});
test("pass2 counter: nothing far from the cap, 'N left' from 80%, 'N over' past it", () => {
  assert.deepEqual(plain(P2.counter(7, 10)), { text: "", over: false });
  assert.deepEqual(plain(P2.counter(8, 10)), { text: "2 left", over: false });
  assert.deepEqual(plain(P2.counter(10, 10)), { text: "0 left", over: false });
  assert.deepEqual(plain(P2.counter(22, 10)), { text: "12 over", over: true });
});
test("pass2 primaryState: over a cap first, then a missing importance, then saved with nothing new", () => {
  const cur = p2state(), saved = p2clone(cur);
  assert.deepEqual(plain(P2.primaryState(P2T, cur, saved, false)), { disabled: true, why: "2 texts need an importance" });
  cur.imp["box:e:3"] = "detail";
  assert.equal(P2.primaryState(P2T, cur, saved, false).why, "1 text needs an importance");
  cur.imp["silent:1"] = "essential";
  assert.deepEqual(plain(P2.primaryState(P2T, cur, saved, false)), { disabled: false, why: "" });
  cur.texts["box:e:3"].brief = "x".repeat(22);
  assert.equal(P2.primaryState(P2T, cur, saved, false).why, "At Bram's line: the brief is 12 over");
  cur.texts["box:e:3"].brief = "c";
  cur.texts.orientation.full = "y".repeat(21);
  assert.equal(P2.primaryState(P2T, cur, saved, false).why, "Before the first line: the full text is 1 over");
  cur.texts.orientation.full = "b";
  const same = p2clone(cur);
  assert.deepEqual(plain(P2.primaryState(P2T, cur, same, true)), { disabled: true, why: "Saved; nothing new" });
  cur.ver.orientation = "correct";
  assert.deepEqual(plain(P2.primaryState(P2T, cur, same, true)), { disabled: false, why: "" });
});
test("pass2 changes: texts, importance and verdicts counted apart", () => {
  const saved = p2state(), cur = p2clone(saved);
  assert.deepEqual(plain(P2.changes(P2T, cur, saved)), { t: 0, i: 0, v: 0, n: 0 });
  cur.texts.orientation.brief = "z"; cur.texts.orientation.full = "zz"; // one text, however many fields
  cur.imp["box:e:3"] = "detail"; cur.ver.orientation = "correct"; cur.ver["silent:1"] = "wrong";
  assert.deepEqual(plain(P2.changes(P2T, cur, saved)), { t: 1, i: 1, v: 2, n: 4 });
});
test("pass2 reviewBody: every text; importance and verdicts only when one changed, each as the whole map", () => {
  const saved = p2state();
  saved.imp = { orientation: null, "box:e:3": "detail", "silent:1": "essential" };
  const cur = p2clone(saved);
  assert.deepEqual(plain(P2.reviewBody(P2T, cur, saved)), { action: "review", texts: [
    { id: "orientation", brief: "a", full: "b" },
    { id: "box:e:3", brief: "c", full: "d", importance: "detail" },
    { id: "silent:1", brief: "e", full: "f", importance: "essential" }] });
  cur.imp["box:e:3"] = "essential"; cur.ver.orientation = "correct";
  const body = plain(P2.reviewBody(P2T, cur, saved));
  assert.deepEqual(body.importance, { "box:e:3": "essential", "silent:1": "essential" });
  assert.deepEqual(body.verdicts, { orientation: "correct" });
  const was = p2clone(cur);
  cur.ver.orientation = null; // pressing the pressed verdict cleared it: the whole map, now empty
  assert.deepEqual(plain(P2.reviewBody(P2T, cur, was)).verdicts, {});
});
test("pass2 restAnswers: the suggestion for each unanswered text that asks for importance", () => {
  const cur = p2state();
  cur.imp["box:e:3"] = "essential";
  assert.deepEqual(plain(P2.restAnswers(P2T, cur)), { "silent:1": "essential" });
  assert.deepEqual(plain(P2.restAnswers([{ ...P2T[1], suggested: null }], p2state())), {});
});
test("pass2 savedMessage: the parts that changed, or Review saved.", () => {
  assert.equal(P2.savedMessage({ t: 2, i: 0, v: 5 }), "Review saved: 2 texts, 5 verdicts.");
  assert.equal(P2.savedMessage({ t: 1, i: 2, v: 1 }), "Review saved: 1 text, 2 importance, 1 verdict.");
  assert.equal(P2.savedMessage({ t: 0, i: 0, v: 0 }), "Review saved.");
});
test("pass2 progressLine and rowStatus", () => {
  assert.equal(P2.progressLine(P2T, { orientation: "correct" }), "1 of 3 have a verdict.");
  assert.equal(P2.progressLine(P2T, { orientation: "correct", "box:e:3": "wrong", "silent:1": "unsure" }),
               "Every text has a verdict.");
  assert.equal(P2.progressLine([], {}), "No texts in this draft.");
  const cur = p2state();
  cur.texts["box:e:3"].brief = "x".repeat(11);
  assert.equal(P2.rowStatus(P2T[0], cur), "todo");
  assert.equal(P2.rowStatus(P2T[1], cur), "over");
  cur.ver["box:e:3"] = "wrong";
  assert.equal(P2.rowStatus(P2T[1], cur), "judged"); // a verdict wins: the list says what is left to judge
});
test("pass2 keyAction: J K 1 2 3 E D U; nothing while typing or with a modifier; E and D only where asked", () => {
  const k = (key, o = {}) => P2.keyAction(key, { typing: false, mods: false, proposes: true, ...o });
  assert.deepEqual(["j", "J", "k", "u", "1", "2", "3", "e", "d"].map(x => k(x)),
                   ["next", "next", "prev", "undo", "verdict:correct", "verdict:wrong", "verdict:unsure",
                    "importance:essential", "importance:detail"]);
  assert.equal(k("e", { proposes: false }), null);
  assert.equal(k("1", { typing: true }), null);
  assert.equal(k("j", { mods: true }), null);
  for (const x of ["4", "F1", "Enter", "x", ""]) assert.equal(k(x), null, x);
});
```

- [ ] **Step 2: Run red**

Run: `node review/tools/js-check.mjs`
Expected: FAIL (`ENOENT ... pass2-plan.js`).

- [ ] **Step 3: Implement** `review/src/fleet_review/static/pass2-plan.js`

```js
// The pass 2 page's pure rules (ADR 0093), so review/tools/js-check.mjs can test them; pass2.js does the DOM.
// pass2page.py mirrors primaryState, counter and progressLine for the first paint.
"use strict";
(function (root) {
  const VERDICTS = ["correct", "wrong", "unsure"];
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  // the next text after i with no verdict, wrapping to the first; i itself when every other text has one
  function nextOpen(ids, ver, i) {
    for (let k = 1; k < ids.length; k++) {
      const j = (i + k) % ids.length;
      if (!ver[ids[j]]) return j;
    }
    return i;
  }
  const toggle = (now, v) => (now === v ? null : v);
  function counter(n, cap) {
    if (n > cap) return { text: `${n - cap} over`, over: true };
    if (n >= cap * 0.8) return { text: `${cap - n} left`, over: false };
    return { text: "", over: false };
  }
  function overOf(t, cur) {
    for (const [k, cap, word] of [["brief", t.bcap, "brief"], ["full", t.fcap, "full text"]]) {
      const n = cur.texts[t.id][k].length;
      if (n > cap) return `${t.place}: the ${word} is ${n - cap} over`;
    }
    return "";
  }
  function changes(texts, cur, saved) {
    let t = 0, i = 0, v = 0;
    for (const x of texts) {
      const a = cur.texts[x.id], b = saved.texts[x.id];
      if (a.brief !== b.brief || a.full !== b.full) t++;
      if ((cur.imp[x.id] ?? null) !== (saved.imp[x.id] ?? null)) i++;
      if ((cur.ver[x.id] ?? null) !== (saved.ver[x.id] ?? null)) v++;
    }
    return { t, i, v, n: t + i + v };
  }
  // Save review: a text over its cap, then a missing importance, then a saved review with nothing new
  function primaryState(texts, cur, saved, reviewed) {
    for (const x of texts) {
      const why = overOf(x, cur);
      if (why) return { disabled: true, why };
    }
    const missing = texts.filter(x => x.proposes && !cur.imp[x.id]).length;
    if (missing) return { disabled: true, why: `${plural(missing, "text needs", "texts need")} an importance` };
    if (reviewed && !changes(texts, cur, saved).n) return { disabled: true, why: "Saved; nothing new" };
    return { disabled: false, why: "" };
  }
  function restAnswers(texts, cur) {
    const out = {};
    for (const x of texts) if (x.proposes && !cur.imp[x.id] && x.suggested) out[x.id] = x.suggested;
    return out;
  }
  // the review action's body: every text; importance and verdicts only when an answer changed, each as the whole map
  function reviewBody(texts, cur, saved) {
    const body = { action: "review", texts: texts.map(x => ({ id: x.id, brief: cur.texts[x.id].brief,
      full: cur.texts[x.id].full, ...(x.proposes ? { importance: cur.imp[x.id] } : {}) })) };
    const c = changes(texts, cur, saved);
    if (c.i) body.importance = Object.fromEntries(texts.filter(x => x.proposes).map(x => [x.id, cur.imp[x.id]]));
    if (c.v) body.verdicts = Object.fromEntries(texts.filter(x => cur.ver[x.id]).map(x => [x.id, cur.ver[x.id]]));
    return body;
  }
  function savedMessage(c) {
    const parts = [c.t && plural(c.t, "text", "texts"), c.i && `${c.i} importance`,
                   c.v && plural(c.v, "verdict", "verdicts")].filter(Boolean);
    return parts.length ? `Review saved: ${parts.join(", ")}.` : "Review saved.";
  }
  function progressLine(texts, ver) {
    if (!texts.length) return "No texts in this draft.";
    const j = texts.filter(x => ver[x.id]).length;
    return j === texts.length ? "Every text has a verdict." : `${j} of ${texts.length} have a verdict.`;
  }
  const rowStatus = (x, cur) => (cur.ver[x.id] ? "judged" : overOf(x, cur) ? "over" : "todo");
  function keyAction(key, { typing, mods, proposes }) {
    if (typing || mods || typeof key !== "string" || key.length !== 1) return null;
    const k = key.toLowerCase();
    if (k === "j") return "next";
    if (k === "k") return "prev";
    if (k === "u") return "undo";
    if (k >= "1" && k <= "3") return `verdict:${VERDICTS[Number(k) - 1]}`;
    if ((k === "e" || k === "d") && proposes) return `importance:${k === "e" ? "essential" : "detail"}`;
    return null;
  }
  root.Pass2Plan = { VERDICTS, nextOpen, toggle, counter, overOf, changes, primaryState, restAnswers, reviewBody,
                     savedMessage, progressLine, rowStatus, keyAction };
})(typeof window !== "undefined" ? window : globalThis);
```

- [ ] **Step 4: Run green**

Run: `node review/tools/js-check.mjs` and `cd review && uv run pytest tests/test_pages.py -q -k served`
Expected: PASS.

- [ ] **Step 5: Mutation check.** In `nextOpen` start the loop at `k = 0` (returns the current text): the nextOpen
  test must FAIL; in `primaryState` drop the `reviewed &&` guard: the primaryState test must FAIL. Restore.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/pass2-plan.js review/src/fleet_review/pages.py review/tools/js-check.mjs
git commit -m "feat(pass2): pass2-plan.js, the page's rules tested in Node (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 5: the page's markup in `pass2page.py`

Load the `fleet-design` skill first.

**Files:**
- Create: `review/src/fleet_review/pass2page.py`
- Modify: `review/src/fleet_review/app.py:21` (import `pass2page`), `app.py:1346-1365` (call `pass2page.render`)
- Modify: `review/src/fleet_review/pages.py:1265-1349` (delete `FIXED_ANCHOR`, `_anchor`, `pass2_page`)
- Modify: `review/src/fleet_review/styleguide.py:610-616` (delete D8), `:686-694` (T1's page becomes
  `"bible, names"`), `:695-703` (delete R2)
- Modify: `review/tools/design-check.mjs:39` and `review/tools/capture.mjs:86`: ready selector `save-texts` →
  `save-review`
- Test: create `review/tests/test_pass2page.py` (pure helpers); in `review/tests/test_pass2review.py` replace
  `test_pass2_page_has_exactly_one_primary_and_it_is_save_texts` (185-205),
  `test_the_page_lists_entries_by_seq_with_type_caps_and_toggles` (208-212) and `test_the_page_badges_sampled_entries`
  (443-444); in `review/tests/test_pages.py` delete `test_pass2_summary_names_the_model_once` (1006-1014); in
  `review/tests/test_styleguide.py` change the R2 line (around 390) to `assert "R2" not in pages_of`.

**Interfaces:**
- Consumes: `pages._page`, `pages.frame(kicker, title, status, summary, primary, primary_why, why_id, work, rail, how)`,
  `pages.fold`, `pages.count`, `pages.kbd`; `leftovers.clock(t) -> "m:ss"`; `pass2rules.caps_of`, `PROPOSES`,
  `IMPORTANCE`, `TOKEN_FALLBACKS`, `key_of`.
- Produces (consumed by Task 6's `pass2.js`; keep these names exactly):
  - `pass2page.render(view, doc, texts, imp, verdicts, shots, cfg, sampled=frozenset()) -> str` (same arguments as
    the old `pages.pass2_page`).
  - `pass2page.line_numbers(entries) -> dict[str, int]`, `place_words(e, numbers) -> str`,
    `flag_notes(doc) -> dict[str, list[str]]`, `initial_why(entries, cur_of, conf, cfg, reviewed, numbers) -> str`,
    `progress_line(entries, ver) -> str`.
  - Markup: `div.p2[data-pass2=<scene>][data-reviewed=0|1]` holding `nav.p2-nav` (`ol.p2-list` of
    `li > button.lrow[data-id][aria-current=true|false]` each with `span.place` and `span.st`, then `div.p2-keys`) and
    `div.p2-main` (the sections, `p.dirty#p2-dirty`, `section.p2-after`). Each text is
    `section.p2-text#p2-t-<seq>[data-id][data-place][data-bcap][data-fcap][data-proposes=1][data-suggested]` with
    `.p2-head` (`h2#p2-h-<seq>`, `span.dim` facts, `.p2-step` with `button.p2-prev`, `span.p2-pos`, `button.p2-next`),
    `.p2-pane` (`.p2-frames`, notes, `.p2-fields` with `textarea.brief#p2-brief-<seq>` and `textarea.full#p2-full-<seq>`
    each under `<label for=...>` and a `span.counter[data-for=brief|full]`, `.p2-answers`). Decisions are
    `span.seg[role=group][data-decision=importance|verdict]` of `button[data-v][aria-pressed]` (+ `data-saved` when
    pressed from the log); importance rows also hold `span.dim` "Suggested: <level>" and
    `button.btn.p2-rest[hidden]` "Use suggested for the rest (<span class=n>0</span>)". The primary is
    `button#save-review.btn.p[aria-describedby=save-why]` followed by `span.why#save-why` (hidden when empty).

- [ ] **Step 1: Write the failing pure tests** (`review/tests/test_pass2page.py`)

```python
"""The pass 2 page's words (ADR 0093): the place in words, flags as notes on the text they concern."""

from fleet_review import pass2page as pp


def box(order, label=None, seq=2, event="demo"):
    e = {
        "id": f"box:{event}:{order}",
        "type": "box",
        "event": event,
        "order": order,
        "seq": seq,
        "shots": [],
    }
    return e | ({"label": label} if label else {})


def test_lines_are_numbered_in_scene_order_by_their_boxes_and_what_quiet_moments_follow():
    entries = [
        {"id": "orientation", "type": "orientation", "seq": 1},
        box(6, seq=2),
        {"id": "silent:1", "type": "silent", "seq": 3, "after": "demo:6", "offset": 1.0},
        {"id": "silent:2", "type": "silent", "seq": 4, "after": "demo:7", "offset": 0.5},
        box(8, seq=5),
    ]
    assert pp.line_numbers(entries) == {"demo:6": 1, "demo:7": 2, "demo:8": 3}


def test_the_place_is_said_in_words():
    n = {"demo:6": 1, "demo:7": 2}
    assert pp.place_words({"type": "orientation"}, n) == "Before the first line"
    assert pp.place_words({"type": "card"}, n) == "Before playback"
    assert pp.place_words({"type": "recap"}, n) == "After the movie"
    assert pp.place_words(box(6, label="bram"), n) == "At Bram's line"
    assert pp.place_words(box(7), n) == "At line 2"
    assert pp.place_words({**box(7), "type": "choice"}, n) == "At the choice, line 2"
    assert pp.place_words({"type": "silent", "after": "demo:6", "offset": 1.0}, n) == "After line 1"
    assert pp.place_words({"type": "silent", "after": None, "offset": 1.0}, n) == "At the start"
    assert pp.place_words({"type": "silent", "at": 75.4, "gap": 3.0}, n) == "At 1:15"


def test_flag_notes_match_whole_line_keys():
    doc = {
        "entries": [box(1, seq=2), box(12, seq=3), {"id": "silent:1", "type": "silent", "seq": 4},
                    {"id": "silent:10", "type": "silent", "seq": 5}],
        "flags": [
            {"flag": "join-low", "reasons": ["line demo:12 scores 0.40, under 0.6"]},
            {"flag": "silent-unsure", "reasons": ["silent:1 follow line demo:12: the gap may include ..."]},
            {"flag": "made-up", "reasons": ["line demo:1"]},
        ],
    }  # fmt: skip
    assert pp.flag_notes(doc) == {
        "box:demo:12": ["Pass 2 was not sure which frames go with this line."],
        "silent:1": ["The model was not sure this moment is quiet."],
    }


def test_progress_line():
    es = [{"id": "a"}, {"id": "b"}]
    assert pp.progress_line(es, {"a": "correct"}) == "1 of 2 have a verdict."
    assert pp.progress_line(es, {"a": "correct", "b": "wrong"}) == "Every text has a verdict."
    assert pp.progress_line([], {}) == "No texts in this draft."
```

- [ ] **Step 2: Write the failing HTTP tests** (in `review/tests/test_pass2review.py`, replacing the three old page
  tests named above)

```python
def page(client):
    r = client.get("/scene/ch1-s002/pass2")
    assert r.status_code == 200, r.text
    return r.text


def test_the_page_has_one_primary_save_review_and_none_of_the_three_old_saves(scene, client):
    html = page(client)
    assert html.count("class='btn p'") == 1
    assert (
        "<button id=save-review class='btn p' aria-describedby=save-why disabled>Save review</button>"
        in html
    )
    assert "<span class=why id=save-why>1 text needs an importance</span>" in html
    for old in (
        "save-texts",
        "save-importance",
        "save-verdicts",
        "type=radio",
        "maxlength",
        "class=badge",
    ):
        assert old not in html, old
    assert "class='pill todo'>not reviewed<" in html and "0 of 2 have a verdict." in html


def test_nothing_is_pressed_on_load_and_the_model_s_importance_is_a_fact(scene, client):
    html = page(client)
    assert "aria-pressed=true" not in html and "data-saved" not in html
    assert "<span class=dim>Suggested: detail</span>" in html
    assert "data-decision=importance" in html and html.count("data-decision=verdict") == 2


def test_saved_answers_are_pressed_with_data_saved(scene, client):
    texts = [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "importance": "detail"}]
    r = review(
        client,
        texts=texts,
        importance={"box:demo_002:3": "detail"},
        verdicts={"orientation": "correct"},
    )
    assert r.status_code == 200, r.text
    html = page(client)
    assert "data-v=detail aria-pressed=true data-saved" in html
    assert "data-v=correct aria-pressed=true data-saved" in html
    assert "class='pill ok'>texts reviewed<" in html and "1 of 2 have a verdict." in html
    assert "<span class=why id=save-why>Saved; nothing new</span>" in html


def test_an_answered_unreviewed_draft_can_be_saved(scene, client):
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"box:demo_002:3": "detail"}},
    )
    html = page(client)
    assert (
        "<button id=save-review class='btn p' aria-describedby=save-why>Save review</button>"
        in html
    )
    assert "<span class=why id=save-why hidden></span>" in html


def test_answers_on_an_older_pass2_are_not_pressed(scene, client):
    review(client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "correct"})
    (scene / "pass2.json").write_text(
        json.dumps({**DOC, "key": "k2"}), encoding="utf-8"
    )  # pass 2 ran again
    html = page(client)
    assert "aria-pressed=true" not in html and "class='pill todo'>not reviewed<" in html


def test_fields_are_labelled_and_places_are_words(scene, client):
    html = page(client)
    assert (
        "<label for=p2-brief-1>Brief</label>" in html
        and "<textarea id=p2-brief-1 class=brief" in html
    )
    assert "<label for=p2-full-2>Full</label>" in html
    assert (
        "<h2 id=p2-h-1>Before the first line</h2>" in html
        and "<h2 id=p2-h-2>At line 1</h2>" in html
    )
    assert html.index("id=p2-t-1 ") < html.index("id=p2-t-2 ")  # by seq
    assert (
        html.count("· in the sample") == 2
    )  # a reference scene is sampled whole (the how fold says it too)
    assert "<span class=p2-pos>1 of 2</span>" in html


def test_flags_are_notes_and_the_draft_is_in_about(scene, client):
    doc = {
        **DOC,
        "flags": [{"flag": "join-low", "reasons": ["line demo_002:3 scores 0.40, under 0.6"]}],
    }
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    html = page(client)
    t2 = html[html.index("id=p2-t-2 ") :]
    assert (
        "<p class=note><b>Check.</b>Pass 2 was not sure which frames go with this line.</p>" in t2
    )
    assert "<summary>About this draft</summary>" in html and "Model m:1, prompt pass2-v2." in html
    assert "Flags:" not in html


def test_labels_and_ids_are_escaped(scene, client):
    doc = json.loads(json.dumps(DOC))
    doc["entries"][1]["label"] = "<b>x</b>'"
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    html = page(client)
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def test_a_draft_without_texts_still_renders(scene, client):
    (scene / "pass2.json").write_text(
        json.dumps({**DOC, "entries": [], "flags": []}), encoding="utf-8"
    )
    html = page(client)
    assert "No texts in this draft." in html and "class=p2-text" not in html
```

Note: `REVIEW_TEXTS` and `review()` come from Task 2 in the same file. For `test_labels_and_ids_are_escaped` the
texts action's validation is not involved (the page only reads the file).

- [ ] **Step 3: Run red**

Run: `cd review && uv run pytest tests/test_pass2page.py tests/test_pass2review.py -q`
Expected: FAIL (`ModuleNotFoundError: fleet_review.pass2page`; the page tests see the old markup).

- [ ] **Step 4: Implement `review/src/fleet_review/pass2page.py`**

```python
"""The pass 2 page, one text at a time (ADR 0093). The server renders every text once, so no-JS still shows them and
the checks' selectors hold; pass2.js (rules in pass2-plan.js) shows one at a time beside the list. Words, not codes:
the place in words, the type in words, a flag as a note on the text it concerns, the draft's model in a fold."""

import re
from html import escape as esc

from . import pass2rules
from .leftovers import clock
from .pages import _page, count, fold, frame, kbd

KIND_WORDS = {"orientation": "Scene opening", "box": "At a line", "silent": "Quiet moment", "choice": "At a choice",
              "card": "Scene card", "recap": "Recap"}  # fmt: skip
FIXED_PLACE = {
    "orientation": "Before the first line",
    "card": "Before playback",
    "recap": "After the movie",
}
FLAG_WORDS = {
    "join-low": "Pass 2 was not sure which frames go with this line.",
    "silent-unsure": "The model was not sure this moment is quiet.",
    "gap-overflow": "The brief may run into the next voice.",
}
IMPORTANCE_WORDS = (("essential", "Essential", "E"), ("detail", "Detail", "D"))
VERDICT_WORDS = (("correct", "Correct", "1"), ("wrong", "Wrong", "2"), ("unsure", "Unsure", "3"))
VERDICTS = tuple(v for v, _, _ in VERDICT_WORDS)
HOW = (
    "<p>Read each text against its frames, fix the wording, answer importance where it is asked and give a verdict, "
    "then Save review. The server checks the texts with pass 2's own rules.</p>"
    "<p>A verdict moves you to the next text without one. Keys: J and K, 1 2 3, E and D, U for Undo; Esc leaves a "
    "field.</p><p>Texts in the sample also count toward the model's agreement score.</p>"
)
KEYS = (
    f"<div class=p2-keys><p>{kbd('J')} {kbd('K')} next, previous</p>"
    f"<p>{kbd('1')} {kbd('2')} {kbd('3')} correct, wrong, unsure</p>"
    f"<p>{kbd('E')} {kbd('D')} essential, detail</p><p>{kbd('U')} undo</p></div>"
)


def _line_key(e: dict) -> str:
    return pass2rules.key_of(e["event"], e["order"])


def line_numbers(entries: list[dict]) -> dict[str, int]:
    """Each line key the texts name, numbered 1, 2, ... in scene order (entries by seq): a box or choice text by its
    own line, a quiet moment by the line it follows."""
    out: dict[str, int] = {}
    for e in sorted(entries, key=lambda e: e["seq"]):
        k = _line_key(e) if e["type"] in ("box", "choice") else e.get("after")
        if k and k not in out:
            out[k] = len(out) + 1
    return out


def place_words(e: dict, numbers: dict[str, int]) -> str:
    t = e["type"]
    if t in FIXED_PLACE:
        return FIXED_PLACE[t]
    if t == "box":
        label = e.get("label")
        who = (
            pass2rules.TOKEN_FALLBACKS.get(label, label)
            if isinstance(label, str) and label
            else None
        )
        return (
            f"At {who[:1].upper()}{who[1:]}'s line" if who else f"At line {numbers[_line_key(e)]}"
        )
    if t == "choice":
        return f"At the choice, line {numbers[_line_key(e)]}"
    if "at" in e:  # a movie's quiet moment
        return f"At {clock(e['at'])}"
    return f"After line {numbers[e['after']]}" if e.get("after") else "At the start"


def flag_notes(doc: dict) -> dict[str, list[str]]:
    """entry id -> the words of each known flag whose reasons name it: a box or choice by `line <event>:<order>`, a
    quiet moment by its id; whole keys only (demo:1 is not demo:12)."""
    out: dict[str, list[str]] = {}
    for f in doc.get("flags", []):
        words = FLAG_WORDS.get(f.get("flag")) if isinstance(f, dict) else None
        if not words:
            continue
        text = " ".join(r for r in f.get("reasons", []) if isinstance(r, str))
        for e in doc["entries"]:
            if e["type"] in ("box", "choice"):
                pat = rf"\bline {re.escape(_line_key(e))}(?![\w:])"
            elif e["type"] == "silent":
                pat = rf"(?<![\w:]){re.escape(e['id'])}(?![\w:])"
            else:
                continue
            if re.search(pat, text) and words not in out.setdefault(e["id"], []):
                out[e["id"]].append(words)
    return out


def counter(n: int, cap: int) -> tuple[str, bool]:
    """pass2-plan.js counter, for the first paint."""
    if n > cap:
        return f"{n - cap} over", True
    if n >= cap * 0.8:
        return f"{cap - n} left", False
    return "", False


def progress_line(entries: list[dict], ver: dict) -> str:
    """pass2-plan.js progressLine, for the first paint."""
    if not entries:
        return "No texts in this draft."
    j = sum(1 for e in entries if ver.get(e["id"]))
    return (
        "Every text has a verdict."
        if j == len(entries)
        else f"{j} of {len(entries)} have a verdict."
    )


def initial_why(entries, cur_of, conf: dict, cfg: dict, reviewed: bool, numbers: dict) -> str:
    """Save review's reason on load; pass2-plan.js primaryState is the same rule, live."""
    for e in entries:
        bcap, fcap = pass2rules.caps_of(e["type"], cfg)
        for k, cap, word in (("brief", bcap, "brief"), ("full", fcap, "full text")):
            over = len(cur_of(e)[k]) - cap
            if over > 0:
                return f"{place_words(e, numbers)}: the {word} is {over} over"
    missing = sum(1 for e in entries if e["type"] in pass2rules.PROPOSES and e["id"] not in conf)
    if missing:
        return count(missing, "text needs", "texts need") + " an importance"
    return "Saved; nothing new" if reviewed else ""


def _seg(decision: str, label_id: str, options, saved: str | None) -> str:
    buttons = "".join(
        f"<button type=button data-v={v} aria-pressed={'true data-saved' if v == saved else 'false'}>"
        f"{esc(word)} {kbd(key)}</button>"
        for v, word, key in options
    )
    return f"<span class=seg role=group aria-labelledby={label_id} data-decision={decision}>{buttons}</span>"


def _field(kind: str, word: str, seq: int, text: str, cap: int) -> str:
    fid = f"p2-{kind}-{seq}"
    said, over = counter(len(text), cap)
    return (
        f"<div class=field><div class=field-tools><label for={fid}>{word}</label>"
        f"<span class='counter{' over' if over else ''}' id={fid}-n data-for={kind}>{esc(said)}</span></div>"
        f"<textarea id={fid} class={kind} rows=4 aria-describedby={fid}-n>{esc(text)}</textarea></div>"
    )


def render(view, doc: dict, texts: dict | None, imp: dict | None, verdicts: dict | None,
           shots: dict[int, float], cfg: dict, sampled: frozenset = frozenset()) -> str:  # fmt: skip
    scene = view.borders.scene
    sid = esc(scene, quote=True)
    entries = sorted(doc["entries"], key=lambda e: e["seq"])
    t_by = {e["id"]: e for e in (texts or {}).get("entries", [])}
    conf = {i: x["confirmed"] for i, x in (imp or {}).get("entries", {}).items()}
    ver = {i: v for i, v in (verdicts or {}).get("entries", {}).items() if v in VERDICTS}
    numbers, notes = line_numbers(entries), flag_notes(doc)

    def cur_of(e: dict) -> dict:
        return t_by.get(e["id"], e)

    n, sections, rows = len(entries), [], []
    for k, e in enumerate(entries):
        eid, t, seq = e["id"], e["type"], e["seq"]
        bcap, fcap = pass2rules.caps_of(t, cfg)
        cur, place = cur_of(e), place_words(e, numbers)
        facts = [KIND_WORDS.get(t, t)] + (["in the sample"] if eid in sampled else [])
        if "fits_chars" in e:
            facts.append(f"room for {e['fits_chars']} characters")
        frames = "".join(f"<img src='/media/{sid}/frame?t={shots[s]:.3f}' alt='Shot {s}'>"
                         for s in e["shots"] if s in shots)  # fmt: skip
        note = "".join(f"<p class=note><b>Check.</b>{esc(w)}</p>" for w in notes.get(eid, []))
        data, imp_row = "", ""
        if t in pass2rules.PROPOSES:
            sug = e.get("importance") if e.get("importance") in pass2rules.IMPORTANCE else ""
            data = f" data-proposes=1 data-suggested='{sug}'"
            imp_row = (
                f"<div class=p2-answer><span class=q id=p2-iq-{seq}>Importance</span>"
                + _seg("importance", f"p2-iq-{seq}", IMPORTANCE_WORDS, conf.get(eid))
                + (f"<span class=dim>Suggested: {sug}</span>" if sug else "")
                + "<button type=button class='btn p2-rest' hidden>Use suggested for the rest "
                "(<span class=n>0</span>)</button></div>"
            )
        ver_row = (f"<div class=p2-answer><span class=q id=p2-vq-{seq}>Verdict</span>"
                   + _seg("verdict", f"p2-vq-{seq}", VERDICT_WORDS, ver.get(eid)) + "</div>")  # fmt: skip
        sections.append(
            f"<section class=p2-text id=p2-t-{seq} aria-labelledby=p2-h-{seq} data-id='{esc(eid, quote=True)}' "
            f"data-place='{esc(place, quote=True)}' data-bcap={bcap} data-fcap={fcap}{data}>"
            f"<div class=p2-head><h2 id=p2-h-{seq}>{esc(place)}</h2><span class=dim>{esc(' · '.join(facts))}</span>"
            "<span class=p2-step><button type=button class=p2-prev>&larr; Previous</button>"
            f"<span class=p2-pos>{k + 1} of {n}</span><button type=button class=p2-next>Next &rarr;</button></span>"
            f"</div><div class=p2-pane><div class=p2-frames>{frames}</div>{note}<div class=p2-fields>"
            + _field("brief", "Brief", seq, cur["brief"], bcap)
            + _field("full", "Full", seq, cur["full"], fcap)
            + f"</div><div class=p2-answers>{imp_row}{ver_row}</div></div></section>"
        )
        over = len(cur["brief"]) > bcap or len(cur["full"]) > fcap
        st = ("<span class='st ok'>✓ judged</span>" if eid in ver
              else "<span class='st pill bad'>too long</span>" if over else "<span class=st>to check</span>")  # fmt: skip
        rows.append(
            f"<li><button type=button class=lrow data-id='{esc(eid, quote=True)}' "
            f"aria-current={'true' if k == 0 else 'false'}><span class=place>{esc(place)}</span>{st}</button></li>"
        )
    reviewed = texts is not None
    why = initial_why(entries, cur_of, conf, cfg, reviewed, numbers)
    primary = (
        f"<button id=save-review class='btn p' aria-describedby=save-why{' disabled' if why else ''}>Save review"
        f"</button><span class=why id=save-why{'' if why else ' hidden'}>{esc(why)}</span>"
    )
    flags = [FLAG_WORDS.get(f.get("flag"), f"Pass 2 flagged {f.get('flag')}.")
             for f in doc.get("flags", []) if isinstance(f, dict)]  # fmt: skip
    about = fold("About this draft", "".join(
        f"<p>{esc(x)}</p>" for x in [f"Model {doc['model']}, prompt {doc['prompt_version']}."] + (flags or ["No flags."])
    ))  # fmt: skip
    after = (
        "<section class=p2-after><h2>This scene</h2>"
        f"<ul class=rail-links><li><a href='/scene/{sid}/listen'>Listen to the scene</a></li>"
        f"<li><a href='/scene/{sid}'>Borders</a></li><li><a href='/history/{sid}'>History</a></li></ul>{about}</section>"
    )
    work = (
        f"<div class=p2 data-pass2='{sid}' data-reviewed={int(reviewed)}>"
        f"<nav class=p2-nav aria-label=Texts><ol class=p2-list>{''.join(rows)}</ol>{KEYS}</nav>"
        f"<div class=p2-main>{''.join(sections) or '<p>No texts in this draft.</p>'}"
        f"<p class=dirty id=p2-dirty aria-live=polite></p>{after}</div></div>"
    )
    body = frame(
        kicker=f"Scene {scene}",
        title="Pass 2 texts",
        status=("ok", "texts reviewed") if reviewed else ("todo", "not reviewed"),
        summary=progress_line(entries, ver),
        primary=primary,
        work=work,
        how=HOW,
    )
    return _page(f"{scene} pass 2", body, crumb=esc(scene), scripts=("pass2-plan.js", "pass2.js"))
```

Then in `app.py`: add `pass2page` to the `from . import ...` line (line 21) and replace `pages.pass2_page(` (line
1355) with `pass2page.render(` (same arguments). In `pages.py` delete lines 1265-1349 (`FIXED_ANCHOR`, `_anchor`,
`pass2_page`); check nothing else uses them (`grep -n "_anchor\|FIXED_ANCHOR\|pass2_page" review -r`). In
`styleguide.py` delete Drift `D8` and Drift `R2`, and set `T1`'s page to `"bible, names"`. In `design-check.mjs:39`
and `capture.mjs:86` replace `getElementById('save-texts')` with `getElementById('save-review')`.

- [ ] **Step 5: Run green, then the neighbours**

Run: `cd review && uv run pytest tests/test_pass2page.py tests/test_pass2review.py tests/test_pages.py tests/test_styleguide.py tests/test_frame.py -q`
Expected: PASS. Then `node review/tools/js-check.mjs` (PASS).

- [ ] **Step 6: Mutation check.** In `_seg` press `v == e.get("importance")` when `saved` is None (today's
  pre-selection): `test_nothing_is_pressed_on_load...` must FAIL. In `flag_notes` drop `(?![\w:])`:
  `test_flag_notes_match_whole_line_keys` must FAIL. Restore.

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/pass2page.py review/src/fleet_review/app.py review/src/fleet_review/pages.py \
  review/src/fleet_review/styleguide.py review/tools/design-check.mjs review/tools/capture.mjs \
  review/tests/test_pass2page.py review/tests/test_pass2review.py review/tests/test_pages.py review/tests/test_styleguide.py
git commit -m "feat(pass2): the page's markup in words, one primary, nothing pressed unless saved (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 6: `pass2.js`, the CSS, and `pass2-check.mjs`

Load the `fleet-design` skill first. This task's red test is the browser check: write it first and run it against the
Task 5 markup with the old `pass2.js` (it must FAIL: the old script looks for `#save-texts` and throws).

**Files:**
- Rewrite: `review/src/fleet_review/static/pass2.js`
- Modify: `review/src/fleet_review/static/review.css` (one block before `/* ---- queue ---- */`, around line 289)
- Create: `review/tools/pass2-check.mjs`
- Modify: `review/tools/cdp.mjs:226-228` (KEYS), `scripts/check.sh:40` (the loop)

**Interfaces:**
- Consumes: Task 4 `Pass2Plan` (every function, exact names); Task 5 markup (class names and ids listed there);
  `review.js` globals `post(url, body)`, `toast(message, error = false, undo = null)`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Extend `press`** in `cdp.mjs` (add to the `KEYS` object):

```js
               "1": [49, "Digit1", "1"], "2": [50, "Digit2", "2"], "3": [51, "Digit3", "3"],
               j: [74, "KeyJ", "j"], k: [75, "KeyK", "k"], e: [69, "KeyE", "e"], d: [68, "KeyD", "d"],
```

- [ ] **Step 2: Write the browser check** `review/tools/pass2-check.mjs`

```js
// The pass 2 page in a real browser, on `fleet-review demo` data (ADR 0093): d1-s003 ships an invented pass2.json
// (an orientation, a detail box and an essential quiet moment). One text at a time; a verdict moves on to the next
// text without one; J/K, 1 2 3, E/D, U, Esc; one Save review with Undo; nothing pressed on load; one queue card.
//   node review/tools/pass2-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const PAGE = "/scene/d1-s003/pass2";
const SHOWN = "section.p2-text:not([hidden])";

let demo, b;
try {
  demo = await startDemo("fleet-review-pass2-check");
  b = await startEdge({ width: 1280, height: 900 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    const en = e.method === "Log.entryAdded" && e.params.entry;
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);
  const load = async () => {
    await b.go(`${demo.base}${PAGE}`);
    await b.until("document.readyState === 'complete' && !!document.getElementById('save-review')", 15000);
    await sleep(200);
  };
  const S = () => b.js(`(() => {
    const secs = [...document.querySelectorAll('section.p2-text')];
    const val = (s, d) => s.querySelector('[data-decision=' + d + '] [aria-pressed=true]')?.dataset.v ?? null;
    return { n: secs.length, at: secs.findIndex(s => !s.hidden), shown: secs.filter(s => !s.hidden).length,
      ver: secs.map(s => val(s, 'verdict')), imp: secs.map(s => s.dataset.proposes === '1' ? val(s, 'importance') : '-'),
      proposes: secs.map(s => s.dataset.proposes === '1'),
      saved: document.querySelectorAll('[data-decision] [data-saved]').length,
      current: [...document.querySelectorAll('.p2-list .lrow')].findIndex(r => r.getAttribute('aria-current') === 'true'),
      marks: [...document.querySelectorAll('.p2-list .lrow .st')].map(x => x.textContent),
      off: document.getElementById('save-review').disabled, why: document.getElementById('save-why').textContent,
      pill: document.querySelector('.phead .pstat .pill').textContent,
      summary: document.querySelector('.phead .pstat span:not(.pill)').textContent,
      dirty: document.getElementById('p2-dirty').textContent }; })()`);
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const cards = () => b.js("fetch('/api/queue').then(r => r.json()).then(q => q.filter(i => i.scene === 'd1-s003' && i.panel === 'pass2').length)");

  check("the queue holds one pass 2 card for the scene", await cards() === 1, String(await cards()));
  await load();
  let s = await S();
  const need = s.proposes.filter(Boolean).length;
  check("the demo scene has three texts, two asking for importance", s.n === 3 && need === 2, JSON.stringify(s.proposes));
  check("nothing is pressed on load", s.ver.every(v => v === null) && s.imp.every(v => v === null || v === "-")
        && s.saved === 0 && s.pill === "not reviewed", JSON.stringify(s));
  check("one text shows, the first, and its list row is current", s.shown === 1 && s.at === 0 && s.current === 0, JSON.stringify(s));
  check("Save review is disabled until every importance is answered", s.off && s.why === "2 texts need an importance", s.why);
  check("every textarea has a visible label", await b.js(`[...document.querySelectorAll('section.p2-text textarea')]
    .every(t => (document.querySelector('label[for="' + t.id + '"]')?.textContent || '').trim() !== '')`), "labels");
  check("no browser radios are left", await b.js("document.querySelectorAll('input[type=radio]').length === 0"), "radios");

  await press(b, "1");
  s = await S();
  check("1 answers Correct and moves to the next text without a verdict", s.ver[0] === "correct" && s.at === 1 && s.current === 1, JSON.stringify(s));
  check("the list marks it judged and the header counts it", s.marks[0] === "✓ judged" && s.summary === "1 of 3 have a verdict.",
        `${s.marks[0]} / ${s.summary}`);
  await press(b, "k");
  await press(b, "1");
  s = await S();
  check("K goes back; pressing the pressed verdict clears it and stays", s.at === 0 && s.ver[0] === null, JSON.stringify(s));

  const p = s.proposes.indexOf(true);
  for (let k = 0; k < p; k++) await press(b, "j");
  await press(b, "e");
  s = await S();
  check("J moves on; E answers Essential where importance is asked", s.at === p && s.imp[p] === "essential", JSON.stringify(s.imp));
  await press(b, "d");
  check("D answers Detail", (await S()).imp[p] === "detail", "");

  await click(b, `${SHOWN} .p2-rest`);
  s = await S();
  check("Use suggested for the rest answers the other importance", s.imp.every(v => v !== null), JSON.stringify(s.imp));
  check("... with a toast that offers Undo", (await toastText()).startsWith("Used the suggestion for 1 text.")
        && await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());
  await press(b, "u");
  s = await S();
  check("U undoes it: the other is unanswered again", s.imp.filter(v => v !== null && v !== "-").length === 1, JSON.stringify(s.imp));
  await click(b, `${SHOWN} .p2-rest`);

  const place = await b.js(`(() => { const s = document.querySelector(${JSON.stringify(SHOWN)}), t = s.querySelector('textarea.brief');
    window.__brief = t.value; t.value = 'x'.repeat(+s.dataset.bcap + 12); t.dispatchEvent(new Event('input', { bubbles: true }));
    return s.dataset.place; })()`);
  s = await S();
  check("a brief 12 over its cap disables Save review with the place and the count", s.off && s.why === `${place}: the brief is 12 over`, s.why);
  check("... and the list says too long", s.marks[s.at] === "too long", s.marks[s.at]);
  await b.js(`(() => { const t = document.querySelector(${JSON.stringify(SHOWN + " textarea.brief")}); t.value = window.__brief;
    t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  await b.js(`document.querySelector(${JSON.stringify(SHOWN + " textarea.brief")}).focus(); 0`);
  await press(b, "Escape");
  check("Esc leaves the field so the keys work again", await b.js("document.activeElement?.tagName !== 'TEXTAREA'"), "");

  await click(b, ".p2-list li:first-child .lrow");
  for (let k = 0; k < s.n; k++) await press(b, String(1 + (k % 3)));
  s = await S();
  check("every text has a verdict and the header says so", s.ver.every(Boolean) && s.summary === "Every text has a verdict.", JSON.stringify(s));
  check("Save review is enabled, without a reason", !s.off && s.why === "", s.why);

  // a double click sends one request (Review Focus 2)
  await b.js(`window.__posts = 0; const f = window.fetch; window.fetch = (u, ...r) => {
    if (/\\/pass2v2$/.test(String(u))) window.__posts++; return f(u, ...r); }; 0`);
  await b.js("const x = document.getElementById('save-review'); x.click(); x.click(); 0");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  check("a double click on Save review sends one request", await b.js("window.__posts") === 1, String(await b.js("window.__posts")));
  s = await S();
  check("Save review toasts what it saved, with Undo", /^Review saved: .*3 verdicts\. Undo$/.test(await toastText()), await toastText());
  check("the pill turns texts reviewed without a reload; Save says nothing new", s.pill === "texts reviewed" && s.off
        && s.why === "Saved; nothing new" && s.dirty === "", JSON.stringify(s));

  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  s = await S();
  check("U undoes the review: the pill is back and the answers are unsaved again", s.pill === "not reviewed" && !s.off
        && s.dirty !== "", JSON.stringify(s));
  await load();
  s = await S();
  check("after the Undo a reload presses nothing", s.saved === 0 && s.ver.every(v => v === null), JSON.stringify(s));

  await click(b, `.p2-list li:nth-child(${p + 1}) .lrow`);
  await click(b, `${SHOWN} .p2-rest`);
  await click(b, ".p2-list li:first-child .lrow");
  for (let k = 0; k < s.n; k++) await press(b, "1");
  await click(b, "#save-review");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  await load();
  s = await S();
  check("a reload shows every saved answer pressed with data-saved", s.saved === s.n + need && s.pill === "texts reviewed"
        && s.why === "Saved; nothing new", JSON.stringify(s));

  await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
  await load();
  const lay = await b.js(`(() => { const s = document.querySelector(${JSON.stringify(SHOWN)});
    return { nav: getComputedStyle(document.querySelector('.p2-nav')).display, pos: !!s.querySelector('.p2-pos').offsetParent,
      framesFirst: s.querySelector('.p2-frames').getBoundingClientRect().top < s.querySelector('.p2-fields').getBoundingClientRect().top,
      scrollW: document.documentElement.scrollWidth }; })()`);
  check("at 390 px the list is hidden, the count shows, frames sit above the fields, nothing scrolls sideways",
        lay.nav === "none" && lay.pos && lay.framesFirst && lay.scrollW <= 390, JSON.stringify(lay));
  check("no script errors on the page", errors.length === 0, errors.join(" | ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
```

If the demo's d1-s003 turns out to hold a different number of texts, fix the check's expectations from what
`demo.py` builds (`V2_TEXTS`, three texts), not the page.

- [ ] **Step 3: Run it red** (the only browser run at this time)

Run: `node review/tools/pass2-check.mjs`
Expected: SOME FAILED (the old `pass2.js` throws on the missing `#save-texts`; no text is hidden; keys do nothing).

- [ ] **Step 4: Rewrite `review/src/fleet_review/static/pass2.js`**

```js
// The pass 2 page, one text at a time (ADR 0093): a list beside one large text; a verdict moves on to the next text
// without one; keys J K, 1 2 3, E D, U, Esc; one Save review posts texts, importance and verdicts in one request.
// The rules are in pass2-plan.js; this file reads the server's markup and draws.
"use strict";
(function () {
  const root = document.querySelector("main .p2[data-pass2]");
  if (!root) return;
  const P = Pass2Plan;
  const url = `/api/scene/${encodeURIComponent(root.dataset.pass2)}/pass2v2`;
  const sections = [...root.querySelectorAll("section.p2-text")];
  const rows = [...root.querySelectorAll(".p2-list .lrow")];
  const texts = sections.map(s => ({ id: s.dataset.id, place: s.dataset.place, proposes: s.dataset.proposes === "1",
    suggested: s.dataset.suggested || null, bcap: Number(s.dataset.bcap), fcap: Number(s.dataset.fcap) }));
  const ids = texts.map(t => t.id);
  const pressed = (s, d) => s.querySelector(`[data-decision=${d}] button[aria-pressed=true]`)?.dataset.v ?? null;
  const copy = o => JSON.parse(JSON.stringify(o));
  let cur = {
    texts: Object.fromEntries(sections.map(s => [s.dataset.id,
      { brief: s.querySelector("textarea.brief").value, full: s.querySelector("textarea.full").value }])),
    imp: Object.fromEntries(sections.map(s => [s.dataset.id, pressed(s, "importance")])),
    ver: Object.fromEntries(sections.map(s => [s.dataset.id, pressed(s, "verdict")])),
  };
  let saved = copy(cur), reviewed = root.dataset.reviewed === "1", at = 0, busy = false;
  const save = document.getElementById("save-review"), why = document.getElementById("save-why");
  const pill = document.querySelector(".phead .pstat .pill");
  const summary = document.querySelector(".phead .pstat span:not(.pill)");
  const dirty = document.getElementById("p2-dirty");

  function paintSeg(s, d, value, was) {
    for (const b of s.querySelectorAll(`[data-decision=${d}] button`)) {
      b.setAttribute("aria-pressed", String(b.dataset.v === value));
      b.toggleAttribute("data-saved", b.dataset.v === value && value === was); // a saved answer, never a proposal
    }
  }
  function update() {
    texts.forEach((t, k) => {
      const s = sections[k];
      paintSeg(s, "importance", cur.imp[t.id], saved.imp[t.id]);
      paintSeg(s, "verdict", cur.ver[t.id], saved.ver[t.id]);
      for (const [f, cap] of [["brief", t.bcap], ["full", t.fcap]]) {
        const c = P.counter(cur.texts[t.id][f].length, cap), el = s.querySelector(`.counter[data-for=${f}]`);
        el.textContent = c.text;
        el.classList.toggle("over", c.over);
      }
      const st = P.rowStatus(t, cur), mark = rows[k].querySelector(".st");
      mark.className = st === "judged" ? "st ok" : st === "over" ? "st pill bad" : "st";
      mark.textContent = st === "judged" ? "✓ judged" : st === "over" ? "too long" : "to check";
    });
    const rest = Object.keys(P.restAnswers(texts, cur)).length;
    for (const b of root.querySelectorAll(".p2-rest")) {
      b.hidden = rest === 0;
      b.querySelector(".n").textContent = String(rest);
    }
    const p = P.primaryState(texts, cur, saved, reviewed);
    save.disabled = p.disabled || busy;
    why.textContent = busy ? "Saving" : p.why;
    why.hidden = !why.textContent;
    const n = P.changes(texts, cur, saved).n;
    dirty.textContent = n ? `${n} ${n === 1 ? "change" : "changes"} not saved` : "";
    summary.textContent = P.progressLine(texts, cur.ver);
    pill.className = `pill ${reviewed ? "ok" : "todo"}`;
    pill.textContent = reviewed ? "texts reviewed" : "not reviewed";
  }
  function show(k) {
    if (!sections.length) return;
    at = Math.max(0, Math.min(sections.length - 1, k));
    sections.forEach((s, j) => { s.hidden = j !== at; });
    rows.forEach((r, j) => r.setAttribute("aria-current", String(j === at)));
    sections[at].querySelector(".p2-prev").hidden = at === 0;
    sections[at].querySelector(".p2-next").hidden = at === sections.length - 1;
  }
  // a verdict moves on to the next text without one; clearing one (the pressed value again) stays
  function answer(k, kind, value) {
    const id = ids[k];
    cur[kind][id] = P.toggle(cur[kind][id], value);
    update();
    if (kind === "ver" && cur.ver[id]) show(P.nextOpen(ids, cur.ver, k));
  }
  function useRest() {
    const add = P.restAnswers(texts, cur), n = Object.keys(add).length;
    if (!n) return;
    Object.assign(cur.imp, add);
    update();
    toast(`Used the suggestion for ${n} ${n === 1 ? "text" : "texts"}.`, false, () => {
      for (const [id, v] of Object.entries(add)) if (cur.imp[id] === v) cur.imp[id] = null;
      update();
      toast("Undone.");
    });
  }
  async function saveReview() {
    if (busy || save.disabled) return;
    const c = P.changes(texts, cur, saved), body = P.reviewBody(texts, cur, saved);
    busy = true;
    update();
    let r;
    try {
      r = await post(url, body);
    } catch (err) {
      toast(String(err.message || err), true);
      return;
    } finally {
      busy = false;
      update();
    }
    const before = { saved, reviewed };
    saved = copy(cur);
    reviewed = true;
    update();
    let undoing = false;
    toast(P.savedMessage(c), false, async () => {
      if (undoing) return;
      undoing = true;
      try {
        for (const id of [...r.recorded].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`);
        ({ saved, reviewed } = before);
        update();
        toast("Undone.");
      } catch (err) { // some reverts may have landed: the server's state is the truth
        toast(String(err.message || err), true);
        setTimeout(() => location.reload(), 1500);
      }
    });
  }

  root.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b || !root.contains(b)) return;
    const seg = b.closest("[data-decision]");
    if (seg) answer(sections.indexOf(b.closest("section.p2-text")), seg.dataset.decision === "verdict" ? "ver" : "imp", b.dataset.v);
    else if (b.matches(".lrow")) show(rows.indexOf(b));
    else if (b.matches(".p2-prev")) show(at - 1);
    else if (b.matches(".p2-next")) show(at + 1);
    else if (b.matches(".p2-rest")) useRest();
  });
  root.addEventListener("input", e => {
    const ta = e.target.closest("textarea");
    if (!ta) return;
    cur.texts[ta.closest("section.p2-text").dataset.id][ta.classList.contains("brief") ? "brief" : "full"] = ta.value;
    update();
  });
  save.addEventListener("click", saveReview);
  const typing = t => t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement
    || t instanceof HTMLSelectElement || (t instanceof HTMLElement && t.isContentEditable);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && typing(e.target)) { e.target.blur(); return; } // Esc leaves a field: the keys work again
    if (e.repeat) return;
    const a = P.keyAction(e.key, { typing: typing(e.target), mods: e.ctrlKey || e.altKey || e.metaKey,
                                   proposes: !!texts[at]?.proposes });
    if (!a) return;
    e.preventDefault();
    if (a === "next") show(at + 1);
    else if (a === "prev") show(at - 1);
    else if (a === "undo") document.querySelector("#toast.show .undo")?.click();
    else if (sections.length) {
      const [kind, v] = a.split(":");
      answer(at, kind === "verdict" ? "ver" : "imp", v);
    }
  });
  const first = ids.findIndex(id => !cur.ver[id]);
  show(first < 0 ? 0 : first);
  update();
})();
```

- [ ] **Step 5: Add the CSS** (one block, immediately before `/* ---- queue ---- */` in `review.css`)

```css
/* ---- pass 2: one text at a time (ADR 0093) ---- */
.p2 { display: grid; gap: var(--space-5); }
@media (min-width: 60rem) {
  .p2 { grid-template-columns: 16rem minmax(0, 1fr); align-items: start; }
  .p2-nav { position: sticky; top: 1rem; }
}
@media (max-width: 59.99rem) { .p2-nav { display: none; } }
.p2-list { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--rule); }
.p2-list .lrow { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0.1rem var(--space-2); width: 100%;
  box-sizing: border-box; padding: var(--space-2) var(--space-3); background: transparent; border: 0;
  border-bottom: 1px solid var(--rule-soft); border-radius: 0; text-align: left; align-items: center;
  font: 400 var(--step--1) / 1.3 var(--font-text); color: var(--ink); cursor: pointer; }
.p2-list .lrow:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.p2-list .lrow:is(:hover, [data-force~=hover]) { background: var(--raised); }
.p2-list .lrow[aria-current=true] { font-weight: 600; background: var(--raised); }
.p2-list .st { color: var(--muted); font-weight: 400; }
.p2-list .st.ok { color: var(--done); font-weight: 600; }
.p2-keys { font-size: var(--step--1); color: var(--muted); margin-top: var(--space-4); }
.p2-keys p { margin: 0 0 0.3rem; }
.p2-text[hidden], .p2 .btn[hidden], .p2-step [hidden], .p2 .why[hidden] { display: none; }
.p2-head { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-3); align-items: center;
  border-bottom: 1px solid var(--rule); padding-bottom: var(--space-2); }
.p2-head h2 { margin: 0; padding: 0; border: 0; font-size: var(--step-2); }
.p2-step { margin-left: auto; display: flex; gap: var(--space-2); align-items: center; }
.p2-pos { font-size: var(--step--1); color: var(--muted); min-width: 4.5rem; text-align: center; }
.p2-pane { display: grid; gap: var(--space-4); padding-top: var(--space-4); }
.p2-frames { display: grid; gap: var(--space-2); grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); }
.p2-frames img { display: block; width: 100%; height: auto; border-radius: var(--radius); }
@media (min-width: 70rem) {
  .p2-pane { grid-template-columns: 22rem minmax(0, 1fr); align-items: start; }
  .p2-frames { grid-template-columns: 1fr; grid-row: 1 / span 3; }
  .p2-pane > :not(.p2-frames) { grid-column: 2; }
}
.p2-pane .note { margin: 0; }
.p2-fields { display: grid; gap: var(--space-3); }
.p2-answers { display: grid; gap: var(--space-3); padding: var(--space-3) 0; border-top: 1px solid var(--rule-soft); }
.p2-answer { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-3); align-items: center; }
.p2-answer .q { font-weight: 600; min-width: 6rem; }
.p2-answer .seg kbd { margin-left: 0.4rem; font-size: var(--step--2); }
.p2-answer .seg button[aria-pressed=true] kbd { background: transparent; color: inherit; border-color: currentColor; }
.p2-after { margin-top: var(--space-5); display: grid; gap: var(--space-4); font-size: var(--step--1); }
.p2-after h2 { font-size: var(--step-0); margin: 0 0 var(--space-2); }
```

Controls must stay 40px: `.p2-list .lrow` is a list row (`min-height: 44px` comes from the canonical `.lrow` rule at
`review.css:1816`, which also draws the current-row bar); the step buttons, `.seg` buttons and `.btn` are canonical.

- [ ] **Step 6: Add the check to `scripts/check.sh:40`**:
  `for t in js-check cleanup-check bible-check names-check design-check browser-check chapter-check listen-check pass2-check; do`

- [ ] **Step 7: Run green** (one browser run at a time, in this order)

Run: `node review/tools/js-check.mjs` → PASS.
Run: `node review/tools/pass2-check.mjs` → `ALL PASS`.
Run: `node review/tools/design-check.mjs` → PASS (no D8/R2 drift left for pass 2; rule 5 holds on the page).
If design-check flags a contrast, size or colour rule on the new markup, fix the CSS, not the check.

- [ ] **Step 8: Mutation check.** In `pass2.js` `answer`, drop the `show(P.nextOpen(...))` line: the "1 answers
  Correct and moves" check must FAIL. Delete `busy = true;` in `saveReview` (so neither the guard nor `disabled`
  holds the second click): the double-click check must FAIL.
  Restore both. Report the two runs.

- [ ] **Step 9: Commit**

```bash
git add review/src/fleet_review/static/pass2.js review/src/fleet_review/static/review.css review/tools/pass2-check.mjs \
  review/tools/cdp.mjs scripts/check.sh
git commit -m "feat(pass2): one text at a time, a verdict moves on, keys, Save review with Undo (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

---

### Task 7: the decision in the docs, and the log

**Files:**
- Modify: `docs/superpowers/specs/2026-12-07-pages-redesign-design.md` (Pass 2 section, after "Save review", before
  "Controls, old → new", around line 294)
- Modify: `docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md` (Decision list item 2, line ~31;
  Consequences, line ~47)
- Modify: `docs/learning-log.md` (append)

- [ ] **Step 1: Spec.** Add:

```markdown
### In the queue: one card per scene (maintainer, 2026-12-07)
A pass 2 scene is **one Check card**, not one per reason. Its reason lists every sentence that applies (texts waiting,
importance not confirmed, pass 2 ran again, the flags in one sentence, sampled verdicts, unsure verdicts, a wrong
verdict in the chapter), in that order. The progress line's done count already counts a pass 2 scene once
(`stage_done`), so open and done now count the same units. A file that cannot be read stays a note above the deck.
`pass2review.scene_cards` folds the items; `queue_items` and `verdict_items` are unchanged otherwise.
```

Also add, under "Save review", one line: "The `review` action's `verdicts` **replace** the saved map (the page holds
every verdict, so a cleared verdict clears); the `verdicts` action keeps merging."

- [ ] **Step 2: ADR 0093.** In Decision item 2 append: "In the queue a pass 2 scene is one card whose reason lists
  every open part (maintainer, 2026-12-07), so the open and done counts count scenes." In Consequences add: "The
  queue's open count drops by the number of extra pass 2 reasons per scene; a reason sentence can be long when a
  scene has several open parts." In Trade-offs add a row: "One pass 2 card per scene | one card per reason (today) |
  a reason per card, easy to skip one part | the counts disagree: open counted reasons, done counted scenes". Keep
  Status: Proposed.

- [ ] **Step 3: Learning log.** Append an entry in the file's existing format: what was built (the `review` action
  and `Store.add_many`, one card per scene, the one-text page), what was learned (SQLite autocommit needs an explicit
  `BEGIN`/`COMMIT` for an all-or-nothing write; in PostgreSQL the same is one `BEGIN; INSERT ...; INSERT ...;
  COMMIT;`, and a failed statement aborts the whole transaction), the numbers (tasks, fix rounds, check counts, test
  counts, time; cost $0), and the failures with what each taught (record-failures rule).

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/specs/2026-12-07-pages-redesign-design.md docs/adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md docs/learning-log.md
git commit -m "docs(pass2): one queue card per scene; the review action's verdicts replace; learning log (ADR 0093)" \
  -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" \
  -m "Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7"
```

The controller then runs `scripts/check.sh` once (it includes `listen-check`, whose queue reason line Task 3 changed,
and the new `pass2-check`), takes the screenshots (light/dark, 1280/390) with `review/tools/capture.mjs`, and compares
them with `pass2-b.html`.

---

## Self-review

- **Spec coverage:** header (kicker, title, pill, summary, one primary) → Task 5; two columns, list rows, keys → Tasks
  5-6; focused text (heading, fact line, Previous/count/Next, large frames, flag note, labelled fields with counter,
  Importance with Suggested and Use suggested, Verdict with kbd, dirty line) → Tasks 5-6; a verdict moves on, wraps,
  stays, clears → Tasks 4 and 6; after the work (This scene, About this draft) and How this page works → Task 5;
  dropped items (id, type code, fixed importance, caps line, room line, badge, raw flags line) → Task 5 tests;
  nothing pre-selected and `data-saved` → Tasks 5-6; Save review one request, three validations first, one
  transaction via `Store.add_many`, `{"recorded"}` → Tasks 1-2; disabled reasons → Tasks 4-6; toast with Undo newest
  first, no reload, pill turns ok → Task 6; keyboard incl. Esc and U → Tasks 4 and 6; narrow screens → Tasks 5-6;
  `pass2-check.mjs` in `check.sh` → Task 6; design-check with drift entries deleted → Tasks 5-6; mutation checks →
  every task; the queue's one card per scene → Task 3; docs → Task 7.
- **Placeholders:** none; every code step carries its code.
- **Names:** `Store.add_many`, `review_rows`, `texts_answer`, `verdicts_ok`, `pass2review.scene_cards`,
  `pass2page.render/line_numbers/place_words/flag_notes/initial_why/progress_line/counter`, `Pass2Plan.*`, the ids
  `save-review`, `save-why`, `p2-dirty`, the classes `p2`, `p2-nav`, `p2-list`, `lrow`, `st`, `p2-text`, `p2-prev`,
  `p2-next`, `p2-pos`, `p2-rest`, `counter[data-for]` are used identically in Tasks 4, 5 and 6.
- **Review Focus:** five lines, each with its pinning test in the owning task.
