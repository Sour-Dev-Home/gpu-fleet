# Names Guided Card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The names page asks about the next undecided name one plain question at a time in a card at the top, lets
a name wait for later lines, and shows every name below as a table of results with one Save per opened row.

**Architecture:** `names.py` gains the optional record field `waiting` and the actions `wait`, `unwait` and
`undecide`; `namecands.page_rows` regroups rows into card, waiting, check and decided and adds each row's evidence
(`returned`, `proposed_role`, `lowercase`, `usable`, `next_key`). `pages.py` renders the card (all four steps in the
markup, one shown) and the table inside the ADR 0083 frame; `names-plan.js` (pure, tested in Node) holds every rule
and `names.js` only does the DOM, posting one action per answer and reloading on the card, as the page does today.

**Tech Stack:** Python 3.11+ / FastAPI (server-rendered HTML strings), the SQLite corrections log (`store.py`),
vanilla JS in `review/src/fleet_review/static/`, pytest, Node 22 checks (`review/tools/js-check.mjs`) and the
headless-Edge browser check (`review/tools/names-check.mjs`) on `fleet-review demo` data.

**Spec:** `docs/superpowers/specs/2026-12-06-names-guided-card-design.md` (approved 2026-12-06, with the mockups it
links). ADR: `docs/adr/0088-names-page-guided-card.md` (Proposed; it stays Proposed in this plan: the maintainer
decides). Rules kept: ADRs 0070, 0083, 0085, 0086, 0087.

## Global Constraints

- Records and chapter views are byte-identical without `waiting`: it is written only when set, and views never carry it.
- Nothing is pre-selected in step 4 (and the table's line list picks nothing either).
- Every disabled button has its reason beside it: the next sibling is a non-empty `<span class=reason>` (a disabled checkbox's reason is inside its label).
- Invented test data only (names, lines, events), never footage or real script lines.
- Edit files with the native Edit tool (Write for new files); no shell or script patching.
- Conventional commit subjects; every commit message ends with the two session trailers shown in each commit step.
- WCAG AA contrast: text 4.5:1 or better in both themes. `--done` is already `#386f44`: 5.19:1 on light `--paper` `#f3efe6` and 5.57:1 on `--raised` `#faf7f0` (darkened in #166; the mockups' ~4.4:1 flag predates it), so no darkening is needed. Task 6 pins every pill colour and `--muted` at 4.5:1 or better.
- Every behaviour change has a test that fails without it; narrow tests first, `bash scripts/check.sh` in full at the end.
- No personal information and no absolute user paths in any committed file.

## Review Focus

The five input classes or failure modes most likely to bite, each with the test that owns it:

1. **A waiting row later decided from the table.** A decision, or a kind set to role, must drop `waiting`; an edit
   must keep it. Task 1: `test_a_decision_or_a_label_ends_the_wait`, `test_an_edit_or_keeping_a_name_keeps_the_wait`.
   Task 4: `test_a_waiting_row_offers_decide_now_and_a_line_and_a_decision_ends_the_wait`.
2. **Stale `based_on` and concurrent tabs.** A `wait` from an old page is a 409 that logs nothing; the page's own
   count is never trusted; a refused card answer forgets the stored step. Task 1:
   `test_a_wait_from_a_stale_tab_is_refused_and_logs_nothing`, `test_the_endpoint_counts_said_itself_and_ignores_the_page_s_number`.
   Task 5: `names: the card resumes a save's step for the same name only`. Task 6 (browser): "a stale card answer
   reloads and saves nothing", "after a refused answer the card starts again at step 1".
3. **The protagonist (token) row on the card.** It may not become a label, change its box or forms, or be marked
   exact-case, so its card asks step 4 only and can still wait. Task 3:
   `test_the_protagonist_s_card_asks_only_from_which_line_and_can_wait`.
4. **A name that is waiting and has also returned.** It is back on the card and in every count, while `waiting`
   stays on the record until a decision. Task 2: `test_a_waiting_name_returns_when_the_finder_has_more_lines_than_it_had`,
   `test_a_marked_name_returns_only_on_a_line_that_says_it_as_a_name`. Task 3:
   `test_a_returned_name_is_back_on_the_card_with_its_reason`. Task 6:
   `test_a_returned_name_counts_again_and_keeps_its_wait_until_decided`.
5. **Back after a save that changed step 4's list.** Step 2's "Yes" turns on ADR 0087's strict finder, so step 4's
   lines change; Back must show the saved answer and step 4 must be the server's new list. Task 3:
   `test_step_four_follows_the_saved_exact_case`. Task 6 (browser): "Back after a save shows the saved answer",
   "answering again overwrites it".

Also covered: step 2's count when the name has forms (Task 2,
`test_lowercase_counts_other_spellings_once_per_line_with_forms`), the role-to-name switch from the table (Task 4,
`test_a_label_made_a_name_again_returns_to_the_card_only_if_undecided`), the queue count (Task 6,
`test_a_waiting_name_leaves_every_count`).

## Choices this plan makes where the spec is silent or meets the code

1. **Redraw from the server's answer = reload on the card.** The page already reloads after every save. A step answer
   that changed the record stores `{id, step, done}` in sessionStorage once and reloads; the card resumes there for
   the same name only. A manual reload, a refused save (409, 5xx) or another name on the card starts at step 1. This
   keeps step 4's list right after step 2 changes `exact_case` (ADR 0087's strict finder).
2. **An answer that is already the row's value saves nothing** and moves to the next step without a reload (no empty
   log rows, no Undo that undoes nothing).
3. **"Back to undecided" is a new action `undecide`.** `decide` keeps refusing `"unset"` (ADR 0070, and
   `test_bad_changes_are_refused_and_nothing_is_logged` pins it).
4. **`said` is counted by the server.** `/api/names` overwrites any `said` the page sends with
   `namecands.said_count`.
5. **Step 1 asks with the shown name** ("Is “More” one person's name…"), as the approved mockup does; the box text
   is step 3's subject. Pronouns are "them/their" everywhere (the mockup's "his" is not used; no gender is inferred).
6. **The protagonist's card is step 4 only** (with the fixed-forms hint), since every other step is refused for it.
7. **"make it a label / make it a name" saves at once** (kind is its own action, as today). The open row's dirty
   count covers the box, the spellings, capital only, and the chosen line or back to undecided; one Save sends them.
8. **The queue's `/names?filter=undecided&chapter=chN` link keeps working** as a filter with no button (no reveal
   decided, waiting or not), and the chapter select and search stay. The header loses its primary button (the
   mockup's header has none); the chapter-file reason stays as the header's `why`.
9. **A table row on the card** says "in the card above", or links `/names?decide=<id>#card`, which puts that name on
   the card (the `i` of "i of n").

**Ruling (maintainer, 2026-12-06, option a): waiting counts as a decision for the views.** `names.chapter_view`
withholds a chapter's view while an unset name talks there ("waits for N: …"). A **waiting** name that talks is
instead written into the view guarded for the whole chapter (`shown_from: null`), exactly as an unset name that does
not talk: pass 2 can run, and descriptions use the box text throughout. Unset names that are **not** waiting keep
withholding the view as today. Views with no waiting row stay byte-identical. Task 1 makes this change in
`names.chapter_view` (its `elif k == UNSET:` branch):

```python
        elif k == UNSET:
            if r["speaker"] in talking and "waiting" not in r:
                waiting.append(r["speaker"])  # undecided and talking here: the chapter waits for a decision
                continue
            at = None  # undecided, or waiting for later lines (ADR 0088): guarded in every chapter (ADR 0085)
```

and pins it in `test_the_endpoint_counts_said_itself_and_ignores_the_page_s_number` (below) plus
`test_a_waiting_name_that_talks_is_written_guarded_and_an_undecided_one_still_withholds` in
`review/tests/test_names_waiting.py`:

```python
def test_a_waiting_name_that_talks_is_written_guarded_and_an_undecided_one_still_withholds(
    client, app_data, store
):  # noqa: F811
    # Pell talks in ch1 and is undecided: ch1's view is withheld
    assert _post(client, store, action="rewrite").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()
    # waiting for later lines is a decision for the views: ch1 is written, Pell guarded all chapter
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    pell = next(s for s in view["speakers"] if s["speaker"] == "Pell")
    assert pell["shown_from"] is None and "waiting" not in pell
```

The spec's non-goal and ADR 0088's Consequences are updated in Task 7 to say this.

---

### Task 1: The `waiting` field and the `wait`, `unwait` and `undecide` actions

**Files:**
- Modify: `review/src/fleet_review/names.py` (`ROW_KEYS` line 21, `_row_ok` lines 40-49, `apply` lines 456-547)
- Modify: `review/src/fleet_review/namecands.py` (`candidates` lines 124-137)
- Modify: `review/src/fleet_review/app.py` (`save_names` lines 541-546)
- Create: `review/tests/test_names_waiting.py`

**Interfaces:**
- Consumes: `names.UNSET`, `names.check_record(doc) -> dict`, `namecands.SaidIndex`, `namecands._said_as_name`,
  `pass2rules._names_in`, `pass2rules.exact_case_forms`.
- Produces: `names.OPTIONAL_KEYS: set[str]`; `names.waiting_ok(w) -> bool`; `names.apply(...)` accepting actions
  `"wait"` (body `{speaker, said: int >= 0}`, change `{"action": "wait", "speaker", "said"}`), `"unwait"` (change
  `{"action": "unwait", "speaker"}`) and `"undecide"` (optional `box`, `forms`, `exact_case`; change
  `{"action": "undecide", "speaker"}`); `namecands.said_lines(row, lines, index=None) -> list[int]`;
  `namecands.said_count(row, lines, index=None) -> int`.

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_names_waiting.py`:

```python
"""Names that wait for later lines (ADR 0088): the record's optional `waiting`, the actions wait, unwait and
undecide, and the views that never carry it. Invented names and lines only."""

import json

import pytest
from fleet_review import namecands, names
from test_names import ROWS, ROWS2, TODAY, _at, _two, ch1  # noqa: F401  (ch1 is a fixture)
from test_names_app import _post, _sha, app_data, client  # noqa: F401  (fixtures)

MORE = {"speaker": "More", "box": "the stranger", "forms": [], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip
KEYS = {("e01_008_001", 2)}
PICK = {"kind": "said", "index": 0, "event": "e01_008_001", "order": 2, "approximate": False}


def _rec(*rows):
    return {"speakers": [dict(r) for r in rows], "shared_forms": []}


def _row(rec, who="More"):
    return next(r for r in rec["speakers"] if r["speaker"] == who)


def _line(order, text, speaker="Pell"):
    return namecands.Line((0, order), None, "e9", order, speaker, text, None, None, None, True)


def test_wait_stores_the_said_count_and_logs_it():
    rec = _rec(MORE)
    new, change = names.apply(
        rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": 0}, KEYS
    )
    assert _row(new) == {**MORE, "waiting": {"said": 0}}
    assert change == {"action": "wait", "speaker": "More", "said": 0}


@pytest.mark.parametrize("said", [-1, True, "0", None, 1.5])
def test_wait_refuses_a_said_that_is_not_a_count(said):
    rec = _rec(MORE)
    with pytest.raises(ValueError, match="said"):
        names.apply(rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": said}, KEYS)


@pytest.mark.parametrize("row", [
    {**MORE, "known_from": None},
    {**MORE, "known_from": {"event": "e01_008_001", "order": 2}},
    {**MORE, "kind": "role"},
])  # fmt: skip
def test_only_an_undecided_name_can_wait(row):
    rec = _rec(row)
    with pytest.raises(ValueError, match="undecided name"):
        names.apply(rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": 0}, KEYS)


def test_wait_takes_no_other_field():
    rec = _rec(MORE)
    with pytest.raises(ValueError, match="box"):
        names.apply(
            rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": 0, "box": "x"}, KEYS
        )


def test_unwait_removes_the_field_byte_for_byte_and_refuses_a_name_that_does_not_wait():
    rec = _rec({**MORE, "waiting": {"said": 0}})
    new, change = names.apply(rec, rec["speakers"], {"action": "unwait", "speaker": "More"}, KEYS)
    assert json.dumps(new) == json.dumps(_rec(MORE)) and change == {
        "action": "unwait",
        "speaker": "More",
    }
    with pytest.raises(ValueError, match="not waiting"):
        names.apply(new, new["speakers"], {"action": "unwait", "speaker": "More"}, KEYS)


@pytest.mark.parametrize("body", [
    {"action": "decide", "speaker": "More", "known_from": None},
    {"action": "decide", "speaker": "More", "known_from": {"event": "e01_008_001", "order": 2}, "pick": PICK},
    {"action": "kind", "speaker": "More", "kind": "role"},
])  # fmt: skip
def test_a_decision_or_a_label_ends_the_wait(body):
    # Review Focus 1: a waiting name decided later (from the table, say) loses `waiting`
    rec = _rec({**MORE, "waiting": {"said": 0}})
    new, _ = names.apply(rec, rec["speakers"], body, KEYS)
    assert "waiting" not in _row(new)


@pytest.mark.parametrize("body", [
    {"action": "edit", "speaker": "More", "box": "the tall stranger", "forms": ["Mr More"], "exact_case": True},
    {"action": "kind", "speaker": "More", "kind": "name"},
])  # fmt: skip
def test_an_edit_or_keeping_a_name_keeps_the_wait(body):
    rec = _rec({**MORE, "waiting": {"said": 2}})
    new, _ = names.apply(rec, rec["speakers"], body, KEYS)
    assert _row(new)["waiting"] == {"said": 2}


@pytest.mark.parametrize("bad", [
    {**MORE, "waiting": {"said": -1}},
    {**MORE, "waiting": {"said": 0, "extra": 1}},
    {**MORE, "waiting": {"said": True}},
    {**MORE, "waiting": None},
    {**MORE, "known_from": None, "waiting": {"said": 0}},
    {**MORE, "kind": "role", "waiting": {"said": 0}},
])  # fmt: skip
def test_the_record_refuses_a_bad_or_misplaced_wait(bad):
    with pytest.raises(names.RecordError):
        names.check_record(_rec(bad))


def test_undecide_puts_a_decided_name_back_and_keeps_its_fields():
    rec = _rec({**MORE, "known_from": None})
    body = {"action": "undecide", "speaker": "More", "box": "the stranger", "forms": ["Mr More"]}
    new, change = names.apply(rec, rec["speakers"], body, KEYS)
    assert _row(new) == {**MORE, "forms": ["Mr More"]} and change == {
        "action": "undecide",
        "speaker": "More",
    }
    with pytest.raises(ValueError, match="already undecided"):
        names.apply(new, new["speakers"], {"action": "undecide", "speaker": "More"}, KEYS)
    role = _rec({**MORE, "kind": "role", "known_from": None})
    with pytest.raises(ValueError, match="only a name"):
        names.apply(role, role["speakers"], {"action": "undecide", "speaker": "More"}, KEYS)


def test_views_never_carry_waiting_and_are_byte_identical(ch1):  # noqa: F811
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    plain = names.check_record({**rec, "speakers": rec["speakers"] + [dict(MORE)]})
    waits = names.check_record(
        {**rec, "speakers": rec["speakers"] + [{**MORE, "waiting": {"said": 0}}]}
    )
    for ch, rows in (("ch1", ROWS), ("ch2", ROWS2)):
        a = names.chapter_view(plain, chapters[ch], rows, captured)
        b = names.chapter_view(waits, chapters[ch], rows, captured)
        assert json.dumps(a.doc) == json.dumps(b.doc) and a == b, ch
        assert _at(b, "More") is None  # ADR 0085: a waiting name is unset, guarded everywhere


@pytest.mark.parametrize("indexed", [False, True])
def test_said_count_is_the_finders_total_not_the_five_shown(indexed):
    lines = [_line(o, f"Wren, wait {o}.") for o in range(7)]
    index = namecands.SaidIndex(lines) if indexed else None
    wren = {**MORE, "speaker": "Wren"}
    assert namecands.said_count(wren, lines, index) == 7
    c = namecands.candidates(wren, lines, index=index)
    assert len(c["said"]) + c["said_more"] == 7
    more = [
        _line(1, "More soldiers arrive!"),
        _line(2, "Ask More about it."),
        _line(3, "we need more"),
    ]
    assert (
        namecands.said_count({**MORE, "exact_case": True}, more) == 1
    )  # ADR 0087: said as a name only


def test_the_endpoint_counts_said_itself_and_ignores_the_page_s_number(client, app_data, store):  # noqa: F811
    r = _post(
        client, store, action="wait", speaker="Pell", said=99
    )  # "Thank you, Pell." says it once
    assert r.status_code == 200, r.text
    rec, row = names.current(store)
    assert _row(rec, "Pell")["waiting"] == {"said": 1}
    assert row.value["change"] == {"action": "wait", "speaker": "Pell", "said": 1}
    # Pell talks in ch1 and now waits: ch1's view is written with Pell guarded all chapter (ruling a, ADR 0088)
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    assert next(s for s in view["speakers"] if s["speaker"] == "Pell")["shown_from"] is None


def test_a_wait_from_a_stale_tab_is_refused_and_logs_nothing(client, store):  # noqa: F811
    old = _sha(store)
    assert _post(client, store, action="decide", speaker="Wren", known_from=None).status_code == 200
    before = names.current(store)[1].id
    r = client.post("/api/names", json={"based_on": old, "action": "wait", "speaker": "Pell"})
    assert r.status_code == 409 and "another tab" in r.text
    assert names.current(store)[1].id == before


def test_undo_of_a_wait_puts_the_name_back(client, store):  # noqa: F811
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 200
    assert "waiting" not in json.dumps(names.current(store)[0])
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --project review pytest review/tests/test_names_waiting.py -q`
Expected: FAIL. The apply tests raise `ValueError: action must be decide, edit, kind, shared or rewrite`; the said
tests fail with `AttributeError: module 'fleet_review.namecands' has no attribute 'said_count'`;
`test_the_record_refuses_a_bad_or_misplaced_wait` fails only where `check_record` already refuses (it refuses every
extra key today, so those 6 cases pass, and they keep passing after the change); the endpoint tests get 400.

- [ ] **Step 3: Implement `names.py`**

Replace `ROW_KEYS` (line 21) with:

```python
ROW_KEYS = {"speaker", "box", "forms", "kind", "known_from", "decided_by"}
OPTIONAL_KEYS = {
    "exact_case",
    "waiting",
}  # ADR 0086, ADR 0088: written only when set, so older records stay as they are
```

Replace `_row_ok` (lines 40-49) with:

```python
def waiting_ok(w) -> bool:
    """ADR 0088: {"said": n}, n the said-as-name lines the finder had when the name was set to wait."""
    return (
        isinstance(w, dict) and set(w) == {"said"} and isinstance(w["said"], int)
        and not isinstance(w["said"], bool) and w["said"] >= 0
    )  # fmt: skip


def _row_ok(r) -> bool:
    # exact_case (ADR 0086) and waiting (ADR 0088) are optional: absent is false / not waiting. Only an undecided name
    # can wait.
    return (
        isinstance(r, dict)
        and ROW_KEYS <= set(r) <= ROW_KEYS | OPTIONAL_KEYS
        and ("exact_case" not in r or isinstance(r["exact_case"], bool))
        and ("waiting" not in r or (waiting_ok(r["waiting"]) and r["kind"] == "name" and r["known_from"] == UNSET))
        and isinstance(r["speaker"], str) and r["speaker"].strip() != ""
        and isinstance(r["box"], str) and isinstance(r["forms"], list)
        and all(isinstance(f, str) and f.strip() != "" for f in r["forms"])
        and r["kind"] in KINDS and _known_ok(r["known_from"]) and r["decided_by"] in DECIDERS
    )  # fmt: skip
```

Directly above `def apply(` (line 456), add:

```python
def _with_row(record: dict, speaker: str, row: dict) -> dict:
    """The record with `row` in place of the speaker's row, or added (a table speaker with no row yet), checked."""
    out = [row if r["speaker"] == speaker else r for r in record["speakers"]]
    if speaker not in {r["speaker"] for r in record["speakers"]}:
        out.append(row)
    return check_record({**record, "speakers": out})


WAIT_KEYS = {"action", "speaker", "said", "based_on"}


def _wait(record: dict, row: dict, body: dict, action: str) -> tuple[dict, dict]:
    """ADR 0088: "Not in the lines loaded yet" (wait) and the table's "Decide now" (unwait). `said` is the finder's
    count of said-as-name lines when the name was set to wait; the endpoint puts it in, never the page."""
    extra = sorted(set(body) - WAIT_KEYS)
    if extra:
        raise ValueError(f"{action} takes the speaker only, not {', '.join(extra)}")
    speaker = row["speaker"]
    if action == "unwait":
        if "waiting" not in row:
            raise ValueError("unwait: this name is not waiting")
        del row["waiting"]
        return _with_row(record, speaker, row), {"action": "unwait", "speaker": speaker}
    if row["kind"] != "name" or row["known_from"] != UNSET:
        raise ValueError("only an undecided name can wait for later lines")
    w = {"said": body.get("said")}
    if not waiting_ok(w):
        raise ValueError("wait needs said: how many lines say the name now (0 or more)")
    row["waiting"] = w
    return _with_row(record, speaker, row), {
        "action": "wait",
        "speaker": speaker,
        "said": w["said"],
    }
```

In `apply`, replace

```python
    if action not in ("decide", "edit", "kind"):
        raise ValueError("action must be decide, edit, kind, shared or rewrite")
```

with

```python
    if action not in ("decide", "edit", "kind", "wait", "unwait", "undecide"):
        raise ValueError("action must be decide, edit, kind, wait, unwait, undecide, shared or rewrite")
```

and directly after `raise LookupError(f"no speaker {speaker!r} in the record or the script table")` add:

```python
    if action in ("wait", "unwait"):
        return _wait(record, row, body, action)
```

In the `decide` branch, replace `row.update(known_from=k, decided_by="maintainer")` with:

```python
        row.update(known_from=k, decided_by="maintainer")
        row.pop("waiting", None)  # ADR 0088: any decision ends the wait
```

Replace the `kind` branch and the tail of `apply` (from `    elif action == "kind":` to the end of the function) with:

```python
    elif action == "kind":
        if body.get("kind") not in KINDS:
            raise ValueError("kind is name or role")
        row.update(kind=body["kind"], decided_by="maintainer")
        if body["kind"] == "role":
            row.pop("waiting", None)  # ADR 0088: a label never waits
        change["kind"] = body["kind"]
    elif action == "undecide":  # ADR 0088: the table's "back to undecided"; the name goes back to the card
        if row["kind"] != "name":
            raise ValueError("only a name can go back to undecided")
        if row["known_from"] == UNSET:
            raise ValueError("this name is already undecided")
        row.update(known_from=UNSET, decided_by="maintainer")
    # "edit" saves only the fields above, on any row. An undecided one (ADR 0087 amends ADR 0070) keeps known_from
    # "unset", its decided_by and its `waiting`: still undecided, guarded everywhere (ADR 0085).
    return _with_row(record, speaker, row), change
```

- [ ] **Step 4: Implement `namecands.py`**

Replace `candidates` (lines 124-137) with:

```python
def said_lines(row: dict, lines: list[Line], index: SaidIndex | None = None) -> list[int]:
    """The lines that say the name as the finder counts them, in game order: the guards' matcher, and for a marked
    name (ADR 0087) only where it is said as a name."""
    own, exact = _own(row), pass2rules.exact_case_forms([row])
    if index is not None:
        said = index.said(own, exact)
    else:
        said = [i for i, x in enumerate(lines) if pass2rules._names_in(x.text, own, exact)]
    if exact:  # a marked name (ADR 0087): a reveal moment says it as a name, not as a sentence's first word
        said = [i for i in said if any(_said_as_name(lines[i].text, f) for f in exact)]
    return said


def said_count(row: dict, lines: list[Line], index: SaidIndex | None = None) -> int:
    """ADR 0088: what `waiting.said` stores, and what a waiting name's return is measured against."""
    return len(said_lines(row, lines, index))


def candidates(row: dict, lines: list[Line], per: int = 5, index: SaidIndex | None = None) -> dict:
    own, exact = _own(row), pass2rules.exact_case_forms([row])
    said = said_lines(row, lines, index)
    if index is not None:
        first = index.first.get(row["speaker"])
    else:
        first = next((i for i, x in enumerate(lines) if x.speaker == row["speaker"]), None)
    return {
        "said": [_cand("said", lines, i, n, own, exact) for n, i in enumerate(said[:per])],
        "said_more": max(0, len(said) - per),
        "first": [] if first is None else [_cand("first", lines, first, 0, own, exact)],
    }
```

`_said_as_name` is defined below `candidates` today; Python resolves it at call time, so its place does not matter.

- [ ] **Step 5: Implement the endpoint's count (`app.py`)**

In `save_names`, replace

```python
            rows = namecands.with_table_speakers(record, lines)
```

with

```python
            rows = namecands.with_table_speakers(record, lines)
            if body.get("action") == "wait":  # ADR 0088: the count is the finder's, never the page's
                who = next((r for r in rows if r["speaker"] == body.get("speaker")), None)
                body = {**body, "said": namecands.said_count(who, lines) if who is not None else 0}
```

- [ ] **Step 6: Run the tests and see them pass**

Run: `uv run --project review pytest review/tests/test_names_waiting.py review/tests/test_names.py review/tests/test_names_app.py review/tests/test_undecided_save.py review/tests/test_exact_case.py review/tests/test_namecands.py -q`
Expected: PASS (every test; `test_bad_changes_are_refused_and_nothing_is_logged` still refuses `decide` with
`"unset"` as "not a line").

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/names.py review/src/fleet_review/namecands.py review/src/fleet_review/app.py review/tests/test_names_waiting.py
git commit -m "$(cat <<'EOF'
feat(names): a name can wait for later lines; wait, unwait and undecide (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 2: Card, waiting, check and decided groups, and each row's evidence

**Files:**
- Modify: `review/src/fleet_review/namecands.py` (`last_picks` lines 190-201, `GROUPS` line 234, `page_rows`
  lines 269-339, `describe_change` lines 418-441; new `lowercase`, `_around`, `_usable`, `card_rows`)
- Modify: `review/src/fleet_review/pages.py` (`NAMES_FILTERS`/`NAMES_GROUPS` lines 1233-1253, `_kind_pill` 1329-1336,
  `_decision` 1377-1415, `_ask` 1418-1436, `_names_row` 1473-1476, `_names_rail` 1503-1504): only what the new
  groups break; Tasks 3 and 4 replace these functions.
- Modify: `review/tests/test_namecands.py` (lines 177-180), `review/tests/test_names_app.py` (tests named below),
  `review/tests/test_undecided_save.py` (line 72)
- Create: `review/tests/test_names_groups.py`

**Interfaces:**
- Consumes: Task 1's `namecands.said_lines`, `names.UNSET`, the row's optional `waiting`.
- Produces: `namecands.GROUPS == ("card", "waiting", "check", "decided")`; each `page_rows` dict gains `waiting:
  dict | None`, `returned: bool`, `proposed_role: bool`, `lowercase: {"count": int, "word": str, "example": str}`,
  `usable: str`, `next_key: tuple | None`; `namecands.lowercase(row, lines, index=None) -> dict`;
  `namecands.card_rows(rows: list[dict]) -> list[dict]`; `describe_change` words for wait, unwait, undecide;
  `last_picks` forgets a speaker's pick on `undecide`.

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_names_groups.py`:

```python
"""The names page's groups and evidence (ADR 0088): the card, waiting, check and decided groups, a name's return
from waiting, the everyday-word count, the card's order and the table's "Usable from". Invented names and lines."""

import pytest
from fleet_review import namecands, names
from fleet_review.store import Store

WREN = {"speaker": "Wren", "box": "the stranger", "forms": [], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip


def _line(order: int, text: str, speaker: str | None = "Pell") -> namecands.Line:
    return namecands.Line((0, order), None, "e9", order, speaker, text, None, None, None, True)


def _rows(speakers: list[dict], lines: list[namecands.Line]) -> dict[str, dict]:
    rec = {"speakers": speakers, "shared_forms": []}
    return {r["speaker"]: r for r in namecands.page_rows(rec, lines, {}, [])}


def test_the_groups_are_card_waiting_check_and_decided():
    assert namecands.GROUPS == ("card", "waiting", "check", "decided")


def test_an_undecided_name_is_on_the_card_and_a_waiting_one_is_not():
    by = _rows([WREN, {**WREN, "speaker": "Ilse", "waiting": {"said": 0}}], [_line(1, "Hello.")])
    assert by["Wren"]["group"] == "card" and by["Wren"]["waiting"] is None
    assert by["Ilse"]["group"] == "waiting" and by["Ilse"]["returned"] is False
    assert (
        by["Ilse"]["unset"] is True
    )  # still undecided and guarded; waiting does not withhold a chapter's view (ruling a)


def test_a_waiting_name_returns_when_the_finder_has_more_lines_than_it_had():
    waits = {**WREN, "waiting": {"said": 1}}
    assert (
        _rows([waits], [_line(1, "Ask Wren.")])["Wren"]["group"] == "waiting"
    )  # the same one line: not back
    back = _rows([waits], [_line(1, "Ask Wren."), _line(2, "Wren, the lamps!")])["Wren"]
    assert back["group"] == "card" and back["returned"] is True
    assert back["waiting"] == {"said": 1}  # the field stays until a decision


def test_a_marked_name_returns_only_on_a_line_that_says_it_as_a_name():
    more = {**WREN, "speaker": "More", "exact_case": True, "waiting": {"said": 0}}
    assert _rows([more], [_line(1, "More soldiers arrive!")])["More"]["group"] == "waiting"
    assert _rows([more], [_line(1, "Ask More about it.")])["More"]["returned"] is True


def test_a_proposed_role_is_step_one_s_reason_not_a_group():
    pell = {**WREN, "speaker": "Pell", "box": "Pell"}
    row = _rows([pell], [_line(1, "Row on.", "Pell")])["Pell"]
    assert row["group"] == "card" and row["proposed_role"] is True
    said = _rows([pell], [_line(1, "Row on.", "Pell"), _line(2, "Thanks, Pell.", None)])["Pell"]
    assert said["proposed_role"] is False


@pytest.mark.parametrize("indexed", [False, True])
def test_lowercase_counts_other_spellings_once_per_line_with_forms(indexed):
    more = {**WREN, "speaker": "More", "forms": ["Mo"]}
    lines = [_line(1, "more and mo, then MORE."), _line(2, "Mo waits."), _line(3, "a mo later"),
             _line(4, "More is here."), _line(5, "Nothing here.")]  # fmt: skip
    lc = namecands.lowercase(more, lines, namecands.SaidIndex(lines) if indexed else None)
    assert lc == {"count": 2, "word": "more", "example": "more and mo, then…"}


def test_lowercase_is_zero_when_only_the_exact_spelling_occurs():
    got = namecands.lowercase({**WREN, "speaker": "More"}, [_line(1, "More, wait!")])
    assert got == {"count": 0, "word": "", "example": ""}


def test_the_example_is_a_few_words_around_the_match():
    lines = [_line(1, "Then we will need more rope for the long crossing tonight.")]
    assert (
        namecands.lowercase({**WREN, "speaker": "More"}, lines)["example"]
        == "…we will need more rope for the…"
    )


def test_the_card_order_is_the_first_line_that_speaks_or_says_the_name():
    oswin = {**WREN, "speaker": "Oswin", "box": "the monk"}  # never speaks; said on line 1
    pell = {**WREN, "speaker": "Pell", "box": "the clerk"}  # speaks first on line 2
    lines = [_line(1, "Ask Oswin to row.", None), _line(2, "Hello.", "Pell")]
    rows = namecands.page_rows({"speakers": [pell, oswin], "shared_forms": []}, lines, {}, [])
    assert [r["speaker"] for r in namecands.card_rows(rows)] == ["Oswin", "Pell"]


@pytest.mark.parametrize(("row", "want"), [
    ({**WREN, "kind": "role"}, "from the start"),
    (WREN, "to decide"),
    ({**WREN, "waiting": {"said": 0}}, "waiting for later lines"),
    ({**WREN, "known_from": None}, "never"),
    ({**WREN, "known_from": {"event": "e9", "order": 1}}, "no chapter · e9 · 1 (approximate)"),
])  # fmt: skip
def test_usable_from_reads_as_a_result(row, want):
    assert _rows([row], [_line(1, "Hello.")])["Wren"]["usable"] == want


@pytest.mark.parametrize(("change", "said"), [
    ({"action": "wait", "speaker": "Wren", "said": 0}, "Wren: waiting for later lines"),
    ({"action": "unwait", "speaker": "Wren"}, "Wren: back on the card"),
    ({"action": "undecide", "speaker": "Wren"}, "Wren: back to undecided"),
])  # fmt: skip
def test_the_rail_says_wait_unwait_and_undecide_in_words(change, said):
    assert namecands.describe_change(change, []) == said


def test_undecide_forgets_the_last_pick(tmp_path):
    store = Store(tmp_path / "c.db")
    rec = {"speakers": [], "shared_forms": []}
    pick = {"kind": "said", "index": 0, "event": "e01_007_001", "order": 1, "approximate": False}
    store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "decide", "speaker": "Wren",
              "known_from": {"event": "e01_007_001", "order": 1}, "pick": pick}})  # fmt: skip
    store.add(
        names.SCOPE,
        names.TARGET,
        "set",
        {"record": rec, "change": {"action": "undecide", "speaker": "Wren"}},
    )
    assert namecands.last_picks(store) == {}
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --project review pytest review/tests/test_names_groups.py -q`
Expected: FAIL: `GROUPS` is `("undecided", "role?", "check", "decided")`, `KeyError: 'waiting'` /
`KeyError: 'usable'`, `AttributeError: ... has no attribute 'lowercase'` and `'card_rows'`, the change summaries read
`Wren: wait`, and `last_picks` still returns Wren's pick.

- [ ] **Step 3: Implement `namecands.py`**

In `last_picks`, replace `if ch.get("action") == "decide":` with:

```python
        if ch.get("action") in ("decide", "undecide"):  # ADR 0088: back to undecided drops the pick too
```

Replace `GROUPS = ("undecided", "role?", "check", "decided")` with:

```python
GROUPS = (
    "card",
    "waiting",
    "check",
    "decided",
)  # ADR 0088: a proposed role is step 1's reason, not a group
```

Directly above `def page_rows(`, add:

```python
def _around(text: str, m: re.Match, words: int = 3) -> str:
    """A few words either side of a match, with "…" where the line goes on: step 2's example (ADR 0088)."""
    pre = re.search(rf"(?:\S+\s+){{0,{words}}}$", text[: m.start()]).group(0)
    post = re.match(rf"\S*(?:\s+\S+){{0,{words}}}", text[m.end() :]).group(0)
    lead = "…" if len(pre) < m.start() else ""
    tail = "…" if m.end() + len(post) < len(text) else ""
    return f"{lead}{pre}{m.group(0)}{post}{tail}"


def lowercase(row: dict, lines: list[Line], index: SaidIndex | None = None) -> dict:
    """Step 2's evidence (ADR 0088): the lines where the speaker or a form occurs, whole word, in a spelling other than
    its own (a case-insensitive match minus the exact one), counted once per line, with the first such spelling and a
    few words around it. For the page only: never logged or written."""
    own = _own(row)
    if index is not None:
        where = index.said(own)
    else:
        where = [i for i, x in enumerate(lines) if pass2rules._names_in(x.text, own)]
    forms = sorted(set(own), key=len, reverse=True)  # "Wren Halloway" before "Wren"
    pat = re.compile("|".join(rf"(?<!\w){re.escape(f)}(?!\w)" for f in forms), re.IGNORECASE)
    hits = []
    for i in where:
        m = next((m for m in pat.finditer(lines[i].text) if m.group(0) not in own), None)
        if m is not None:
            hits.append((i, m))
    if not hits:
        return {"count": 0, "word": "", "example": ""}
    i, m = hits[0]
    return {"count": len(hits), "word": m.group(0), "example": _around(lines[i].text, m)}


def _usable(row: dict, group: str, reveal: str) -> str:
    """The table's "Usable from" (ADR 0088): a result, not a state name."""
    if row["kind"] == "role":
        return "from the start"
    if row["known_from"] == names.UNSET:
        return "waiting for later lines" if group == "waiting" else "to decide"
    if row["known_from"] is None:
        return "never"
    return reveal


def card_rows(rows: list[dict]) -> list[dict]:
    """ADR 0088: the names the card asks about, next first: by the first line that speaks or says the name; a row the
    table no longer has comes last."""
    return sorted(
        (r for r in rows if r["group"] == "card"),
        key=lambda r: (r["not_in_table"], r["next_key"] or (1, FAR)),
    )
```

Replace `page_rows` (lines 269-339) with:

```python
def page_rows(record: dict, lines: list[Line], picks: dict[str, dict],
              captured_chapters: list[str]) -> list[dict]:  # fmt: skip
    """One row per speaker for the names page (ADR 0070, ADR 0088), sorted card, waiting, check, decided, then by
    first line in game order; rows the table no longer has come last (kept, never deleted). `affects` is the captured
    chapters whose view lists the speaker (names.chapter_view: who talks there, whose name is said there, and every
    migrated row), so the page can say which chapter files a change rewrites. ADR 0088 adds `waiting` (the record's
    field on an undecided name), `returned` (the finder now has more said-as-name lines than when it was set to wait:
    back on the card), `proposed_role` (step 1's reason), `lowercase` (step 2's evidence), `usable` (the table's
    "Usable from") and `next_key` (the card's order: the first line that speaks or says the name)."""
    every = with_table_speakers(record, lines)
    shared = shared_forms(every)
    marked = {f.casefold() for f in record["shared_forms"]}
    at: dict[tuple[str, int], Line] = {}
    for x in lines:
        at.setdefault((x.event, x.order), x)
    first: dict[str, Line] = {}
    talks: dict[str, set[str]] = {}
    for x in lines:
        if x.speaker:
            first.setdefault(x.speaker, x)
            if x.chapter:
                talks.setdefault(x.speaker, set()).add(x.chapter)
    pos: dict[tuple[str, int], int] = {}
    for i, x in enumerate(lines):
        pos.setdefault((x.event, x.order), i)
    index = SaidIndex(lines)
    shown = display_names(every)
    out = []
    for r in every:
        said_idx = said_lines(r, lines, index)
        c = candidates(r, lines, index=index)
        own = _own(r)
        said_in = {
            lines[i].chapter
            for i in index.said(own, pass2rules.exact_case_forms([r]))
            if lines[i].chapter
        }
        token = bible.token_fallback(r) is not None
        check = check_reason(r, picks.get(r["speaker"]), c)
        unset = r["kind"] == "name" and r["known_from"] == names.UNSET
        waiting = r.get("waiting") if unset else None
        returned = waiting is not None and len(said_idx) > waiting["said"]
        if unset:
            group = "waiting" if waiting is not None and not returned else "card"
        elif check:
            group = "check"
        else:
            group = "decided"
        reveal = _reveal(r, at)
        mine = talks.get(r["speaker"], set())
        cap = set(captured_chapters)
        affects = cap if r["decided_by"] == "migrated" else cap & (mine | said_in)
        sh = [
            f for f in dict.fromkeys(own) if f.casefold() in shared and f.casefold() not in marked
        ]
        sh_ok = [f for f in dict.fromkeys(own) if f.casefold() in shared and f.casefold() in marked]
        # the page shows these, so by display name: "the protagonist", never the default name (re-review N2)
        others = {
            f: [shown[s] for s in shared[f.casefold()] if s != r["speaker"]] for f in sh + sh_ok
        }
        fl = first.get(r["speaker"])
        firsts = [
            k
            for k in (fl.key if fl else None, lines[said_idx[0]].key if said_idx else None)
            if k is not None
        ]
        out.append({
            "speaker": r["speaker"], "id": row_id(r["speaker"]), "box": r["box"], "forms": list(r["forms"]),
            "kind": r["kind"], "known_from": r["known_from"], "decided_by": r["decided_by"], "group": group,
            "check": check, "token": token, "not_in_table": fl is None,
            "chapters": sorted(mine, key=chapter_order), "first_key": fl.key if fl else None,
            "first": where(fl.chapter, fl.scene, fl.event, fl.order) if fl else None,
            "cands": c, "pick": _picked(r, c), "shared": sh, "shared_ok": sh_ok, "shared_with": others,
            "reveal": reveal, "affects": sorted(affects, key=chapter_order),
            "name": shown[r["speaker"]], "moments": _moments(c, pos, shown),
            "reveal_chapter": _reveal_chapter(r, at), "unset": unset,
            "said_in": sorted(said_in, key=chapter_order), "exact_case": r.get("exact_case") is True,
            "waiting": waiting, "returned": returned,
            "proposed_role": r["kind"] == "name" and propose_role(r, lines, index),
            "lowercase": lowercase(r, lines, index), "usable": _usable(r, group, reveal),
            "next_key": min(firsts) if firsts else None,
        })  # fmt: skip
    far = (1, FAR)
    out.sort(key=lambda x: (x["not_in_table"], GROUPS.index(x["group"]), x["first_key"] or far))
    return out
```

In `describe_change`, directly above `    return f"{who}: {action}" if who else str(action)`, add:

```python
    if action == "wait":
        return f"{who}: waiting for later lines"
    if action == "unwait":
        return f"{who}: back on the card"
    if action == "undecide":
        return f"{who}: back to undecided"
```

- [ ] **Step 4: Keep the current page rendering on the new groups (`pages.py`)**

Replace `NAMES_FILTERS` and `NAMES_GROUPS` (lines 1233-1253) with:

```python
NAMES_FILTERS = (
    ("undecided", "Undecided"),
    ("check", "Check"),
    ("decided", "Decided"),
    ("all", "All"),
)
NAMES_GROUPS = {
    "card": ("grp-card", "To decide", "nobody has decided when the player learns these names"),
    "waiting": (
        "grp-waiting",
        "Waiting for later lines",
        "off the card until a newly loaded line says the name",
    ),
    "check": (
        "grp-check",
        "Check",
        "moved from a hand-written chapter file, or a moment that moved since",
    ),
    "decided": ("grp-decided", "Decided", ""),
    "gone": (
        "grp-gone",
        "Not in the table",
        "kept: a new export may have renamed them; nothing is deleted",
    ),
}
```

In `_kind_pill`, delete:

```python
    if row["group"] == "role?":
        return pill("todo", "role?")
```

In `_decision`, replace the block from `    if row["group"] == "role?":` through `    elif unset and row["kind"] == "name":` with:

```python
    if unset and row["kind"] == "name":
```

In `_ask`, delete the first branch (`if row["group"] == "role?": return (...)`, lines 1419-1423).

In `_names_row`, delete:

```python
    if row["group"] == "role?":  # the mockup's quick confirm on the closed row
        when = "<button type=button class='btn confirm-role quick'>Confirm role</button>"
```

In `_names_rail`, delete:

```python
    if by["role?"]:
        todo.append(("#grp-roles", "Roles to confirm", str(len(by["role?"]))))
```

- [ ] **Step 5: Update the tests the new groups change**

In `review/tests/test_namecands.py`, `test_page_rows_group_sort_and_describe_each_speaker`, replace

```python
    assert [r["speaker"] for r in rows] == ["Wren", "Pell", "Ferryman", "Tamsin", "Ada"]
    by = {r["speaker"]: r for r in rows}
    assert [by[s]["group"] for s in ("Wren", "Pell", "Ferryman", "Tamsin", "Ada")] == [
        "undecided", "role?", "role?", "check", "decided"]  # fmt: skip
```

with

```python
# ADR 0088: every undecided name is on the card, by first line; a proposed role is a reason, not a group
assert [r["speaker"] for r in rows] == ["Pell", "Wren", "Ferryman", "Tamsin", "Ada"]
by = {r["speaker"]: r for r in rows}
assert [by[s]["group"] for s in ("Wren", "Pell", "Ferryman", "Tamsin", "Ada")] == [
    "card", "card", "card", "check", "decided"]  # fmt: skip
assert (
    by["Pell"]["proposed_role"]
    and by["Ferryman"]["proposed_role"]
    and not by["Wren"]["proposed_role"]
)
```

In `review/tests/test_undecided_save.py` line 72, replace `assert row["group"] == "undecided"` with
`assert row["group"] == "card"`.

In `review/tests/test_names_app.py`:
- Delete `test_a_proposed_role_row_offers_confirm_and_keep_a_name` and
  `test_a_proposed_role_s_hidden_name_buttons_hold_save_decide_later` (the Roles to confirm group is gone; step 1
  replaces it, Task 3 tests it).
- In `test_undecided_counts_the_same_everywhere_including_a_proposed_role`, replace
  `assert "data-group='role?'" in bram and "data-unset=1" in bram` with
  `assert "data-group='card'" in bram and "data-unset=1" in bram`.
- In `test_the_queue_count_is_the_rows_the_link_shows`, replace
  `assert "data-speaker='Oswin' data-group='role?'" in page  # a real role? row` with
  `assert "data-speaker='Oswin' data-group='card'" in page  # proposed as a role, and still to decide`.
- In `test_the_rail_to_do_links_undecided_talk_per_chapter_and_the_chapter_file_waits`, replace
  `assert "Roles to confirm" in rail and "href='#grp-check'" in rail` with `assert "href='#grp-check'" in rail`.
- In `test_save_decide_later_stores_an_undecided_row_s_fields_and_it_stays_undecided`, replace both
  `"data-group='undecided'"` with `"data-group='card'"`.

- [ ] **Step 6: Run the tests and see them pass**

Run: `uv run --project review pytest review/tests/test_names_groups.py review/tests/test_namecands.py review/tests/test_names_app.py review/tests/test_undecided_save.py review/tests/test_names_waiting.py -q`
Expected: PASS.

- [ ] **Step 7: Mutation check on the return rule**

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/namecands.py 'len(said_idx) > waiting["said"]' 'len(said_idx) >= waiting["said"]' --pkg review -- review/tests/test_names_groups.py -q`
Expected: `CAUGHT` (`test_a_waiting_name_returns_when_the_finder_has_more_lines_than_it_had`).

- [ ] **Step 8: Commit**

```bash
git add review/src/fleet_review/namecands.py review/src/fleet_review/pages.py review/tests/test_names_groups.py review/tests/test_namecands.py review/tests/test_names_app.py review/tests/test_undecided_save.py
git commit -m "$(cat <<'EOF'
feat(names): card, waiting, check and decided groups with each name's evidence (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

`names-check.mjs` (and so the review-js block of `check.sh`) is red from here until Task 6 rewrites it: it drives
the old Roles to confirm buttons.

---

### Task 3: The card, its header, and its CSS

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`_moment` lines 1286-1326, `_name_fields` lines 1339-1374,
  `_names_row` line 1458, `names_page` lines 1557-1681; new `CARD_STEPS`, `BACK`, `card_steps`, `_card_pick`,
  `_answers`, `_shared_notes`, `_token`, `_card_step`, `names_card`)
- Modify: `review/src/fleet_review/app.py` (`names_page` lines 566-588)
- Modify: `review/src/fleet_review/static/review.css` (insert after the names block's `@media (max-width: 900px)`,
  line ~1527, before `/* ---- run panels`)
- Modify: `review/tests/test_names_app.py` (tests named below), `review/tests/test_undecided_save.py` (last test)
- Create: `review/tests/test_names_card.py`

**Interfaces:**
- Consumes: Task 2's row keys and `namecands.card_rows`; `pages.frame`, `pages.pill`, `pages.count`, `esc`.
- Produces: `pages.card_steps(row) -> list[str]` (a subset of `["kind", "case", "box", "when"]`);
  `pages._card_step(row, step) -> str`; `pages.names_card(rows, want: str | None) -> str` (a `<section id=card>`;
  with a name it carries `data-id`, `data-card-speaker`, `data-box`, `data-forms` (JSON), `data-exact` (0/1),
  `data-kind`, `data-steps`); `pages._card_pick(rows, want) -> tuple[list[dict], int]`;
  `pages._moment(row, m, *, picked: dict | None, group: str) -> str`; `pages._shared_notes(row) -> str`;
  `pages._token(row) -> str`; `GET /names?decide=<row id>`; the names page model key `decide`.
  Answer buttons are `button.ans[data-answer=name|role|yes|no|box|pick|wait|never|forms]`; step 4's pick button
  also has class `from`; Back is `button.back`; a step's question is `.q` with `tabindex=-1`.

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_names_card.py`:

```python
"""The names card (ADR 0088): the next name to decide, one question at a time. Invented names and lines only."""

from fleet_review.namecands import row_id
from test_names import ROWS, write_table
from test_names_app import _add_joker, _post, app_data, client  # noqa: F401  (fixtures)

PELL = {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}


def _card(page: str) -> str:
    return page.split("<section id=card")[1].split("</section>")[0]


def _step(card: str, step: str) -> str:
    return card.split(f"<div class=step data-step={step}")[1].split("<div class=step data-step=")[0]


def test_the_card_holds_the_next_name_and_opens_at_step_one(client):  # noqa: F811
    card = _card(client.get("/names").text)
    assert "data-card-speaker='Pell'" in card and "To decide &middot; 1 of 1</p>" in card
    assert (
        "data-steps='kind box when'" in card
    )  # no other spelling of "Pell" in the script: no step 2
    assert "<div class=step data-step=kind>" in card
    assert (
        "<div class=step data-step=box hidden>" in card
        and "<div class=step data-step=when hidden>" in card
    )
    assert "<h2 id=card-name class=card-name>Pell</h2>" in card


def test_step_one_lights_the_current_kind_and_says_why(client):  # noqa: F811
    kind = _step(_card(client.get("/names").text), "kind")
    assert "class='btn ans p' data-answer=name>A name: hide it until it's revealed</button>" in kind
    assert "class='btn ans' data-answer=role>A label: show it from the start</button>" in kind
    assert "Why we ask: names stay hidden until a line reveals them" in kind
    assert "<span class=reason>Now: a name. Each answer saves when you click it.</span>" in kind


def test_step_one_gives_the_role_proposal_as_its_reason(app_data, client):  # noqa: F811
    bram = {"scene": "e01_008_001", "order": 6, "text": "Mind the rope.", "speakerName": "Bram"}
    write_table(app_data, ROWS + [PELL, bram])
    card = _card(client.get(f"/names?decide={row_id('Bram')}").text)
    assert "data-card-speaker='Bram'" in card and "To decide &middot; 2 of 2</p>" in card
    assert "the text box shows &ldquo;Bram&rdquo; from their first line" in _step(card, "kind")


def test_step_two_shows_only_for_another_spelling_with_its_count_and_example(app_data, client):  # noqa: F811
    more = {"scene": "e01_008_001", "order": 6, "text": "We need more rope.", "speakerName": "More"}
    write_table(app_data, ROWS + [PELL, more])
    card = _card(client.get(f"/names?decide={row_id('More')}").text)
    assert "data-steps='kind case box when'" in card
    case = _step(card, "case")
    assert (
        "&ldquo;more&rdquo; is also an everyday word. Treat only &ldquo;More&rdquo; with a capital"
        in case
    )
    assert (
        "turns up in lowercase in <b>1 line</b>" in case
        and "e.g. &ldquo;We need more rope.&rdquo;" in case
    )
    assert "class='btn ans p' data-answer=no>No, any spelling</button>" in case  # the current value


def test_step_three_is_the_box_field_with_its_keep_button(client):  # noqa: F811
    box = _step(_card(client.get("/names").text), "box")
    assert "<input id=card-box class=field maxlength=200 value='Pell'>" in box
    assert (
        "data-answer=box>Keep &ldquo;Pell&rdquo;</button><span class=reason>Enter does the same.</span>"
        in box
    )
    assert "class='linkish back'>&larr; Back</button>" in box


def test_step_four_picks_nothing_and_says_why_from_this_line_waits(client):  # noqa: F811
    when = _step(_card(client.get("/names").text), "when")
    assert "type=radio" in when and " checked" not in when
    assert (
        "data-answer=pick disabled>From this line</button><span class=reason>Pick a line above first.</span>"
        in when
    )
    assert "data-answer=wait>Not in the lines loaded yet</button>" in when
    assert "data-answer=never>Never: never named</button>" in when
    assert "Other spellings&hellip;</button>" in when and "id=card-forms-t" in when


def test_step_four_follows_the_saved_exact_case(app_data, client, store):  # noqa: F811
    # Review Focus 5: step 2's "Yes" turns on ADR 0087's strict finder, so step 4's lines change after the save
    write_table(app_data, ROWS + [PELL,
        {"scene": "e01_008_001", "order": 6, "text": "More soldiers arrive!", "speakerName": "Tamsin"},
        {"scene": "e01_008_001", "order": 7, "text": "We need more rope.", "speakerName": "More"}])  # fmt: skip
    url = f"/names?decide={row_id('More')}"
    assert "data-order='6'" in _step(
        _card(client.get(url).text), "when"
    )  # any case: the sentence start counts
    r = _post(client, store, action="edit", speaker="More", box="More", forms=[], exact_case=True)
    assert r.status_code == 200, r.text
    card = _card(client.get(url).text)
    assert "class='btn ans p' data-answer=yes>" in _step(
        card, "case"
    )  # Back shows the saved answer
    when = _step(card, "when")
    assert (
        "data-order='6'" not in when and "data-order='7'" in when
    )  # marked: only their first line is left


def test_the_protagonist_s_card_asks_only_from_which_line_and_can_wait(app_data, client, store):  # noqa: F811
    # Review Focus 3
    _add_joker(store)
    joker = {"scene": "e01_007_001", "order": 3, "text": "Lamps again.", "speakerName": "Joker"}
    write_table(app_data, ROWS + [PELL, joker])
    card = _card(client.get(f"/names?decide={row_id('Joker')}").text)
    assert (
        "data-steps='when'" in card and "data-answer=role" not in card and "id=card-box" not in card
    )
    assert "the protagonist&#x27;s forms are fixed: &lt;HERO_NAME&gt;" in card
    assert "Other spellings" not in card and "class='linkish back'" not in card
    assert _post(client, store, action="wait", speaker="Joker").status_code == 200
    assert "data-card-speaker='Joker'" not in client.get("/names").text


def test_nothing_to_decide_shrinks_the_card_to_one_line_with_the_waiting_link(client, store):  # noqa: F811
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    page = client.get("/names").text
    card = _card(page)
    assert "Nothing to decide." in card and "data-steps" not in card
    assert "<a href='/names?filter=waiting#names-list'>1 name waiting for later lines</a>" in card
    assert "<span class='pill ok'>nothing to decide</span>" in page.split("<div class=work>")[0]
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    assert "waiting for later lines</a>" not in _card(client.get("/names").text)


def test_a_returned_name_is_back_on_the_card_with_its_reason(app_data, client, store):  # noqa: F811
    # Review Focus 4
    assert (
        _post(client, store, action="wait", speaker="Pell").status_code == 200
    )  # said once: "Thank you, Pell."
    again = {"scene": "e01_008_001", "order": 6, "text": "Pell, the oars.", "speakerName": "Tamsin"}
    write_table(app_data, ROWS + [PELL, again])
    card = _card(client.get("/names").text)
    assert "data-card-speaker='Pell'" in card
    assert (
        "Back from waiting: 2 lines in the loaded script now say &ldquo;Pell&rdquo; as a name."
        in card
    )


def test_the_header_has_no_primary_and_counts_the_card(client):  # noqa: F811
    head = client.get("/names").text.split("<div class=work>")[0]
    assert "btn p" not in head and "next-undecided" not in head
    assert "<span class='pill todo'>1 to decide</span>" in head
    assert "4 speakers · 1 to decide · 3 need a look" in head


def test_decide_only_picks_a_name_that_is_on_the_card(client):  # noqa: F811
    for url in ("/names?decide=sp-nope", f"/names?decide={row_id('Tamsin')}"):
        assert "data-card-speaker='Pell'" in _card(client.get(url).text), url
```

In `review/tests/test_undecided_save.py`, replace `test_no_moment_found_shows_when_the_strict_rule_leaves_no_candidate`
with:

```python
def test_no_line_found_shows_in_step_four_when_the_strict_rule_leaves_none():
    lines = LINES[:3]  # More never talks and is never said as a name
    rec = {"speakers": [{**MORE, "exact_case": True}], "shared_forms": []}
    row = next(r for r in namecands.page_rows(rec, lines, {}, []) if r["speaker"] == "More")
    assert row["group"] == "card"
    assert row["pick"] is None and row["cands"]["said"] == [] and row["cands"]["first"] == []
    html = pages._card_step(row, "when")
    assert "No line in the loaded script says &ldquo;More&rdquo; as a name yet." in html
    assert "From this line" not in html and "class='btn ans p' data-answer=wait>" in html
```

In `review/tests/test_names_app.py`:
- Replace `test_the_page_uses_the_frame_with_one_header_primary_and_undecided_first` with:

```python
def test_the_page_uses_the_frame_with_no_header_primary_and_the_card_first(client, store):
    page = client.get("/names").text
    head = page.split("<div class=work>")[0]
    assert "btn p" not in head and "id=next-undecided" not in page
    assert "waits for 1" in head  # ch1 waits for Pell: the reason stays in the header
    work = page.split("<div class=work>")[1]
    assert work.index("<section id=card") < work.index("id=names-list")
    order = [page.index(f"data-speaker='{s}'") for s in ("Pell", "Tamsin")]
    assert order[0] < order[1]  # Pell is to decide; Tamsin is migrated (needs a look)
    assert "moved from the hand-written chapter file" in page
```

- Delete `test_the_header_primary_is_disabled_with_its_reason_when_nothing_is_undecided` (replaced by
  `test_nothing_to_decide_shrinks_the_card_to_one_line_with_the_waiting_link`).
- Replace `test_undecided_counts_the_same_everywhere_including_a_proposed_role` with:

```python
def test_undecided_counts_the_same_everywhere_including_a_proposed_role(app_data, client):
    import re

    # Bram is new in the table, box = speaker and nobody says his name: proposed as a role, and still to decide
    write_table(app_data, ROWS + [
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"},
        {"scene": "e01_008_001", "order": 6, "text": "Mind the rope.", "speakerName": "Bram"}])  # fmt: skip
    page = client.get("/names").text
    head, rail = page.split("<div class=work>")[0], page.split("<aside")[1]
    bram = _article(page, "Bram")
    assert "data-group='card'" in bram and "data-unset=1" in bram
    pill = int(re.search(r"<span class='pill todo'>(\d+) to decide</span>", head).group(1))
    why = int(re.search(r"waits for (\d+) of them", head).group(1))
    card = int(re.search(r"To decide &middot; 1 of (\d+)</p>", page).group(1))
    file = int(re.search(r"<span class='pill todo'>waits for (\d+)</span>", rail).group(1))
    # what ?filter=undecided&chapter=ch1 shows: NamesPlan.filterRows keeps data-unset=1 rows talking in ch1
    listed = sum(
        "data-unset=1" in a and "ch1" in re.search(r"data-chapters='([^']*)'", a).group(1).split()
        for a in re.findall(r"<article.*?</article>", page, re.DOTALL)
    )
    assert pill == why == card == file == listed == 2  # Pell and Bram
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --project review pytest review/tests/test_names_card.py review/tests/test_undecided_save.py -q`
Expected: FAIL: `IndexError: list index out of range` in `_card` (no `<section id=card` yet) and
`AttributeError: module 'fleet_review.pages' has no attribute '_card_step'`.

- [ ] **Step 3: Implement the card (`pages.py`)**

Replace `_moment`'s first lines (from `def _moment(row: dict, m: dict) -> str:` through
`    on = pick is not None and (pick["kind"], pick["index"]) == (c["kind"], c["index"])`) with:

```python
def _moment(row: dict, m: dict, *, picked: dict | None, group: str) -> str:
    """One candidate line as a radio row. `picked`: the candidate to check, or None: the card and the table pick
    nothing for you (ADR 0088). `group`: the radio group's name."""
    c = m["cand"]
    on = picked is not None and (picked["kind"], picked["index"]) == (c["kind"], c["index"])
```

and in its returned markup replace `f"<label class='cand{' sel' if on else ''}'><input type=radio name='pick-{rid}' "`
with `f"<label class='cand{' sel' if on else ''}'><input type=radio name='{esc(group)}' "`.

In `_names_row`, replace `cands = "".join(_moment(row, m) for m in row["moments"])` with
`cands = "".join(_moment(row, m, picked=row["pick"], group=f"pick-{rid}") for m in row["moments"])` (Task 4 replaces
the table row).

Directly above `def _name_fields(`, add:

```python
def _token(row: dict) -> str:
    """The protagonist's token, for the fixed-forms hint ("" for anyone else)."""
    return next(
        (t for t in (row["speaker"], row["box"].strip()) if t in pass2rules.TOKEN_FALLBACKS), ""
    )


def _shared_notes(row: dict) -> str:
    """A form shared with another speaker: red until marked shared on purpose (ADR 0070), with its checkbox."""
    return "".join(
        f"<p class=prob>&ldquo;{esc(f)}&rdquo; is also a form of {esc(', '.join(row['shared_with'][f]))}. "
        f"<label class=check><input type=checkbox class=shared-ok data-form='{esc(f)}'> shared on purpose</label></p>"
        for f in row["shared"]
    ) + "".join(
        f"<p class=hint>&ldquo;{esc(f)}&rdquo; is also a form of {esc(', '.join(row['shared_with'][f]))}. "
        f"<label class=check><input type=checkbox class=shared-ok data-form='{esc(f)}' checked> shared on purpose"
        "</label></p>"
        for f in row["shared_ok"]
    )  # fmt: skip
```

In `_name_fields`, replace the `token = next(...)` statement and the `probs = (...)` statement with
`token = _token(row)` and `probs = _shared_notes(row)`.

Directly above `def _names_rail(`, add:

```python
# ---- the card (ADR 0088): the next name to decide, one question at a time ----

CARD_STEPS = {"kind": (1, "Name or label"), "case": (2, "Everyday word"), "box": (3, "Box text"),
              "when": (4, "From which line")}  # fmt: skip
BACK = "<button type=button class='linkish back'>&larr; Back</button>"


def card_steps(row: dict) -> list[str]:
    """The card's steps for a row, in order. The protagonist is always a name with a fixed box and any-case matching,
    so only step 4 is asked; step 2 only when another spelling of the name occurs in the loaded script."""
    if row["token"]:
        return ["when"]
    return ["kind", *(["case"] if row["lowercase"]["count"] else []), "box", "when"]


def _card_pick(rows: list[dict], want: str | None) -> tuple[list[dict], int]:
    """The card's names, next first, and the index of the one shown: `want` (?decide=) when it is on the card."""
    card = _nc().card_rows(rows)
    return card, next((n for n, r in enumerate(card) if r["id"] == want), 0)


def _answers(*buttons: tuple[str, str, bool], note: str = "") -> str:
    """One step's answers: (data-answer, label HTML, lit). The lit one is the row's current value (the step is not
    stored, the value is); `note` sits beside them."""
    out = "".join(
        f"<button type=button class='btn ans{' p' if lit else ''}' data-answer={a}>{label}</button>"
        for a, label, lit in buttons
    )
    return f"<div class=acts>{out}{f'<span class=reason>{note}</span>' if note else ''}</div>"


def _card_step(row: dict, step: str) -> str:
    """One step of the card (spec "The card"); every value from the record or the table goes through esc()."""
    name, box = esc(row["name"]), esc(row["box"])
    q = f"<p class=q id=card-q-{step} tabindex=-1>"
    nav = f"<p class=nav>{BACK}</p>"
    if step == "kind":
        why = (
            f"the text box shows &ldquo;{box}&rdquo; from their first line, and no line in the loaded script calls "
            "them by it."
            if row["proposed_role"]
            else "names stay hidden until a line reveals them; labels are shown from the start."
        )
        now = "a name" if row["kind"] == "name" else "a label"
        return (
            f"{q}Is &ldquo;{name}&rdquo; one person's name, or a label anyone could have?</p>"
            f"<p class=why>Why we ask: {why}</p>"
            + _answers(("name", "A name: hide it until it's revealed", row["kind"] == "name"),
                       ("role", "A label: show it from the start", row["kind"] == "role"),
                       note=f"Now: {now}. Each answer saves when you click it.")
        )  # fmt: skip
    if step == "case":
        lc = row["lowercase"]
        word = esc(lc["word"])
        lower = " in lowercase" if lc["word"] == lc["word"].lower() else ""
        return (
            f"{q}&ldquo;{word}&rdquo; is also an everyday word. Treat only &ldquo;{name}&rdquo; with a capital as "
            "their name?</p>"
            f"<p class=why>Why we ask: &ldquo;{word}&rdquo; turns up{lower} in <b>{count(lc['count'], 'line')}</b> "
            f"of the loaded script, e.g. &ldquo;{esc(lc['example'])}&rdquo;. With yes, &ldquo;{word}&rdquo; stays "
            f"free to use, but a sentence that starts &ldquo;{name} &hellip;&rdquo; is still checked.</p>"
            + _answers(("yes", f"Yes, capital &ldquo;{name}&rdquo; only", row["exact_case"]),
                       ("no", "No, any spelling", not row["exact_case"]))
            + nav
        )  # fmt: skip
    if step == "box":
        return (
            "<label for=card-box class=q id=card-q-box tabindex=-1>Until then, what does the text box call them?"
            "</label><p class=why>Descriptions use these words before the reveal. Filled in from the script; change "
            "it if the game shows something else.</p>"
            f"<input id=card-box class=field maxlength=200 value='{box}'>"
            f"<div class=acts><button type=button class='btn p ans' data-answer=box>Keep &ldquo;{box}&rdquo;</button>"
            "<span class=reason>Enter does the same.</span></div>" + nav
        )
    moments = "".join(_moment(row, m, picked=None, group="card-pick") for m in row["moments"])
    if moments:
        lines = (
            "<p class=why>Lines where someone says it as a name, or their first line, earliest first. None is "
            f"picked for you.</p><div class=cands role=radiogroup aria-label=Lines>{moments}</div>"
            "<div class='acts first'><button type=button class='btn p ans from' data-answer=pick disabled>From this "
            "line</button><span class=reason>Pick a line above first.</span></div>"
            + _answers(
                ("wait", "Not in the lines loaded yet", False),
                ("never", "Never: never named", False),
            )
        )
    else:
        lines = (
            f"<p class=none>No line in the loaded script says &ldquo;{name}&rdquo; as a name yet.</p>"
            + _answers(
                ("wait", "Not in the lines loaded yet", True),
                ("never", "Never: never named", False),
            )
            + "<p class=reason>&ldquo;Not in the lines loaded yet&rdquo; keeps them hidden everywhere. They come "
            "back here when a new script says their name.</p>"
        )
    fixed = (
        f"<p class=reason>{esc(PROTAGONIST_FIXED + _token(row))}; the name is matched in any case.</p>"
        if row["token"] else ""
    )  # fmt: skip
    links, spell = [], ""
    if not row["token"]:
        links.append(
            "<button type=button class=linkish data-open=card-forms aria-expanded=false aria-controls=card-forms>"
            "Other spellings&hellip;</button>"
        )
        spell = (
            "<div id=card-forms class=spellings hidden><label for=card-forms-t>Other spellings, one per line</label>"
            f"<textarea id=card-forms-t class=field rows=3>{esc(chr(10).join(row['forms']))}</textarea>"
            f"{_shared_notes(row)}<div class=acts><button type=button class='btn ans' data-answer=forms>Save "
            "spellings</button><span class=reason>Saves the spellings only; this step stays open.</span></div></div>"
        )
    if len(card_steps(row)) > 1:
        links.append(BACK)
    nav = f"<p class=nav>{' &middot; '.join(links)}</p>" if links else ""
    return f"{q}From which line may descriptions use &ldquo;{name}&rdquo;?</p>{fixed}{lines}{nav}{spell}"


def names_card(rows: list[dict], want: str | None) -> str:
    """The card (ADR 0088): the next name to decide, all its steps in the page and names.js showing one. With nothing
    to decide, one line, and a link to the names waiting for later lines when there are any."""
    card, i = _card_pick(rows, want)
    if not card:
        waiting = sum(r["group"] == "waiting" for r in rows)
        link = (
            f"<a href='/names?filter=waiting#names-list'>{count(waiting, 'name')} waiting for later lines</a>"
            if waiting else ""
        )  # fmt: skip
        return (
            f"<section id=card class='ncard none-left' aria-label='To decide'>{pill('ok', 'done')}"
            f"<span class=none-t>Nothing to decide.</span>{link}</section>"
        )
    row = card[i]
    steps = card_steps(row)
    marks = "".join(f"<li data-step={s}>{CARD_STEPS[s][0]} {CARD_STEPS[s][1]}</li>" for s in steps)
    back = ""
    if row["returned"]:
        n = len(row["cands"]["said"]) + row["cands"]["said_more"]
        back = (
            f"<p class=returned>Back from waiting: {count(n, 'line')} in the loaded script now "
            f"say{'s' if n == 1 else ''} &ldquo;{esc(row['name'])}&rdquo; as a name.</p>"
        )
    body = "".join(
        f"<div class=step data-step={s}{'' if s == steps[0] else ' hidden'}>{_card_step(row, s)}</div>"
        for s in steps
    )
    return (
        f"<section id=card class=ncard aria-labelledby=card-name data-id='{esc(row['id'])}' "
        f"data-card-speaker='{esc(row['speaker'])}' data-box='{esc(row['box'])}' "
        f"data-forms='{esc(json.dumps(row['forms']))}' data-exact={1 if row['exact_case'] else 0} "
        f"data-kind='{esc(row['kind'])}' data-steps='{' '.join(steps)}'>"
        f"<div class=card-head><p class=kick>To decide &middot; {i + 1} of {len(card)}</p>"
        f"<ol class=steps aria-label=Steps>{marks}</ol></div>"
        f"<h2 id=card-name class=card-name>{esc(row['name'])}</h2>{back}{body}</section>"
    )
```

In `names_page`, change the docstring's model list to add `decide (a row id from ?decide=, or None)` and replace
the end of the function, from `    work = problem + (` to the end, with:

```python
work = (
    problem
    + names_card(rows, model.get("decide"))
    + (
        "<div class=filters role=search>"
        "<input type=search id=names-search placeholder='Search a name or form' aria-label='Search a name or form'>"
        f"<div class=seg role=group aria-label=Show>{segs}</div>"
        f"<select id=names-chapter aria-label=Chapter><option value=''>Any chapter</option>{opts}</select></div>"
        "<div class=nhead aria-hidden=true><span>Speaker</span><span>Kind</span>"
        "<span class=box>Box before the reveal</span><span>Known from</span><span></span></div>"
        f"<div id=names-list data-based-on='{esc(model['based_on'])}' class=list>{listing}</div>"
        "<p id=names-none class=hint hidden>No speaker matches these filters.</p>"
        "<dialog id=lightbox aria-label='Play the line'><video controls preload=none></video>"
        "<p class=dim></p><p><button type=button class=close>Close</button></p></dialog>"
    )
)
shown = model.get("shown") or {}
waiting = next(
    ((ch, model["views"][ch].waiting) for ch in captured if model["views"][ch].waiting), None
)
why = ""
if waiting:  # the chapter file that waits: the one reason pass 2 refuses that chapter
    ch, who = waiting
    named = ", ".join(shown.get(s, s) for s in who)  # the protagonist by its stand-in (review M1)
    why = f"{ch}'s names.json waits for {len(who)} of them: {named}"
bits = [count(counts["total"], "speaker"), f"{counts['card']} to decide",
        count(counts["check"], "needs a look", "need a look")]  # fmt: skip
if counts["waiting"]:
    bits.append(f"{counts['waiting']} waiting for later lines")
summary = " · ".join(bits)
last = model.get("last")
if last is not None:
    summary += f" · last change {last.made_at[:16].replace('T', ' ')}"
body = frame(
    kicker=f"Whole game · {count(model['chapters_total'], 'chapter')} in the script, {len(captured)} captured",
    title="Names",
    status=("todo", f"{counts['card']} to decide")
    if counts["card"]
    else ("ok", "nothing to decide"),
    summary=summary,
    primary_why=why,
    work=work,
    rail=_names_rail(model),
)
return _page("Names", body, crumb="names", scripts=scripts)
```

(`counts["card"]`, `counts["check"]` and `counts["waiting"]` come from `app.py`'s
`counts |= {g: ... for g in namecands.GROUPS}`.)

- [ ] **Step 4: Pass `?decide=` through (`app.py`)**

Replace `def names_page():` and its docstring with:

```python
    def names_page(decide: str | None = None):
        """The names page (ADR 0070, ADR 0088). It only reads: the chapter files' state is computed, never written.
        `decide`: a row id to put on the card (the table's "decide it in the card"), when that name is to decide."""
```

and in its final `pages.names_page({...})` call, replace `"migrated": True, "has_table": True,` with
`"migrated": True, "has_table": True, "decide": decide,`.

- [ ] **Step 5: The card's CSS (`review.css`)**

Insert after the names block's `@media (max-width: 900px) { ... }` (the one ending with
`.cand .fr, .cand .nofr { max-width: 18rem; }`) and before `/* ---- run panels`:

```css
/* ---- the names card (ADR 0088): the next name to decide, one question at a time, above the table. The mockups'
   inline styles, as rules: accent rule on top, one lit answer per step, reasons in muted text beside buttons ---- */
.ncard { border-top: 3px solid var(--accent); border-bottom: 1px solid var(--rule-soft); padding: 1.1rem 0 1.4rem;
  margin-bottom: 2.2rem; }
.ncard .card-head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; flex-wrap: wrap; }
.ncard .card-head .kick { margin: 0; }
.ncard .steps { display: flex; flex-wrap: wrap; gap: 0.4rem 1.1rem; list-style: none; margin: 0; padding: 0;
  font-size: 0.85rem; color: var(--muted); }
.ncard .steps li[aria-current=step] { color: var(--ink); font-weight: 600; }
.ncard .steps li.done::after { content: " \2713"; }
.ncard h2.card-name { font: 500 var(--step-2) / 1.05 var(--font-display); font-variation-settings: var(--display-axes);
  color: var(--ink); margin: 0.5rem 0 0.9rem; padding: 0; border: 0; }
.ncard .q { display: block; font-size: 1.15rem; font-weight: 600; color: var(--ink); margin: 0 0 0.35rem; }
.ncard .q:focus:not(:focus-visible) { outline: none; }
.ncard .why { font-size: 0.92rem; color: var(--muted); margin: 0 0 1.1rem; max-width: 64ch; }
.ncard .why b { color: var(--ink-soft); }
.ncard .returned { font-size: 0.92rem; color: var(--ink-soft); margin: 0 0 0.9rem; }
.ncard .acts { display: flex; gap: 0.6rem; flex-wrap: wrap; align-items: center; }
.ncard .acts + .acts { margin-top: 0.6rem; }
.ncard .acts.first { border-top: 1px solid var(--rule-soft); padding-top: 0.9rem; }
.ncard p.reason { margin: 0.6rem 0 0; }
.ncard .none { font-size: 0.95rem; color: var(--ink-soft); margin: 0 0 1rem; padding: 0.8rem 0;
  border-top: 1px solid var(--rule-soft); border-bottom: 1px solid var(--rule-soft); }
.ncard .field { display: block; width: 100%; box-sizing: border-box; font: var(--step-0) / 1.4 var(--font-text);
  color: var(--ink); background: var(--raised); border: 1px solid var(--rule-soft); border-radius: var(--radius);
  padding: 0.6rem 0.75rem; margin: 0 0 0.8rem; }
.ncard .field:focus { border-color: var(--ink); }
.ncard .cand { grid-template-columns: 1.6rem 9rem minmax(0, 1fr); }
.ncard .nav { margin: 0.9rem 0 0; font-size: 0.85rem; }
.ncard .spellings { margin-top: 0.9rem; }
.ncard .spellings label { display: block; font-size: 0.85rem; font-weight: 600; color: var(--ink); margin-bottom: 0.25rem; }
.ncard.none-left { border-top: 1px solid var(--rule); padding: 0.9rem 0; display: flex; gap: 1rem; align-items: center;
  flex-wrap: wrap; }
.ncard.none-left .none-t { color: var(--ink); font-weight: 600; }
.ncard.none-left a { font-size: 0.92rem; }
.reason { font-size: 0.82rem; color: var(--muted); }
.linkish { font: inherit; color: inherit; background: none; border: 0; border-radius: 0; padding: 0; min-height: 0;
  text-decoration: underline; text-decoration-color: var(--accent); text-underline-offset: 0.2em; cursor: pointer; }
.linkish:hover:not(:disabled) { background: none; color: var(--accent); }
.linkish[aria-pressed=true] { color: var(--ink); font-weight: 600; text-decoration-thickness: 2px; }
@media (max-width: 600px) {
  .ncard .acts > button { width: 100%; }
  .ncard .cand { grid-template-columns: 1.6rem minmax(0, 1fr); }
  .ncard .cand > :not(input) { grid-column: 2; }
}
```

- [ ] **Step 6: Run the tests and see them pass**

Run: `uv run --project review pytest review/tests/test_names_card.py review/tests/test_undecided_save.py review/tests/test_names_app.py review/tests/test_pages.py review/tests/test_frame.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/review.css review/tests/test_names_card.py review/tests/test_undecided_save.py review/tests/test_names_app.py
git commit -m "$(cat <<'EOF'
feat(names): a card asks about the next name one question at a time (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 4: The table: plain columns, filters with counts, and an open row with one Save

**Files:**
- Modify: `review/src/fleet_review/pages.py` (delete `NAMES_GROUPS`, `known_label`, `_kind_pill`, `_name_fields`,
  `_decision`, `_ask`; replace `NAMES_FILTERS` and `_names_row`; new `NAMES_COLUMNS`, `_filter_counts`,
  `_decide_link`, `_note`, `_kind_cell`, `_capital_only`, `_usable_cell`, `_row_detail`; `names_page`'s listing,
  filters and table head)
- Modify: `review/src/fleet_review/static/review.css` (the names block, from
  `/* ---- the names page (ADR 0070) in the frame` through its `@media (max-width: 900px) { ... }`, lines ~1438-1527)
- Modify: `review/tests/test_names_app.py` (tests named below), `review/tests/test_pages.py`
  (`test_an_open_names_row_that_needs_work_has_the_accent_rule`)
- Create: `review/tests/test_names_table.py`

**Interfaces:**
- Consumes: Task 2's row keys (`usable`, `lowercase`, `group`, `moments`), Task 3's `_card_pick`, `_moment`,
  `_shared_notes`, `_token`, `names_card`; Task 1's actions `undecide`, `unwait`.
- Produces: `<article class=nrow>` with `data-speaker`, `data-group`, `data-kind`, `data-chapters`, `data-search`,
  `data-captured`, `data-unset`, `data-known`, `data-reveal`; the name button `.open-row`; in the detail `.fields`
  (labels `Kind`, `Before the reveal`, `Other spellings`, `Capital only`, `Usable from`), `input.box`,
  `textarea.forms`, `input.exact-case`, `p.hint.changed`, `button.to-kind[data-kind]`, `button.choose` (controls
  `#<id>-c`), `button.undecide[aria-pressed]`, `button.unwait`, `button.keep-moment`, `button.save-edit`,
  `span.reason.dirty`; seg filters `all|names|labels|waiting|look` with `<span class=n>` counts.

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_names_table.py`:

```python
"""The names table (ADR 0088): every name as a result, filters with counts, and one Save per open row. Invented names
and lines only."""

import re

from fleet_review import names
from fleet_review.namecands import row_id
from test_names import ROWS, write_table
from test_names_app import _article, _post, app_data, client  # noqa: F401  (fixtures)

PELL = {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}
DISABLED = re.compile(
    r"<button[^>]*\sdisabled[^>]*>.*?</button>(<span class='?reason[^>]*>[^<]+</span>)?", re.DOTALL
)


def _detail(article: str) -> str:
    return article.split("<div class=detail")[1]


def test_the_table_has_five_columns_and_reads_as_results(client):  # noqa: F811
    page = client.get("/names").text
    assert ("<div class=nhead aria-hidden=true><span>Name</span><span>Kind</span><span>Before the reveal</span>"
            "<span>Usable from</span><span></span></div>") in page  # fmt: skip
    wren, pell = _article(page, "Wren"), _article(page, "Pell")
    assert (
        "<span class=kd>name</span><span class=box>the stranger</span><span class=when>never</span>"
        in wren
    )
    assert "<span class='when und'>to decide</span>" in pell and "in the card above" in pell


def test_needs_a_look_shows_its_reason_beside_and_looks_right_in_the_row(client):  # noqa: F811
    tam = _article(client.get("/names").text, "Tamsin")
    assert ("<span class='pill todo'>needs a look</span><span class=why>moved from the hand-written chapter file"
            "</span>") in tam  # fmt: skip
    assert "<button type=button class='btn keep-moment'>Looks right: keep it</button>" in tam


def test_the_filters_carry_their_counts(client, store):  # noqa: F811
    page = client.get("/names").text
    for key, label, n in (("all", "All", 4), ("names", "Names", 4), ("labels", "Labels", 0),
                          ("waiting", "Waiting", 0), ("look", "Needs a look", 3)):  # fmt: skip
        pressed = "true" if key == "all" else "false"
        assert (
            f"data-filter={key} aria-pressed={pressed}>{label} <span class=n>{n}</span></button>"
            in page
        ), key
    _post(client, store, action="wait", speaker="Pell")
    assert (
        "data-filter=waiting aria-pressed=false>Waiting <span class=n>1</span>"
        in client.get("/names").text
    )


def test_an_open_row_shows_every_field_with_its_label_and_one_save(client):  # noqa: F811
    d = _detail(_article(client.get("/names").text, "Wren"))
    labels = re.findall(r"<(?:span class=lbl|label for='[^']+')>([^<]+)</", d)
    assert labels == ["Kind", "Before the reveal", "Other spellings", "Capital only", "Usable from"]
    assert ("<button type=button class='btn p save-edit' disabled>Save changes</button>"
            "<span class='reason dirty'>No changes</span>") in d  # fmt: skip
    fields = d.split("<div class=fields>")[1].split("<div class=decide>")[0]
    assert "<span hidden" not in fields and "<label hidden" not in fields


def test_capital_only_says_why_it_is_off_or_gives_the_count(app_data, client):  # noqa: F811
    more = {"scene": "e01_008_001", "order": 6, "text": "We need more rope.", "speakerName": "More"}
    write_table(app_data, ROWS + [PELL, more])
    page = client.get("/names").text
    assert ("<input type=checkbox class=exact-case disabled> <span class=reason>Not needed: &ldquo;wren&rdquo; is "
            "not an everyday word in the script (0 lines).</span>") in _detail(_article(page, "Wren"))  # fmt: skip
    assert ("<input type=checkbox class=exact-case> <span class=reason>&ldquo;more&rdquo; turns up in 1 line"
            in _detail(_article(page, "More")))  # fmt: skip


def test_a_waiting_row_offers_decide_now_and_a_line_and_a_decision_ends_the_wait(client, store):  # noqa: F811
    # Review Focus 1
    _post(client, store, action="wait", speaker="Pell")
    pell = _article(client.get("/names").text, "Pell")
    assert (
        "data-group='waiting'" in pell and "<span class=when>waiting for later lines</span>" in pell
    )
    assert ("<button type=button class='btn unwait'>Decide now</button><span class=reason>puts it back on the "
            "card</span>") in pell  # fmt: skip
    assert "class='linkish choose'" in pell
    r = _post(
        client,
        store,
        action="decide",
        speaker="Pell",
        known_from={"event": "e01_008_001", "order": 5},
    )
    assert r.status_code == 200, r.text
    row = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Pell")
    assert "waiting" not in row and row["known_from"] == {"event": "e01_008_001", "order": 5}


def test_decide_now_puts_a_waiting_name_back_on_the_card(client, store):  # noqa: F811
    _post(client, store, action="wait", speaker="Pell")
    assert _post(client, store, action="unwait", speaker="Pell").status_code == 200
    page = client.get("/names").text
    assert "data-group='card'" in _article(page, "Pell") and "data-card-speaker='Pell'" in page


def test_back_to_undecided_saves_through_undecide_and_the_name_goes_to_the_card(client, store):  # noqa: F811
    tam = _detail(_article(client.get("/names").text, "Tamsin"))
    assert (
        "<button type=button class='linkish undecide' aria-pressed=false>back to undecided</button>"
        in tam
    )
    r = _post(client, store, action="undecide", speaker="Tamsin", box="???", forms=["Tam"])
    assert r.status_code == 200, r.text
    page = client.get(f"/names?decide={row_id('Tamsin')}").text
    assert "data-card-speaker='Tamsin'" in page and "data-group='card'" in _article(page, "Tamsin")


def test_a_label_made_a_name_again_returns_to_the_card_only_if_undecided(client, store):  # noqa: F811
    assert _post(client, store, action="kind", speaker="Ferryman", kind="role").status_code == 200
    ferry = _article(client.get("/names").text, "Ferryman")
    assert (
        "<span class=kd>label</span><span class=box>-</span><span class=when>from the start</span>"
        in ferry
    )
    assert "data-kind=name>make it a name</button>" in ferry
    _post(client, store, action="kind", speaker="Ferryman", kind="name")
    assert "data-group='decided'" in _article(
        client.get("/names").text, "Ferryman"
    )  # its moment is kept
    _post(client, store, action="kind", speaker="Pell", kind="role")
    assert "data-card-speaker='Pell'" not in client.get("/names").text
    _post(client, store, action="kind", speaker="Pell", kind="name")
    assert "data-card-speaker='Pell'" in client.get("/names").text


def test_no_button_on_the_page_is_disabled_without_its_reason_beside_it(client):  # noqa: F811
    page = client.get("/names").text
    found = list(DISABLED.finditer(page))
    assert found and all(m.group(1) for m in found), [
        m.group(0)[:120] for m in found if not m.group(1)
    ]
    for after in re.findall(r"<input type=checkbox class=exact-case[^>]*disabled>(.{0,22})", page):
        assert after.startswith(" <span class=reason>"), after


def test_save_decide_later_is_gone_and_the_table_save_edits_an_undecided_row(client, store):  # noqa: F811
    page = client.get("/names").text
    assert "Save, decide later" not in page and "save-later" not in page
    assert "class='btn p save-edit' disabled>Save changes" in _article(page, "Pell")
    r = _post(client, store, action="edit", speaker="Pell", box="the clerk", forms=["Pell"])
    assert r.status_code == 200 and "data-card-speaker='Pell'" in client.get("/names").text
```

Update the existing tests in `review/tests/test_names_app.py`:
- Replace `test_an_open_row_offers_the_two_candidate_kinds_with_the_said_one_picked` with:

```python
def test_an_open_row_offers_the_two_candidate_kinds_with_none_picked(client):
    page = client.get("/names").text
    assert "Their first line" in _article(page, "Pell")
    radios = re.findall(
        r"<input[^>]*type=radio[^>]*>", _article(page, "Wren")
    )  # "Ask Wren about the lamps."
    assert any("data-kind='said'" in r for r in radios) and not any(" checked" in r for r in radios)
```

- In `test_the_candidates_are_in_game_order_and_a_shared_moment_is_shown_once`, replace
  `assert pell.count("type=radio") == 1 and "Their first line" in pell and " checked" in pell` with
  `assert pell.count("type=radio") == 1 and "Their first line" in pell and " checked" not in pell`.
- In `test_the_protagonist_row_has_fixed_forms_and_shows_the_stand_in`, replace
  `assert ">protagonist<" in joker and "<span class=nm>the protagonist" in joker` with
  `assert "<small>protagonist</small>" in joker and ">the protagonist</button>" in joker`.
- In `test_the_exact_case_box_is_shown_and_its_save_is_stored_and_written_to_the_view`, replace
  `assert "Also an ordinary word: count only this exact spelling" in wren` with
  `assert "<span class=lbl>Capital only</span>" in wren`.
- Replace `test_a_decided_row_offers_save_and_move_the_moment` with:

```python
def test_a_decided_row_offers_save_changes_another_line_and_back_to_undecided(client, store):
    _post(client, store, action="decide", speaker="Tamsin", known_from=None)
    tam = _article(client.get("/names").text, "Tamsin")
    assert "data-group='decided'" in tam and "<span class=when>never</span>" in tam
    assert ("<button type=button class='btn p save-edit' disabled>Save changes</button>"
            "<span class='reason dirty'>No changes</span>") in tam  # fmt: skip
    assert "choose another line</button>" in tam and "back to undecided</button>" in tam
```

- Delete `SAVE_LATER` and `test_save_decide_later_stores_an_undecided_row_s_fields_and_it_stays_undecided` (its
  replacement is `test_save_decide_later_is_gone_and_the_table_save_edits_an_undecided_row`).

In `review/tests/test_pages.py`, `test_an_open_names_row_that_needs_work_has_the_accent_rule`, replace
`assert ".nrow.open[data-unset='1']" in sel and ".nrow.open[data-group='role?']" in sel` with
`assert ".nrow.open[data-group='card']" in sel`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --project review pytest review/tests/test_names_table.py -q`
Expected: FAIL: the old column heads (`Speaker`, `Known from`), no `data-filter=names`, `class='btn save-edit'
disabled>Saved`, no `Capital only`, `Save, decide later` still on the page.

- [ ] **Step 3: Implement the table (`pages.py`)**

Delete `NAMES_GROUPS`, `known_label`, `_kind_pill`, `_name_fields`, `_decision` and `_ask`. Replace `NAMES_FILTERS`
with:

```python
NAMES_FILTERS = (("all", "All"), ("names", "Names"), ("labels", "Labels"), ("waiting", "Waiting"),
                 ("look", "Needs a look"))  # fmt: skip
NAMES_COLUMNS = ("Name", "Kind", "Before the reveal", "Usable from", "")


def _filter_counts(rows: list[dict]) -> dict[str, int]:
    """Each table filter's row count (ADR 0088): the same rules as NamesPlan.filterRows."""
    return {"all": len(rows), "names": sum(r["kind"] == "name" for r in rows),
            "labels": sum(r["kind"] == "role" for r in rows),
            "waiting": sum(r["group"] == "waiting" for r in rows),
            "look": sum(r["group"] == "check" for r in rows)}  # fmt: skip
```

Replace `_names_row` with:

```python
def _decide_link(row: dict) -> str:
    return f"<a href='/names?decide={quote(row['id'])}#card'>decide it in the card</a>"


def _note(row: dict, card_id: str | None) -> str:
    """The table's last column (ADR 0088): why a row needs a look, or where a name to decide is decided."""
    if row["group"] == "check":
        return f"{pill('todo', 'needs a look')}<span class=why>{esc(row['check'])}</span>"
    if row["group"] == "card":
        return (
            "<span class=why>in the card above</span>"
            if row["id"] == card_id
            else _decide_link(row)
        )
    if row["not_in_table"]:
        return "<span class=why>not in the table</span>"
    return ""


def _kind_cell(row: dict) -> str:
    out = "label" if row["kind"] == "role" else "name"
    if row["token"]:
        out += " <small>protagonist</small>"
    if row["shared"]:
        out += " " + pill("bad", "shared form")
    return out


def _capital_only(row: dict) -> str:
    """ADR 0086's exact-case box with its evidence (step 2's count), or why it is off, beside it."""
    lc, ex = row["lowercase"], row["exact_case"]
    if row["token"]:
        off, why = True, "The protagonist's name is matched in any case."
    elif lc["count"]:
        off = False
        why = (
            f"&ldquo;{esc(lc['word'])}&rdquo; turns up in {count(lc['count'], 'line')} of the loaded script, e.g. "
            f"&ldquo;{esc(lc['example'])}&rdquo;."
        )
    elif ex:
        off, why = False, "No other spelling is in the loaded script now (0 lines)."
    else:
        off = True
        why = f"Not needed: &ldquo;{esc(row['name'].lower())}&rdquo; is not an everyday word in the script (0 lines)."
    return (
        "<span class=lbl>Capital only</span><div><label class=check><input type=checkbox class=exact-case"
        f"{' checked' if ex else ''}{' disabled' if off else ''}> <span class=reason>{why}</span></label></div>"
    )


def _usable_cell(row: dict) -> str:
    """Usable from, with its actions: decide in the card, choose a line (the step 4 list, inline), Decide now for a
    waiting name, back to undecided for a decided one."""
    rid, links, choose = row["id"], [], ""
    if row["kind"] == "name":
        if row["group"] == "card":
            links.append(_decide_link(row))
        if row["moments"]:
            label = "choose a line" if row["unset"] else "choose another line"
            links.append(
                f"<button type=button class='linkish choose' aria-expanded=false aria-controls='{rid}-c'>{label}"
                "</button>"
            )
            more = row["cands"]["said_more"]
            cands = "".join(
                _moment(row, m, picked=None, group=f"pick-{rid}") for m in row["moments"]
            )
            choose = (
                f"<div id='{rid}-c' class=choose hidden><div class=cands role=radiogroup aria-label=Lines>{cands}"
                f"</div><p class=more data-more={more}{'' if more else ' hidden'}>"
                f"{count(more, 'more moment')} where the name is said</p></div>"
            )
        if row["group"] == "waiting":
            links.append(
                "<button type=button class='btn unwait'>Decide now</button>"
                "<span class=reason>puts it back on the card</span>"
            )
        elif not row["unset"]:
            links.append(
                "<button type=button class='linkish undecide' aria-pressed=false>back to undecided</button>"
            )
    tail = " &middot; ".join([f"<span class=now-when>{esc(row['usable'])}</span>", *links])
    return f"<span class=lbl>Usable from</span><div class=val>{tail}{choose}</div>"


def _row_detail(row: dict) -> str:
    """An opened row (ADR 0088): every field with its label, always shown, and one Save with its count of changes."""
    rid, name = row["id"], esc(row["name"])
    if row["token"]:
        kind = "Name (the protagonist): hidden until the line below"
    elif row["kind"] == "name":
        kind = (
            "Name: hidden until the line below &middot; <button type=button class='linkish to-kind' data-kind=role>"
            "make it a label</button> <span class=reason>saves now</span>"
        )
    else:
        kind = (
            "Label: shown from the start &middot; <button type=button class='linkish to-kind' data-kind=name>"
            "make it a name</button> <span class=reason>saves now</span>"
        )
    ro = " readonly" if row["token"] else ""
    fixed = f"<p class=hint>{esc(PROTAGONIST_FIXED + _token(row))}</p>" if row["token"] else ""
    files = ", ".join(row["affects"])
    hint = (
        f"Rewrites the names.json of: {files}"
        if files
        else "No captured chapter's names.json lists them yet: nothing is rewritten now."
    )
    keep = (
        "<button type=button class='btn keep-moment'>Looks right: keep it</button>"
        if row["check"]
        else ""
    )
    return (
        f"<div class=detail hidden id='{rid}-d'><div class=fields>"
        f"<span class=lbl>Kind</span><span class=val>{kind}</span>"
        f"<label for='box-{rid}'>Before the reveal</label><div><input id='box-{rid}' class=box maxlength=200 "
        f"value='{esc(row['box'])}'{ro}><p class='hint changed' hidden></p>{fixed}</div>"
        f"<label for='forms-{rid}'>Other spellings</label><div><textarea id='forms-{rid}' class=forms rows=2{ro}>"
        f"{esc(chr(10).join(row['forms']))}</textarea><p class=hint>One per line. &ldquo;{name}'s&rdquo; and "
        f"&ldquo;{name},&rdquo; are already covered.</p>{_shared_notes(row)}</div>"
        f"{_capital_only(row)}{_usable_cell(row)}</div>"
        "<div class=decide><button type=button class='btn p save-edit' disabled>Save changes</button>"
        f"<span class='reason dirty'>No changes</span><span class=grow></span>{keep}</div>"
        f"<p class=hint>{esc(hint)}</p></div>"
    )


def _names_row(row: dict, captured: set[str], card_id: str | None) -> str:
    rid = row["id"]
    search = "\n".join([row["speaker"], row["name"], *row["forms"]]).lower()
    aa = "<abbr class=aa title='Matched with a capital only'>Aa</abbr>" if row["exact_case"] else ""
    before = "-" if row["kind"] == "role" else esc(row["box"])
    when = "<span class='when und'>" if row["group"] == "card" else "<span class=when>"
    return (
        f"<article class=nrow id='{rid}' data-speaker='{esc(row['speaker'])}' data-group='{esc(row['group'])}' "
        f"data-kind='{esc(row['kind'])}' data-chapters='{esc(' '.join(row['chapters']))}' "
        f"data-search='{esc(search)}' data-captured={1 if captured & set(row['chapters']) else 0} "
        f"data-unset={1 if row['unset'] else 0} data-known='{esc(json.dumps(row['known_from']))}' "
        f"data-reveal='{esc(row['reveal_chapter'] or '')}'>"
        f"<div class=rsum><span class=nm><button type=button class=open-row aria-expanded=false "
        f"aria-controls='{rid}-d'>{esc(row['name'])}</button>{aa}</span><span class=kd>{_kind_cell(row)}</span>"
        f"<span class=box>{before}</span>{when}{esc(row['usable'])}</span>"
        f"<span class=nnote>{_note(row, card_id)}</span></div>{_row_detail(row)}</article>"
    )
```

In `names_page`, replace the block from `    groups = {}` through the `segs = "".join(...)` statement with:

```python
    cap = set(captured)
    card, i = _card_pick(rows, model.get("decide"))
    card_id = card[i]["id"] if card else None
    listing = "".join(_names_row(r, cap, card_id) for r in rows)
    n = _filter_counts(rows)
    segs = "".join(
        f"<button type=button data-filter={k} aria-pressed={'true' if k == 'all' else 'false'}>{t} "
        f"<span class=n>{n[k]}</span></button>"
        for k, t in NAMES_FILTERS
    )
```

and in the `work = problem + names_card(...) + (...)` string replace the search input, the `.nhead` and the
"none" line with:

```python
        "<input type=search id=names-search placeholder='Find a name' aria-label='Find a name'>"
```

```python
(
    "<div class=nhead aria-hidden=true>"
    + "".join(f"<span>{c}</span>" for c in NAMES_COLUMNS)
    + "</div>"
)
```

```python
"<p id=names-none class=hint hidden>No name matches these filters.</p>"

"<p class=hint>Click a name to open it.</p>"
```

- [ ] **Step 4: The table's CSS (`review.css`)**

Replace the names block, from `/* ---- the names page (ADR 0070) in the frame` through its
`@media (max-width: 900px) { ... }` (keep the card block added in Task 3 after it), with:

```css
/* ---- the names page (ADR 0070, ADR 0088) in the frame: a table of every name, one row open at a time with every
   field labelled and one Save. Ink marks a saved open row and a picked line; the accent marks the actions and the
   rule of an open row still to decide (ADR 0083's card rule); red is a problem (a shared form) only ---- */
.filters { display: flex; gap: 0.6rem; align-items: center; flex-wrap: wrap; margin-bottom: 1rem; }
.filters input[type=search] { max-width: 16rem; font: var(--step--1) / 1.4 var(--font-text); color: var(--ink);
  background: var(--raised); border: 1px solid var(--rule-soft); border-radius: var(--radius); padding: 0.5rem 0.65rem; }
.filters select { width: auto; margin-top: 0; }
.seg { display: inline-flex; flex-wrap: wrap; border: 1px solid var(--rule-soft); border-radius: var(--radius); overflow: hidden; }
.seg button { font: 600 0.85rem var(--font-text); background: transparent; color: var(--ink); border: 0;
  border-right: 1px solid var(--rule-soft); border-radius: 0; padding: 0.5em 0.9em; min-height: 40px; }
.seg button:last-child { border-right: 0; }
.seg button[aria-pressed=true] { background: var(--ink); color: var(--paper); }
.seg button .n { font-weight: 400; margin-left: 0.2rem; font-variant-numeric: tabular-nums; }
.nhead, .nrow .rsum { display: grid; gap: 0.8rem; align-items: center;
  grid-template-columns: minmax(0, 1fr) 6rem minmax(0, 1.1fr) minmax(0, 1.2fr) minmax(0, 1.5fr); }
.nhead { font: 600 0.75rem var(--font-text); letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted);
  padding: 0.5rem 0; }
.list { border-top: 1px solid var(--rule); }
.nrow[hidden], .nrow [hidden] { display: none; }
.nrow { border-bottom: 1px solid var(--rule-soft); }
.nrow .rsum { padding: 0.7rem 0; cursor: pointer; }
.nrow .nm { font-weight: 600; color: var(--ink); overflow-wrap: anywhere; }
.nrow .open-row { font: inherit; color: inherit; background: none; border: 0; border-radius: 0; padding: 0;
  min-height: 0; text-align: left; cursor: pointer; }
.nrow .open-row:hover:not(:disabled) { background: none; color: var(--accent); }
.nrow .aa { margin-left: 0.35rem; font-size: 0.75rem; font-weight: 400; color: var(--muted); text-decoration: none;
  cursor: help; }
.nrow .kd small { display: block; font-size: 0.78rem; color: var(--muted); }
.nrow .when { font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.nrow .when.und { color: var(--ink); font-weight: 600; }
.nrow .nnote { display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; font-size: 0.82rem; color: var(--muted); }
.nrow.open { border-top: 3px solid var(--ink); padding-bottom: 1.5rem; }
/* the card rule (ADR 0083): accent while the open row is still to decide */
.nrow.open[data-group='card'] { border-top-color: var(--accent); }
.nrow.open .rsum .nm { font: 500 var(--step-1) var(--font-display); font-variation-settings: var(--display-axes); }
.nrow .fields { display: grid; grid-template-columns: 11rem minmax(0, 1fr); gap: 0.9rem 1.2rem; align-items: start;
  padding-top: 0.4rem; }
.nrow .fields > .lbl, .nrow .fields > label { font-weight: 600; color: var(--ink); padding-top: 0.5rem; }
.nrow .fields .val { padding-top: 0.5rem; }
.nrow .fields input.box, .nrow .fields textarea.forms { display: block; width: 100%; max-width: 26rem; box-sizing: border-box;
  font: var(--step--1) / 1.4 var(--font-text); color: var(--ink); background: var(--raised);
  border: 1px solid var(--rule-soft); border-radius: var(--radius); padding: 0.5rem 0.65rem; margin: 0; }
.nrow .fields input.box:focus, .nrow .fields textarea.forms:focus { border-color: var(--ink); }
.nrow .fields [readonly] { color: var(--muted); }
.nrow .fields label.check { display: inline-flex; gap: 0.45rem; align-items: center; padding-top: 0.5rem; }
.nrow .choose { margin-top: 0.7rem; }
.cands { display: grid; gap: 0.7rem; margin-bottom: 0.6rem; }
.cand { display: grid; grid-template-columns: 1.6rem 13rem minmax(0, 1fr); gap: 0.9rem; align-items: start;
  padding: 0.75rem; border: 1px solid var(--rule-soft); border-radius: var(--radius); cursor: pointer; }
.cand.sel { border-color: var(--ink); box-shadow: inset 3px 0 0 var(--ink); }
.cand input[type=radio] { width: 1.1rem; height: 1.1rem; margin: 0.2rem 0 0; accent-color: var(--ink); }
.cand .what { font-weight: 600; color: var(--ink); display: flex; gap: 0.4rem; align-items: center; flex-wrap: wrap; }
.cand .where { font: 0.85rem ui-monospace, "Cascadia Code", Consolas, monospace; color: var(--muted);
  margin: 0.1rem 0 0.4rem; overflow-wrap: anywhere; }
.ctx { margin: 0; padding: 0 0 0 0.7rem; list-style: none; font-size: 0.92rem; border-left: 1px solid var(--rule-soft); }
.ctx li { color: var(--muted); }
.ctx li.hit { color: var(--ink); }
.ctx mark { background: transparent; color: var(--ink); font-weight: 700; text-decoration: underline;
  text-underline-offset: 0.18em; }
.ctx .who { font-weight: 600; }
/* Night film: frames only */
.cand .fr { background: var(--fleet-stage); border-radius: 4px; padding: 6px; color: var(--fleet-ink); }
.cand .fr img { display: block; width: 100%; height: auto; aspect-ratio: 16 / 9; border-radius: 2px;
  background: var(--fleet-stage-2); object-fit: cover; }
.cand .frow { display: flex; justify-content: space-between; align-items: center; gap: 0.4rem; padding: 0.35rem 0.15rem 0;
  font-size: 0.78rem; color: var(--fleet-dim); }
.cand .play { font: 600 0.78rem var(--font-text); border: 1px solid var(--fleet-dim); background: transparent;
  color: var(--fleet-ink); border-radius: 999px; padding: 0.2em 0.75em; }
.cand .play:hover:not(:disabled) { background: var(--fleet-stage-2); color: var(--fleet-ink); }
.cand .nofr { border: 1px dashed var(--rule-soft); border-radius: 4px; aspect-ratio: 16 / 9; display: grid;
  place-items: center; text-align: center; font-size: 0.8rem; color: var(--muted); padding: 0.5rem; }
.nrow .more { font-size: 0.85rem; color: var(--muted); margin: 0 0 0.8rem; }
.nrow .hint { font-size: 0.8rem; color: var(--muted); margin: 0.25rem 0 0; }
.nrow .prob { font-size: 0.8rem; color: var(--conflict); font-weight: 600; margin: 0.25rem 0 0; }
.nrow .prob label.check, .nrow .hint label.check { display: inline-flex; gap: 0.3rem; align-items: center;
  font-weight: 400; color: var(--ink); margin-left: 0.3rem; }
.decide { display: flex; gap: 0.6rem; align-items: center; flex-wrap: wrap; border-top: 1px solid var(--rule-soft);
  padding-top: 0.9rem; margin-top: 1.1rem; }
.decide .grow { flex: 1; }
.decide .reason.dirty { color: var(--ink-soft); }
.rail ul.todo li.bad a, .rail ul.todo li.bad .n { color: var(--conflict); }
.rail ul.files .pill { white-space: normal; text-align: right; }
.rail .hint { font-size: 0.85rem; color: var(--muted); }
@media (max-width: 900px) {
  .nhead { display: none; }
  .nrow .rsum { grid-template-columns: minmax(0, 1fr) auto; row-gap: 0.2rem; }
  .nrow .rsum .box, .nrow .rsum .when { font-size: 0.85rem; color: var(--muted); }
  .nrow .rsum .when { text-align: right; }
  .nrow .rsum .nnote { grid-column: 1 / -1; }
  .nrow .fields { grid-template-columns: minmax(0, 1fr); gap: 0.3rem; }
  .nrow .fields > .lbl, .nrow .fields > label { padding-top: 0.7rem; }
  .cand { grid-template-columns: 1.6rem minmax(0, 1fr); }
  .cand > :not(input) { grid-column: 2; }
  .cand .fr, .cand .nofr { max-width: 18rem; }
}
```

- [ ] **Step 5: Run the tests and see them pass**

Run: `uv run --project review pytest review/tests/test_names_table.py review/tests/test_names_card.py review/tests/test_names_app.py review/tests/test_pages.py review/tests/test_undecided_save.py review/tests/test_exact_case.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/static/review.css review/tests/test_names_table.py review/tests/test_names_app.py review/tests/test_pages.py
git commit -m "$(cat <<'EOF'
feat(names): a table of every name with one Save per open row (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 5: `names-plan.js` and `names.js`: the card's steps and Back, and the open row's changes

**Files:**
- Modify (whole file): `review/src/fleet_review/static/names-plan.js`
- Modify (whole file): `review/src/fleet_review/static/names.js`
- Modify: `review/tools/js-check.mjs` (the names tests, lines 886-1010)

**Interfaces:**
- Consumes: Task 3's card markup (`#card[data-steps]`, `.step[data-step]`, `button.ans[data-answer]`, `.back`,
  `#card-box`, `#card-forms-t`, `[data-open]`), Task 4's row markup; `POST /api/names`; `window.BiblePlan`
  (`clipOf`, `clipUrl`, `LINE_LEAD`); the global `toast`.
- Produces: `NamesPlan.{filterRows, lineLabel, parseForms, dirtyCount(orig, cur) -> number, dirtyText(n) -> string,
  saveAction(moment) -> "edit"|"decide"|"undecide", body(action, speaker, x) -> object, nextStep(steps, step) ->
  string|null, cardResume(saved, id, steps) -> {step, done}, cardAnswer(step, answer, cur, x) -> {post: [action, x]
  | null, last: boolean, stay?: true}, candVisible, moreText, onAnswer, hashId, onLoad, NOTES}`; sessionStorage key
  `fleet-names-card` = `{id, step, done}`. Removed: `nextUndecided`, `afterSave`, `editState`, `knownLabel`.

- [ ] **Step 1: Write the failing tests (`review/tools/js-check.mjs`)**

Replace the block from `const ROWS = [` (line 888) through the end of the test
`names: undecided means no reveal decided, also for a row proposed as a role (review I1)` (line 914) with:

```js
const ROWS = [
  { id: "sp-a", speaker: "Wren", forms: ["Halloway"], group: "card", kind: "name", unset: true, chapters: ["ch2"], captured: true },
  { id: "sp-b", speaker: "Pell", forms: [], group: "waiting", kind: "name", unset: true, chapters: ["ch4"], captured: false },
  { id: "sp-c", speaker: "Ferryman", forms: [], group: "decided", kind: "role", unset: false, chapters: ["ch2"], captured: true },
  { id: "sp-d", speaker: "Tamsin", forms: ["Tam"], group: "check", kind: "name", unset: false, chapters: ["ch1"], captured: true },
];
const only = (filter, chapter = "", hideUncaptured = false) =>
  plain(NP.filterRows(ROWS, { query: "", filter, chapter, hideUncaptured }));
test("names: search matches a name or a form, case-insensitively", () => {
  assert.deepEqual(plain(NP.filterRows(ROWS, { query: "halloway", filter: "all", chapter: "", hideUncaptured: false })), ["sp-a"]);
});
test("names: the table's filters are names, labels, waiting and needs a look (ADR 0088)", () => {
  assert.deepEqual(only("names"), ["sp-a", "sp-b", "sp-d"]);
  assert.deepEqual(only("labels"), ["sp-c"]);
  assert.deepEqual(only("waiting"), ["sp-b"]);
  assert.deepEqual(only("look"), ["sp-d"]);
});
test("names: the filters and the chapter combine", () => {
  assert.deepEqual(only("names", "ch2"), ["sp-a"]);
  assert.deepEqual(only("names", "", true), ["sp-a", "sp-d"]);
});
test("names: the chapter list also filters by where the name is revealed (spec 5)", () => {
  const rows = ROWS.map(r => ({ ...r, revealIn: r.id === "sp-d" ? "ch3" : "" }));
  assert.deepEqual(plain(NP.filterRows(rows, { query: "", filter: "all", chapter: "reveal:ch3", hideUncaptured: false })), ["sp-d"]);
  assert.deepEqual(plain(NP.filterRows(rows, { query: "", filter: "all", chapter: "reveal:ch1", hideUncaptured: false })), []);
});
test("names: the queue's undecided link lists every name with no reveal, waiting or not", () => {
  assert.deepEqual(only("undecided"), ["sp-a", "sp-b"]);
  assert.deepEqual(only("undecided", "ch2"), ["sp-a"]);
});
```

Replace the test `names: an unknown filter shows every row instead of none` with:

```js
test("names: an unknown filter shows every row instead of none", () => {
  for (const f of ["bogus", "constructor", "__proto__", "all", undefined]) assert.equal(only(f).length, 4, String(f));
});
```

Replace the test `names: the button names the picked moment` with:

```js
test("names: a line in one phrase, for the reason beside From this line", () => {
  assert.equal(NP.lineLabel({ chapter: "ch2", event: "e02_019", order: 14, approximate: false }), "ch2 · e02_019 · 14");
  assert.equal(NP.lineLabel({ chapter: null, event: "e04_012", order: 34, approximate: true }), "no chapter · e04_012 · 34 (approximate)");
});
```

Replace the tests `names: Save turns accent only when box or forms changed` and
`names: the exact-case box makes the row dirty and is sent with the box and forms (ADR 0086)` with:

```js
test("names: an open row counts its unsaved changes, one per field, and says it (ADR 0088)", () => {
  const was = { box: "Hooded Girl", forms: ["Wrennie"], exactCase: false };
  assert.equal(NP.dirtyCount(was, { ...was, moment: null }), 0);
  assert.equal(NP.dirtyCount(was, { ...was, box: " Hooded Girl ", moment: null }), 0); // the server trims
  assert.equal(NP.dirtyCount(was, { ...was, box: "Hooded Girl in Grey", moment: null }), 1);
  assert.equal(NP.dirtyCount(was, { ...was, exactCase: true }), 1);
  assert.equal(NP.dirtyCount(was, { box: "x", forms: [], exactCase: true, moment: "unset" }), 4);
  assert.equal(NP.dirtyText(0), "No changes");
  assert.equal(NP.dirtyText(1), "1 change not saved");
  assert.equal(NP.dirtyText(3), "3 changes not saved");
});
test("names: an open row's one Save decides with a chosen line, undecides, or edits", () => {
  assert.equal(NP.saveAction(null), "edit");
  assert.equal(NP.saveAction("unset"), "undecide");
  assert.equal(NP.saveAction({ kind: "said", index: 0, event: "e1", order: 2, approximate: false }), "decide");
  assert.deepEqual(plain(NP.body("undecide", "Wren", { basedOn: "h", box: "b", formsText: "W", exactCase: false })),
    { action: "undecide", speaker: "Wren", based_on: "h", box: "b", forms: ["W"], exact_case: false });
});
test("names: the exact-case box is sent with the box and forms (ADR 0086)", () => {
  assert.deepEqual(plain(NP.body("edit", "More", { basedOn: "h", box: "b", formsText: "", exactCase: true })),
    { action: "edit", speaker: "More", based_on: "h", box: "b", forms: [], exact_case: true });
  assert.deepEqual(plain(NP.body("never", "More", { basedOn: "h", box: "b", formsText: "", exactCase: false })),
    { action: "decide", speaker: "More", based_on: "h", known_from: null, box: "b", forms: [], exact_case: false });
  assert.equal("exact_case" in NP.body("kind", "More", { basedOn: "h", kind: "role", exactCase: true }), false);
});
test("names: wait and unwait send the speaker only; the server counts the lines itself", () => {
  assert.deepEqual(plain(NP.body("wait", "Pell", { basedOn: "h", box: "x", said: 9 })), { action: "wait", speaker: "Pell", based_on: "h" });
  assert.deepEqual(plain(NP.body("unwait", "Pell", { basedOn: "h" })), { action: "unwait", speaker: "Pell", based_on: "h" });
});
```

Replace the tests `names: next undecided prefers captured chapters, then wraps` and
`names: after a save the page opens the next undecided row, or this one after an edit` with:

```js
test("names: the card resumes a save's step for the same name only (ADR 0088)", () => {
  const steps = ["kind", "case", "box", "when"];
  assert.deepEqual(plain(NP.cardResume(null, "sp-a", steps)), { step: "kind", done: [] });
  assert.deepEqual(plain(NP.cardResume(JSON.stringify({ id: "sp-a", step: "box", done: ["kind", "case"] }), "sp-a", steps)),
    { step: "box", done: ["kind", "case"] });
  assert.deepEqual(plain(NP.cardResume(JSON.stringify({ id: "sp-b", step: "box", done: ["kind"] }), "sp-a", steps)),
    { step: "kind", done: [] }); // another name (decided in another tab, say): start again
  assert.deepEqual(plain(NP.cardResume(JSON.stringify({ id: "sp-a", step: "case", done: ["kind"] }), "sp-a", ["when"])),
    { step: "when", done: [] }); // a step this name does not have
  assert.deepEqual(plain(NP.cardResume("{not json", "sp-a", steps)), { step: "kind", done: [] });
  assert.equal(NP.nextStep(steps, "kind"), "case");
  assert.equal(NP.nextStep(["kind", "box", "when"], "kind"), "box");
  assert.equal(NP.nextStep(steps, "when"), null);
  assert.equal(NP.nextStep(steps, "bogus"), null);
});
test("names: a card answer that is already the row's value saves nothing and moves on", () => {
  const cur = { box: "Mysterious Stranger", forms: ["Mo"], exact: true, kind: "name" };
  const x = { basedOn: "h", box: "Mysterious Stranger", formsText: "", cand: null };
  assert.deepEqual(plain(NP.cardAnswer("kind", "name", cur, x)), { post: null, last: false });
  assert.deepEqual(plain(NP.cardAnswer("case", "yes", cur, x)), { post: null, last: false });
  assert.deepEqual(plain(NP.cardAnswer("box", "box", cur, { ...x, box: " Mysterious Stranger " })), { post: null, last: false });
});
test("names: a changed card answer posts one action; a label or a step-4 answer ends the card", () => {
  const cur = { box: "the stranger", forms: ["Mo"], exact: false, kind: "name" };
  const x = { basedOn: "h", box: "the tall stranger", formsText: "Mo\nMr More",
              cand: { kind: "said", index: 0, event: "e1", order: 2, approximate: false } };
  const bodyOf = r => plain(NP.body(r.post[0], "More", r.post[1]));
  const role = NP.cardAnswer("kind", "role", cur, x);
  assert.deepEqual(bodyOf(role), { action: "kind", speaker: "More", based_on: "h", kind: "role" });
  assert.equal(role.last, true);
  assert.deepEqual(bodyOf(NP.cardAnswer("case", "yes", cur, x)),
    { action: "edit", speaker: "More", based_on: "h", box: "the stranger", forms: ["Mo"], exact_case: true });
  assert.deepEqual(bodyOf(NP.cardAnswer("box", "box", cur, x)),
    { action: "edit", speaker: "More", based_on: "h", box: "the tall stranger", forms: ["Mo"] });
  const forms = NP.cardAnswer("when", "forms", cur, x);
  assert.deepEqual(bodyOf(forms), { action: "edit", speaker: "More", based_on: "h", box: "the stranger", forms: ["Mo", "Mr More"] });
  assert.equal(forms.last, false);
  assert.equal(forms.stay, true);
  for (const [a, want] of [["pick", "decide"], ["wait", "wait"], ["never", "decide"]]) {
    const r = NP.cardAnswer("when", a, cur, x);
    assert.equal(r.last, true, a);
    assert.equal(bodyOf(r).action, want, a);
  }
  assert.deepEqual(bodyOf(NP.cardAnswer("when", "never", cur, x)), { action: "decide", speaker: "More", based_on: "h", known_from: null });
});
```

In the test `names: after a save's reload the row gets the focus, and the note is shown (review M2)`, add as its
last line:

```js
  assert.deepEqual(plain(NP.onLoad(NP.NOTES.waited)), { focus: true, note: NP.NOTES.waited, error: false });
```

- [ ] **Step 2: Run them and see them fail**

Run: `node review/tools/js-check.mjs`
Expected: FAIL: `TypeError: NP.dirtyCount is not a function`, `NP.cardResume is not a function`,
`NP.lineLabel is not a function`, and the filter tests return every row for `names`/`labels`/`waiting`/`look`.

- [ ] **Step 3: Implement `names-plan.js` (whole file)**

```js
// The names page's choices (ADR 0070, ADR 0088), pure over the rows' and the card's data attributes; names.js does
// the DOM and review/tools/js-check.mjs tests these in Node.
"use strict";
(function (root) {
  // The table's filters (ADR 0088). "undecided" has no button: the queue's "names undecided" item and the chapter
  // files' "waits for N" link to it, and it means what they count (no reveal decided, waiting or not).
  const FILTERS = {
    names: r => r.kind === "name",
    labels: r => r.kind === "role",
    waiting: r => r.group === "waiting",
    look: r => r.group === "check",
    undecided: r => !!r.unset,
  };
  const has = (o, k) => typeof k === "string" && Object.prototype.hasOwnProperty.call(o, k);
  // The chapter list holds "chN" (talks there) and "reveal:chN" (the name is revealed there, spec 5).
  const REVEAL = "reveal:";
  const inChapter = (r, ch) => !ch
    || (ch.startsWith(REVEAL) ? r.revealIn === ch.slice(REVEAL.length) : r.chapters.includes(ch));
  function filterRows(rows, { query, filter, chapter, hideUncaptured }) {
    const q = (query || "").trim().toLowerCase();
    const keep = has(FILTERS, filter) ? FILTERS[filter] : () => true; // "all", none or an unknown word: every row
    return rows.filter(r =>
      (!q || [r.speaker, ...r.forms].some(s => s.toLowerCase().includes(q))) &&
      keep(r) && inChapter(r, chapter) && (!hideUncaptured || r.captured)).map(r => r.id);
  }
  // A candidate line in one phrase: the reason beside "From this line" once a line is picked.
  const lineLabel = c => `${c.chapter || "no chapter"} · ${c.event} · ${c.order}${c.approximate ? " (approximate)" : ""}`;
  // One form per line, trimmed, no blanks, no repeats ignoring case (the server's rule, names._forms).
  function parseForms(text) {
    const seen = new Set(), out = [];
    for (const f of String(text).split(/\r?\n/).map(s => s.trim()).filter(Boolean))
      if (!seen.has(f.toLowerCase())) { seen.add(f.toLowerCase()); out.push(f); }
    return out;
  }
  // An open row (ADR 0088): how many fields differ from what the server holds. `moment` is a chosen line, "unset"
  // for back to undecided, or null for no change.
  function dirtyCount(orig, cur) {
    let n = 0;
    if (orig.box.trim() !== cur.box.trim()) n += 1;
    if (JSON.stringify(orig.forms) !== JSON.stringify(cur.forms)) n += 1;
    if (!!orig.exactCase !== !!cur.exactCase) n += 1;
    if (cur.moment != null) n += 1;
    return n;
  }
  const dirtyText = n => n === 0 ? "No changes" : `${n} change${n === 1 ? "" : "s"} not saved`;
  // The one Save of an open row: a chosen line decides, back to undecided undecides, anything else is an edit; the
  // box, the forms and the exact-case box go with it.
  const saveAction = moment => moment === "unset" ? "undecide" : moment ? "decide" : "edit";
  // The POST /api/names body. The pick is exactly {kind, index, event, order, approximate} (names._pick). wait and
  // unwait carry the speaker only: the server counts the said-as-name lines itself (ADR 0088).
  function body(action, speaker, x) {
    if (action === "shared") return { action, based_on: x.basedOn, form: x.form, on: x.on };
    if (action === "rewrite") return { action, based_on: x.basedOn };
    if (action === "wait" || action === "unwait") return { action, speaker, based_on: x.basedOn };
    const plainAction = action === "never" || action === "keep" ? "decide" : action;
    const b = { action: plainAction, speaker, based_on: x.basedOn };
    if (action === "never") b.known_from = null;
    if (action === "keep") b.known_from = x.known ? { event: x.known.event, order: x.known.order } : null;
    if (action === "decide") {
      const c = x.cand;
      b.known_from = { event: c.event, order: c.order };
      b.pick = { kind: c.kind, index: c.index, event: c.event, order: c.order, approximate: c.approximate };
    }
    if (["decide", "never", "edit", "undecide"].includes(action)) {
      if (x.box !== undefined) b.box = x.box;
      if (x.formsText !== undefined) b.forms = parseForms(x.formsText);
      if (x.exactCase !== undefined) b.exact_case = x.exactCase;
    }
    if (action === "kind") b.kind = x.kind;
    return b;
  }
  // ---- the card (ADR 0088) ----
  // The step after `step`, or null after the last (or for a step the name does not have).
  function nextStep(steps, step) {
    const i = steps.indexOf(step);
    return i >= 0 && i + 1 < steps.length ? steps[i + 1] : null;
  }
  // Where the card opens: the step a save's reload stored for this same name, else its first step. A stored step for
  // another name, or a step this name does not have, is ignored.
  function cardResume(saved, id, steps) {
    let s = null;
    try { s = saved ? JSON.parse(saved) : null; } catch { s = null; }
    if (!s || s.id !== id || !steps.includes(s.step)) return { step: steps[0], done: [] };
    const done = (Array.isArray(s.done) ? s.done : []).filter(d => steps.includes(d) && d !== s.step);
    return { step: s.step, done };
  }
  // What one answer does: `post` is [action, body fields] (null when the answer is the row's value already: nothing to
  // save, the card moves on); `last` when the name leaves the card; `stay` when the card stays on this step.
  // cur: the card's data (box, forms, exact, kind); x: basedOn and what the step's fields hold.
  function cardAnswer(step, answer, cur, x) {
    const base = { basedOn: x.basedOn };
    const formsText = cur.forms.join("\n");
    if (step === "kind")
      return answer === cur.kind ? { post: null, last: false }
        : { post: ["kind", { ...base, kind: answer }], last: answer === "role" };
    if (step === "case") {
      const want = answer === "yes";
      return want === cur.exact ? { post: null, last: false }
        : { post: ["edit", { ...base, box: cur.box, formsText, exactCase: want }], last: false };
    }
    if (step === "box")
      return x.box.trim() === cur.box.trim() ? { post: null, last: false }
        : { post: ["edit", { ...base, box: x.box, formsText }], last: false };
    if (answer === "forms") return { post: ["edit", { ...base, box: cur.box, formsText: x.formsText }], last: false, stay: true };
    if (answer === "pick") return { post: ["decide", { ...base, cand: x.cand }], last: true };
    if (answer === "wait") return { post: ["wait", base], last: true };
    if (answer === "never") return { post: ["never", base], last: true };
    return { post: null, last: false };
  }
  // The "Candidates per kind" setting: later "someone says it" moments fold away; the checked one and a first line
  // always stay.
  const candVisible = (c, per) => c.kind !== "said" || c.index < per || !!c.checked;
  const moreText = (serverMore, hidden) => {
    const n = serverMore + hidden;
    return n ? `${n} more moment${n === 1 ? "" : "s"} where the name is said` : "";
  };
  // The notes a reload shows (sessionStorage carries them over it).
  const NOTES = {
    stale: "The names changed in another tab, so nothing was saved. The page now shows the saved names: " +
           "check this row and decide again.",
    staleUndo: "The names changed in another tab, so nothing was undone.",
    saved: "Saved",
    waited: "Waiting for later lines: it comes back to the card when a newly loaded script says the name.",
    undone: "Undone",
    rewritten: "The record file and the chapter files were rewritten from the log",
    unsure: "The server did not say whether the change was stored, so the page now shows the saved names: " +
            "check this row.",
  };
  // What the page does with an answer of POST /api/names or the names Undo (`what` "undo"): go on (2xx), reload
  // with a note (409: another tab changed the names), offer Rewrite (a JSON 500: the change is logged but a file
  // was not rewritten; Rewrite comes back to `rowId`), reload the row from the server (no answer, or another 5xx:
  // the change may have been stored before the failure, so the page shows the stored truth, re-review N4), or say
  // the server's sentence (a 4xx). `undoControl`: a control flipped for this change (a checkbox) goes back, which
  // only a 4xx allows, as it stored nothing. names.js shows `message` with textContent only.
  function onAnswer(status, json, what, rowId) {
    if (status >= 200 && status < 300) return { do: "go", undoControl: false };
    const d = json && json.detail;
    const message = d == null ? `the server failed (${status})` : typeof d === "string" ? d : JSON.stringify(d);
    if (status === 409)
      return { do: "refresh", message, note: what === "undo" ? NOTES.staleUndo : NOTES.stale, undoControl: false };
    if (status === 500 && json && typeof json.record_sha === "string" && /rewrite/i.test(message))
      return { do: "rewrite", message, basedOn: json.record_sha, rowId: rowId || null, undoControl: false };
    if (status === 0 || status >= 500)
      return { do: "reload", message, note: `${NOTES.unsure} (${message})`, rowId: rowId || null, undoControl: false };
    return { do: "say", message, undoControl: true };
  }
  // The row id in a URL hash; a malformed escape ("#%E0") is read as it is rather than stopping the page.
  function hashId(hash) {
    const raw = String(hash || "").replace(/^#/, "");
    try { return decodeURIComponent(raw); } catch { return raw; }
  }
  // On load: a note means a save (or a refused one) reloaded the page, so the row or the card takes the focus.
  const onLoad = note => ({ focus: !!note, note: note || null,
                            error: note === NOTES.stale || note === NOTES.staleUndo ||
                                   (typeof note === "string" && note.startsWith(NOTES.unsure)) });
  root.NamesPlan = { filterRows, lineLabel, parseForms, dirtyCount, dirtyText, saveAction, body, nextStep, cardResume,
                     cardAnswer, candVisible, moreText, onAnswer, hashId, onLoad, NOTES };
})(globalThis);
```

- [ ] **Step 4: Implement `names.js` (whole file)**

```js
// The names page (ADR 0070, ADR 0088): the DOM only. Every rule (filters, bodies, the card's steps, an open row's
// changes, what an answer means) is in names-plan.js, tested in Node. Every string from the server reaches the page
// through textContent.
"use strict";
(function () {
  if (!document.getElementById("names-list")) return;
  const P = window.NamesPlan, B = window.BiblePlan;
  const $ = (s, n = document) => n.querySelector(s);
  const list = $("#names-list");
  const articles = () => [...list.querySelectorAll("article.nrow")];
  const rowOf = a => ({ id: a.id, speaker: a.dataset.speaker, forms: a.dataset.search.split("\n"), group: a.dataset.group,
                        kind: a.dataset.kind, chapters: a.dataset.chapters ? a.dataset.chapters.split(" ") : [],
                        captured: a.dataset.captured === "1", revealIn: a.dataset.reveal || "", unset: a.dataset.unset === "1" });
  const candOf = i => ({ kind: i.dataset.kind, index: Number(i.dataset.index), event: i.dataset.event,
                         order: Number(i.dataset.order), approximate: i.dataset.approximate === "true",
                         chapter: i.dataset.chapter });
  const NOTE = "fleet-names-note", CARD = "fleet-names-card", PER = "fleet-names-per", HIDE = "fleet-names-hide";

  // ---- after a save the page reloads on the row or the card; a note set before the reload is shown after it ----
  // The page puts the reopened row in view itself: the browser's own restoration would scroll elsewhere (review M2).
  history.scrollRestoration = "manual";
  function reloadAt(id, note) {
    if (note) sessionStorage.setItem(NOTE, note);
    history.replaceState(null, "", `${location.pathname}${location.search}${id ? "#" + id : ""}`);
    location.reload();
  }
  const problem = $("#names-problem"), rewrite = $("#names-rewrite");
  // rowId: the row (or "card") to come back to; undoControl puts back a control flipped for a refused change
  function answer(status, json, rowId, ok, what, undoControl) {
    const r = P.onAnswer(status, json, what, rowId);
    if (r.do === "go") return ok();
    if (rowId === "card") sessionStorage.removeItem(CARD); // not saved, or not known: the card starts again
    if (r.do === "refresh") return reloadAt(rowId, r.note);
    if (r.do === "reload") return reloadAt(r.rowId, r.note); // maybe stored: show the server's state (re-review N4)
    if (r.undoControl && undoControl) undoControl();
    toast(r.message, true);
    if (r.do === "rewrite") { // the change is in the log; a file was not rewritten: offer the one action that heals it
      problem.querySelector("p").textContent = r.message;
      rewrite.dataset.basedOn = r.basedOn;
      rewrite.dataset.row = r.rowId || ""; // Rewrite comes back to this row (review M5)
      rewrite.hidden = false;
      problem.hidden = false;
      problem.scrollIntoView({ block: "nearest" });
    }
  }
  async function call(url, body) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) });
      let json = null;
      try { json = await r.json(); } catch { /* not JSON: onAnswer words it */ }
      return [r.status, json];
    } catch (e) {
      return [0, { detail: `the server did not answer (${e.message})` }];
    }
  }
  async function send(a, action, extra, undoControl) {
    const body = P.body(action, a.dataset.speaker, { basedOn: list.dataset.basedOn, ...extra });
    const [status, json] = await call("/api/names", body);
    answer(status, json, a.id, () => reloadAt(a.id, P.NOTES.saved), "save", undoControl);
  }
  rewrite.addEventListener("click", async () => {
    const [status, json] = await call("/api/names", P.body("rewrite", null, { basedOn: rewrite.dataset.basedOn }));
    answer(status, json, null, () => reloadAt(rewrite.dataset.row || null, P.NOTES.rewritten));
  });

  // ---- the card (ADR 0088): the next name, one step shown at a time; Back is the page's own ----
  const card = $("#card[data-steps]");
  let focusCard = () => {};
  if (card) {
    const steps = card.dataset.steps.split(" ");
    const cur = { box: card.dataset.box, forms: JSON.parse(card.dataset.forms), exact: card.dataset.exact === "1",
                  kind: card.dataset.kind };
    const stepEl = s => $(`.step[data-step='${s}']`, card);
    const state = P.cardResume(sessionStorage.getItem(CARD), card.dataset.id, steps);
    sessionStorage.removeItem(CARD);
    const show = (step, focus) => {
      state.step = step;
      for (const s of steps) stepEl(s).hidden = s !== step;
      for (const li of card.querySelectorAll(".steps li")) {
        li.classList.toggle("done", state.done.includes(li.dataset.step));
        if (li.dataset.step === step) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
      }
      if (focus) $(".q", stepEl(step)).focus();
    };
    focusCard = () => show(state.step, true);
    const markDone = step => { state.done = [...state.done.filter(d => d !== step), step]; };
    // the step a save's reload comes back to, for this name only (NamesPlan.cardResume)
    const keep = step => sessionStorage.setItem(CARD, JSON.stringify({ id: card.dataset.id, step, done: state.done }));
    async function post(step, r) {
      const [action, x] = r.post;
      const [status, json] = await call("/api/names", P.body(action, card.dataset.cardSpeaker, x));
      answer(status, json, "card", () => {
        if (r.last) sessionStorage.removeItem(CARD);
        else if (r.stay) keep(step);
        else { markDone(step); keep(P.nextStep(steps, step)); }
        reloadAt("card", action === "wait" ? P.NOTES.waited : P.NOTES.saved);
      }, "save");
    }
    card.addEventListener("click", e => {
      const b = e.target.closest("button");
      if (!b) return;
      const step = b.closest(".step")?.dataset.step;
      if (b.matches(".play")) { e.preventDefault(); play(b); return; }
      if (b.matches(".back")) { // the step before, with its saved answer lit (the server rendered it)
        const prev = state.done.at(-1) || steps[steps.indexOf(state.step) - 1];
        if (prev) { state.done = state.done.filter(d => d !== prev); show(prev, true); }
        return;
      }
      if (b.matches("[data-open]")) {
        const panel = document.getElementById(b.dataset.open);
        panel.hidden = !panel.hidden;
        b.setAttribute("aria-expanded", String(!panel.hidden));
        if (!panel.hidden) $("textarea", panel).focus();
        return;
      }
      if (!b.matches("button.ans") || b.disabled) return;
      const picked = $(".cand input:checked", card), field = $("#card-box"), spell = $("#card-forms-t");
      const r = P.cardAnswer(step, b.dataset.answer, cur, { basedOn: list.dataset.basedOn,
        box: field ? field.value : cur.box, formsText: spell ? spell.value : "", cand: picked ? candOf(picked) : null });
      if (r.post) { post(step, r); return; }
      markDone(step);
      const next = P.nextStep(steps, step);
      if (next) show(next, true);
    });
    card.addEventListener("change", async e => {
      const t = e.target;
      if (t.matches(".cand input[type=radio]")) {
        for (const lab of card.querySelectorAll("label.cand")) lab.classList.toggle("sel", lab.contains(t));
        const from = $("button.ans.from", card);
        from.disabled = false;
        from.nextElementSibling.textContent = `Usable from ${P.lineLabel(candOf(t))}`;
      } else if (t.matches("input.shared-ok")) {
        const [status, json] = await call("/api/names", P.body("shared", null,
          { basedOn: list.dataset.basedOn, form: t.dataset.form, on: t.checked }));
        answer(status, json, "card", () => { keep(state.step); reloadAt("card", P.NOTES.saved); }, "save",
               () => { t.checked = !t.checked; });
      }
    });
    const field = $("#card-box");
    if (field) {
      const keepBtn = $("button.ans[data-answer=box]", card); // its label follows the field
      field.addEventListener("input", () => { keepBtn.textContent = `Keep “${field.value.trim()}”`; });
      field.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); keepBtn.click(); } });
    }
    show(state.step, false);
  }

  // ---- filters: search, the filter buttons, the chapter, and the "hide not captured" setting ----
  const params = new URLSearchParams(location.search);
  const search = $("#names-search"), chapter = $("#names-chapter"), none = $("#names-none");
  const hide = $("#hide-uncaptured"), per = $("#per-kind");
  const segs = [...document.querySelectorAll(".seg button[data-filter]")];
  const asked = params.get("filter"); // "undecided" has no button: the queue's names item links to it
  let filter = segs.some(b => b.dataset.filter === asked) || asked === "undecided" ? asked : "all";
  search.value = params.get("q") || "";
  if ([...chapter.options].some(o => o.value === params.get("chapter"))) chapter.value = params.get("chapter");
  hide.checked = localStorage.getItem(HIDE) === "1";
  per.value = localStorage.getItem(PER) === "5" ? "5" : "3";
  function applyFilters() {
    const shown = new Set(P.filterRows(articles().map(rowOf),
      { query: search.value, filter, chapter: chapter.value, hideUncaptured: hide.checked }));
    for (const a of articles()) a.hidden = !shown.has(a.id) && !a.classList.contains("open");
    none.hidden = articles().some(a => !a.hidden);
    for (const b of segs) b.setAttribute("aria-pressed", String(b.dataset.filter === filter));
    const p = new URLSearchParams(); // the URL keeps the filters, so a save comes back to the same list
    if (search.value) p.set("q", search.value);
    if (filter !== "all") p.set("filter", filter);
    if (chapter.value) p.set("chapter", chapter.value);
    const q = p.toString();
    history.replaceState(null, "", `${location.pathname}${q ? "?" + q : ""}${location.hash}`);
  }
  search.addEventListener("input", applyFilters);
  chapter.addEventListener("change", applyFilters);
  hide.addEventListener("change", () => { localStorage.setItem(HIDE, hide.checked ? "1" : "0"); applyFilters(); });
  for (const b of segs) b.addEventListener("click", () => { filter = b.dataset.filter; applyFilters(); });

  // ---- the "Candidates per kind" setting ----
  function applyPer() {
    const n = Number(per.value);
    for (const a of articles()) {
      let hidden = 0;
      for (const lab of a.querySelectorAll("label.cand")) {
        const i = lab.querySelector("input");
        lab.hidden = !P.candVisible({ ...candOf(i), checked: i.checked }, n);
        if (lab.hidden) hidden += 1;
      }
      const more = a.querySelector("p.more");
      if (more) { more.textContent = P.moreText(Number(more.dataset.more), hidden); more.hidden = !more.textContent; }
    }
  }
  per.addEventListener("change", () => { localStorage.setItem(PER, per.value); applyPer(); });

  // ---- one row open at a time: its detail, the URL hash, the focus ----
  function closeRow(a) {
    a.classList.remove("open");
    $(".detail", a).hidden = true;
    $(".open-row", a).setAttribute("aria-expanded", "false");
  }
  function openRow(a, focus) {
    for (const o of articles()) if (o !== a && o.classList.contains("open")) closeRow(o);
    if (a.hidden) { filter = "all"; search.value = ""; chapter.value = ""; hide.checked = false; }
    a.classList.add("open");
    $(".detail", a).hidden = false;
    $(".open-row", a).setAttribute("aria-expanded", "true");
    applyFilters();
    history.replaceState(null, "", `${location.pathname}${location.search}#${a.id}`);
    a.scrollIntoView({ block: "start" });
    if (focus) $(".open-row", a).focus({ preventScroll: true });
  }
  const toggle = a => a.classList.contains("open") ? (closeRow(a), applyFilters()) : openRow(a, true);
  function openHash(focus) {
    const id = P.hashId(location.hash);
    if (id === "card") { if (focus) focusCard(); return; }
    const a = id && document.getElementById(id);
    if (a && a.matches("article.nrow")) openRow(a, !!focus);
  }
  window.addEventListener("hashchange", () => openHash(true)); // a To do link: what it names takes the focus

  // ---- an open row: its fields, its one Save and the count of unsaved changes (ADR 0088) ----
  const pending = new Map(); // row id -> the chosen line, or "unset" for back to undecided
  const exactBox = a => $("input.exact-case", a);
  const now = a => ({ box: $("input.box", a).value, forms: P.parseForms($("textarea.forms", a).value),
                      exactCase: !!exactBox(a) && exactBox(a).checked, moment: pending.get(a.id) ?? null });
  const held = a => ({ box: $("input.box", a).defaultValue, forms: P.parseForms($("textarea.forms", a).defaultValue),
                       exactCase: !!exactBox(a) && exactBox(a).defaultChecked });
  function updateSave(a) {
    const n = P.dirtyCount(held(a), now(a));
    $("button.save-edit", a).disabled = n === 0;
    $(".reason.dirty", a).textContent = P.dirtyText(n);
    const box = $("input.box", a), was = $("p.changed", a);
    was.textContent = `Changed from “${box.defaultValue}”.`;
    was.hidden = box.value.trim() === box.defaultValue.trim();
  }
  list.addEventListener("input", e => {
    const a = e.target.closest("article.nrow");
    if (a && e.target.matches("input.box, textarea.forms, input.exact-case")) updateSave(a);
  });
  list.addEventListener("change", e => {
    const t = e.target, a = t.closest("article.nrow");
    if (!a) return;
    if (t.matches(".cand input[type=radio]")) {
      for (const lab of a.querySelectorAll("label.cand")) lab.classList.toggle("sel", lab.contains(t));
      pending.set(a.id, candOf(t));
      const u = $("button.undecide", a);
      if (u) u.setAttribute("aria-pressed", "false");
      updateSave(a);
    } else if (t.matches("input.shared-ok")) {
      send(a, "shared", { form: t.dataset.form, on: t.checked }, () => { t.checked = !t.checked; });
    } else if (t.matches("input.exact-case")) updateSave(a);
  });
  list.addEventListener("click", e => {
    const a = e.target.closest("article.nrow");
    if (!a) return;
    const b = e.target.closest("button");
    if (!b) { if (e.target.closest(".rsum") && !e.target.closest("a")) toggle(a); return; }
    if (b.matches(".open-row")) toggle(a);
    else if (b.matches(".play")) { e.preventDefault(); play(b); }
    else if (b.matches("button.choose")) {
      const c = document.getElementById(b.getAttribute("aria-controls"));
      c.hidden = !c.hidden;
      b.setAttribute("aria-expanded", String(!c.hidden));
    } else if (b.matches("button.undecide")) {
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      for (const i of a.querySelectorAll(".cand input:checked")) i.checked = false;
      for (const lab of a.querySelectorAll("label.cand")) lab.classList.remove("sel");
      if (on) pending.set(a.id, "unset"); else pending.delete(a.id);
      updateSave(a);
    } else if (b.matches("button.save-edit")) {
      const m = pending.get(a.id) ?? null, ex = exactBox(a);
      send(a, P.saveAction(m), { box: $("input.box", a).value, formsText: $("textarea.forms", a).value,
        exactCase: ex ? ex.checked : undefined, ...(m && m !== "unset" ? { cand: m } : {}) });
    } else if (b.matches("button.to-kind")) send(a, "kind", { kind: b.dataset.kind });
    else if (b.matches("button.unwait")) send(a, "unwait", {});
    else if (b.matches("button.keep-moment")) send(a, "keep", { known: JSON.parse(a.dataset.known) });
  });

  // ---- Undo the last change (the rail) ----
  const undo = $("#names-undo");
  if (undo) undo.addEventListener("click", async () => {
    const [status, json] = await call(`/api/correction/${encodeURIComponent(undo.dataset.id)}/revert`);
    answer(status, json, null, () => reloadAt(null, P.NOTES.undone), "undo");
  });

  // ---- Play: the line's clip in the lightbox, fetched only on click (preload=none) ----
  const box = $("#lightbox"), video = $("video", box), cap = $("p.dim", box);
  let clip = null;
  function play(b) {
    const t = Number(b.dataset.t), end = b.dataset.end === "" ? null : Number(b.dataset.end);
    clip = { scene: b.dataset.scene, ...B.clipOf(t, end, B.LINE_LEAD) };
    cap.textContent = b.getAttribute("aria-label") || "";
    video.src = B.clipUrl(clip.scene, clip);
    if (!box.open) box.showModal();
    video.play().catch(() => {});
  }
  $("button.close", box).addEventListener("click", () => box.close());
  box.addEventListener("close", () => { video.pause(); video.removeAttribute("src"); video.load(); });
  video.addEventListener("timeupdate", () => { if (clip && video.currentTime >= clip.to - clip.from) video.pause(); });

  // ---- on load ----
  applyFilters();
  applyPer();
  const load = P.onLoad(sessionStorage.getItem(NOTE));
  sessionStorage.removeItem(NOTE);
  openHash(load.focus); // after a save's reload the reopened row, or the card's question, takes the focus (review M2)
  if (load.note) toast(load.note, load.error);
})();
```

- [ ] **Step 5: Run the tests and see them pass**

Run: `node review/tools/js-check.mjs`
Expected: every `names:` test passes, and `every static script of the room parses` passes.
Run: `uv run --project review pytest review/tests/test_js.py review/tests/test_namecands.py -q`
Expected: PASS (`test_namecands.py` asserts `history.scrollRestoration = "manual"`, `P.onLoad(` and `P.hashId(`
in `names.js`).

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/names-plan.js review/src/fleet_review/static/names.js review/tools/js-check.mjs
git commit -m "$(cat <<'EOF'
feat(names): names.js walks the card with Back and counts an open row's changes (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 6: The queue count, the rail's To do, the contrast pin, and the browser check walking the card

**Files:**
- Modify: `review/src/fleet_review/app.py` (`names_todo` lines 263-270)
- Modify: `review/src/fleet_review/pages.py` (`NAMES_HOW` lines 1226-1232, `_names_rail` lines 1489-1554)
- Modify: `review/tests/test_names_app.py` (`test_the_rail_to_do_links_undecided_talk_per_chapter_and_the_chapter_file_waits`)
- Modify: `review/tests/test_frame.py` (new test after `test_to_do_pills_are_not_the_accent_and_differ_from_problem_pills`)
- Modify (whole file): `review/tools/names-check.mjs`
- Modify: `review/tools/capture.mjs` (lines 89-91)
- Create: `review/tests/test_names_counts.py`

**Interfaces:**
- Consumes: `namecands.card_rows`, `pages.todo_list`, `pages.rail_section`, `pages.fold`; `cdp.mjs`'s `click`,
  `press`, `sleep`, `startDemo`, `startEdge`; Task 5's `NamesPlan.body`.
- Produces: `names_todo(scenes) -> int | None` = the number of card rows; the rail To do items
  `("#card", "To decide", n)` and `("/names?filter=look", "Need a look", n)`; the rail fold "How names work".

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_names_counts.py`:

```python
"""The counts of names to decide (ADR 0088): the queue link, the card, the header and the rail say the same number,
and a waiting name is in none of them until it returns. Invented names and lines only."""

import re

from fleet_review import names
from test_names import ROWS, write_table
from test_names_app import _post, app_data, client  # noqa: F401  (fixtures)

PELL = {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}


def _counts(client) -> dict:  # noqa: F811
    home = client.get("/").text
    page = client.get("/names").text
    head, rail = page.split("<div class=work>")[0], page.split("<aside")[1]
    link = re.search(r"<a class=btn href='/names'>Names(?: &middot; (\d+) to decide)?</a>", home)
    pill = re.search(r"<span class='pill (?:todo|ok)'>(\d+|nothing) to decide</span>", head)
    card = re.search(r"To decide &middot; \d+ of (\d+)</p>", page)
    todo = re.search(r"<span>To decide</span><span class=n>(\d+)</span>", rail)
    return {
        "link": int(link.group(1) or 0),
        "pill": 0 if pill.group(1) == "nothing" else int(pill.group(1)),
        "card": int(card.group(1)) if card else 0,
        "rail": int(todo.group(1)) if todo else 0,
    }


def test_every_count_of_names_to_decide_agrees(client):  # noqa: F811
    assert _counts(client) == {"link": 1, "pill": 1, "card": 1, "rail": 1}


def test_a_waiting_name_leaves_every_count(client, store):  # noqa: F811
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    assert _counts(client) == {"link": 0, "pill": 0, "card": 0, "rail": 0}


def test_a_returned_name_counts_again_and_keeps_its_wait_until_decided(app_data, client, store):  # noqa: F811
    # Review Focus 4
    _post(client, store, action="wait", speaker="Pell")
    again = {"scene": "e01_008_001", "order": 6, "text": "Pell, the oars.", "speakerName": "Tamsin"}
    write_table(app_data, ROWS + [PELL, again])
    assert _counts(client) == {"link": 1, "pill": 1, "card": 1, "rail": 1}
    row = next(r for r in names.current(store)[0]["speakers"] if r["speaker"] == "Pell")
    assert row["waiting"] == {"said": 1}
```

In `review/tests/test_names_app.py`, replace
`test_the_rail_to_do_links_undecided_talk_per_chapter_and_the_chapter_file_waits` with:

```python
def test_the_rail_to_do_links_the_card_and_the_look_filter_and_the_chapter_file_waits(client):
    rail = client.get("/names").text.split("<aside")[1]
    assert "<a href='#card'><span>To decide</span><span class=n>1</span></a>" in rail
    assert "<a href='/names?filter=look'><span>Need a look</span><span class=n>3</span></a>" in rail
    assert "Undecided, talk in ch1" not in rail
    assert (
        "<span class='pill todo'>waits for 1</span>" in rail
    )  # the chapter file still waits for Pell
    assert "<summary>How names work</summary>" in rail and "<summary>Settings</summary>" in rail
    assert "id=per-kind" in rail and "id=hide-uncaptured" in rail
```

In `review/tests/test_frame.py`, after `test_to_do_pills_are_not_the_accent_and_differ_from_problem_pills`, add:

```python
def test_every_status_pill_and_the_muted_text_pass_aa_on_paper_and_raised():
    # ADR 0088's build note: the mockups flagged the done pill at ~4.4:1. review.css's --done has been #386f44 since
    # #166: 5.19:1 on --paper (#f3efe6) and 5.57:1 on --raised (#faf7f0). Every pill and the muted reasons beside
    # the names page's buttons stay at 4.5:1 or better, in both themes.
    import re

    from fleet_review.pages import asset

    css = asset("review.css").decode()
    for name, t in _themes().items():
        for kind in ("todo", "ok", "bad", "stale"):
            tok = re.search(rf"\.pill\.{kind} {{ color: var\(--([a-z0-9-]+)\); }}", css).group(1)
            for bg in ("paper", "raised"):
                assert _contrast(t[tok], t[bg]) >= 4.5, (name, kind, bg, t[tok])
        for bg in ("paper", "raised"):
            assert _contrast(t["muted"], t[bg]) >= 4.5, (name, "muted", bg)
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --project review pytest review/tests/test_names_counts.py review/tests/test_names_app.py -q -k "count or rail_to_do"`
Expected: FAIL: the queue link still counts every unset row (`link` is 1 after the wait; `rail` is 0 because the
rail has no "To decide" item yet), and the rail test finds `Undecided, talk in ch1`.

Run: `uv run --project review pytest review/tests/test_frame.py -q -k aa_on_paper`
Expected: PASS on the current file (a guard: no token changes). Prove it guards with
`uv run --no-project scripts/mutate.py review/src/fleet_review/static/review.css "--done: #386f44;" "--done: #4f8a5c;" --pkg review -- review/tests/test_frame.py -q`
Expected: `CAUGHT` (`#4f8a5c` is 3.57:1 on `--paper`).

- [ ] **Step 3: Implement the count (`app.py`) and the rail (`pages.py`)**

Replace `names_todo` with:

```python
    def names_todo(scenes) -> int | None:
        """The names link's count: the names on the card (ADR 0088: undecided and not waiting, or back from waiting).
        None (a plain link) without a record or a readable table, so the home page never fails for the names data."""
        try:
            model = names_model(scenes)
        except SourceError:
            return None
        return None if model is None else len(namecands.card_rows(model[3]))
```

Replace `NAMES_HOW` with:

```python
NAMES_HOW = (
    "<p>A <b>name</b> is hidden from descriptions until the line you pick. A <b>label</b> (&ldquo;Guard&rdquo;) is "
    "shown from the start.</p><p>Until the reveal, descriptions use the text box's words instead.</p>"
    "<p>A name waiting for later lines stays hidden everywhere, and comes back to the card when a newly loaded "
    "script says it as a name.</p>"
    "<p>For chapters not captured yet the order comes from the event ids, so it is marked approximate.</p>"
)
```

In `_names_rail`, replace the block from `    by = {g: [r for r in rows if r["group"] == g] for g in _nc().GROUPS}`
through `    rail = rail_section("To do", todo_list(todo))` with:

```python
    card = _nc().card_rows(rows)
    look = sum(r["group"] == "check" for r in rows)
    todo = []
    if card:
        todo.append(("#card", "To decide", str(len(card))))
    if look:
        todo.append(("/names?filter=look", "Need a look", str(look)))
    rail = rail_section("To do", todo_list(todo))
```

and replace `rail += fold("How this page works", NAMES_HOW)` with `rail += fold("How names work", NAMES_HOW)`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --project review pytest review/tests/test_names_counts.py review/tests/test_names_app.py review/tests/test_frame.py review/tests/test_pages.py -q`
Expected: PASS.

- [ ] **Step 5: Mutation check on the count**

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/app.py "len(namecands.card_rows(model[3]))" 'sum(r["unset"] for r in model[3])' --pkg review -- review/tests/test_names_counts.py -q`
Expected: `CAUGHT` (`test_a_waiting_name_leaves_every_count`).

- [ ] **Step 6: The browser check walks the card (`review/tools/names-check.mjs`, whole file)**

```js
// The names page in a real browser, on `fleet-review demo` data (ADR 0070, ADR 0088): invented speakers in an
// uncaptured chapter 2 (Wren, Pell and the Ferryman to decide; the Ferryman is said in lowercase once, "Ask the
// ferryman.", so his card asks step 2) and d1's migrated Ilse, Bram and Cass, which need a look.
//   node review/tools/names-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// A card answer that changes the record reloads the page on the card; one that is already the row's value moves on
// without a reload. Every check looks at what a person would: the step shown, the lit answer, the focus, the note.
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const row = who => `article.nrow[data-speaker='${who}']`;
const STEP = "#card .step:not([hidden])";
const q = s => JSON.stringify(s);

let demo, b;
try {
  demo = await startDemo("fleet-review-names-check");
  b = await startEdge({ width: 1280, height: 800 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    const en = e.method === "Log.entryAdded" && e.params.entry;
    // the favicon request 404s on every page; a refused save (409) is what the stale step below asks for
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")
        && !/status of 409/.test(en.text)) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);

  // helpers: arm() marks this document; settled() waits until a reload has replaced it with a ready page
  const ready = "document.readyState === 'complete' && !!document.getElementById('names-list') && !!document.getElementById('card')";
  const arm = () => b.js("window.__kept = 1; true");
  const kept = () => b.js("window.__kept === 1");
  const settled = async (ms = 10000) => {
    for (let t = 0; t < ms; t += 100) {
      try { if (await b.js(`window.__kept === undefined && ${ready}`)) { await sleep(200); return true; } } catch { /* navigating */ }
      await sleep(100);
    }
    return false;
  };
  const load = async path => { await b.go(`${demo.base}${path}`); await b.until(ready, 10000); await sleep(200); };
  const queueLink = async () => {
    await b.go(`${demo.base}/`);
    await b.until(`!!document.querySelector("a.btn[href='/names']")`, 10000);
    return b.js(`document.querySelector("a.btn[href='/names']").textContent`);
  };
  const step = () => b.js(`document.querySelector(${q(STEP)})?.dataset.step || ""`);
  const cardWho = () => b.js("document.getElementById('card').dataset.cardSpeaker || ''");
  const kick = () => b.js("document.querySelector('#card .kick')?.textContent || ''");
  const lit = () => b.js(`[...document.querySelectorAll(${q(STEP + " button.ans.p")})].map(x => x.dataset.answer).join()`);
  const why = () => b.js(`document.querySelector(${q(STEP + " .why")})?.textContent || ""`);
  const answer = a => click(b, `${STEP} button.ans[data-answer='${a}']`);
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const pillText = () => b.js("document.querySelector('.phead .pstat .pill').textContent");
  const groupOf = who => b.js(`document.querySelector(${q(row(who))})?.dataset.group`);
  const whenOf = who => b.js(`document.querySelector(${q(row(who) + " .when")}).textContent`);
  const focusQ = () => b.js(`document.activeElement?.classList.contains('q') && !!document.activeElement.closest(${q(STEP)})`);
  const noneChecked = () => b.js("document.querySelectorAll('#card input[type=radio]:checked').length === 0");
  const reasonsBeside = () => b.js(`[...document.querySelectorAll("button:disabled")].filter(x => x.offsetParent !== null)
    .every(x => x.nextElementSibling?.classList.contains("reason") && x.nextElementSibling.textContent.trim() !== "")`);
  const typeInto = (sel, text) => b.js(`(() => { const i = document.querySelector(${q(sel)}); i.focus(); i.value = ${q(text)};
    i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  // another tab: the same page's own body builder, with the based_on this page holds
  const otherTab = (action, who, extra) => b.js(`(async () => {
    const body = NamesPlan.body(${q(action)}, ${q(who)}, { basedOn: document.getElementById("names-list").dataset.basedOn, ...${JSON.stringify(extra)} });
    const r = await fetch("/api/names", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    return r.status; })()`);

  // ---- the first look: the card asks about Wren, the counts agree, nothing is picked ----
  const link0 = await queueLink();
  check("the queue link counts the card's names", link0 === "Names · 3 to decide", link0);
  await load("/names");
  check("the card opens on Wren at step 1", await cardWho() === "Wren" && await step() === "kind" && /1 of 3/.test(await kick()),
        `${await cardWho()} ${await step()} ${await kick()}`);
  check("the pill counts the card", await pillText() === "3 to decide", await pillText());
  check("step 1 lights the current kind", await lit() === "name", await lit());
  check("no line is picked in the card", await noneChecked(), "checked");
  check("every disabled button has its reason beside it", await reasonsBeside(), "reasons");

  // ---- Wren: answers that are already his values move on without a save; step 2 is skipped ----
  await arm();
  await answer("name");
  check("an unchanged answer moves on without a reload, focus on the question", await kept() && await step() === "box" && await focusQ(), await step());
  await answer("box");
  check("keeping the box moves on to step 4", await kept() && await step() === "when", await step());
  check("From this line waits for a pick and says so", await b.js(`document.querySelector(${q(STEP + " button.from")}).disabled`)
        && await reasonsBeside() && await noneChecked(), "disabled");
  await click(b, `${STEP} .cand input[type=radio]`);
  const fromWhy = await b.js(`document.querySelector(${q(STEP + " button.from")}).nextElementSibling.textContent`);
  check("picking a line enables From this line and names the line", await b.js(`!document.querySelector(${q(STEP + " button.from")}).disabled`)
        && fromWhy.startsWith("Usable from "), fromWhy);
  await arm();
  await answer("pick");
  check("From this line saves and the card moves to the next name", await settled() && await cardWho() === "Pell" && /1 of 2/.test(await kick()),
        `${await cardWho()} ${await kick()} | ${errors.join(" | ")}`);
  check("the decision shows in the table", await groupOf("Wren") === "decided" && !/to decide/.test(await whenOf("Wren")), await whenOf("Wren"));
  check("the save says so", await toastText() === "Saved", await toastText());

  // ---- Pell waits for later lines: off the card and out of every count ----
  await answer("name");
  await answer("box");
  await arm();
  await answer("wait");
  check("waiting saves and the card moves on", await settled() && await cardWho() === "Ferryman", await cardWho());
  check("a waiting name leaves the pill", await pillText() === "1 to decide", await pillText());
  check("the table says Pell waits", await groupOf("Pell") === "waiting" && /waiting for later lines/.test(await whenOf("Pell")), await groupOf("Pell"));
  const link1 = await queueLink();
  check("a waiting name leaves the queue count", link1 === "Names · 1 to decide", link1);

  // ---- the Ferryman: step 2, a save, Back after the save, a changed answer ----
  await load("/names");
  check("the Ferryman's step 1 says why it asks", /from their first line/.test(await why()), await why());
  await answer("name");
  check("an everyday word brings step 2 with its count", await step() === "case" && /1 line/.test(await why()) && await lit() === "no",
        `${await step()} ${await lit()}`);
  await arm();
  await answer("yes");
  check("a changed answer saves and the card comes back at the next step", await settled() && await step() === "box"
        && await b.js("[...document.querySelectorAll('#card .steps li.done')].map(l => l.dataset.step).join()") === "kind,case", await step());
  await click(b, `${STEP} button.back`);
  check("Back after a save shows the saved answer", await step() === "case" && await lit() === "yes", await lit());
  await arm();
  await answer("no");
  check("answering again overwrites it", await settled() && await step() === "box", await step());
  await click(b, `${STEP} button.back`);
  check("the overwritten answer is the saved one", await lit() === "no", await lit());
  await arm();
  await answer("no");
  check("the same answer again moves on without a save", await kept() && await step() === "box", await step());
  await typeInto("#card-box", "the ferryman");
  const keepLabel = await b.js(`document.querySelector(${q(STEP + " button.ans[data-answer=box]")}).textContent`);
  check("the keep button follows the field", keepLabel === "Keep “the ferryman”", keepLabel);
  await arm();
  await press(b, "Enter");
  check("Enter saves the box and the card moves to step 4", await settled() && await step() === "when", await step());
  check("step 4 still picks nothing after the reload", await noneChecked(), "checked");
  await arm();
  await answer("never");
  const cardText = () => b.js("document.getElementById('card').textContent");
  check("Never empties the card", await settled() && /Nothing to decide/.test(await cardText()), await cardText());
  check("the empty card links the waiting names", /1 name waiting for later lines/.test(await cardText()), await cardText());
  check("the pill says nothing to decide", await pillText() === "nothing to decide", await pillText());

  // ---- the table: one Save per open row, with its count of unsaved changes ----
  await click(b, `${row("Wren")} .open-row`);
  const save = `${row("Wren")} button.save-edit`, dirty = `${row("Wren")} .reason.dirty`, wbox = `${row("Wren")} input.box`;
  const labels = await b.js(`[...document.querySelectorAll(${q(row("Wren") + " .fields > .lbl, " + row("Wren") + " .fields > label")})].map(l => l.textContent).join("|")`);
  check("an open row shows every field with its label", labels === "Kind|Before the reveal|Other spellings|Capital only|Usable from", labels);
  check("a clean row's Save is disabled with No changes beside it", await b.js(`document.querySelector(${q(save)}).disabled`)
        && await b.js(`document.querySelector(${q(dirty)}).textContent`) === "No changes", "clean");
  await typeInto(wbox, "Wren, the lamplighter");
  check("an edit counts one change not saved", await b.js(`document.querySelector(${q(dirty)}).textContent`) === "1 change not saved"
        && await b.js(`!document.querySelector(${q(save)}).disabled`)
        && await b.js(`!document.querySelector(${q(row("Wren") + " p.changed")}).hidden`), await b.js(`document.querySelector(${q(dirty)}).textContent`));
  check("every disabled button on the page has its reason beside it", await reasonsBeside(), "reasons");
  await arm();
  await click(b, save);
  check("Save changes saves and reopens the row with the focus", await settled() && await b.js(`document.querySelector(${q(wbox)}).value`) === "Wren, the lamplighter"
        && await b.js("document.activeElement?.closest('article.nrow')?.dataset.speaker === 'Wren'"), await b.js(`document.querySelector(${q(wbox)}).value`));
  await arm();
  await click(b, "#names-undo");
  check("Undo brings the old box back", await settled() && await b.js(`document.querySelector(${q(wbox)}).value`) !== "Wren, the lamplighter",
        await b.js(`document.querySelector(${q(wbox)}).value`));

  // ---- Decide now puts a waiting name back on the card ----
  await click(b, `${row("Pell")} .open-row`);
  await arm();
  await click(b, `${row("Pell")} button.unwait`);
  check("Decide now puts Pell back on the card", await settled() && await cardWho() === "Pell" && await pillText() === "1 to decide",
        `${await cardWho()} ${await pillText()}`);

  // ---- another tab changed the names: the card's save is refused and the card starts again ----
  await arm();
  await answer("name"); // Pell is a name already: no save, on to step 3
  check("the card is at step 3 before the stale save", await kept() && await step() === "box", await step());
  check("the other tab's change is stored", await otherTab("edit", "Wren", { box: "Wren (other tab)", formsText: "" }) === 200, "200");
  await typeInto("#card-box", "Pell (stale page)");
  await arm();
  await answer("box");
  check("a stale card answer reloads and saves nothing", await settled() && /changed in another tab/.test(await toastText()), await toastText());
  check("after a refused answer the card starts again at step 1", await step() === "kind", await step());

  // ---- back to undecided from the table: one change, then the name is on the card ----
  await load("/names");
  await click(b, `${row("Wren")} .open-row`);
  await click(b, `${row("Wren")} button.undecide`);
  check("back to undecided counts as a change", await b.js(`document.querySelector(${q(row("Wren") + " .reason.dirty")}).textContent`) === "1 change not saved", "dirty");
  await arm();
  await click(b, `${row("Wren")} button.save-edit`);
  check("back to undecided puts Wren on the card", await settled() && await groupOf("Wren") === "card" && await cardWho() === "Wren",
        `${await groupOf("Wren")} ${await cardWho()}`);

  // ---- the Needs a look filter and its count agree ----
  await click(b, ".seg button[data-filter='look']");
  const looks = (await b.js(`[...document.querySelectorAll("article.nrow")].filter(a => !a.hidden).map(a => a.dataset.speaker).join()`)).split(",").filter(Boolean);
  const lookN = Number(await b.js(`document.querySelector(".seg button[data-filter='look'] .n").textContent`));
  check("Needs a look lists d1's migrated speakers and its count", ["Ilse", "Bram", "Cass"].every(s => looks.includes(s)) && looks.length === lookN,
        `${looks.join()} / ${lookN}`);

  // ---- at 900 px and 390 px the card comes first, the rail after the work, nothing scrolls sideways (ADR 0084) ----
  for (const width of [900, 390]) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await load("/names");
    const lay = await b.js(`(() => { const w = document.querySelector(".cols .work").getBoundingClientRect(),
      r = document.querySelector(".cols .rail").getBoundingClientRect(), c = document.getElementById("card").getBoundingClientRect(),
      t = document.getElementById("names-list").getBoundingClientRect();
      return { workBottom: Math.round(w.bottom), railTop: Math.round(r.top), cardTop: Math.round(c.top), listTop: Math.round(t.top),
               scrollW: document.documentElement.scrollWidth }; })()`);
    check(`at ${width} px the card comes before the table and the rail after the work`, lay.cardTop < lay.listTop && lay.railTop >= lay.workBottom - 1, JSON.stringify(lay));
    check(`at ${width} px nothing scrolls sideways`, lay.scrollW <= width, String(lay.scrollW));
  }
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

In `review/tools/capture.mjs`, replace the comment line 89 and the `names-open` entry (line 91) with:

```js
    // the first table row opened by its name button, as a person would
    ["names-open", "/names", `(document.querySelector('article.nrow.open') || document.querySelector('article.nrow .open-row')?.click(), document.querySelector('article.nrow.open') !== null)`],
```

- [ ] **Step 7: Run the browser check**

Run: `node review/tools/names-check.mjs`
Expected: `ALL PASS (n)` (one PASS line per check above, 55 or so).

- [ ] **Step 8: Commit**

```bash
git add review/src/fleet_review/app.py review/src/fleet_review/pages.py review/tests/test_names_counts.py review/tests/test_names_app.py review/tests/test_frame.py review/tools/names-check.mjs review/tools/capture.mjs
git commit -m "$(cat <<'EOF'
feat(names): the queue and the rail count the card; the browser check walks it (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 7: Learning log and the spec's and ADR's references (ADR 0088 stays Proposed)

**Files:**
- Modify: `docs/learning-log.md` (append at the end)
- Modify: `docs/superpowers/specs/2026-12-06-names-guided-card-design.md` (header lines 3-20; "Server" and "Client"
  sections)
- Modify: `docs/adr/0088-names-page-guided-card.md` (Decision item 3, Consequences)

Ruling (a) must be written into both: the spec's Non-goals gain "except: a waiting name that talks in a chapter is
written into that chapter's view guarded all chapter (`shown_from: null`) instead of withholding the view (maintainer,
2026-12-06)"; ADR 0088 Decision item 3 gains the same sentence, and its Consequences gain "a chapter no longer waits
for a name the maintainer has marked as waiting; pass 2 runs with that name hidden all chapter".

**Interfaces:**
- Consumes: the numbers the commands in Step 1 print.
- Produces: documentation only; no code.

- [ ] **Step 1: Measure the numbers**

Run each and keep the printed value:
- `uv run --project review pytest review/tests/test_names_waiting.py review/tests/test_names_groups.py review/tests/test_names_card.py review/tests/test_names_table.py review/tests/test_names_counts.py -q` (the "N passed" count of new Python tests)
- `node review/tools/names-check.mjs` (the `ALL PASS (K)` count)
- `uv run --project review pytest review/tests/test_names_app.py -q -k game_sized --durations=1` (GET /names on the
  synthetic 300-speaker, 30,000-line table: the duration line)
- `git log --format=%ad --date=iso main..HEAD` (the first and last commit times: the build time)

- [ ] **Step 2: Append the learning-log entry**

Append to `docs/learning-log.md`, writing the four measured values into the Numbers line:

```markdown
## The names page asks one question at a time (2026-12-06, ADR 0088)

**What was built:** a card at the top of `/names` holds the next name to decide and asks four questions, one at a
time: name or label; also an everyday word (only when another spelling occurs in the loaded script); the box text
before the reveal; from which line. Each answer saves when clicked, and Back reopens the step before. A name can wait
for later lines (`waiting: {"said": n}` on its record row, never in a view) and comes back when the finder has more
said-as-name lines than `n`. Below the card, a table of every name reads as results (before the reveal, usable from)
with one Save per open row and a count of unsaved changes. New record actions: `wait`, `unwait`, `undecide`.

**Why:** the first real session on the page (31 ch1 speakers) needed a walkthrough for nearly every action. The worst
case, More, needed a button that sat behind a question about roles, started disabled, and came with a wrong line
pre-selected.

**What was learned:**
- *A step is not state.* The record cannot tell "answered step 1" from "never asked" (most rows are names already),
  so the card stores nothing: it opens at step 1 and lights each step's current value. A save's reload carries the
  step in sessionStorage once; a refused save drops it.
- *An answer that changes nothing saves nothing.* Posting "A name" for a name would log an empty row and an Undo
  that undoes nothing; the card moves on instead.
- *Count on the server.* The page shows the said-as-name count, but `wait` stores the server's own count, so a stale
  or edited page cannot make a name return early or never.
- *Waiting is a to-do state, not a guard state.* A waiting name is still unset: guarded everywhere, and a chapter
  where it talks still waits for it (ADR 0087). The card and the queue link stop asking; that chapter's file does not.
- *Check the token before acting on a flag.* The mockups flagged the green pill at ~4.4:1, but `--done` has been
  `#386f44` (5.19:1 on paper) since #166; a test now pins every pill at 4.5:1 or better instead of a new colour.

**Numbers:** new Python tests: <the "N passed" value>; browser checks: <K> steps; GET /names on the synthetic
30,000-line table: <duration> s; build time: <first to last commit>; cost $0 (local only).
```

Then replace each `<...>` in the Numbers line with the value from Step 1 (the entry is committed with real numbers
only).

- [ ] **Step 3: Update the spec's references**

In `docs/superpowers/specs/2026-12-06-names-guided-card-design.md`, after the line that begins
`**Spec approved 2026-12-06. Mockups approved 2026-12-06**` (and its paragraph), add:

```markdown
**Implementation plan:** [2026-12-06-names-guided-card.md](../plans/2026-12-06-names-guided-card.md) (its "Choices"
section records where it settled what this spec left open: the `undecide` action, the server-side `said` count, the
step resumed after a save's reload, and a waiting name that talks in a captured chapter still holding that chapter's
view).
```

In the "Server" section, replace the `names.apply` bullet with:

```markdown
- `names.apply`: actions `wait`, `unwait` and `undecide` (the table's "back to undecided"); `waiting` validated as
  `{"said": int >= 0}`, only on undecided name rows; removed on decide/kind-to-role/unwait. `_row_ok` accepts it. The
  change log records `wait`/`unwait`/`undecide` like the others. `/api/names` counts `said` itself
  (`namecands.said_count`); a page's number is ignored.
```

In the "Client" section, replace the first bullet with:

```markdown
- Each step's buttons post one action; the page reloads on the card (as it does after every save) and resumes at the
  next step for the same name. An answer that is already the row's value posts nothing and moves on.
```

- [ ] **Step 4: Update ADR 0088 (status unchanged: Proposed)**

In `docs/adr/0088-names-page-guided-card.md`, Decision item 3, after `(written only when set; views never carry it).`
add ` The server counts \`said\`; the page never sends it.` Under Consequences, replace
`- A new record field (\`waiting\`) and two actions (\`wait\`, \`unwait\`). Records and views without it are byte-identical.`
with:

```markdown
- A new record field (`waiting`) and three actions (`wait`, `unwait`, and `undecide` for the table's "back to
  undecided"; `decide` still refuses "unset"). Records and views without the field are byte-identical.
- A waiting name that talks in a captured chapter still holds that chapter's `names.json` (ADR 0087: an unset name
  that talks there withholds the view), so pass 2 still refuses that chapter while the "Names" link shows no count.
```

- [ ] **Step 5: Commit**

```bash
git add docs/learning-log.md docs/superpowers/specs/2026-12-06-names-guided-card-design.md docs/adr/0088-names-page-guided-card.md
git commit -m "$(cat <<'EOF'
docs(names): learning log and spec references for the guided card (ADR 0088)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

## After the tasks: the commands

Narrow tests, one file at a time while iterating:

```bash
uv run --project review pytest review/tests/test_names_waiting.py -q
uv run --project review pytest review/tests/test_names_groups.py -q
uv run --project review pytest review/tests/test_names_card.py -q
uv run --project review pytest review/tests/test_names_table.py -q
uv run --project review pytest review/tests/test_names_counts.py -q
uv run --project review pytest review/tests/test_names_app.py -q
```

Browser check:

```bash
node review/tools/names-check.mjs
```

Full check, once, at the end:

```bash
bash scripts/check.sh
```
