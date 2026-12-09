# Scene Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A page per movie scene, `/scene/{id}/edit`, where the maintainer fixes a pass 2 answer by hand (from the
model's written answer, from the answer of a failed run, or blank), checked as they type with pass 2's own rules,
and makes it the scene's `pass2.json`; the worker keeps a failed scene's last answer and never overwrites a
hand-made scene.

**Architecture:** The worker (`fleet_worker.pass2`) writes `<scene>/pass2.failed.json` when a scene fails and skips a
`pass2.json` whose `producer` is `"hand"`. The review app gets a module `editor.py` (draft files, Use, Stop using,
Undo, one lock), a module `editcontext.py` (shots, lines, stand-ins beside each entry), two API routes and one page
route; the page's rules are a browser mirror of `pass2rules.validate_answer` (`editor-plan.js`, tested against the
shared golden files) and its DOM lives in `editor.js`. The listening room stops creating and editing drafts and
links to the editor. A compact player pinned to the top under 62rem joins the design inventory (ADR 0101).

**Tech Stack:** Python 3.11+ (FastAPI, pytest, uv), vanilla browser JavaScript (classic scripts, `node:test` via
`review/tools/js-check.mjs`), headless Microsoft Edge over CDP (`review/tools/*.mjs`).

**Spec:** `docs/superpowers/specs/2026-12-09-scene-editor-design.md` (approved 2026-12-09). ADRs:
`docs/adr/0100-scene-editor-and-hand-made-pass2.md`, `docs/adr/0101-compact-pinned-player-on-narrow-screens.md`.
Approved mockup: the maintainer's mockup folder `editor-mockup/index.html` and `critique.md` (outside the repo; the
markup it fixes is restated in Task 8 and Task 9).

---

## Global Constraints

- **No personal or private data in repo files.** No personal information (real name, email, phone), no absolute
  paths into a user profile (use repo-relative paths or environment variables), no dialogue and no `derived` text
  (descriptions, script lines, bible text) from the real game. Character names may be committed (2026-12-05).
  Every test, fixture and demo file uses invented data only. `scripts/check_private.py` (pre-commit) enforces it.
- **No footage, state or secrets** in commits. `pass2.failed.json`, drafts and hand-made files live beside the
  scenes in the data folder (outside the repo) and are never logged: run logs and console lines carry codes, ids and
  numbers only.
- **LF line endings** in every new file. Silence CRLF noise with `git -c core.safecrlf=false ...`; never blanket
  `2>/dev/null` on git, npm or test commands.
- **Tests narrow first, full suites last.** While iterating run only the test file you changed (with
  `set -o pipefail` when piping, and read the tool's own summary line). Full suites, once per task, before the
  commit:
  - `uv run --project worker pytest worker/tests -q`
  - `uv run --project review pytest review/tests -q`
  - the review-js checks CI runs (`bash scripts/check.sh review-js` runs all of them):
    `node review/tools/js-check.mjs` and the browser checks `cleanup-check bible-check names-check design-check
    browser-check chapter-check listen-check pass2-check`, plus the new `editor-check` from Task 9.
    A browser check runs as `node review/tools/<name>.mjs` and needs uv, ffmpeg, Node 22+ and Microsoft Edge.
- **`scripts/check.sh` before every commit**, one run at a time across all builders (it starts demos and Edge;
  two at once collide on ports and folders).
- **Every behaviour change has a test that fails without it.** Each task's first step writes that test and runs it
  red.
- **Commits:** conventional subjects ending in `(ADR 0100)` or `(ADR 0101)`, short bodies, and these trailers:

  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
  ```

- **ADRs 0100 and 0101 stay Proposed.** No task changes their status; the maintainer approves them.
- **Design rules** (`.claude/skills/fleet-design/SKILL.md`): one primary per page; act then confirm (toast with
  Undo, no consequence text under buttons); a disabled control has its reason beside it, linked by
  `aria-describedby`; nothing pre-selected (only a saved answer shows as pressed, marked `data-saved`); work first;
  AA contrast; one meaning said once; calm motion; only what is needed; canonical components only. After any UI
  change: build, delete the page's entries in `styleguide.DRIFT` (the editor is new and has none), run
  `node review/tools/design-check.mjs`.
- **Read interfaces before writing against them.** Every name this plan uses was read from the code on
  2026-12-09; if a signature differs when you start, stop and report it instead of guessing.
- Builders run in separate git worktrees (see Task dependencies); never `git stash` (the stash is shared).

## Review Focus

1. A second Use, then Undo, must restore the hand-made file it replaced, never a stale `pass2.before-hand.json`
   (Task 5: `test_a_second_use_sets_the_first_hand_made_file_aside_and_undo_puts_it_back`).
2. Two tabs: a Save made on an older draft hash is refused with 409 and the file keeps its bytes
   (Task 4: `test_save_with_an_old_hash_is_refused_and_leaves_the_file`).
3. The worker never asks the model for, nor writes, a scene whose `pass2.json` is hand-made, in one call or split,
   and its log line holds no text (Task 2: `test_a_hand_made_scene_is_not_asked_and_not_written`,
   `test_a_split_scene_made_by_hand_is_not_asked`, `test_a_hand_made_pass2_is_skipped_and_logged_as_hand`).
4. A failed answer that was not JSON still leaves a usable failed file (empty texts), and `problems` holds ids and
   codes only (Task 1: `test_a_not_json_failure_keeps_empty_entries`,
   `test_a_failed_scene_keeps_its_last_answer_beside_the_scene`).
5. The page and the server agree on what blocks Use: a silent entry without importance blocks it, a text over its
   cap does not (Task 5: `test_use_refuses_a_silent_entry_without_importance`,
   `test_a_text_over_its_cap_still_becomes_pass2_and_is_flagged`; Task 7: the golden-file loop and
   `editor: the primary follows the state`).

## File Structure

Worker (`worker/src/fleet_worker/pass2/`):
- `run.py` (modify): `FAILED`, `FAILED_SCHEMA`, `HAND`, `Outcome.answer`/`Outcome.problems`, `lenient_entries`,
  `problem_ids`, `failed_doc`, `keep_failed`, `drop_failed`, `hand_made`; failure keeps the answer, success drops it.
- `window.py` (modify): `run_split` keeps the failed answer (passed calls plus the failing call), drops it on
  success, returns `hand` first.
- `cli.py` (modify): `_run` reports a hand-made scene as `hand` before building it.
- Tests: `worker/tests/test_pass2_run.py`, `test_pass2_window.py`, `test_pass2_cli_windows.py` (modify).

Review app (`review/src/fleet_review/`):
- `pass2rules.py` (modify): `is_hand`, `answer_flags` (mirror of the worker's).
- `listen.py` (modify): draft and machine keys accept `started_from`, `checks`, `producer`, `based_on`;
  `apply_texts` removed (Task 10).
- `pass2review.py`, `export.py`, `pass2page.py` (modify): a hand-made file needs no model trust; the page says
  "Made by hand in the scene editor."
- `editor.py` (create): the editor's files and actions.
- `editcontext.py` (create): shots, lines and stand-ins for the page.
- `app.py` (modify): `/scene/{scene}/edit`, `GET|POST /api/scene/{scene}/edit`; `POST /api/scene/{scene}/draft`
  removed (Task 10).
- `pages.py` (modify): `editor_page`, `editor_not_movie`, `EDITOR_SCRIPTS`, assets; listening room link and empty
  state (Task 10).
- `styleguide.py` (modify): the compact pinned player row.
- `demo.py` (modify): an invented `d1-s001/pass2.failed.json`.
- `static/editor-plan.js`, `static/editor.js` (create); `static/review.css` (modify);
  `static/listen-panel.js` (modify, Task 10).
- Tests: `review/tests/test_hand_made.py`, `test_editor.py`, `test_editcontext.py` (create); `test_pages.py`,
  `test_styleguide.py`, `test_listen.py`, `test_demo.py` (modify).
- Tools: `review/tools/js-check.mjs`, `design-check.mjs`, `listen-check.mjs` (modify); `editor-check.mjs` (create);
  `scripts/check.sh` (modify: one more check name).

Docs: `docs/learning-log.md` (Task 11).

## Task dependencies

Each task is one builder in its own worktree, merged in this order. Tasks in one wave touch disjoint files or
disjoint hunks of `app.py`, so they run concurrently; `scripts/check.sh` still runs one at a time.

| Wave | Tasks (run in parallel) | Waits for |
|---|---|---|
| 1 | T1 worker failed file; T3 review hand-made documents; T7 `editor-plan.js`; T8 page shell, CSS, inventory | nothing |
| 2 | T2 worker skips hand-made; T4 editor drafts and API; T10 listening room | T2 after T1; T4 and T10 after T3 |
| 3 | T5 Use, Stop using, Undo; T6 editor context | T4 |
| 4 | T9 page script, demo, browser checks | T4, T5, T6, T7, T8 |
| 5 | T11 full verification and learning log | all |

`app.py` hunks: T8 adds the HTML route after `listen_page`'s route; T4 appends the API routes at the end of
`create_app` (after `/api/chapter/{chapter}/runs`); T10 deletes the `/api/scene/{scene}/draft` route; T6 changes
one line in T4's GET route.

---

## Task 1: The worker keeps a failed scene's last answer

**Files:**
- Modify: `worker/src/fleet_worker/pass2/run.py`
- Modify: `worker/src/fleet_worker/pass2/window.py`
- Test: `worker/tests/test_pass2_run.py`, `worker/tests/test_pass2_window.py`

**Interfaces:**
- Consumes: `rules.PROPOSES`, `rules.IMPORTANCE`, `run._entry_of`, `run._write_atomic`, `bundle.cache_key`.
- Produces (Task 4 reads the file; Task 2 extends `run.py`):
  - `run.FAILED = "pass2.failed.json"`, `run.FAILED_SCHEMA = "pass2-failed-v1"`
  - `run.lenient_entries(skeleton: list[dict], answer: dict | None) -> list[dict]`
  - `run.problem_ids(problems: list[dict], answer: dict | None, ids: set[str]) -> list[dict]` (`[{"id", "code"}]`)
  - `run.failed_doc(inp, key, model, version, entries, problems) -> dict`
  - `run.keep_failed(out_path: Path, doc: dict) -> None`, `run.drop_failed(out_path: Path) -> None`
  - `Outcome.answer` and `Outcome.problems` (keyword, `repr=False`, `compare=False`): a split call's last answer
    and its `[{id, code}]`.
  - The file: `{"schema": "pass2-failed-v1", "scene", "kind", "key", "prompt_version", "model", "entries":
    [skeleton fields + brief, full, importance where proposed], "problems": [{"id": str | null, "code": str}]}`.

- [ ] **Step 1: Write the failing tests**

Append to `worker/tests/test_pass2_run.py`:

```python
def test_a_failed_scene_keeps_its_last_answer_beside_the_scene(inp, tmp_path):
    # ADR 0100: the scene editor starts from the answer pass 2 could not write
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    ask, _ = _asker(first, {"entries": [first["entries"][0]]})
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "failed" and not out.exists()
    doc = json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8"))
    assert (doc["schema"], doc["scene"], doc["kind"], doc["model"], doc["prompt_version"]) == (
        "pass2-failed-v1", inp.scene, inp.kind, "m:1", run.PROMPT,
    )  # fmt: skip
    assert doc["key"] == bundle.cache_key(inp, "d" * 64, run.PROMPT)
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    assert doc["entries"][0]["brief"] == "Ilse waits."
    assert all({"type", "seq", "shots", "brief", "full"} <= set(e) for e in doc["entries"])
    assert {"id": inp.skeleton[0]["id"], "code": "name"} in doc["problems"]
    assert all(set(p) == {"id", "code"} for p in doc["problems"])
    assert "Ilse" not in json.dumps(doc["problems"]) and "Ilse" not in repr(got)


def test_a_not_json_failure_keeps_empty_entries(inp, tmp_path):
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out)
    doc = json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8"))
    assert got.status == "failed"
    assert all(e["brief"] == "" and e["full"] == "" for e in doc["entries"])
    assert all(e["importance"] is None for e in doc["entries"] if e["type"] in ("box", "silent"))
    assert doc["problems"] == [{"id": None, "code": "json"}]


def test_the_next_failure_replaces_the_failed_file(inp, tmp_path):
    out = tmp_path / "pass2.json"
    run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out)
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    ask, _ = _asker(first, {"entries": [first["entries"][0]]})
    run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    doc = json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8"))
    assert doc["entries"][0]["brief"] == "Ilse waits."


def test_a_written_scene_deletes_an_old_failed_file(inp, tmp_path):
    out = tmp_path / "pass2.json"
    (tmp_path / run.FAILED).write_text("{}", encoding="utf-8")
    got = run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and not (tmp_path / run.FAILED).exists()


def test_lenient_entries_never_raises_on_a_bad_answer(inp):
    for bad in (None, [], {"entries": "x"}, {"entries": [1, {"id": 3}, {"id": "nope"}]}):
        got = run.lenient_entries(inp.skeleton, bad)
        assert [e["id"] for e in got] == [e["id"] for e in inp.skeleton]
        assert all(e["brief"] == "" and e["full"] == "" for e in got)
```

Append to `worker/tests/test_pass2_window.py`:

```python
def test_a_failed_window_keeps_the_passed_entries_and_the_failing_answer(inp, tmp_path):
    # ADR 0100: a split scene's failed file holds every passed call's entries and the failing call's last answer
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    calls = []

    def ask(b, note):
        calls.append(1)
        a = answer_for(b)
        if len(calls) >= 3:  # window 2 and its repair: an unknown field is a hard problem
            a["entries"][0]["brief"] = "A lantern swings."
            a["entries"][0]["colour"] = "red"
        return a

    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "failed" and not out.exists()
    doc = json.loads((out.parent / "pass2.failed.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "pass2-failed-v1" and doc["prompt_version"] == config.WINDOW_PROMPT
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    briefs = [e["brief"] for e in doc["entries"]]
    assert "A lantern swings." in briefs and "A courier waits." in briefs
    assert {"field"} <= {p["code"] for p in doc["problems"]}
    assert all(set(p) == {"id", "code"} for p in doc["problems"])


def test_a_written_split_scene_deletes_an_old_failed_file(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    (out.parent / "pass2.failed.json").write_text("{}", encoding="utf-8")
    got = window.run_split(
        inp, lambda b, n: answer_for(b), "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "written" and not (out.parent / "pass2.failed.json").exists()
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_run.py worker/tests/test_pass2_window.py -q -k "failed_file or failed_scene or not_json_failure or lenient or failed_window"`
Expected: FAIL (`AttributeError: module ... has no attribute 'FAILED'` / `'lenient_entries'`, and no
`pass2.failed.json`).

- [ ] **Step 3: Implement in `run.py`**

Change the dataclass import and the rules import at the top of `run.py`:

```python
from dataclasses import dataclass, field
```

```python
from .rules import IMPORTANCE, PROPOSES, run_in, script_runs, validate_answer
```

Below `SOFT = ...` add:

```python
FAILED = "pass2.failed.json"  # a failed scene's last answer, for the scene editor (ADR 0100); never logged
FAILED_SCHEMA = "pass2-failed-v1"
```

Add two fields at the end of `Outcome` (after `entries_missing_reasked`):

```python
    # a split call's last answer and its [{id, code}] (ADR 0100): run_split writes them to the failed file. Never in a
    # repr or a log: the answer holds derived text
    answer: dict | None = field(default=None, repr=False, compare=False)
    problems: list[dict] | None = field(default=None, repr=False, compare=False)
```

Add after `answer_flags` (before `_write_atomic`):

```python
def lenient_entries(skeleton: list[dict], answer: dict | None) -> list[dict]:
    """The skeleton with whatever the answer gave each entry (ADR 0100): brief and full when they are strings (else
    empty), importance where the type proposes one and the value is known (else None). Never raises on a bad
    answer: a failed answer is kept as far as it goes."""
    got: dict[str, dict] = {}
    if isinstance(answer, dict) and isinstance(answer.get("entries"), list):
        for e in answer["entries"]:
            if isinstance(e, dict) and isinstance(e.get("id"), str):
                got.setdefault(e["id"], e)
    out = []
    for s in skeleton:
        a = got.get(s["id"], {})
        m = dict(s)
        for k in ("brief", "full"):
            m[k] = a[k].strip() if isinstance(a.get(k), str) else ""
        if s["type"] in PROPOSES:
            m["importance"] = a.get("importance") if a.get("importance") in IMPORTANCE else None
        out.append(m)
    return out


def problem_ids(problems: list[dict], answer: dict | None, ids: set[str]) -> list[dict]:
    """[{id, code}] for the failed file: the skeleton entry each problem belongs to (None for the whole answer or an
    entry the skeleton does not hold), once each. Never a message: messages may name characters, and the editor
    checks the texts again itself."""
    out: list[dict] = []
    for p in problems:
        try:
            eid = _entry_of(p, answer, ids)
        except (
            IndexError,
            KeyError,
            TypeError,
        ):  # a path into an answer that is not {entries: [...]}
            eid = None
        row = {"id": eid if eid in ids else None, "code": p["code"]}
        if row not in out:
            out.append(row)
    return out


def failed_doc(inp: SceneInput, key: str, model: str, version: str, entries: list[dict],
               problems: list[dict]) -> dict:  # fmt: skip
    return {"schema": FAILED_SCHEMA, "scene": inp.scene, "kind": inp.kind, "key": key, "prompt_version": version,
            "model": model, "entries": entries, "problems": problems}  # fmt: skip


def keep_failed(out_path: Path, doc: dict) -> None:
    """Beside pass2.json, atomically; the next failure replaces it (ADR 0100)."""
    _write_atomic(out_path.with_name(FAILED), doc)


def drop_failed(out_path: Path) -> None:
    """A written scene has no failed answer any more."""
    out_path.with_name(FAILED).unlink(missing_ok=True)
```

In `_single_call`, track the last answer that parsed. Replace

```python
    answer = ask(inp.bundle, "")
    problems = check(answer, inp.skeleton)
```

with

```python
    answer = ask(inp.bundle, "")
    last = answer  # the last answer that parsed: what the failed file keeps (ADR 0100)
    problems = check(answer, inp.skeleton)
```

In the whole-scene re-ask branch replace

```python
            answer = ask(inp.bundle, note)
            problems = check(answer, inp.skeleton)
            asked, returned = len(inp.skeleton), _count(answer)
```

with

```python
            answer = ask(inp.bundle, note)
            last = answer if answer is not None else last
            problems = check(answer, inp.skeleton)
            asked, returned = len(inp.skeleton), _count(answer)
```

After the joined answer is built, replace

```python
                answer = {"entries": sorted([*kept.values(), *got], key=lambda e: order[e["id"]])}
                problems = check(answer, inp.skeleton)
```

with

```python
                answer = {"entries": sorted([*kept.values(), *got], key=lambda e: order[e["id"]])}
                last = answer
                problems = check(answer, inp.skeleton)
```

Replace the failure return and the success write at the end of `_single_call`:

```python
    hard = [p for p in problems if p["code"] not in SOFT]
    if hard:
        keep_failed(out_path, failed_doc(inp, key, model, version, lenient_entries(inp.skeleton, last),
                                         problem_ids(hard, answer, set(order))))  # fmt: skip
        return Outcome(inp.scene, "failed", f"invalid after repair: {sorted({p['code'] for p in hard})}", first,
                       entries_asked=asked, entries_returned=returned, swapped=swaps[0],
                       entries_missing_reasked=reasked)  # fmt: skip
    entries = merge_entries(inp.skeleton, answer)
    doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)
    _write_atomic(out_path, doc)
    drop_failed(out_path)
```

(the `return Outcome(inp.scene, "written", ...)` line after it stays).

In `run_scene`'s partial branch, track the last parsed answer and hand it back on failure. Replace

```python
    note, first, problems, answer, swaps = "", [], [], None, 0
```

with

```python
    note, first, problems, answer, swaps, last = "", [], [], None, 0, None
```

and right after `swaps += n` add

```python
        last = answer if answer is not None else last
```

and replace the partial failure return with

```python
    if hard:
        return Outcome(
            inp.scene,
            "failed",
            f"invalid after repair: {sorted({p['code'] for p in hard})}",
            first,
            swapped=swaps,
            answer=last,
            problems=problem_ids(hard, answer, {e["id"] for e in inp.skeleton}),
        )
```

(A partial call writes no failed file: `run_split` writes one for the whole scene.)

- [ ] **Step 4: Implement in `window.py`**

In `run_split`, replace the `if got is None:` block with:

```python
        if got is None:
            if out.status == "failed":  # ADR 0100: passed calls plus the failing call's last answer
                done = {e["id"]: e for e in written}
                done |= {e["id"]: e for e in runner.lenient_entries(skeleton, out.answer)}
                rest = runner.lenient_entries(inp.skeleton, None)
                entries = [done.get(e["id"], e) for e in rest]
                runner.keep_failed(out_path, runner.failed_doc(
                    inp, key, model, config.WINDOW_PROMPT, entries, out.problems or []))  # fmt: skip
            return runner.Outcome(
                inp.scene,
                "failed",
                f"{name}: {out.detail}",
                sorted(first),
                n,
                name,
                swapped=swapped,
            )
```

Replace the joined failure block with:

```python
    if hard:
        ids = {e["id"] for e in inp.skeleton}
        bad = [p for p in problems if p["code"] not in runner.SOFT]
        runner.keep_failed(out_path, runner.failed_doc(
            inp, key, model, config.WINDOW_PROMPT, runner.lenient_entries(inp.skeleton, answer),
            runner.problem_ids(bad, answer, ids)))  # fmt: skip
        return runner.Outcome(
            inp.scene, "failed", f"joined: {hard}", sorted(first), n, "joined", swapped=swapped
        )
```

After `runner._write_atomic(out_path, doc)` add:

```python
    runner.drop_failed(out_path)
```

- [ ] **Step 5: Run the tests to see them pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_run.py worker/tests/test_pass2_window.py -q`
Expected: PASS (all tests in both files, the old ones included).

- [ ] **Step 6: Full worker suite, check, commit**

Run: `uv run --project worker pytest worker/tests -q` (expect PASS), then `bash scripts/check.sh` (expect every stage
OK), then:

```bash
git add worker/src/fleet_worker/pass2/run.py worker/src/fleet_worker/pass2/window.py worker/tests/test_pass2_run.py worker/tests/test_pass2_window.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(pass2): keep a failed scene's last answer for the scene editor (ADR 0100)

pass2.failed.json beside the scene: the merged entries and [{id, code}] only; replaced by the next
failure, deleted when the scene is written. A split scene keeps its passed calls' entries.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 2: The worker never overwrites a hand-made scene

**Files:**
- Modify: `worker/src/fleet_worker/pass2/run.py`, `worker/src/fleet_worker/pass2/window.py`,
  `worker/src/fleet_worker/pass2/cli.py`
- Test: `worker/tests/test_pass2_run.py`, `worker/tests/test_pass2_window.py`,
  `worker/tests/test_pass2_cli_windows.py`

**Interfaces:**
- Consumes: Task 1's `run.py`.
- Produces: `run.HAND = "made by hand"`, `run.hand_made(path: Path) -> bool`; outcome status `"hand"`; run-log
  `status: "hand"`.

- [ ] **Step 1: Write the failing tests**

Append to `worker/tests/test_pass2_run.py`:

```python
HAND_DOC = {
    "schema": "pass2-v2",
    "scene": "ch1-s002",
    "kind": "evt",
    "producer": "hand",
    "entries": [],
}


def test_a_hand_made_scene_is_not_asked_and_not_written(inp, tmp_path):
    # ADR 0100: the scene editor's pass2.json is the scene's until the maintainer stops using it
    out = tmp_path / "pass2.json"
    raw = json.dumps(HAND_DOC).encode()
    out.write_bytes(raw)
    calls = []
    got = run.run_scene(
        inp, lambda b, n: calls.append(1) or good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out
    )
    assert (
        (got.status, got.detail) == ("hand", run.HAND) and calls == [] and out.read_bytes() == raw
    )


def test_an_unreadable_pass2_is_not_hand_made(tmp_path):
    p = tmp_path / "pass2.json"
    assert run.hand_made(p) is False
    p.write_text("{not json", encoding="utf-8")
    assert run.hand_made(p) is False
    p.write_text(json.dumps({**HAND_DOC, "producer": "fleet-pass2"}), encoding="utf-8")
    assert run.hand_made(p) is False
```

Append to `worker/tests/test_pass2_window.py`:

```python
def test_a_split_scene_made_by_hand_is_not_asked(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    raw = json.dumps({"schema": "pass2-v2", "producer": "hand", "entries": []}).encode()
    out.write_bytes(raw)
    calls = []
    got = window.run_split(
        inp, lambda b, n: calls.append(1) or answer_for(b), "m:1", "d" * 64, CFG, 15.0, out,
        budget=small(inp),
    )  # fmt: skip
    assert got.status == "hand" and calls == [] and out.read_bytes() == raw
    assert not (out.parent / "pass2.windows").exists()
```

Append to `worker/tests/test_pass2_cli_windows.py`:

```python
def test_a_hand_made_pass2_is_skipped_and_logged_as_hand(tmp_path, run_env, capsys):
    path = tmp_path / "data" / "ch1-s002" / "pass2.json"
    raw = json.dumps({"schema": "pass2-v2", "producer": "hand", "entries": []}).encode()
    path.write_bytes(raw)
    assert cli.main(_args(tmp_path)) == 0
    assert run_env == [] and path.read_bytes() == raw
    log = _last_log(tmp_path)
    assert (log["scene"], log["status"], log["first_codes"]) == ("ch1-s002", "hand", [])
    assert "ch1-s002: hand made by hand" in capsys.readouterr().out
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_run.py worker/tests/test_pass2_window.py worker/tests/test_pass2_cli_windows.py -q -k "hand"`
Expected: FAIL (`AttributeError: ... 'HAND'`, and the model is asked).

- [ ] **Step 3: Implement**

In `run.py`, below `FAILED_SCHEMA` add:

```python
HAND = "made by hand"  # the outcome detail of a scene the scene editor made (ADR 0100)


def hand_made(path: Path) -> bool:
    """Whether pass2.json was made in the scene editor (ADR 0100): the run never asks for it nor touches it. A file
    that does not parse is not hand-made (a good answer replaces it, as before)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("producer") == "hand"
```

`hand_made` sits below the module constants and above `Outcome`; it uses only `json` and `Path`, already imported.

In `run_scene`, make the first statement (before `key = cache_key(...)`):

```python
    if hand_made(out_path):
        return Outcome(inp.scene, "hand", HAND, [])
```

In `window.run_split`, make the first statement (before `check_skeleton(...)`):

```python
    if runner.hand_made(out_path):
        return runner.Outcome(inp.scene, "hand", runner.HAND, [])
```

In `cli.py` `_run`, replace the loop head up to the `if isinstance(inp, Skip):` line, so a hand-made scene is
reported before it is built:

```python
    for name in [s["scene"] for s in ch.scenes] + ch.leftovers:
        if a.scene and name not in a.scene:
            continue
        seconds[0], ctx[0] = 0.0, 0
        version = runner.PROMPT
        path = a.data / name / "pass2.json"
        if name not in ch.leftovers and runner.hand_made(path):
            # ADR 0100: the scene editor's file stays; no bundle, no call, no cache check
            out = runner.Outcome(name, "hand", runner.HAND, [])
            print(f"{out.scene}: {out.status} {out.detail}")
        else:
            inp = (
                Skip(name, "a leftover scene (ADR 0090): pass 2 does not describe leftovers yet")
                if name in ch.leftovers
                else build_scene(ch, a.data, name, cfg, cps)
            )
            if isinstance(inp, Skip):
                print(f"{inp.scene}: skipped: {inp.reason}")
                out = runner.Outcome(inp.scene, "skipped", "", [])
            else:
                try:
                    if bundle_mod.num_ctx_for(runner.PROMPT, inp.bundle) is None:
                        # ADR 0099: too big for one call, so it runs as windows
                        version = config.WINDOW_PROMPT
                        out = window.run_split(
                            inp, make_ask(version), model, digest, cfg, cps, path,
                            budget=config.WINDOW_BUDGET,
                        )  # fmt: skip
                    else:
                        out = runner.run_scene(inp, make_ask(version), model, digest, cfg, cps, path)
                except JobFailed as e:
                    out = runner.Outcome(name, "failed", f"model: {e.reason}", [])
                failed += out.status == "failed"
                print(f"{out.scene}: {out.status} {out.detail} ({seconds[0]:.0f} s)")
```

The log block after it (`log = a.data / "review" / "pass2-runs.jsonl"` ...) stays as it is, at the loop's
indentation, so a hand-made scene logs `status: "hand"` with no text.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_run.py worker/tests/test_pass2_window.py worker/tests/test_pass2_cli_windows.py -q`
Expected: PASS.

- [ ] **Step 5: Full worker suite, check, commit**

Run: `uv run --project worker pytest worker/tests -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add worker/src/fleet_worker/pass2/run.py worker/src/fleet_worker/pass2/window.py worker/src/fleet_worker/pass2/cli.py worker/tests/test_pass2_run.py worker/tests/test_pass2_window.py worker/tests/test_pass2_cli_windows.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(pass2): never ask for or overwrite a hand-made pass2.json (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 3: The review app loads, reviews and exports a hand-made pass2.json

**Files:**
- Modify: `review/src/fleet_review/pass2rules.py`, `review/src/fleet_review/listen.py`,
  `review/src/fleet_review/pass2review.py`, `review/src/fleet_review/export.py`,
  `review/src/fleet_review/pass2page.py`
- Create test: `review/tests/test_hand_made.py`

**Interfaces:**
- Consumes: `listen.V2_DOC_KEYS`, `listen.V2_MACHINE_KEYS`, `pass2review.queue_items`, `export._scene_card_for`.
- Produces (Tasks 4 and 5 use them):
  - `pass2rules.is_hand(doc) -> bool`
  - `pass2rules.answer_flags(entries: list[dict], cps: float, margin: float) -> list[dict]` (same output as the
    worker's `run.answer_flags`)
  - `listen.V2_DOC_KEYS` also allows `started_from` and `checks`; `listen.V2_MACHINE_KEYS` also allows
    `producer`, `based_on`, `started_from`.

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_hand_made.py`:

```python
"""A hand-made pass2.json (ADR 0100) loads, is reviewed and exports like a model answer. Invented text only."""

import hashlib
import json

import pytest
from fleet_review import export, listen, pass2review, pass2rules
from fleet_review.sources import load_scenes

CHECKS = {"guarded": [], "shown": {}, "script": [], "literals": [], "marks": [], "exact": []}
ENTRIES = [
    {"id": "orientation", "seq": 1, "type": "orientation", "importance": "essential", "shots": [1],
     "brief": "Morning.", "full": "Morning in a square."},
    {"id": "box:demo_002:3", "seq": 2, "type": "box", "event": "demo_002", "order": 3, "shots": [2],
     "importance": "detail", "brief": "A satchel.", "full": "A satchel on the cobbles."},
]  # fmt: skip
HAND = {
    "schema": "pass2-v2", "scene": "ch1-s002", "kind": "evt", "producer": "hand", "key": None, "model": None,
    "model_digest": None, "prompt_version": None, "based_on": "0" * 64, "started_from": "blank", "flags": [],
    "checks": CHECKS, "entries": ENTRIES,
}  # fmt: skip
IMPORTANCE = "The importance of this scene's lines is not confirmed yet."
TEXTS_WAIT = "The pass 2 texts are waiting for you."


@pytest.fixture
def hand(data):
    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(HAND), encoding="utf-8")
    return d


def test_a_hand_made_pass2_loads_as_pass2_output(hand):
    doc, sha = listen.load_machine(hand)
    assert doc["producer"] == "hand" and doc["based_on"] == "0" * 64 and len(sha) == 64


def test_a_draft_may_carry_its_origin_and_its_checks(tmp_path):
    p = tmp_path / "pass2-draft.json"
    draft = {"schema": "pass2-v2", "scene": "ch1-s002", "kind": "evt", "producer": "hand",
             "started_from": "model", "checks": CHECKS, "snap_t": 1.0, "flags": [], "entries": ENTRIES}  # fmt: skip
    p.write_text(json.dumps(draft), encoding="utf-8")
    assert listen.load_doc(p, machine=False)["started_from"] == "model"


def test_the_pass2_page_says_made_by_hand_never_model_none(hand, client):
    html = client.get("/scene/ch1-s002/pass2").text
    assert "Made by hand in the scene editor." in html and "Model None" not in html


def test_a_hand_made_file_asks_for_its_texts_but_not_for_importance(hand, data, store):
    reasons = {i.reason for i in pass2review.queue_items(data, load_scenes(data), store)}
    assert TEXTS_WAIT in reasons and IMPORTANCE not in reasons


def test_a_reviewed_hand_made_file_exports_its_scene_card(hand, data, store):
    sha = hashlib.sha256((hand / "pass2.json").read_bytes()).hexdigest()
    texts = {"entries": [
        {"id": e["id"], "brief": e["brief"], "full": e["full"]}
        | ({"importance": e["importance"]} if e["type"] in pass2rules.PROPOSES else {})
        for e in ENTRIES
    ]}  # fmt: skip
    store.add("ch1-s002", pass2review.TEXTS, "confirm", texts, based_on=sha)
    card = export._scene_card_for(data, "ch1-s002", store)
    assert isinstance(card, dict), card


def test_answer_flags_mirror_the_workers():
    entries = [
        {
            "id": "silent:1",
            "type": "silent",
            "room": 1.0,
            "importance": "essential",
            "brief": "x" * 30,
        },
        {
            "id": "silent:2",
            "type": "silent",
            "room": 1.0,
            "importance": "detail",
            "brief": "y" * 30,
        },
        {"id": "silent:3", "type": "silent", "room": 9.0, "importance": "detail", "brief": "short"},
        {"id": "card", "type": "card", "brief": "z" * 300},
    ]
    assert pass2rules.answer_flags(entries, 15.0, 0.5) == [
        {"flag": "pause-needed",
         "reasons": ["silent:1: the brief needs 2.0 s; the room is 1.0 s less a 0.5 s margin"]},
        {"flag": "gap-overflow",
         "reasons": ["silent:2: the brief needs 2.0 s; the room is 1.0 s less a 0.5 s margin"]},
    ]  # fmt: skip


def test_is_hand():
    assert pass2rules.is_hand(HAND) and not pass2rules.is_hand({**HAND, "producer": "fleet-pass2"})
    assert not pass2rules.is_hand(None) and not pass2rules.is_hand([])
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project review pytest review/tests/test_hand_made.py -q`
Expected: FAIL (`unknown keys: based_on, producer, started_from` from `load_machine`; no `is_hand` or
`answer_flags`; "Model None" on the page; the importance reason present; the export says "importance not
confirmed").

- [ ] **Step 3: Implement**

`pass2rules.py`, after `IMPORTANCE = ...` (line 448) add:

```python
def is_hand(doc) -> bool:
    """A pass2.json made in the scene editor (ADR 0100): no model made it, so no model trust applies."""
    return isinstance(doc, dict) and doc.get("producer") == "hand"


def answer_flags(entries: list[dict], cps: float, margin: float) -> list[dict]:
    """The worker's run.answer_flags, for the scene editor's hand-made pass2.json (ADR 0100): pause-needed for an
    essential silent brief longer than its room less the margin, gap-overflow for the same in detail. Rank, never
    block."""
    pause, over = [], []
    for e in entries:
        if e["type"] != "silent" or not e.get("brief"):
            continue
        need = len(e["brief"]) / cps
        if need > e["room"] - margin:
            (pause if e.get("importance") == "essential" else over).append(
                f"{e['id']}: the brief needs {need:.1f} s; the room is {e['room']:.1f} s less a {margin:g} s margin"
            )
    return ([{"flag": "pause-needed", "reasons": pause}] if pause else []) + (
        [{"flag": "gap-overflow", "reasons": over}] if over else [])  # fmt: skip
```

`listen.py` lines 79-99: add `"started_from"` and `"checks"` to `V2_DOC_KEYS`, and keep `producer` on machine
documents:

```python
V2_DOC_KEYS = {
    "schema",
    "scene",
    "kind",
    "producer",
    "migrated_from",
    "snap_t",
    "flags",
    "entries",
    "firstLineAt",
    "started_from",  # the scene editor's draft: model, failed or blank (ADR 0100)
    "checks",  # a draft started from the model carries the model's checks (ADR 0100)
}
V2_MACHINE_KEYS = V2_DOC_KEYS - {"migrated_from", "snap_t"} | {
    "key",
    "model",
    "model_digest",
    "prompt_version",
    "names_sha256",
    "bible_sha256",
    "checks",
    "windows",  # a split scene's window count (ADR 0099)
    "based_on",  # a hand-made pass2.json: the draft's hash (ADR 0100); producer is "hand"
}
```

`pass2review.py` `queue_items`: replace

```python
        trusted = trust.get((doc["model"], doc["prompt_version"]), agreement([])).trusted
```

with

```python
# a hand-made file's importance was set by a person (ADR 0100): no model to trust
trusted = (
    pass2rules.is_hand(doc)
    or trust.get((doc["model"], doc["prompt_version"]), agreement([])).trusted
)
```

`export.py` `_scene_card_for`: replace

```python
        trusted = (
            pass2review.agreement_by_model(store, refs)
            .get((doc["model"], doc["prompt_version"]), pass2review.agreement([]))
            .trusted
        )
```

with

```python
        trusted = pass2rules.is_hand(doc) or (  # ADR 0100: a person set a hand-made file's importance
            pass2review.agreement_by_model(store, refs)
            .get((doc["model"], doc["prompt_version"]), pass2review.agreement([]))
            .trusted
        )
```

`pass2page.py` (the `about` fold, line 217-219): replace

```python
    about = fold("About this draft", "".join(
        f"<p>{esc(x)}</p>" for x in [f"Model {doc['model']}, prompt {doc['prompt_version']}."] + (flags or ["No flags."])
    ))  # fmt: skip
```

with

```python
made = ("Made by hand in the scene editor." if pass2rules.is_hand(doc)  # ADR 0100
        else f"Model {doc['model']}, prompt {doc['prompt_version']}.")  # fmt: skip
about = fold(
    "About this draft", "".join(f"<p>{esc(x)}</p>" for x in [made] + (flags or ["No flags."]))
)
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --project review pytest review/tests/test_hand_made.py review/tests/test_pass2review.py review/tests/test_listen.py -q`
Expected: PASS.

- [ ] **Step 5: Full review suite, check, commit**

Run: `uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add review/src/fleet_review/pass2rules.py review/src/fleet_review/listen.py review/src/fleet_review/pass2review.py review/src/fleet_review/export.py review/src/fleet_review/pass2page.py review/tests/test_hand_made.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): load, review and export a hand-made pass2.json (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 4: The editor's drafts: start and save, behind its API

**Files:**
- Create: `review/src/fleet_review/editor.py`
- Modify: `review/src/fleet_review/app.py` (import `editor`; routes appended at the end of `create_app`)
- Create test: `review/tests/test_editor.py`

**Interfaces:**
- Consumes: `listen.Context`, `listen.DRAFT`, `listen.MACHINE`, `listen.MIGRATE_HINT`, `listen.is_v2`,
  `listen._v2_problem`, `listen.V2_DOC_KEYS`, `listen.load_machine`, `listen.blank_draft_v2`, `listen.NotReady`,
  `listen.checks_v2`, `listen.apply_entries`, `listen.write_json_atomic`, `listen.load_config`, `listen.read_rate`,
  `pass2rules.validate_answer`, `pass2rules.is_hand` (Task 3), `pass2rules.SCAFFOLDING_RAW`,
  `pass2rules.ALLOWED_TOKENS`, `pass2rules.speech_cps`, `media.snap`; in `app.py` the closures `room(scene)` and
  `view_of(scene)`.
- Produces (Tasks 5, 6, 9 use them):
  - `editor.FAILED`, `editor.FAILED_SCHEMA`, `editor.BEFORE = "pass2.before-hand.json"`,
    `editor.ASIDE = "pass2.hand.json"`, `editor.LOCK`, `editor.CHANGED`, `editor.NOT_MOVIE`
  - `class editor.EditError(Exception)` with `.status: int`
  - `editor.read_draft(scene_dir) -> (dict | None, str | None)`, `editor.read_failed(scene_dir) -> dict | None`,
    `editor.sha_of(path) -> str | None`, `editor.skeleton_of(doc)`, `editor.answer_of(doc)`,
    `editor.create(ctx, cfg, cps, origin)`, `editor.save(ctx, cfg, base, entries) -> list[dict]`,
    `editor.payload(ctx, cfg, cps) -> dict`, `editor.act(ctx, cfg, cps, body) -> dict`, `editor.ACTIONS`
  - `GET /api/scene/{scene}/edit` → the payload; `POST /api/scene/{scene}/edit` with
    `{"action": "start", "from": "model"|"failed"|"blank"}` or `{"action": "save", "base": sha, "entries": [...]}`
    → the payload plus `"result"`. An in-engine scene answers 404 with `editor.NOT_MOVIE`.
  - Payload keys: `scene {id, chapter, kind, start, end, clip_start}`, `draft`, `draft_sha`, `draft_error`,
    `sources {model, failed}`, `hand`, `in_use`, `checks` (a `Checks` as a dict, or null), `problems`
    (`[{id, code, field, message}]`, checked as Use would), `config`, `cps`, `scaffolding {patterns, allowed}`,
    `table` (bool).

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_editor.py`:

```python
"""The scene editor's drafts and actions (ADR 0100), on ch1-s001, the fixtures' movie scene. Invented text only:
Tam is not shown in ch1-s001 (test_listen.NAMES), so naming Tam is a hard problem."""

import json

from fleet_review import editor, listen
from test_listen import make_client, room  # noqa: F401  (fixtures)

URL = "/api/scene/ch1-s001/edit"
IDS = ["card", "silent:1", "silent:2", "recap"]


def start(c, origin="blank"):
    r = c.post(URL, json={"action": "start", "from": origin})
    assert r.status_code == 200, r.text
    return r.json()


def texts(doc, over=None) -> list[dict]:
    """An answer for the draft's entries with invented texts; over: {id: fields} to change one entry."""
    out = []
    for e in doc["entries"]:
        a = {"id": e["id"], "brief": "Gulls wheel over the pier.",
             "full": "Gulls wheel low over the wooden pier at dusk."}  # fmt: skip
        if e["type"] == "silent":
            a["importance"] = "detail"
        out.append(a | (over or {}).get(e["id"], {}))
    return out


def merged(p, over=None) -> list[dict]:
    return [{**e, **{k: v for k, v in a.items() if k != "id"}}
            for e, a in zip(p["draft"]["entries"], texts(p["draft"], over), strict=True)]  # fmt: skip


def model_pass2(room, c) -> bytes:  # noqa: F811  (room: the fixture's folder)
    """An invented pass 2 answer for ch1-s001 written as pass2.json from a blank draft's skeleton; its bytes."""
    p = start(c)
    (room / "ch1-s001" / listen.DRAFT).unlink()
    doc = {"schema": "pass2-v2", "scene": "ch1-s001", "kind": "movie", "key": "k", "model": "m:1",
           "model_digest": "d", "prompt_version": "pass2-v4", "names_sha256": "n", "bible_sha256": "b",
           "checks": p["checks"], "flags": p["draft"]["flags"], "entries": merged(p)}  # fmt: skip
    if "firstLineAt" in p["draft"]:
        doc["firstLineAt"] = p["draft"]["firstLineAt"]
    raw = json.dumps(doc, indent=1).encode()
    (room / "ch1-s001" / listen.MACHINE).write_bytes(raw)
    return raw


def failed_file(room, c, over=None) -> dict:  # noqa: F811
    p = start(c)
    (room / "ch1-s001" / listen.DRAFT).unlink()
    doc = {"schema": "pass2-failed-v1", "scene": "ch1-s001", "kind": "movie", "key": "k",
           "prompt_version": "pass2-v4", "model": "m:1", "entries": merged(p, over),
           "problems": [{"id": "silent:1", "code": "name"}]}  # fmt: skip
    (room / "ch1-s001" / editor.FAILED).write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_an_in_engine_scene_has_no_editor(make_client):  # noqa: F811
    c = make_client()
    r = c.get("/api/scene/ch1-s002/edit")
    assert r.status_code == 404 and r.json()["detail"] == editor.NOT_MOVIE
    assert (
        c.post("/api/scene/ch1-s002/edit", json={"action": "start", "from": "blank"}).status_code
        == 404
    )
    assert c.get("/api/scene/nope/edit").status_code == 404


def test_start_blank_builds_the_skeleton_and_never_overwrites(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    d = p["draft"]
    assert (d["schema"], d["producer"], d["started_from"], d["kind"]) == (
        "pass2-v2",
        "hand",
        "blank",
        "movie",
    )
    assert [e["id"] for e in d["entries"]] == IDS
    assert all(e["brief"] == "" and e["full"] == "" for e in d["entries"])
    assert json.loads((room / "ch1-s001" / listen.DRAFT).read_text(encoding="utf-8")) == d
    assert p["draft_sha"] == editor.sha_of(room / "ch1-s001" / listen.DRAFT)
    r = c.post(URL, json={"action": "start", "from": "blank"})
    assert r.status_code == 409 and "already has a draft" in r.json()["detail"]


def test_start_from_the_model_copies_its_texts_and_checks(make_client, room):  # noqa: F811
    c = make_client()
    assert (
        c.post(URL, json={"action": "start", "from": "model"}).status_code == 409
    )  # no pass2.json yet
    raw = model_pass2(room, c)
    model = json.loads(raw)
    p = start(c, "model")
    assert p["draft"]["started_from"] == "model" and p["draft"]["checks"] == model["checks"]
    assert [(e["brief"], e["full"]) for e in p["draft"]["entries"]] == [
        (e["brief"], e["full"]) for e in model["entries"]
    ]
    assert (room / "ch1-s001" / listen.MACHINE).read_bytes() == raw, (
        "starting never touches pass2.json"
    )


def test_start_from_the_failed_answer_lays_its_texts_on_the_skeleton(make_client, room):  # noqa: F811
    c = make_client()
    assert (
        c.post(URL, json={"action": "start", "from": "failed"}).status_code == 409
    )  # no failed file
    failed_file(room, c, {"silent:1": {"brief": "Tam rows out."}})
    p = start(c, "failed")
    by = {e["id"]: e for e in p["draft"]["entries"]}
    assert p["draft"]["started_from"] == "failed" and by["silent:1"]["brief"] == "Tam rows out."
    assert by["silent:1"]["importance"] == "detail"
    assert any(
        (x["id"], x["code"], x["field"]) == ("silent:1", "name", "brief") for x in p["problems"]
    )


def test_a_failed_answer_on_other_entries_is_refused(make_client, room):  # noqa: F811
    c = make_client()
    doc = failed_file(room, c)
    doc["entries"] = doc["entries"][:2]
    (room / "ch1-s001" / editor.FAILED).write_text(json.dumps(doc), encoding="utf-8")
    r = c.post(URL, json={"action": "start", "from": "failed"})
    assert r.status_code == 409 and editor.FAILED in r.json()["detail"]
    assert not (room / "ch1-s001" / listen.DRAFT).exists()


def test_the_payload_offers_only_the_sources_there_are(make_client, room):  # noqa: F811
    c = make_client()
    p = c.get(URL).json()
    assert p["draft"] is None and p["sources"] == {"model": False, "failed": False}
    assert p["scene"] == {"id": "ch1-s001", "chapter": "ch1", "kind": "movie", "start": 0.0, "end": 10.0,
                          "clip_start": 0.0}  # fmt: skip
    failed_file(room, c)
    model_pass2(room, c)
    assert c.get(URL).json()["sources"] == {"model": True, "failed": True}


def test_save_writes_the_texts_and_keeps_hard_problems(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    body = {"action": "save", "base": p["draft_sha"],
            "entries": texts(p["draft"], {"silent:1": {"brief": "Tam rows out."}})}  # fmt: skip
    r = c.post(URL, json=body)
    assert r.status_code == 200, r.text
    saved = json.loads((room / "ch1-s001" / listen.DRAFT).read_text(encoding="utf-8"))
    assert {e["id"]: e["brief"] for e in saved["entries"]}["silent:1"] == "Tam rows out."
    got = r.json()
    assert got["draft_sha"] == editor.sha_of(room / "ch1-s001" / listen.DRAFT) != p["draft_sha"]
    assert any(
        (x["id"], x["code"], x["field"]) == ("silent:1", "name", "brief") for x in got["problems"]
    )


def test_save_with_an_old_hash_is_refused_and_leaves_the_file(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    path = room / "ch1-s001" / listen.DRAFT
    first = {"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"])}
    assert c.post(URL, json=first).status_code == 200
    raw = path.read_bytes()
    second = {"action": "save", "base": p["draft_sha"],
              "entries": texts(p["draft"], {"card": {"brief": "A pier."}})}  # fmt: skip
    r = c.post(URL, json=second)
    assert r.status_code == 409 and r.json()["detail"] == editor.CHANGED
    assert path.read_bytes() == raw


def test_save_refuses_a_shape_problem_and_a_bad_importance(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    path = room / "ch1-s001" / listen.DRAFT
    raw = path.read_bytes()
    short = {"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"])[:3]}
    r = c.post(URL, json=short)
    assert r.status_code == 400 and "recap has no text" in r.json()["detail"]
    bad = {"action": "save", "base": p["draft_sha"],
           "entries": texts(p["draft"], {"silent:1": {"importance": "maybe"}})}  # fmt: skip
    assert c.post(URL, json=bad).status_code == 400
    empty = {"action": "save", "base": p["draft_sha"],
             "entries": texts(p["draft"], {"silent:1": {"importance": None, "brief": ""}})}  # fmt: skip
    assert c.post(URL, json=empty).status_code == 200, (
        "a draft may keep a text empty and importance unset"
    )
    assert path.read_bytes() != raw


def test_unknown_actions_and_keys_are_400(make_client):  # noqa: F811
    c = make_client()
    assert c.post(URL, json={"action": "publish"}).status_code == 400
    r = c.post(URL, json={"action": "start", "from": "blank", "colour": "red"})
    assert r.status_code == 400 and "colour" in r.json()["detail"]
    assert c.post(URL, json={"action": "start", "from": "elsewhere"}).status_code == 400


def test_a_v1_draft_is_reported_not_opened(make_client, room):  # noqa: F811
    c = make_client()
    v1 = {"scene": "ch1-s001", "kind": "movie", "producer": "hand", "snap_t": 1.0, "flags": [],
          "summary": {"brief": "", "full": ""}, "lines": []}  # fmt: skip
    (room / "ch1-s001" / listen.DRAFT).write_text(json.dumps(v1), encoding="utf-8")
    p = c.get(URL).json()
    assert p["draft"] is None and "migrate-drafts" in p["draft_error"]
    assert c.post(URL, json={"action": "start", "from": "blank"}).status_code == 409


def test_the_payload_carries_the_checks_and_the_problems_use_would_find(make_client):  # noqa: F811
    c = make_client()
    start(c)
    p = c.get(URL).json()
    assert "Tam" in p["checks"]["guarded"] and p["checks"]["script"]
    assert {x["code"] for x in p["problems"]} >= {"empty", "importance"}
    assert p["in_use"] is False and p["hand"] is False and p["table"] is True
    assert {"patterns", "allowed"} == set(p["scaffolding"])
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project review pytest review/tests/test_editor.py -q`
Expected: FAIL (`ImportError: cannot import name 'editor'`).

- [ ] **Step 3: Implement `editor.py`**

Create `review/src/fleet_review/editor.py`:

```python
"""The scene editor's files (ADR 0100): the draft it owns (pass2-draft.json), the failed answer pass 2 kept
(pass2.failed.json, written by fleet_worker.pass2.run) and, from Task 5, the hand-made pass2.json. app.py turns an
EditError into an HTTP answer; every write is atomic and runs under LOCK."""

import dataclasses
import hashlib
import json
import os
import re
import threading
from pathlib import Path

from . import listen, pass2rules
from .media import snap

FAILED = "pass2.failed.json"
FAILED_SCHEMA = "pass2-failed-v1"
BEFORE = "pass2.before-hand.json"  # the model's pass2.json that a Use replaced
ASIDE = (
    "pass2.hand.json"  # a hand-made pass2.json set aside: Stop using, or replaced by a later Use
)
SHAPE = frozenset({"schema", "extra", "duplicate", "field", "missing"})
SAVE_REFUSES = SHAPE | {
    "importance"
}  # draft=True reports importance only for a value that is not null
SOFT = frozenset({"cap"})  # as pass 2: a text over its cap is flagged, never refused (ADR 0096)
ANSWER_FLAGS = frozenset(
    {"pause-needed", "gap-overflow", "over-cap"}
)  # flags made from the texts, rebuilt on Use
LOCK = threading.Lock()  # one editor write at a time: read, check the hash, write
CHANGED = "the draft changed in another tab: reload"
NOT_MOVIE = "the scene editor is for movie scenes"
V1_DRAFT = f"this scene has a v1 draft, which the scene editor cannot open: {listen.MIGRATE_HINT}"
_AT = re.compile(r"^\$\.entries\[(?:id=([^\]]+)|(\d+))\](?:\.(\w+))?$")


class EditError(Exception):
    """A refusal and its HTTP status. Messages name ids, codes and file names, never text."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def sha_of(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def read_draft(scene_dir: Path) -> tuple[dict | None, str | None]:
    """(the v2 draft, the SHA-256 of the bytes it was read from); (None, None) when there is none. A v1 draft or one
    that does not parse is EditError 409: the editor never overwrites a file it cannot read."""
    path = scene_dir / listen.DRAFT
    if not path.is_file():
        return None, None
    raw = path.read_bytes()
    try:
        doc = json.loads(raw)
    except ValueError as e:
        raise EditError(409, f"{listen.DRAFT} does not parse: fix or delete it") from e
    if not isinstance(doc, dict):
        raise EditError(409, f"{listen.DRAFT} is not a JSON object: fix or delete it")
    if not listen.is_v2(doc):
        raise EditError(409, V1_DRAFT)
    problem = listen._v2_problem(doc, listen.V2_DOC_KEYS)
    if problem:
        raise EditError(409, f"{listen.DRAFT}: {problem}: fix or delete it")
    return doc, hashlib.sha256(raw).hexdigest()


def read_failed(scene_dir: Path) -> dict | None:
    path = scene_dir / FAILED
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_bytes())
    except ValueError as e:
        raise EditError(409, f"{FAILED} does not parse") from e
    ok = (isinstance(doc, dict) and doc.get("schema") == FAILED_SCHEMA and isinstance(doc.get("entries"), list)
          and all(isinstance(e, dict) and isinstance(e.get("id"), str) for e in doc["entries"]))  # fmt: skip
    if not ok:
        raise EditError(409, f"{FAILED} is not a {FAILED_SCHEMA} document")
    return doc


def _machine(scene_dir: Path) -> tuple[dict | None, str | None]:
    loaded = listen.load_machine(
        scene_dir
    )  # SourceError (a 500 naming the file) when malformed, as in the room
    return loaded if loaded is not None else (None, None)


def sources(scene_dir: Path) -> dict:
    """What a draft can start from besides blank: a model's v2 pass2.json, a failed answer."""
    doc, _ = _machine(scene_dir)
    model = doc is not None and listen.is_v2(doc) and not pass2rules.is_hand(doc)
    return {"model": model, "failed": (scene_dir / FAILED).is_file()}


def _blank(ctx: listen.Context, cfg: dict, cps: float) -> dict:
    try:
        return listen.blank_draft_v2(ctx, cfg, cps)
    except listen.NotReady as e:
        raise EditError(409, str(e)) from e


def draft_from_model(ctx: listen.Context, cfg: dict) -> dict:
    m, _ = _machine(ctx.scene_dir)
    if m is None or not listen.is_v2(m) or pass2rules.is_hand(m):
        raise EditError(409, "no pass 2 answer to start from")
    doc = {"schema": "pass2-v2", "scene": m["scene"], "kind": m["kind"], "producer": "hand",
           "started_from": "model", "snap_t": cfg["snap_t"],
           "flags": [f for f in m.get("flags", []) if isinstance(f, dict) and f.get("flag") not in ANSWER_FLAGS],
           "entries": [dict(e) for e in m["entries"]]}  # fmt: skip
    if isinstance(m.get("checks"), dict):
        doc["checks"] = m["checks"]  # the checks pass 2 used: a hand edit is held to the same ones
    if "firstLineAt" in m:
        doc["firstLineAt"] = m["firstLineAt"]
    return doc


def draft_from_failed(ctx: listen.Context, cfg: dict, cps: float) -> dict:
    """The failed answer's texts on today's skeleton (its flags and firstLineAt come from the skeleton; the failed
    file has none). Refused when the skeleton's entries are not the failed answer's."""
    failed = read_failed(ctx.scene_dir)
    if failed is None:
        raise EditError(409, "no failed answer to start from")
    doc = _blank(ctx, cfg, cps)
    if [e["id"] for e in failed["entries"]] != [e["id"] for e in doc["entries"]]:
        raise EditError(
            409, f"{FAILED} was made on other entries than the scene has now: start blank"
        )
    by = {e["id"]: e for e in failed["entries"]}
    entries = []
    for e in doc["entries"]:
        f = by[e["id"]]
        new = {**e, **{k: f[k] if isinstance(f.get(k), str) else "" for k in ("brief", "full")}}
        if e["type"] in pass2rules.PROPOSES:
            new["importance"] = (
                f.get("importance") if f.get("importance") in pass2rules.IMPORTANCE else None
            )
        entries.append(new)
    return {**doc, "started_from": "failed", "entries": entries}


def create(ctx: listen.Context, cfg: dict, cps: float, origin) -> None:
    if origin not in ("model", "failed", "blank"):
        raise EditError(400, "from must be model, failed or blank")
    if (ctx.scene_dir / listen.DRAFT).exists():
        raise EditError(409, "this scene already has a draft")
    if origin == "model":
        doc = draft_from_model(ctx, cfg)
    elif origin == "failed":
        doc = draft_from_failed(ctx, cfg, cps)
    else:
        doc = {**_blank(ctx, cfg, cps), "started_from": "blank"}
    listen.write_json_atomic(ctx.scene_dir / listen.DRAFT, doc)


def skeleton_of(doc: dict) -> list[dict]:
    """The draft's skeleton: its entries without texts, and without importance where the type proposes one."""
    return [{k: v for k, v in e.items() if k not in ("brief", "full")
             and not (k == "importance" and e["type"] in pass2rules.PROPOSES)} for e in doc["entries"]]  # fmt: skip


def answer_of(doc: dict) -> list[dict]:
    return [{"id": e["id"], "brief": e["brief"], "full": e["full"]}
            | ({"importance": e.get("importance")} if e["type"] in pass2rules.PROPOSES else {})
            for e in doc["entries"]]  # fmt: skip


def located(found: list[dict], entries) -> list[dict]:
    """validate_answer's problems with the entry id and field they belong to (None for the whole answer)."""
    out = []
    for p in found:
        m = _AT.match(p["path"])
        eid = field = None
        if m:
            if m.group(1) is not None:
                eid = m.group(1)
            else:
                i = int(m.group(2))
                e = entries[i] if isinstance(entries, list) and i < len(entries) else None
                eid = e.get("id") if isinstance(e, dict) and isinstance(e.get("id"), str) else None
            field = m.group(3)
        out.append({"id": eid, "code": p["code"], "field": field, "message": p["message"]})
    return out


def problems_of(ctx: listen.Context, doc: dict, entries, cfg: dict, *, draft: bool) -> list[dict]:
    found = pass2rules.validate_answer({"entries": entries}, doc["kind"], skeleton_of(doc),
                                       listen.checks_v2(ctx, doc, cfg), cfg, draft=draft)  # fmt: skip
    return located(found, entries)


def save(ctx: listen.Context, cfg: dict, base, entries) -> list[dict]:
    """New texts on the draft's own entries, made on the draft the page loaded (base: its hash). Hard problems are
    kept (the page shows them); only an answer that does not fit the skeleton is refused."""
    doc, sha = read_draft(ctx.scene_dir)
    if doc is None:
        raise EditError(404, "no draft for this scene")
    if base != sha:
        raise EditError(409, CHANGED)
    found = problems_of(ctx, doc, entries, cfg, draft=True)
    refused = [p for p in found if p["code"] in SAVE_REFUSES]
    if refused:
        raise EditError(400, "; ".join(p["message"] for p in refused))
    listen.write_json_atomic(ctx.scene_dir / listen.DRAFT, listen.apply_entries(doc, entries))
    return found


def payload(ctx: listen.Context, cfg: dict, cps: float) -> dict:
    s, v = ctx.view.borders, ctx.view
    try:
        draft, sha = read_draft(ctx.scene_dir)
        error = None
    except EditError as e:
        draft, sha, error = None, None, str(e)
    machine, _ = _machine(ctx.scene_dir)
    hand = pass2rules.is_hand(machine)
    checks = listen.checks_v2(ctx, draft, cfg) if draft is not None else None
    return {
        "scene": {
            "id": s.scene,
            "chapter": s.chapter,
            "kind": s.kind,
            "start": v.start.value,
            "end": v.end.value,
            "clip_start": snap(v.start.value),
        },  # fmt: skip
        "draft": draft,
        "draft_sha": sha,
        "draft_error": error,
        "sources": sources(ctx.scene_dir),
        "hand": hand,
        "in_use": bool(hand and draft is not None and machine.get("based_on") == sha),
        "checks": dataclasses.asdict(checks) if checks is not None else None,
        "problems": problems_of(ctx, draft, answer_of(draft), cfg, draft=False)
        if draft is not None
        else [],
        "config": cfg,
        "cps": cps,
        "scaffolding": {
            "patterns": pass2rules.SCAFFOLDING_RAW["patterns"],
            "allowed": pass2rules.ALLOWED_TOKENS,
        },
        "table": ctx.rows is not None,
    }


ACTIONS = {"start": {"action", "from"}, "save": {"action", "base", "entries"}}


def act(ctx: listen.Context, cfg: dict, cps: float, body: dict) -> dict:
    """One POST: the action, then the editor's state as GET gives it, with the action's result."""
    action = body.get("action")
    if action not in ACTIONS:
        raise EditError(400, "action must be one of: " + ", ".join(ACTIONS))
    extra = sorted(set(body) - ACTIONS[action])
    if extra:
        raise EditError(400, f"unknown keys: {', '.join(extra)}")
    result: dict = {}
    with LOCK:
        if action == "start":
            create(ctx, cfg, cps, body.get("from"))
        else:
            save(ctx, cfg, body.get("base"), body.get("entries"))
        return {**payload(ctx, cfg, cps), "result": result}
```

`Path` and `os` are used from Task 5 on; if ruff flags `os` as unused in this commit, drop it here and Task 5 adds
it back.

- [ ] **Step 4: Add the routes to `app.py`**

Add `editor` to the package import list at the top of `app.py` (the line that imports `listen`, `pass2review`,
`pass2rules` from `.`). At the end of `create_app`, after the `/api/chapter/{chapter}/runs` route and before the
final `return app`, add:

```python
# ---- the scene editor (ADR 0100): movie scenes only ----
def editor_room(scene: str) -> listen.Context:
    ctx = room(scene)
    if ctx.view.borders.kind != "movie":
        raise HTTPException(404, editor.NOT_MOVIE)
    return ctx


def editor_rates() -> tuple[dict, float]:
    cfg = listen.load_config(data)
    return cfg, pass2rules.speech_cps(listen.read_rate(data), cfg)


@app.get("/api/scene/{scene}/edit")
def api_edit(scene: str):
    ctx = editor_room(scene)
    cfg, cps = editor_rates()
    body = editor.payload(ctx, cfg, cps)
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.post("/api/scene/{scene}/edit")
def post_edit(scene: str, body: dict):
    ctx = editor_room(scene)
    cfg, cps = editor_rates()
    try:
        out = editor.act(ctx, cfg, cps, body)
    except editor.EditError as e:
        raise HTTPException(e.status, str(e)) from e
    return JSONResponse(out, headers={"Cache-Control": "no-store"})
```

- [ ] **Step 5: Run the tests to see them pass**

Run: `uv run --project review pytest review/tests/test_editor.py -q`
Expected: PASS.

- [ ] **Step 6: Full review suite, check, commit**

Run: `uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add review/src/fleet_review/editor.py review/src/fleet_review/app.py review/tests/test_editor.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): scene editor drafts: start from model, failed or blank; save with a hash guard (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 5: Use a draft as the scene's pass 2; Stop using; Undo

**Files:**
- Modify: `review/src/fleet_review/editor.py`
- Test: `review/tests/test_editor.py`

**Interfaces:**
- Consumes: Task 4's `editor.py`; `pass2rules.answer_flags` and `pass2rules.is_hand` (Task 3).
- Produces: `editor.hand_doc(ctx, doc, sha, cfg, cps) -> dict`, `editor.use(ctx, cfg, cps, base) -> dict`
  (`{"sha", "replaced": "none"|"model"|"hand"}`), `editor.undo_use(scene_dir, sha, replaced)`,
  `editor.stop(scene_dir) -> dict` (`{"sha"}`), `editor.undo_stop(scene_dir, sha)`; POST actions
  `use {base}`, `undo-use {sha, replaced}`, `stop {}`, `undo-stop {sha}`; their result in the response's `result`.
  The hand-made file: the pass2-v2 document with `producer "hand"`, `key`/`model`/`model_digest`/`prompt_version`
  null, `based_on` (the draft's hash), `started_from`, `checks`, flags rebuilt.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_editor.py` (add `import hashlib` to its imports):

```python
def saved(c, over=None) -> dict:
    """A started blank draft saved with the invented texts; the response."""
    p = start(c)
    r = c.post(
        URL, json={"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"], over)}
    )
    assert r.status_code == 200, r.text
    return r.json()


def use(c, p) -> dict:
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_use_refuses_a_draft_with_a_hard_problem_naming_codes_only(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(c, {"silent:1": {"brief": "Tam rows out."}})
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 400 and r.json()["detail"] == "the draft still has problems: name"
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_use_refuses_a_silent_entry_without_importance(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(c, {"silent:1": {"importance": None}})
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 400 and r.json()["detail"] == "the draft still has problems: importance"


def test_use_writes_the_hand_made_pass2_and_keeps_the_old_one(make_client, room):  # noqa: F811
    c = make_client()
    old = model_pass2(room, c)
    failed_file(room, c)
    (room / "ch1-s001" / listen.DRAFT).unlink(missing_ok=True)
    p = saved(c)
    got = use(c, p)
    d = room / "ch1-s001"
    doc, sha = listen.load_machine(d)
    assert (doc["producer"], doc["model"], doc["key"], doc["prompt_version"], doc["model_digest"]) == (
        "hand", None, None, None, None,
    )  # fmt: skip
    assert doc["based_on"] == p["draft_sha"] and doc["started_from"] == "blank"
    assert "Tam" in doc["checks"]["guarded"]
    assert (d / editor.BEFORE).read_bytes() == old and not (d / editor.FAILED).exists()
    assert got["result"] == {"sha": sha, "replaced": "model"}
    assert got["in_use"] is True and got["hand"] is True


def test_undo_use_restores_the_replaced_file(make_client, room):  # noqa: F811
    c = make_client()
    old = model_pass2(room, c)
    got = use(c, saved(c))
    r = c.post(URL, json={"action": "undo-use", **got["result"]})
    assert r.status_code == 200, r.text
    d = room / "ch1-s001"
    assert (d / listen.MACHINE).read_bytes() == old and not (d / editor.BEFORE).exists()
    assert r.json()["in_use"] is False


def test_undo_use_with_no_earlier_file_removes_the_hand_made_one(make_client, room):  # noqa: F811
    c = make_client()
    got = use(c, saved(c))
    assert got["result"]["replaced"] == "none"
    assert c.post(URL, json={"action": "undo-use", **got["result"]}).status_code == 200
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_undo_use_after_pass2_changed_is_refused(make_client, room):  # noqa: F811
    c = make_client()
    got = use(c, saved(c))
    path = room / "ch1-s001" / listen.MACHINE
    path.write_bytes(path.read_bytes() + b"\n")
    r = c.post(URL, json={"action": "undo-use", **got["result"]})
    assert r.status_code == 409 and "nothing undone" in r.json()["detail"]
    assert (
        c.post(URL, json={"action": "undo-use", "sha": "0", "replaced": "elsewhere"}).status_code
        == 400
    )


def test_a_second_use_sets_the_first_hand_made_file_aside_and_undo_puts_it_back(make_client, room):  # noqa: F811
    c = make_client()
    old = model_pass2(room, c)
    first = use(c, saved(c))
    d = room / "ch1-s001"
    hand1 = (d / listen.MACHINE).read_bytes()
    body = {"action": "save", "base": first["draft_sha"],
            "entries": texts(first["draft"], {"card": {"brief": "Boats at rest."}})}  # fmt: skip
    p = c.post(URL, json=body).json()
    second = use(c, p)
    assert second["result"]["replaced"] == "hand"
    assert (d / editor.ASIDE).read_bytes() == hand1 and (d / editor.BEFORE).read_bytes() == old
    assert c.post(URL, json={"action": "undo-use", **second["result"]}).status_code == 200
    assert (d / listen.MACHINE).read_bytes() == hand1, "never the stale model file in BEFORE"
    assert (d / editor.BEFORE).read_bytes() == old


def test_stop_using_moves_the_hand_made_file_aside_and_undo_puts_it_back(make_client, room):  # noqa: F811
    c = make_client()
    use(c, saved(c))
    d = room / "ch1-s001"
    hand = (d / listen.MACHINE).read_bytes()
    r = c.post(URL, json={"action": "stop"})
    assert r.status_code == 200, r.text
    assert not (d / listen.MACHINE).exists() and (d / editor.ASIDE).read_bytes() == hand
    assert r.json()["hand"] is False and r.json()["result"] == {
        "sha": hashlib.sha256(hand).hexdigest()
    }
    assert c.post(URL, json={"action": "undo-stop", **r.json()["result"]}).status_code == 200
    assert (d / listen.MACHINE).read_bytes() == hand and not (d / editor.ASIDE).exists()


def test_stop_refuses_a_model_file_and_undo_stop_refuses_a_rewritten_scene(make_client, room):  # noqa: F811
    c = make_client()
    model_pass2(room, c)
    r = c.post(URL, json={"action": "stop"})
    assert r.status_code == 409 and r.json()["detail"] == "pass2.json is not hand-made"
    r = c.post(URL, json={"action": "undo-stop", "sha": "0" * 64})
    assert r.status_code == 409 and "nothing undone" in r.json()["detail"]


def test_a_text_over_its_cap_still_becomes_pass2_and_is_flagged(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(c, {"silent:1": {"brief": "x" * 120, "full": "y" * 130}})
    use(c, p)
    doc, _ = listen.load_machine(room / "ch1-s001")
    assert {"over-cap", "gap-overflow"} <= {f["flag"] for f in doc["flags"]}
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project review pytest review/tests/test_editor.py -q -k "use or stop or cap"`
Expected: FAIL (400 `action must be one of: start, save`).

- [ ] **Step 3: Implement in `editor.py`**

Add before `ACTIONS`:

```python
def _write_bytes(path: Path, raw: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def hand_doc(ctx: listen.Context, doc: dict, sha: str, cfg: dict, cps: float) -> dict:
    """The draft as pass2.json (spec section 2), or EditError 400 naming the hard problems' codes only."""
    checks = listen.checks_v2(ctx, doc, cfg)
    found = pass2rules.validate_answer(
        {"entries": answer_of(doc)}, doc["kind"], skeleton_of(doc), checks, cfg
    )
    hard = sorted({p["code"] for p in found if p["code"] not in SOFT})
    if hard:
        raise EditError(400, "the draft still has problems: " + ", ".join(hard))
    entries = [
        {**e, "brief": e["brief"].strip(), "full": e["full"].strip()} for e in doc["entries"]
    ]
    over = [p["message"] for p in found if p["code"] == "cap"]
    flags = [
        f for f in doc.get("flags", []) if isinstance(f, dict) and f.get("flag") not in ANSWER_FLAGS
    ]
    flags += pass2rules.answer_flags(entries, cps, cfg["gap_margin"])
    flags += [{"flag": "over-cap", "reasons": over}] if over else []
    out = {"schema": "pass2-v2", "scene": doc["scene"], "kind": doc["kind"], "producer": "hand", "key": None,
           "model": None, "model_digest": None, "prompt_version": None, "based_on": sha,
           "started_from": doc.get("started_from", "blank"), "checks": dataclasses.asdict(checks),
           "flags": flags, "entries": entries}  # fmt: skip
    if "firstLineAt" in doc:
        out["firstLineAt"] = doc["firstLineAt"]
    return out


def use(ctx: listen.Context, cfg: dict, cps: float, base) -> dict:
    """The saved draft becomes pass2.json. The file it replaces is kept: a model's in BEFORE, a hand-made one in
    ASIDE, so Undo restores exactly what was there. The failed answer is deleted (the scene is written)."""
    doc, sha = read_draft(ctx.scene_dir)
    if doc is None:
        raise EditError(404, "no draft for this scene")
    if base != sha:
        raise EditError(409, CHANGED)
    new = hand_doc(ctx, doc, sha, cfg, cps)
    path = ctx.scene_dir / listen.MACHINE
    replaced = "none"
    if path.is_file():
        raw = path.read_bytes()
        try:
            old = json.loads(raw)
        except ValueError:
            old = None
        replaced = "hand" if pass2rules.is_hand(old) else "model"
        _write_bytes(ctx.scene_dir / (ASIDE if replaced == "hand" else BEFORE), raw)
    listen.write_json_atomic(path, new)
    (ctx.scene_dir / FAILED).unlink(missing_ok=True)
    return {"sha": sha_of(path), "replaced": replaced}


def undo_use(scene_dir: Path, sha, replaced) -> None:
    if replaced not in ("none", "model", "hand"):
        raise EditError(400, "replaced must be none, model or hand")
    path = scene_dir / listen.MACHINE
    if not isinstance(sha, str) or sha_of(path) != sha:
        raise EditError(409, "pass2.json changed since: nothing undone")
    if replaced == "none":
        path.unlink()
        return
    keep = scene_dir / (BEFORE if replaced == "model" else ASIDE)
    if not keep.is_file():
        raise EditError(409, f"{keep.name} is gone: nothing undone")
    os.replace(keep, path)


def stop(scene_dir: Path) -> dict:
    """The hand-made pass2.json moves aside to ASIDE, so the next pass 2 run makes the scene again."""
    doc, sha = _machine(scene_dir)
    if doc is None or not pass2rules.is_hand(doc):
        raise EditError(409, "pass2.json is not hand-made")
    os.replace(scene_dir / listen.MACHINE, scene_dir / ASIDE)
    return {"sha": sha}


def undo_stop(scene_dir: Path, sha) -> None:
    path, aside = scene_dir / listen.MACHINE, scene_dir / ASIDE
    if path.exists():
        raise EditError(409, "pass 2 wrote this scene again since: nothing undone")
    if not isinstance(sha, str) or sha_of(aside) != sha:
        raise EditError(409, f"{ASIDE} changed since: nothing undone")
    os.replace(aside, path)
```

Replace `ACTIONS` and `act` with:

```python
ACTIONS = {
    "start": {"action", "from"},
    "save": {"action", "base", "entries"},
    "use": {"action", "base"},
    "undo-use": {"action", "sha", "replaced"},
    "stop": {"action"},
    "undo-stop": {"action", "sha"},
}


def act(ctx: listen.Context, cfg: dict, cps: float, body: dict) -> dict:
    """One POST: the action, then the editor's state as GET gives it, with the action's result (what its Undo
    needs)."""
    action = body.get("action")
    if action not in ACTIONS:
        raise EditError(400, "action must be one of: " + ", ".join(ACTIONS))
    extra = sorted(set(body) - ACTIONS[action])
    if extra:
        raise EditError(400, f"unknown keys: {', '.join(extra)}")
    result: dict = {}
    with LOCK:
        if action == "start":
            create(ctx, cfg, cps, body.get("from"))
        elif action == "save":
            save(ctx, cfg, body.get("base"), body.get("entries"))
        elif action == "use":
            result = use(ctx, cfg, cps, body.get("base"))
        elif action == "undo-use":
            undo_use(ctx.scene_dir, body.get("sha"), body.get("replaced"))
        elif action == "stop":
            result = stop(ctx.scene_dir)
        else:
            undo_stop(ctx.scene_dir, body.get("sha"))
        return {**payload(ctx, cfg, cps), "result": result}
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --project review pytest review/tests/test_editor.py review/tests/test_hand_made.py -q`
Expected: PASS.

- [ ] **Step 5: Mutation check, full suite, check, commit**

Run `uv run --project review python scripts/mutate.py --help` to see its arguments, then mutate `editor.use` (swap
`ASIDE if replaced == "hand" else BEFORE` to always `BEFORE`) and confirm
`test_a_second_use_sets_the_first_hand_made_file_aside_and_undo_puts_it_back` fails. Then
`uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), and:

```bash
git add review/src/fleet_review/editor.py review/tests/test_editor.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): use a draft as the scene's pass 2, stop using it, undo either (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 6: What the editor shows beside each entry

**Files:**
- Create: `review/src/fleet_review/editcontext.py`
- Modify: `review/src/fleet_review/app.py` (the GET route from Task 4)
- Create test: `review/tests/test_editcontext.py`

**Interfaces:**
- Consumes: `listen.read_shots`, `listen.scene_lines`, `pass2rules.key_of`, `bible.bible_state`,
  `bible.BibleFileError`, `chapter_dirs` (already imported in `app.py`), `Store`.
- Produces: `editcontext.context_of(ctx, folder, store) -> dict` = `{"shots": [{shot, t, end, setting, people,
  actions}], "lines": [{key, who, text, t, end}], "stand_ins": {casefolded name: {name, stand_in, href}},
  "bible": "/chapter/{ch}/bible"}`; times are seconds from the scene's start. The GET payload gains `"context"`.

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_editcontext.py`:

```python
"""What the scene editor shows beside each entry (ADR 0100): shots with pass 1's notes, lines with who the box
shows, stand-ins from the bible. Invented data only."""

import json

from test_listen import make_client, room  # noqa: F401  (fixtures)

URL = "/api/scene/ch1-s001/edit"
OBS = {"setting": "a grey pier", "people": [{"appearance": "a boatman in oilskins", "position": "left",
       "doing": "rowing"}], "actions": ["oars dip"], "on_screen_text": [], "camera": "wide",
       "confidence": "high"}  # fmt: skip
BIBLE = {"entities": [{"id": "char-01", "kind": "character", "label": "the lamplighter", "full": "A tall lamplighter.",
                       "speaker": "Tam", "also_speakers": [], "appearances": []},
                      {"id": "char-02", "kind": "character", "label": "", "full": "", "speaker": "Wren",
                       "also_speakers": [], "appearances": []}]}  # fmt: skip


def test_shots_carry_their_times_and_pass_1_notes(make_client, room):  # noqa: F811
    (room / "ch1-s001" / "pass1").mkdir()
    (room / "ch1-s001" / "pass1" / "002-1.json").write_text(
        json.dumps({"prompt_version": "pass1-v2", "observation": OBS}), encoding="utf-8"
    )
    (room / "ch1-s001" / "pass1" / "003-1.json").write_text("{broken", encoding="utf-8")
    shots = make_client().get(URL).json()["context"]["shots"]
    assert [(s["shot"], s["t"], s["end"]) for s in shots] == [
        (1, 0.0, 3.0),
        (2, 3.0, 7.0),
        (3, 7.0, 10.0),
    ]
    assert shots[1] == {"shot": 2, "t": 3.0, "end": 7.0, "setting": "a grey pier",
                        "people": ["a boatman in oilskins (rowing)"], "actions": ["oars dip"]}  # fmt: skip
    assert (shots[0]["setting"], shots[2]["people"]) == ("", []), (
        "no notes, or unreadable ones: empty"
    )


def test_lines_say_who_the_box_shows_and_their_text(make_client):  # noqa: F811
    lines = make_client().get(URL).json()["context"]["lines"]
    assert lines[0] == {"key": "e01_006_001:1", "who": "Lamplighter", "text": "The tide is turning early.",
                        "t": 2.0, "end": 4.0}  # fmt: skip
    assert [x["key"] for x in lines] == ["e01_006_001:1", "e01_006_001:2"]


def test_without_the_table_a_line_has_no_text(make_client):  # noqa: F811
    lines = make_client(table=False).get(URL).json()["context"]["lines"]
    assert lines and all(x["text"] is None for x in lines)


def test_stand_ins_come_from_the_bible_by_speaker(make_client, room):  # noqa: F811
    c = make_client()
    assert c.get(URL).json()["context"]["stand_ins"] == {}, "no bible yet"
    (room / "ch1" / "bible.draft.json").write_text(json.dumps(BIBLE), encoding="utf-8")
    ctx = c.get(URL).json()["context"]
    assert ctx["stand_ins"]["tam"] == {"name": "Tam", "stand_in": "the lamplighter",
                                       "href": "/chapter/ch1/bible#c=char-01"}  # fmt: skip
    assert ctx["stand_ins"]["wren"]["stand_in"] is None and ctx["bible"] == "/chapter/ch1/bible"
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project review pytest review/tests/test_editcontext.py -q`
Expected: FAIL (`KeyError: 'context'`).

- [ ] **Step 3: Implement**

Create `review/src/fleet_review/editcontext.py`:

```python
"""What the scene editor shows beside each entry (ADR 0100): the scene's shots with pass 1's notes, its dialogue
lines with who the box shows, and each speaker's stand-in from the story bible. Read per request. Derived text and
dialogue: served to the local page only, never logged."""

import json
from pathlib import Path

from . import bible, listen, pass2rules
from .store import Store


def _person(p) -> str | None:
    if not isinstance(p, dict) or not isinstance(p.get("appearance"), str):
        return None
    doing = p.get("doing")
    return f"{p['appearance']} ({doing})" if isinstance(doing, str) and doing else p["appearance"]


def _piece(path: Path) -> int:
    tail = path.stem.split("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _notes(scene_dir: Path, shot: int) -> dict:
    """A shot's pass 1 notes, its pieces merged in order; empty when pass 1 has not run or a file is unreadable."""
    setting: list[str] = []
    people: list[str] = []
    actions: list[str] = []
    for path in sorted((scene_dir / "pass1").glob(f"{shot:03d}-*.json"), key=_piece):
        try:
            obs = json.loads(path.read_text(encoding="utf-8"))["observation"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not isinstance(obs, dict):
            continue
        if isinstance(obs.get("setting"), str) and obs["setting"] and obs["setting"] not in setting:
            setting.append(obs["setting"])
        people += [x for p in obs.get("people") or [] if (x := _person(p))]
        actions += [a for a in obs.get("actions") or [] if isinstance(a, str)]
    return {"setting": " / ".join(setting), "people": people, "actions": actions}


def shot_notes(ctx: listen.Context) -> list[dict]:
    shots = listen.read_shots(ctx.scene_dir) or []
    start, end = ctx.view.start.value, ctx.view.end.value
    out = []
    for i, s in enumerate(shots):
        nxt = shots[i + 1]["start"] if i + 1 < len(shots) else end
        out.append({"shot": s["shot"], "t": round(s["start"] - start, 3), "end": round(nxt - start, 3),
                    **_notes(ctx.scene_dir, s["shot"])})  # fmt: skip
    return out


def line_notes(ctx: listen.Context) -> list[dict]:
    s = ctx.view.borders
    placed, _ = listen.scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    text = {(r["scene"], r["order"]): r.get("text") for r in ctx.rows or []}
    start = ctx.view.start.value
    out = []
    for x in placed:
        t = text.get((x["event"], x["order"]))
        out.append({"key": pass2rules.key_of(x["event"], x["order"]), "who": x.get("speaker"),
                    "text": t if isinstance(t, str) else None, "t": round(x["t"] - start, 3),
                    "end": round(x["end"] - start, 3)})  # fmt: skip
    return out


def stand_ins(folder: Path, chapter: str, store: Store, order: list[str]) -> dict:
    """{casefolded speaker name: {name, stand_in (the card's label, None when empty), href}}; {} without a bible."""
    try:
        state = bible.bible_state(folder, chapter, store, order)
    except bible.BibleFileError:
        return {}
    if state is None:
        return {}
    out: dict[str, dict] = {}
    for e in state.entities:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            continue
        label = e["label"].strip() if isinstance(e.get("label"), str) else ""
        for name in [e.get("speaker"), *(e.get("also_speakers") or [])]:
            if isinstance(name, str) and name:
                out.setdefault(name.casefold(), {"name": name, "stand_in": label or None,
                                                 "href": f"/chapter/{chapter}/bible#c={e['id']}"})  # fmt: skip
    return out


def context_of(ctx: listen.Context, folder: Path, store: Store) -> dict:
    ch = ctx.view.borders.chapter
    return {"shots": shot_notes(ctx), "lines": line_notes(ctx),
            "stand_ins": stand_ins(folder, ch, store, ctx.order), "bible": f"/chapter/{ch}/bible"}  # fmt: skip
```

In `app.py`, add `editcontext` to the `from . import ...` line, and in Task 4's `api_edit` replace

```python
        body = editor.payload(ctx, cfg, cps)
```

with

```python
        scenes, view, _ = view_of(scene)
        folder = chapter_dirs(data, scenes)[view.borders.chapter]
        body = editor.payload(ctx, cfg, cps) | {"context": editcontext.context_of(ctx, folder, store)}
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --project review pytest review/tests/test_editcontext.py review/tests/test_editor.py -q`
Expected: PASS. If `bible_state` refuses the invented bible (a field it needs that `BIBLE` lacks), add that field
to `BIBLE` with an invented value, not a code change.

- [ ] **Step 5: Full review suite, check, commit**

Run: `uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add review/src/fleet_review/editcontext.py review/src/fleet_review/app.py review/tests/test_editcontext.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): scene editor context: shots, lines and stand-ins beside each entry (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 7: The editor's rules in the browser (`editor-plan.js`)

**Files:**
- Create: `review/src/fleet_review/static/editor-plan.js`
- Modify: `review/tools/js-check.mjs`

**Interfaces:**
- Consumes: `ListenPlan.guard(text, patterns, marks, allowed)` from `listen-plan.js` (loaded after `pass2join.js`);
  the golden files `review/tests/golden/pass2v2/validate-v2-*.json` (22 files: `config, kind, skeleton, checks,
  answer, expect [{path, code}]`); `review/src/fleet_review/scaffolding.json`; `pass2-config.json`.
- Produces `globalThis.EditorPlan` (Task 9 uses every name): `PROPOSES` (array), `USE` (the primary's label),
  `words`, `runsOf`, `runIn`, `namesIn`, `scaffoldHits`, `validateAnswer(answer, kind, skeleton, checks, cfg, scaf,
  draft)`, `skeletonOf(draft)`, `answersOf(draft)`, `check(data, answers)`, `byEntry(problems, answers)`,
  `stateOf(problems)`, `capsOf(type, cfg)`, `counter(text, cap)`, `factCounts(states)`,
  `primaryState({dirty, hard, inUse})`, `nextProblem(states, from)`, `labelOf(i)`, `spanOf(entry, firstLineAt,
  dur)`, `mss(seconds)`, `contextOf(entry, span, shots, lines)`, `shotNote(shot)`, `noteOf(problem)`,
  `originText(startedFrom)`. Problems are `{path, code, message}`; `name` problems add `names`, `script-run`
  problems add `run` (the copied words).

- [ ] **Step 1: Write the failing checks**

In `review/tools/js-check.mjs`, add `editor-plan.js` to the header comment's file list and append at the end of
the file:

```js
// editor-plan.js: the scene editor's rules (ADR 0100), a mirror of pass2rules.validate_answer checked on the
// golden files the worker and the review app share, and the page's choices
const EP = load("pass2join.js", "listen-plan.js", "editor-plan.js").EditorPlan;
const SCAF = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "scaffolding.json"), "utf8"));
const SC = { patterns: SCAF.patterns, allowed: SCAF.allowed_tokens };
const V2_DIR = join(GOLDEN, "..", "pass2v2");
const V2_FILES = readdirSync(V2_DIR).filter(f => /^validate-v2-.*\.json$/.test(f)).sort();
test("editor: the validate-v2 golden files are there", () => assert.equal(V2_FILES.length, 22));
for (const f of V2_FILES) {
  const c = JSON.parse(readFileSync(join(V2_DIR, f), "utf8"));
  test(`editor validate: ${f}`, () => {
    const got = EP.validateAnswer(c.answer, c.kind, c.skeleton, c.checks, { ...DEFAULTS, ...c.config }, SC, false);
    const key = p => `${p.path} ${p.code}`;
    assert.deepStrictEqual(plain(got).map(key).sort(), c.expect.map(key).sort());
  });
}

test("editor: a script run names the copied words; a guarded name names who", () => {
  const sk = [{ id: "silent:1", seq: 1, type: "silent", shots: [1] }];
  const checks = { guarded: ["Tam"], shown: { "silent:1": [] }, script: ["Then we row before it does."],
    literals: [], marks: [], exact: [] };
  const answer = { entries: [{ id: "silent:1", brief: "Tam waits.", full: "Then we row before it does, says nobody.", importance: "detail" }] };
  const got = plain(EP.validateAnswer(answer, "movie", sk, checks, DEFAULTS, SC, false));
  const by = Object.fromEntries(got.map(p => [p.code, p]));
  assert.deepStrictEqual(by.name.names, ["Tam"]);
  assert.deepStrictEqual(by["script-run"].run, ["then", "we", "row", "before", "it", "does"]);
  assert.equal(EP.noteOf({ ...by.name, field: "brief" }), "names someone not shown yet: Tam.");
  assert.equal(EP.noteOf({ ...by["script-run"], field: "full" }), "repeats 6 or more script words: “then we row before it does”.");
  assert.equal(EP.noteOf({ code: "brief-longer", field: "brief" }), "brief longer than full.");
  assert.equal(EP.noteOf({ code: "empty", field: "full" }), "full is empty.");
  assert.equal(EP.noteOf({ code: "importance", field: "importance" }), "needs an importance: essential or detail.");
  assert.equal(EP.noteOf({ code: "cap", field: "brief" }), null);
});

test("editor: a draft's answer, and problems by entry", () => {
  const draft = { kind: "movie", entries: [
    { id: "card", type: "card", seq: 1, shots: [], importance: "essential", brief: "A", full: "AB" },
    { id: "silent:1", type: "silent", seq: 2, shots: [2], at: 4, gap: 2, room: 2, importance: null, brief: "", full: "" }] };
  assert.deepStrictEqual(plain(EP.answersOf(draft)), [{ id: "card", brief: "A", full: "AB" },
    { id: "silent:1", brief: "", full: "", importance: null }]);
  assert.deepStrictEqual(plain(EP.skeletonOf(draft))[1], { id: "silent:1", type: "silent", seq: 2, shots: [2], at: 4, gap: 2, room: 2 });
  const probs = EP.byEntry([{ path: "$.entries[1].brief", code: "empty" }, { path: "$.entries[id=card]", code: "missing" },
    { path: "$", code: "schema" }], EP.answersOf(draft));
  assert.deepStrictEqual(plain([...probs.keys()]), ["silent:1", "card"]);
  assert.equal(probs.get("silent:1")[0].field, "brief");
  assert.equal(EP.stateOf([]), "clean");
  assert.equal(EP.stateOf([{ code: "cap" }]), "over");
  assert.equal(EP.stateOf([{ code: "cap" }, { code: "name" }]), "problem");
});

test("editor: the counter says how far over the cap, in characters", () => {
  assert.deepStrictEqual(plain(EP.counter("  abc  ", 10)), { text: "3 / 10", over: false });
  assert.deepStrictEqual(plain(EP.counter("x".repeat(190), 180)), { text: "190 / 180 · 10 over", over: true });
  assert.deepStrictEqual(plain(EP.counter("é".repeat(3), 2)), { text: "3 / 2 · 1 over", over: true });
  assert.deepStrictEqual(plain(EP.capsOf("silent", DEFAULTS)), [DEFAULTS.silent_brief_cap, DEFAULTS.silent_full_cap]);
});

test("editor: the primary follows the state", () => {
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: true, hard: 2, inUse: false })),
    { act: "save", label: "Save", disabled: false, why: "" });
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 2, inUse: false })),
    { act: "use", label: EP.USE, disabled: true, why: "2 entries still have problems." });
  assert.equal(EP.primaryState({ dirty: false, hard: 1, inUse: true }).why, "1 entry still has problems.");
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 0, inUse: true })),
    { act: "use", label: EP.USE, disabled: true, why: "This draft is the scene's pass 2." });
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 0, inUse: false })),
    { act: "use", label: EP.USE, disabled: false, why: "" });
  assert.equal(EP.USE, "Use as the scene's pass 2");
});

test("editor: Next problem goes round from the current entry; none left is -1", () => {
  const s = ["clean", "problem", "clean", "over"];
  assert.equal(EP.nextProblem(s, -1), 1);
  assert.equal(EP.nextProblem(s, 1), 3);
  assert.equal(EP.nextProblem(s, 3), 1);
  assert.equal(EP.nextProblem(["clean", "clean"], 0), -1);
  assert.equal(EP.nextProblem([], -1), -1);
  assert.equal(EP.factCounts(["problem", "problem", "over", "clean", "clean", "clean", "clean", "clean"]),
    "8 entries: 2 with problems, 1 over its cap, 5 clean");
  assert.equal(EP.factCounts(["problem", "clean"]), "2 entries: 1 with a problem, 1 clean");
});

test("editor: spans, labels and the context of an entry", () => {
  const silent = { id: "silent:1", type: "silent", at: 6.2, gap: 1.3, room: 1.3, shots: [2], after: "e:1" };
  assert.deepStrictEqual(plain(EP.spanOf(silent, 2, 12)), [6.2, 7.5]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "card", shots: [] }, 2, 12)), [0, 2]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "card", shots: [] }, undefined, 12)), [0, 12]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "recap", shots: [] }, 2, 12)), [0, 12]);
  assert.equal(EP.mss(41.4), "0:41");
  assert.equal(EP.mss(192), "3:12");
  assert.equal(EP.labelOf(2), "Entry 3");
  const shots = [{ shot: 1, t: 0, end: 4 }, { shot: 2, t: 4, end: 8.5 }, { shot: 3, t: 8.5, end: 12 }];
  const lines = [{ key: "e:1", who: "Ilse", text: "One.", t: 2, end: 6.2 }, { key: "e:2", who: "Bram", text: "Two.", t: 7.5, end: 10 }];
  const c = plain(EP.contextOf(silent, [6.2, 7.5], shots, lines));
  assert.deepStrictEqual(c.shots.map(s => s.shot), [2]);
  assert.deepStrictEqual(c.lines, []);
  assert.equal(c.before.key, "e:1");
  const card = plain(EP.contextOf({ type: "card", shots: [] }, [0, 2], shots, lines));
  assert.deepStrictEqual(card.shots.map(s => s.shot), [1]);
  assert.equal(card.before, null);
  assert.equal(EP.shotNote({ setting: "a pier", people: ["a boatman (rowing)"], actions: ["oars dip", "gulls"] }),
    "a pier; a boatman (rowing); oars dip, gulls");
  assert.equal(EP.shotNote({ setting: "", people: [], actions: [] }), "");
  assert.equal(EP.originText("failed"), "Started from the failed answer");
  assert.equal(EP.originText(undefined), "Started blank");
});
```

- [ ] **Step 2: Run the checks to see them fail**

Run: `node review/tools/js-check.mjs`
Expected: FAIL (`ENOENT ... editor-plan.js`).

- [ ] **Step 3: Implement `editor-plan.js`**

Create `review/src/fleet_review/static/editor-plan.js`:

```js
// The scene editor's rules and choices, pure (ADR 0100). validateAnswer mirrors fleet_review/pass2rules.py's
// validate_answer (without its skeleton check: the server built the skeleton) and is checked on the golden files the
// worker and the review app share (review/tools/js-check.mjs). The page's verdict is a convenience: the server's
// check on Save and on Use decides. Loads after listen-plan.js (ListenPlan.guard).
(function (root) {
  "use strict";
  const W = "\\p{L}\\p{N}_"; // Python's \w, near enough for words and names
  const PROPOSES = ["box", "silent"];
  const IMPORTANCE = ["essential", "detail"];
  const SOFT = new Set(["cap"]);
  const USE = "Use as the scene's pass 2";
  const chars = s => [...String(s)].length; // code points, as Python's len
  const esc = s => String(s).replace(/[\\^$.*+?()[\]{}|/]/g, "\\$&"); // never "-": an invalid escape under u

  function words(text) {
    const flat = String(text).toLowerCase().replace(/['‘’]/g, "");
    return flat.replace(new RegExp(`[^${W}\\s]`, "gu"), " ").split(/\s+/u).filter(Boolean);
  }
  function runsOf(script, n) {
    const stream = script.flatMap(words), out = new Set();
    for (let i = 0; i + n <= stream.length; i++) out.add(stream.slice(i, i + n).join(" "));
    return out;
  }
  function runIn(text, runs, n) {
    const w = words(text);
    for (let i = 0; i + n <= w.length; i++) {
      const r = w.slice(i, i + n);
      if (runs.has(r.join(" "))) return r;
    }
    return null;
  }
  const namesIn = (text, names, exact = []) => names.filter(n =>
    new RegExp(`(?<![${W}])${esc(n)}(?![${W}])`, exact.includes(n) ? "u" : "iu").test(text));
  function scaffoldHits(text, literals, marks, scaf) {
    let s = String(text);
    for (const tok of scaf.allowed || []) s = s.split(tok).join(" ");
    const hits = new Set(), low = s.toLowerCase();
    for (const lit of literals)
      if (lit && new RegExp(`(?<![${W}-])${esc(lit.toLowerCase())}(?![${W}-])`, "u").test(low)) hits.add("literal");
    for (const c of root.ListenPlan.guard(s, scaf.patterns, marks, [])) hits.add(c);
    return [...hits].sort();
  }
  const problem = (path, code, message, extra = {}) => ({ path, code, message, ...extra });
  const isObject = x => !!x && typeof x === "object" && !Array.isArray(x);

  function validateAnswer(answer, kind, skeleton, checks, cfg, scaf, draft = false) {
    if (!(isObject(answer) && Object.keys(answer).length === 1 && Array.isArray(answer.entries)))
      return [problem("$", "schema", "the answer is {entries: [...]}")];
    const types = new Map(skeleton.map(e => [e.id, e.type]));
    const out = [], seen = new Set(), items = [];
    answer.entries.forEach((e, i) => {
      const at = `$.entries[${i}]`;
      if (!isObject(e) || typeof e.id !== "string") { out.push(problem(at, "schema", "an entry is an object with a text id")); return; }
      const id = e.id;
      if (!types.has(id)) { out.push(problem(at, "extra", "an id the skeleton does not hold")); return; }
      if (seen.has(id)) { out.push(problem(at, "duplicate", `${id} is given twice`)); return; }
      seen.add(id);
      const t = types.get(id), proposes = PROPOSES.includes(t);
      const allowed = new Set(["id", "brief", "full", ...(proposes ? ["importance"] : [])]);
      if (Object.keys(e).some(k => !allowed.has(k)) || !["id", "brief", "full"].every(k => k in e)
          || typeof e.brief !== "string" || typeof e.full !== "string") {
        out.push(problem(at, "field", `${id}: the fields are id, brief, full${proposes ? ", importance" : ""}`));
        return;
      }
      if (proposes && !IMPORTANCE.includes(e.importance) && !(draft && (e.importance === null || e.importance === undefined)))
        out.push(problem(`${at}.importance`, "importance", `${id}: importance is essential or detail`));
      items.push([at, id, t, e]);
    });
    for (const id of types.keys()) if (!seen.has(id)) out.push(problem(`$.entries[id=${id}]`, "missing", `${id} has no text`));
    const n = Number(cfg.script_run_words), runs = runsOf(checks.script, n);
    for (const [at, id, t, e] of items) {
      const caps = { brief: Number(cfg[`${t}_brief_cap`]), full: Number(cfg[`${t}_full_cap`]) };
      const texts = { brief: e.brief.trim(), full: e.full.trim() };
      for (const k of ["brief", "full"]) {
        const text = texts[k], path = `${at}.${k}`;
        if (!text) { if (!draft) out.push(problem(path, "empty", `${id} ${k} is empty`)); continue; }
        if (chars(text) > caps[k]) out.push(problem(path, "cap", `${id} ${k} is ${chars(text)} characters; the cap is ${caps[k]}`));
        const ok = new Set((checks.shown[id] || []).map(x => x.toLowerCase()));
        const bad = [...new Set(namesIn(text, checks.guarded, checks.exact || []).filter(x => !ok.has(x.toLowerCase())))].sort();
        if (bad.length) out.push(problem(path, "name", `${id} ${k} names ${bad.join(", ")}, who the game has not shown yet`, { names: bad }));
        const run = runIn(text, runs, n);
        if (run) out.push(problem(path, "script-run", `${id} ${k} repeats ${n} or more script words in a row`, { run }));
        if (scaffoldHits(text, checks.literals, checks.marks || [], scaf).length) out.push(problem(path, "scaffold", `${id} ${k} holds scaffolding`));
      }
      if (texts.brief && texts.full && chars(texts.brief) > chars(texts.full))
        out.push(problem(`${at}.brief`, "brief-longer", `${id}: brief is longer than full`));
    }
    return out;
  }

  const skeletonOf = draft => draft.entries.map(e => Object.fromEntries(Object.entries(e).filter(([k]) =>
    k !== "brief" && k !== "full" && !(k === "importance" && PROPOSES.includes(e.type)))));
  const answersOf = draft => draft.entries.map(e => ({ id: e.id, brief: e.brief, full: e.full,
    ...(PROPOSES.includes(e.type) ? { importance: e.importance ?? null } : {}) }));
  // checked as Use checks it (draft=false): an empty text or a missing importance is a problem to show
  const check = (data, answers) => validateAnswer({ entries: answers }, data.draft.kind, skeletonOf(data.draft),
    data.checks, data.config, data.scaffolding, false);
  const AT = /^\$\.entries\[(?:id=([^\]]+)|(\d+))\](?:\.(\w+))?$/;
  function byEntry(problems, answers) {
    const out = new Map();
    for (const p of problems) {
      const m = AT.exec(p.path);
      if (!m) continue;
      const id = m[1] ?? (answers[Number(m[2])] || {}).id;
      if (typeof id !== "string") continue;
      if (!out.has(id)) out.set(id, []);
      out.get(id).push({ ...p, field: m[3] || null });
    }
    return out;
  }
  const stateOf = probs => (probs.some(p => !SOFT.has(p.code)) ? "problem" : probs.length ? "over" : "clean");
  const capsOf = (type, cfg) => [Number(cfg[`${type}_brief_cap`]), Number(cfg[`${type}_full_cap`])];
  function counter(text, cap) {
    const n = chars(String(text).trim());
    return { text: n > cap ? `${n} / ${cap} · ${n - cap} over` : `${n} / ${cap}`, over: n > cap };
  }
  function factCounts(states) {
    const n = k => states.filter(s => s === k).length, p = n("problem"), o = n("over"), c = n("clean");
    const parts = [];
    if (p) parts.push(p === 1 ? "1 with a problem" : `${p} with problems`);
    if (o) parts.push(o === 1 ? "1 over its cap" : `${o} over their caps`);
    if (c) parts.push(`${c} clean`);
    return `${states.length} ${states.length === 1 ? "entry" : "entries"}: ${parts.join(", ")}`;
  }
  function primaryState({ dirty, hard, inUse }) {
    if (dirty) return { act: "save", label: "Save", disabled: false, why: "" };
    if (hard) return { act: "use", label: USE, disabled: true,
      why: hard === 1 ? "1 entry still has problems." : `${hard} entries still have problems.` };
    if (inUse) return { act: "use", label: USE, disabled: true, why: "This draft is the scene's pass 2." };
    return { act: "use", label: USE, disabled: false, why: "" };
  }
  function nextProblem(states, from) {
    const base = from < 0 ? -1 : from;
    for (let k = 1; k <= states.length; k++) {
      const i = (base + k) % states.length;
      if (states[i] !== "clean") return i;
    }
    return -1;
  }
  const labelOf = i => `Entry ${i + 1}`;
  const r3 = x => Math.round(x * 1000) / 1000;
  // seconds from the scene's start: a quiet moment its gap; the card the scene's head, up to the first line; the
  // recap the whole scene it sums up
  function spanOf(e, firstLineAt, dur) {
    if (e.type === "silent") return [r3(e.at), r3(e.at + (e.gap ?? e.room))];
    if (e.type === "card") return [0, r3(firstLineAt ?? dur)];
    return [0, r3(dur)];
  }
  const mss = s => { const t = Math.max(0, Math.round(s)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
  function contextOf(e, span, shots, lines) {
    const [a, b] = span;
    const sh = e.shots && e.shots.length ? shots.filter(s => e.shots.includes(s.shot)) : shots.filter(s => s.t < b && s.end > a);
    const ls = lines.filter(l => l.t < b && l.end > a);
    const before = e.after && !ls.some(l => l.key === e.after) ? lines.find(l => l.key === e.after) || null : null;
    return { shots: sh, lines: ls, before };
  }
  const shotNote = s => [s.setting, (s.people || []).join(", "), (s.actions || []).join(", ")].filter(Boolean).join("; ");
  function noteOf(p) {
    if (p.code === "name") return `names someone not shown yet: ${p.names.join(", ")}.`;
    if (p.code === "script-run") return `repeats ${p.run.length} or more script words: “${p.run.join(" ")}”.`;
    if (p.code === "brief-longer") return "brief longer than full.";
    if (p.code === "scaffold") return `${p.field} holds scaffolding: an id, a key or a placeholder.`;
    if (p.code === "empty") return `${p.field} is empty.`;
    if (p.code === "importance") return "needs an importance: essential or detail.";
    return null; // cap: the counter says it
  }
  const ORIGIN = { model: "Started from the model's answer", failed: "Started from the failed answer", blank: "Started blank" };
  const originText = s => ORIGIN[s] || ORIGIN.blank;

  root.EditorPlan = {
    PROPOSES, USE, words, runsOf, runIn, namesIn, scaffoldHits, validateAnswer, skeletonOf, answersOf, check, byEntry,
    stateOf, capsOf, counter, factCounts, primaryState, nextProblem, labelOf, spanOf, mss, contextOf, shotNote, noteOf,
    originText,
  };
})(globalThis);
```

- [ ] **Step 4: Run the checks to see them pass**

Run: `node review/tools/js-check.mjs`
Expected: PASS (every test, the 22 golden files included). If a golden file differs, the mirror is wrong: compare
the failing case with `pass2rules.validate_answer` line by line; never edit a golden file.

- [ ] **Step 5: Mutation check, full check, commit**

Mutate `validateAnswer` once by hand (drop the `brief-longer` push) and confirm
`editor validate: validate-v2-brief-longer.json` fails; restore it. Run
`uv run --project review pytest review/tests/test_js.py -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add review/src/fleet_review/static/editor-plan.js review/tools/js-check.mjs
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): the scene editor's rules in the browser, checked on the golden files (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 8: The editor's page shell, its CSS, and the compact pinned player

**Files:**
- Modify: `review/src/fleet_review/pages.py`, `review/src/fleet_review/app.py` (one HTML route),
  `review/src/fleet_review/static/review.css`, `review/src/fleet_review/styleguide.py`
- Test: `review/tests/test_pages.py`, `review/tests/test_styleguide.py`

**Interfaces:**
- Consumes: `pages._page`, `pages.frame`, `pages._mss`, `pages.esc`, `media.snap` (already imported in
  `pages.py`), `app.view_of`, `styleguide._row`, `styleguide._cell`.
- Produces (Task 9's `editor.js` relies on these ids and classes): `pages.EDITOR_SCRIPTS`, `pages.EDITOR_HOW`,
  `pages.EDITOR_NOT_MOVIE`, `pages.editor_page(view) -> str`, `pages.editor_not_movie(view) -> str`;
  `GET /scene/{scene}/edit` (404 page for an in-engine scene). Page ids: `edit` (with `data-scene`,
  `data-chapter`, `data-start`, `data-end`, `data-clip-start`), `primary`, `primary-why`, `video`, `clock`,
  `entries-title`, `dirty`, `next-problem`, `next-why`, `start`, `start-note`, `start-model`, `start-failed`,
  `start-blank`, `entries`, `fact-counts`, `stop-using`, `said`. CSS: `.split.pin-player` (ADR 0101),
  `--player-compact-h`, `.ctx2`, `#edit [hidden]`.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_pages.py`:

```python
EDITOR_IDS = (
    "edit", "primary", "primary-why", "video", "clock", "entries-title", "dirty", "next-problem", "next-why",
    "start", "start-note", "start-model", "start-failed", "start-blank", "entries", "fact-counts", "stop-using",
    "said",
)  # fmt: skip


def test_the_editor_page_carries_the_mockups_parts(data, store):
    from fleet_review import pages

    html = pages.editor_page(_view(data, store, "ch1-s001"))
    for name in EDITOR_IDS:
        assert f"id={name} " in html or f"id={name}>" in html, name
    assert "<h1>Edit pass 2</h1>" in html and "Scene ch1-s001 · 0:10" in html
    assert "<span class='pill todo'>not in use</span>" in html
    assert "class='split pin-player'" in html, "the compact pinned player under 62rem (ADR 0101)"
    assert "src='/media/ch1-s001/preview?from=0.000&to=10.000'" in html
    assert "<details class=how><summary>How this page works</summary>" in html
    assert html.count("class='btn p'") == 1, "one primary"
    assert "href='/scene/ch1-s001/listen'" in html and "href='/chapter/ch1/bible'" in html
    for s in pages.EDITOR_SCRIPTS:
        assert f"/static/{s}?v=" in html, s


def test_the_editor_is_for_movie_scenes_only(client):
    r = client.get("/scene/ch1-s002/edit")
    assert r.status_code == 404 and "href='/scene/ch1-s002/listen'" in r.text
    assert client.get("/scene/ch1-s001/edit").status_code == 200
    assert client.get("/scene/nope/edit").status_code == 404


def test_the_editor_scripts_are_served():
    from fleet_review import pages

    assert {"editor-plan.js", "editor.js"} <= set(pages.assets())


def test_the_compact_player_pins_to_the_top_under_62rem():  # ADR 0101
    import re

    from cssfacts import css, decls

    blocks = re.finditer(r"@media \(max-width: 61\.99rem\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}", css())
    assert any(".split.pin-player .player {" in m.group(1) for m in blocks), (
        "inside the under-62rem block"
    )
    assert decls(".split.pin-player .player")["position"] == "sticky"
    assert decls(".split.pin-player .player")["top"] == "var(--bar-h, 3.5rem)"
    assert decls(".split.pin-player .stage video")["height"] == "var(--player-compact-h)"
    assert decls(".pin-player")["--player-compact-h"] == "9rem"
    assert decls("#edit [hidden]")["display"] == "none"
```

`editor.js` does not exist until Task 9; `assets()` must still list it, so Step 3 creates it as a stub with one
comment line, which Task 9 replaces.

Append to `review/tests/test_styleguide.py`:

```python
def test_the_inventory_has_the_compact_pinned_player():  # ADR 0101
    html = styleguide.page()
    assert "sect>Compact pinned player <span>.split.pin-player</span>" in html
    sample = re.search(r"<div class='split pin-player'[^>]*>", html)
    assert sample and "data-sg-measure" in sample.group(0)
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --project review pytest review/tests/test_pages.py review/tests/test_styleguide.py -q -k "editor or compact"`
Expected: FAIL (`AttributeError: ... 'editor_page'`, the CSS selectors missing).

- [ ] **Step 3: Implement**

Create `review/src/fleet_review/static/editor.js` with this one line (Task 9 writes the script):

```js
// The scene editor's page script (ADR 0100): Task 9 of the scene editor plan.
```

`pages.py`: add `"editor-plan.js", "editor.js"` to `assets()`:

```python
    names += ["listen-review.js", "history.js", "editor-plan.js", "editor.js"]
```

and add after `listen_page`:

```python
EDITOR_SCRIPTS: tuple[str, ...] = ("pass2join.js", "listen-plan.js", "editor-plan.js", "editor.js")
EDITOR_HOW = (
    "Each entry is checked as you type, with pass 2's own rules. Entries with a problem stay open; the rest fold. "
    "Play span plays exactly the entry's time in the player. Clear empties an entry so you can write it fresh.",
    "A text over its cap does not stop the draft becoming the scene's pass 2; the other problems do.",
)
EDITOR_NOT_MOVIE = (
    "The scene editor is for movie scenes: an in-engine scene keeps its pass 2 as the run wrote it."
)


def editor_page(view: SceneView) -> str:
    """The scene editor (ADR 0100), as the approved mockup: header with the one primary (Save, then "Use as the
    scene's pass 2"), the How fold, the player beside the entries (pinned compact under 62rem, ADR 0101), and This
    scene under the entries. editor.js fills it from /api/scene/{scene}/edit."""
    s = view.borders
    start, hi = view.start.value, view.end.value
    lo = snap(start)
    scene, ch = esc(s.scene), esc(s.chapter)
    player = (
        "<div class=player><div class=stage><div class=screen>"
        f"<video id=video controls preload=auto src='/media/{scene}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        "</div><p class=transport><span id=clock class='num dim'></span></p></div></div>"
    )
    entries = (
        "<section class=script-sec aria-labelledby=entries-title>"
        "<div class=script-head><h2 id=entries-title>Entries</h2><div class=script-tools>"
        "<span id=dirty class=dirty aria-live=polite></span>"
        "<button type=button id=next-problem aria-describedby=next-why>Next problem &rarr;</button>"
        "<span id=next-why class=reason hidden>No problems left.</span></div></div>"
        "<div id=start hidden><p class=empty>No draft yet.</p><p id=start-note class=note hidden></p>"
        "<div class=btns><button type=button id=start-model hidden>Start from the model's answer</button>"
        "<button type=button id=start-failed hidden>Start from the failed answer</button>"
        "<button type=button id=start-blank>Start blank</button></div></div>"
        "<ol id=entries class=script></ol>"
        "<div class=tail><section><h2>This scene</h2>"
        f"<p class=dim>Movie scene, {_mss(hi - start)} · <span id=fact-counts></span></p>"
        "<div class=btns><button type=button id=stop-using hidden>Stop using</button></div>"
        f"<ul class=rail-links><li><a href='/scene/{scene}/listen'>Listen to the scene</a></li>"
        f"<li><a href='/chapter/{ch}/bible'>Character bible, {ch}</a></li></ul></section></div></section>"
    )
    primary = (
        "<button type=button id=primary class='btn p' aria-describedby=primary-why hidden>Save</button>"
        "<span id=primary-why class=why hidden></span>"
    )
    body = frame(
        kicker=f"Scene {s.scene} · {_mss(hi - start)}",
        title="Edit pass 2",
        status=("todo", "not in use"),
        summary="",
        fact="No draft yet",
        primary=primary,
        work=f"<div class='split pin-player'>{player}{entries}</div><div id=said class=sr-only aria-live=polite></div>",
        how="".join(f"<p>{esc(p)}</p>" for p in EDITOR_HOW),
    )
    body = (
        f"<section id=edit data-scene='{scene}' data-chapter='{ch}' data-start='{start:.3f}' "
        f"data-end='{hi:.3f}' data-clip-start='{lo:.3f}'>{body}</section>"
    )
    return _page(f"Edit {s.scene}", body, crumb=scene, scripts=EDITOR_SCRIPTS)


def editor_not_movie(view: SceneView) -> str:
    scene = esc(view.borders.scene)
    body = (
        f"<p class=backline><a class=back href='/scene/{scene}/listen'>&larr; Back to the listening room</a></p>"
        f"<h1>No scene editor here</h1><p>{esc(EDITOR_NOT_MOVIE)}</p>"
    )
    return _page(f"Edit {view.borders.scene}", body, crumb=scene)
```

`app.py`: after the `/scene/{scene}/listen` route add:

```python
    @app.get("/scene/{scene}/edit", response_class=HTMLResponse)
    def edit_page(scene: str):
        _, view, _ = view_of(scene)
        if view.borders.kind != "movie":  # ADR 0100: movie scenes only
            return HTMLResponse(pages.editor_not_movie(view), status_code=404)
        return pages.editor_page(view)
```

`review.css`: after the `.split` and `.player` rules (line 1036) add:

```css
/* ---- the compact player pinned to the top under 62rem (ADR 0101): the video at a reduced height and its
   transport stay in view above the work; wide screens keep the sticky player beside it ---- */
.pin-player { --player-compact-h: 9rem; }
@media (max-width: 61.99rem) {
  .split.pin-player .player { position: sticky; top: var(--bar-h, 3.5rem); z-index: 4; background: var(--paper);
    padding-block: var(--space-2); border-bottom: 1px solid var(--rule); }
  .split.pin-player .stage { padding: var(--space-2); }
  .split.pin-player .stage video { height: var(--player-compact-h); max-height: none; }
  .split.pin-player .script-head { position: static; }
}
/* ---- the scene editor (ADR 0100) ---- */
.ctx2 { display: grid; gap: var(--space-4); grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); }
.ctx2 .rail-links { font-size: var(--step--1); }
#edit [hidden] { display: none; }
```

`styleguide.py`: after the "Leftover player" `_row(...)` (line 412-423) add:

```python
(
    _row(
        "Compact pinned player",
        ".split.pin-player",
        [
            _cell(
                "under 62rem (ADR 0101)",
                "<div class='split pin-player' data-sg-measure><div class=player><div class=stage>"
                "<video controls preload=metadata></video></div>"
                "<p class=transport><span class='num dim'>Entry 3 · 0:41–0:52</span></p></div></div>",
                canon=light,
            )
        ],
    ),
)
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --project review pytest review/tests/test_pages.py review/tests/test_styleguide.py -q`
Expected: PASS.

- [ ] **Step 5: Design check, full suite, check, commit**

Run `node review/tools/design-check.mjs` (the styleguide now carries the new row; expect ALL PASS). Then
`uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), and:

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/review.css review/src/fleet_review/static/editor.js review/src/fleet_review/styleguide.py review/tests/test_pages.py review/tests/test_styleguide.py
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): scene editor page and the compact pinned player under 62rem (ADR 0101)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 9: The page script, the demo's failed answer, and the browser checks

**Files:**
- Modify (replace the stub): `review/src/fleet_review/static/editor.js`
- Modify: `review/src/fleet_review/demo.py`, `review/tests/test_demo.py`
- Create: `review/tools/editor-check.mjs`
- Modify: `review/tools/design-check.mjs`, `scripts/check.sh`

**Interfaces:**
- Consumes: Task 4-6's API (`GET|POST /api/scene/{scene}/edit`, payload with `context`), Task 7's `EditorPlan`,
  Task 8's page ids; `review.js`'s `post(url, body)`, `toast(message, error, undo)`, `toastDismiss()`;
  `cdp.mjs`'s `startDemo`, `startEdge`, `demoFolder`, `click`, `sleep`.
- Produces: `window.SceneEditor` (read-only `data` and `answers`, for the checks); the demo's
  `d1-s001/pass2.failed.json`; `node review/tools/editor-check.mjs`; `/scene/d1-s001/edit` in the design check.

- [ ] **Step 1: Write the failing tests and checks**

Append to `review/tests/test_demo.py`:

```python
def test_the_demo_ships_a_failed_answer_for_the_movie(tmp_path, fake_ffmpeg):
    # ADR 0100: the scene editor's demo starts from it; invented text, codes only in problems
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    doc = json.loads((data / "d1-s001" / "pass2.failed.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "pass2-failed-v1" and doc["scene"] == "d1-s001"
    assert [e["id"] for e in doc["entries"]] == ["card", "silent:1", "silent:2", "recap"]
    assert all(set(p) == {"id", "code"} for p in doc["problems"])
```

(`json` and `build` are already imported in `test_demo.py`; if `build` is imported inside each test there, import
it the same way here.)

Create `review/tools/editor-check.mjs`:

```js
// The scene editor in a real browser, on `fleet-review demo` data (ADR 0100, ADR 0101): d1-s001 (the movie) has an
// invented failed answer; its v1 draft is deleted first in this check's own demo folder. Start from the failed answer;
// problems open, clean entries fold; live checks as you type; the primary's states and reason; Save; Next problem;
// Play span pauses at the span's end; Clear with Undo; Use with Undo; Stop using with Undo; the compact player
// pinned under 62rem.
//   node review/tools/editor-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { existsSync, readFileSync, unlinkSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const NAME = "fleet-review-editor-check";
const PAGE = "/scene/d1-s001/edit";
const J = JSON.stringify;

let demo, b;
try {
  demo = await startDemo(NAME);
  const dir = join(demoFolder(NAME), "d1-s001");
  for (const f of ["pass2-draft.json", "pass2.json", "pass2.hand.json", "pass2.before-hand.json"])
    if (existsSync(join(dir, f))) unlinkSync(join(dir, f));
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
    await b.until("document.getElementById('edit')?.dataset.ready === '1'", 30000);
    await sleep(200);
  };
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const waitToast = t => b.until(`document.getElementById('toast').textContent.startsWith(${J(t)})`, 8000);
  const S = () => b.js(`(() => {
    const rows = [...document.querySelectorAll('#entries > li')];
    return { n: rows.length, open: rows.map(li => li.querySelector('.rowbtn').getAttribute('aria-expanded') === 'true'),
      states: rows.map(li => li.dataset.state), pill: document.querySelector('.phead .pstat .pill').textContent,
      origin: document.querySelector('.phead .pstat .dim').textContent, label: document.getElementById('primary').textContent,
      off: document.getElementById('primary').disabled, why: document.getElementById('primary-why').hidden ? '' : document.getElementById('primary-why').textContent,
      dirty: document.getElementById('dirty').textContent, facts: document.getElementById('fact-counts').textContent }; })()`);
  const type = async (i, field, text) => {
    await b.js(`(() => { const t = document.getElementById('ta-${i}-${field}'); t.focus(); t.value = ${J(text)};
      t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  };
  const openRow = async i => {
    if (!(await b.js(`document.querySelector('#entry-${i} .rowbtn').getAttribute('aria-expanded') === 'true'`)))
      await click(b, `#entry-${i} .rowbtn`);
  };

  await load();
  check("no draft: the start buttons offer the failed answer and blank, not the model", await b.js(`!document.getElementById('start').hidden
    && !document.getElementById('start-failed').hidden && document.getElementById('start-model').hidden
    && document.getElementById('primary').hidden`), "");
  await click(b, "#start-failed");
  await waitToast("Draft started.");
  let s = await S();
  check("the failed answer's four entries are drawn", s.n === 4, J(s));
  check("entries with a problem are open, clean ones fold", J(s.open) === J([true, false, false, true])
        && J(s.states) === J(["problem", "clean", "clean", "problem"]), J(s));
  check("the header says not in use, started from the failed answer", s.pill === "not in use"
        && s.origin === "Started from the failed answer", J(s));
  check("Use is disabled with its reason beside it", s.label === "Use as the scene's pass 2" && s.off
        && s.why === "2 entries still have problems." && await b.js(
          "document.getElementById('primary').getAttribute('aria-describedby') === 'primary-why'"), J(s));
  check("the card says who it names too early, and that there is no stand-in yet", await b.js(`(() => {
    const t = document.querySelector('#entry-0 .notes').textContent;
    return t.includes('names someone not shown yet: Cass.') && t.includes('No stand-in yet.')
      && !!document.querySelector('#entry-0 .notes a[href^="/chapter/d1/bible"]'); })()`),
        await b.js("document.querySelector('#entry-0 .notes').textContent"));
  check("This scene counts the entries by state", s.facts === "4 entries: 2 with problems, 2 clean", s.facts);
  check("every textarea has a visible label", await b.js(`[...document.querySelectorAll('#entries textarea')]
    .every(t => (document.querySelector('label[for="' + t.id + '"]')?.textContent || '').trim() !== '')`), "");

  await openRow(1);
  await type(1, "brief", "x".repeat(120));
  check("the counter says how far over the cap", await b.js(
    "document.querySelector('#entry-1 .count').textContent") === "120 / 100 · 20 over", await b.js("document.querySelector('#entry-1 .count').textContent"));
  await type(1, "brief", "A gull lands.");
  await type(0, "brief", "The watcher waits.");
  await type(0, "full", "The watcher waits on the sea wall as the boats come in.");
  s = await S();
  check("a fixed entry's problem goes as you type; Save becomes the primary", s.states[0] === "clean"
        && s.label === "Save" && !s.off && s.dirty === "Not saved", J(s));
  await click(b, "#primary");
  await waitToast("Saved");
  s = await S();
  check("Save says Saved; Use is the primary again with one problem left", s.label === "Use as the scene's pass 2"
        && s.off && s.why === "1 entry still has problems." && s.dirty === "", `${await toastText()} ${J(s)}`);

  await b.js("document.getElementById('ta-0-brief').focus(); 0");
  await click(b, "#next-problem");
  check("Next problem opens and focuses the next broken entry", await b.js(
    "document.activeElement?.id === 'ta-3-brief'"), await b.js("document.activeElement?.id"));
  await type(3, "brief", "The boats are in.");
  await type(3, "full", "By dusk every boat is in and the watcher has gone home.");
  await click(b, "#primary");
  await waitToast("Saved");
  s = await S();
  check("no problems left: Use is enabled, no reason, Next problem disabled with its reason", !s.off && s.why === ""
        && await b.js("document.getElementById('next-problem').disabled && !document.getElementById('next-why').hidden"), J(s));

  // Play span: silent:1 sits at 6.2 s for 1.3 s on the 0.0 clip, so it stops at 7.5 s
  await openRow(1);
  await b.js("document.getElementById('video').muted = true; 0");
  await click(b, "#entry-1 [data-act=play]");
  await b.until("document.getElementById('video').paused && document.getElementById('video').currentTime > 7", 15000);
  const at = await b.js("document.getElementById('video').currentTime");
  check("Play span pauses at the span's end", at >= 7.49 && at <= 7.75, at);
  check("the clock names the entry and its span", await b.js("document.getElementById('clock').textContent") === "Entry 2 · 0:06–0:08",
        await b.js("document.getElementById('clock').textContent"));

  await openRow(2);
  await click(b, "#entry-2 [data-act=clear]");
  await waitToast("Cleared entry 3");
  check("Clear empties the entry and offers Undo", await b.js("document.getElementById('ta-2-brief').value === '' && !!document.querySelector('#toast .undo')"), await toastText());
  await click(b, "#toast .undo");
  check("Undo puts the cleared texts back", await b.js("document.getElementById('ta-2-brief').value") === "The bell sways.",
        await b.js("document.getElementById('ta-2-brief').value"));

  await click(b, "#primary");
  await waitToast("This draft is now the scene's pass 2");
  s = await S();
  const pass2 = () => existsSync(join(dir, "pass2.json")) ? JSON.parse(readFileSync(join(dir, "pass2.json"), "utf8")) : null;
  check("Use writes the hand-made pass2.json and says so, with Undo", pass2()?.producer === "hand" && s.pill === "in use"
        && s.off && s.why === "This draft is the scene's pass 2." && !!(await b.js("document.querySelector('#toast .undo')")), J(s));
  await click(b, "#toast .undo");
  await waitToast("Undone.");
  check("Undo after Use takes the hand-made file away", pass2() === null && (await S()).pill === "not in use", "");

  await click(b, "#primary");
  await waitToast("This draft is now the scene's pass 2");
  await click(b, "#stop-using");
  await waitToast("Stopped using this draft");
  check("Stop using moves the file aside", pass2() === null && existsSync(join(dir, "pass2.hand.json")), "");
  await click(b, "#toast .undo");
  await waitToast("Undone.");
  check("Undo after Stop using puts it back", pass2()?.producer === "hand", "");

  await b.send("Emulation.setDeviceMetricsOverride", { width: 600, height: 800, deviceScaleFactor: 1, mobile: false });
  await load();
  await b.js("window.scrollTo(0, document.body.scrollHeight); 0");
  await sleep(300);
  const lay = await b.js(`(() => { const p = document.querySelector('.split.pin-player .player').getBoundingClientRect();
    const bar = document.querySelector('header.bar').getBoundingClientRect();
    return { pos: getComputedStyle(document.querySelector('.split .player')).position, top: Math.round(p.top),
      bar: Math.round(bar.bottom), h: Math.round(p.height), scrollW: document.documentElement.scrollWidth }; })()`);
  check("under 62rem the compact player stays pinned under the bar, nothing scrolls sideways",
        lay.pos === "sticky" && Math.abs(lay.top - lay.bar) <= 2 && lay.h < 320 && lay.scrollW <= 600, J(lay));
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

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --project review pytest review/tests/test_demo.py -q -k failed_answer` (FAIL: no file), then
`node review/tools/editor-check.mjs` (FAIL: `#start-failed` stays hidden, `edit` never ready).

- [ ] **Step 3: The demo's failed answer**

In `review/src/fleet_review/demo.py`, near the other module constants add:

```python
FAILED_SCENE = (
    "d1-s001"  # the movie: the scene editor's demo starts from its failed answer (ADR 0100)
)
FAILED_TEXTS = {  # invented; the card names Cass before the game shows her, the recap is empty
    "card": (
        "Cass watches the harbour.",
        "Cass watches the harbour from the sea wall as the boats come in.",
    ),
    "silent:1": ("A gull lands.", "A gull lands on the harbour rail."),
    "silent:2": ("The bell sways.", "The harbour bell sways in the wind."),
    "recap": ("", ""),
}
```

and before `_write_pass2` add:

```python
def _failed_answer(s: dict, rows: list[dict], lines: list[dict], cfg: dict) -> dict:
    """An invented pass2.failed.json for the movie, in fleet_worker.pass2.run's shape (ADR 0100)."""
    sk = pass2rules.build_skeleton(s["kind"], s["start"], s["end"], lines, [], pass2rules.merge_shots(rows), cfg,
                                   cfg["fallback_cps"])  # fmt: skip
    entries = []
    for e in sk["entries"]:
        brief, full = FAILED_TEXTS[e["id"]]
        entries.append(
            {**e, "brief": brief, "full": full}
            | ({"importance": "detail"} if e["type"] == "silent" else {})
        )
    return {"schema": "pass2-failed-v1", "scene": s["scene"], "kind": s["kind"], "key": "0" * 64,
            "prompt_version": "pass2-v4", "model": "demo-model", "entries": entries,
            "problems": [{"id": "card", "code": "name"}, {"id": "recap", "code": "empty"}]}  # fmt: skip
```

In `_write_pass2`, at the end of the loop body for a `DRAFTS` scene (after the `for name, texts, meta in made:`
loop), add:

```python
        if s["scene"] == FAILED_SCENE:
            (folder / "pass2.failed.json").write_text(
                json.dumps(_failed_answer(s, rows, lines, cfg), indent=1) + "\n", encoding="utf-8"
            )
```

and add `"d1-s001/pass2.failed.json"` to the `written` list in `build` (after `"d1-s001/pass2-draft.json"`).

- [ ] **Step 4: The page script**

Replace `review/src/fleet_review/static/editor.js` with:

```js
// The scene editor (ADR 0100): one draft per movie scene, checked as you type with pass 2's own rules
// (editor-plan.js), saved with a hash guard, and made the scene's pass 2 with Use. Every action confirms with a
// toast; Clear, Use and Stop using carry Undo (design rule 2). The server's check on Save and on Use decides.
(function () {
  "use strict";
  const E = EditorPlan, $ = id => document.getElementById(id);
  const root = $("edit");
  if (!root) return;
  const url = `/api/scene/${root.dataset.scene}/edit`;
  const start = parseFloat(root.dataset.start), end = parseFloat(root.dataset.end);
  const clipStart = parseFloat(root.dataset.clipStart), dur = end - start;
  const video = $("video"), list = $("entries");
  let data = null, answers = [], saved = [], busy = false, stopAt = null, current = -1, opened = null;

  const el = (tag, cls, text) => {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  };
  const button = (text, cls) => { const b = el("button", cls, text); b.type = "button"; return b; };
  const clone = x => JSON.parse(JSON.stringify(x));
  const describe = (btn, why, on) => (on ? btn.setAttribute("aria-describedby", why) : btn.removeAttribute("aria-describedby"));
  const dirty = () => JSON.stringify(answers) !== JSON.stringify(saved);
  const problems = () => (data.draft ? E.byEntry(E.check(data, answers), answers) : new Map());
  const statesOf = probs => data.draft.entries.map(e => E.stateOf(probs.get(e.id) || []));
  const spanAt = i => E.spanOf(data.draft.entries[i], data.draft.firstLineAt, dur);

  function take(p) {
    data = { ...p, context: p.context || (data && data.context) || { shots: [], lines: [], stand_ins: {}, bible: "" } };
    saved = data.draft ? E.answersOf(data.draft) : [];
    answers = clone(saved);
  }
  async function load() {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`could not load the scene's draft (${r.status})`);
    take(await r.json());
  }

  // ---- drawing ----
  function draw() {
    const has = !!data.draft;
    $("start").hidden = has;
    list.hidden = !has;
    if (!has) { list.replaceChildren(); drawStart(); sync(); return; }
    const probs = problems();
    list.replaceChildren(...data.draft.entries.map((e, i) => row(e, i, probs.get(e.id) || [])));
    opened = new Set(data.draft.entries.filter((e, i) => !$(`ed-${i}`).hidden).map(e => e.id));
    sync(probs);
  }
  function drawStart() {
    const s = data.sources || {}, note = $("start-note");
    $("start-model").hidden = !s.model;
    $("start-failed").hidden = !s.failed;
    note.hidden = !data.draft_error;
    note.textContent = data.draft_error || "";
    for (const id of ["start-model", "start-failed", "start-blank"]) {
      $(id).disabled = !!data.draft_error || busy;
      describe($(id), "start-note", !!data.draft_error);
    }
  }
  function row(e, i, probs) {
    const li = el("li", "lrow text"), b = button("", "rowbtn"), ed = el("div", "editor");
    li.id = `entry-${i}`;
    li.dataset.id = e.id;
    ed.id = `ed-${i}`;
    b.setAttribute("aria-controls", ed.id);
    b.append(el("span", "k", E.labelOf(i)), el("span", "txt"), el("span", "st"));
    b.addEventListener("click", () => toggle(i));
    const open = opened ? opened.has(e.id) : E.stateOf(probs) !== "clean";
    b.setAttribute("aria-expanded", String(open));
    ed.hidden = !open;
    ed.append(el("div", "notes"), ...fields(e, i), ...importance(e, i), buttons(i), context(e, i));
    li.append(b, ed);
    paint(li, i, probs);
    return li;
  }
  function fields(e, i) {
    const [bcap, fcap] = E.capsOf(e.type, data.config);
    return [["brief", "Brief", bcap, 2], ["full", "Full", fcap, 4]].map(([field, label, cap, rows]) => {
      const f = el("div", "field"), lab = el("div", "lab"), l = el("label", "", label), count = el("span", "count num");
      const ta = document.createElement("textarea");
      ta.id = `ta-${i}-${field}`;
      l.htmlFor = ta.id;
      ta.rows = rows;
      ta.value = answers[i][field];
      ta.dataset.field = field;
      count.dataset.cap = String(cap);
      ta.addEventListener("input", () => { answers[i][field] = ta.value; current = i; refresh(); });
      lab.append(l, count);
      f.append(lab, ta);
      return f;
    });
  }
  function importance(e, i) {
    if (!E.PROPOSES.includes(e.type)) return [];
    const wrap = el("div", "imp"), lab = el("span", "", "Importance"), seg = el("span", "seg");
    lab.id = `imp-${i}`;
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-labelledby", lab.id);
    for (const v of ["essential", "detail"]) {
      const b = button(v);
      b.dataset.imp = v;
      b.addEventListener("click", () => {
        answers[i].importance = answers[i].importance === v ? null : v; // pressing the pressed value clears it
        current = i;
        refresh();
      });
      seg.appendChild(b);
    }
    wrap.append(lab, seg);
    return [wrap];
  }
  function buttons(i) {
    const [a, b] = spanAt(i), btns = el("div", "btns");
    const play = button(`Play span ${E.mss(a)}–${E.mss(b)}`), clear = button("Clear", "linkish");
    play.dataset.act = "play";
    clear.dataset.act = "clear";
    play.addEventListener("click", () => playSpan(i));
    clear.addEventListener("click", () => clearEntry(i));
    btns.append(play, clear);
    return btns;
  }
  function lineItem(l) {
    const li = el("li");
    li.append(el("b", "", l.who || "Someone"), " ", l.text ? `“${l.text}”` : el("span", "dim", "(script table not loaded)"));
    return li;
  }
  function context(e, i) {
    const c = E.contextOf(e, spanAt(i), data.context.shots, data.context.lines);
    const panel = el("div", "ref-panel ctx2"), shots = el("div"), lines = el("div");
    const sl = el("ul", "rail-links"), ll = el("ul", "rail-links");
    for (const s of c.shots) {
      const li = el("li"), note = E.shotNote(s);
      li.append(el("b", "", `Shot ${s.shot}`), " ", el("span", "dim", E.mss(s.t)));
      if (note) li.append(el("br"), note);
      sl.appendChild(li);
    }
    if (!c.shots.length) sl.appendChild(el("li", "dim", "No shots in this span."));
    for (const l of c.lines) ll.appendChild(lineItem(l));
    if (c.before) { const li = lineItem(c.before); li.prepend(el("span", "dim", "Just before: ")); ll.appendChild(li); }
    if (!c.lines.length && !c.before) ll.appendChild(el("li", "dim", "No lines in this span."));
    shots.append(el("p", "sect", "Shots"), sl);
    lines.append(el("p", "sect", "Lines in this span"), ll);
    panel.append(shots, lines);
    return panel;
  }
  function helper(name) {
    const si = data.context.stand_ins[name.toLowerCase()], n = el("p", "note plain");
    if (si && si.stand_in) { n.append(el("b", "", "Refer to them as"), " ", si.stand_in); return n; }
    const a = el("a", "", `${name} on the bible page`);
    a.href = (si && si.href) || data.context.bible;
    n.append(el("b", "", "No stand-in yet."), " ", a);
    return n;
  }
  function notes(li, probs) {
    const seen = new Set(), out = [];
    for (const p of probs) {
      const text = E.noteOf(p);
      if (!text || seen.has(text)) continue;
      seen.add(text);
      const n = el("p", "note conflict");
      n.append(el("b", "", "Problem"), " ", text);
      out.push(n);
      if (p.code === "name") for (const name of p.names) out.push(helper(name));
    }
    li.querySelector(".notes").replaceChildren(...out);
  }
  // one entry's row, counters, importance and notes, from the answers as typed
  function paint(li, i, probs) {
    const a = answers[i], txt = li.querySelector(".txt"), st = li.querySelector(".st"), state = E.stateOf(probs);
    txt.textContent = a.brief.trim() || "(empty)";
    txt.classList.toggle("dim", !a.brief.trim());
    st.replaceChildren(...(state === "problem" ? [el("span", "pill bad", "problem")]
      : state === "over" ? [el("span", "pill todo", "over its cap")] : []));
    li.dataset.state = state;
    for (const ta of li.querySelectorAll("textarea")) {
      if (ta.value !== a[ta.dataset.field]) ta.value = a[ta.dataset.field];
      const count = ta.closest(".field").querySelector(".count"), c = E.counter(ta.value, Number(count.dataset.cap));
      count.textContent = c.text;
      count.classList.toggle("over", c.over);
    }
    li.querySelectorAll("[data-imp]").forEach(b => {
      const on = a.importance === b.dataset.imp;
      b.setAttribute("aria-pressed", String(on));
      b.toggleAttribute("data-saved", on && saved[i].importance === b.dataset.imp); // a saved answer, rule 4
    });
    notes(li, probs);
  }
  function refresh() {
    const probs = problems();
    data.draft.entries.forEach((e, i) => paint($(`entry-${i}`), i, probs.get(e.id) || []));
    sync(probs);
  }

  // ---- the header, the dirty line, Next problem and This scene follow the state ----
  function sync(probs = data.draft ? problems() : new Map()) {
    const has = !!data.draft, states = has ? statesOf(probs) : [];
    const d = has && dirty(), hard = states.filter(s => s === "problem").length;
    const pill = document.querySelector(".phead .pstat .pill"), origin = document.querySelector(".phead .pstat .dim");
    pill.className = `pill ${data.in_use ? "ok" : "todo"}`;
    pill.textContent = data.in_use ? "in use" : "not in use";
    origin.textContent = has ? E.originText(data.draft.started_from) : "No draft yet";
    const btn = $("primary"), why = $("primary-why"), s = E.primaryState({ dirty: d, hard, inUse: data.in_use });
    btn.hidden = !has;
    btn.textContent = s.label;
    btn.dataset.act = s.act;
    btn.disabled = s.disabled || busy;
    why.textContent = s.why;
    why.hidden = !has || !s.why;
    describe(btn, "primary-why", !why.hidden);
    $("dirty").textContent = d ? "Not saved" : "";
    const next = has ? E.nextProblem(states, current) : -1;
    $("next-problem").hidden = !has;
    $("next-problem").disabled = next < 0;
    $("next-why").hidden = !has || next >= 0;
    describe($("next-problem"), "next-why", has && next < 0);
    $("fact-counts").textContent = has ? E.factCounts(states) : "no draft yet";
    $("stop-using").hidden = !data.hand;
    $("stop-using").disabled = busy;
  }
  function clock(i) {
    const [a, b] = spanAt(i);
    $("clock").textContent = `${E.labelOf(i)} · ${E.mss(a)}–${E.mss(b)}`;
  }
  function toggle(i, force) {
    const li = $(`entry-${i}`), b = li.querySelector(".rowbtn"), ed = $(`ed-${i}`);
    const open = force ?? ed.hidden;
    ed.hidden = !open;
    b.setAttribute("aria-expanded", String(open));
    if (open) opened.add(data.draft.entries[i].id); else opened.delete(data.draft.entries[i].id);
    if (open) { current = i; clock(i); }
    sync();
  }

  // ---- Play span: exactly the entry's range, then pause ----
  function watch() {
    if (stopAt === null) return;
    if (video.currentTime >= stopAt || video.ended) { stopAt = null; video.pause(); return; }
    requestAnimationFrame(watch);
  }
  function playSpan(i) {
    const [a, b] = spanAt(i);
    current = i;
    clock(i);
    stopAt = start - clipStart + b;
    video.currentTime = start - clipStart + a;
    video.play().then(() => requestAnimationFrame(watch)).catch(() => { stopAt = null; });
  }
  video.addEventListener("timeupdate", () => { if (stopAt !== null && video.currentTime >= stopAt) watch(); });
  // a pause by hand before the end drops the stop (the stop's own pause clears stopAt first)
  video.addEventListener("pause", () => { stopAt = null; });

  // ---- actions ----
  function clearEntry(i) {
    const before = clone(answers[i]);
    answers[i] = { ...answers[i], brief: "", full: "" };
    current = i;
    refresh();
    $(`ta-${i}-brief`).focus();
    toast(`Cleared entry ${i + 1}`, false, () => { answers[i] = before; refresh(); });
  }
  async function request(body, said, undo) {
    if (busy) return;
    busy = true;
    toastDismiss(); // an older Undo must not stay live under a new request
    sync();
    try {
      const r = await post(url, body);
      take(r);
      draw();
      toast(said, false, undo ? () => undo(r.result) : null);
    } catch (e) {
      toast(e.message, true);
    } finally {
      busy = false;
      if (data.draft) sync(); else drawStart();
    }
  }
  const undoing = body => request(body, "Undone.", null);
  $("primary").addEventListener("click", () => {
    if (busy || $("primary").disabled) return;
    if ($("primary").dataset.act === "save")
      request({ action: "save", base: data.draft_sha, entries: answers }, "Saved", null);
    else
      request({ action: "use", base: data.draft_sha }, "This draft is now the scene's pass 2",
        res => undoing({ action: "undo-use", sha: res.sha, replaced: res.replaced }));
  });
  $("stop-using").addEventListener("click", () =>
    request({ action: "stop" }, "Stopped using this draft as the scene's pass 2",
      res => undoing({ action: "undo-stop", sha: res.sha })));
  for (const [id, from] of [["start-model", "model"], ["start-failed", "failed"], ["start-blank", "blank"]])
    $(id).addEventListener("click", () => { opened = null; request({ action: "start", from }, "Draft started.", null); });
  $("next-problem").addEventListener("click", () => {
    const i = E.nextProblem(statesOf(problems()), current);
    if (i < 0) return;
    toggle(i, true);
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    $(`entry-${i}`).scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
    $(`ta-${i}-brief`).focus({ preventScroll: true });
  });

  window.SceneEditor = { get data() { return data; }, get answers() { return answers; } };
  load().then(draw).catch(e => toast(e.message, true)).finally(() => { root.dataset.ready = "1"; });
})();
```

`request` keeps the open and folded entries across a Save or a Use (`opened` is kept); a start resets it so the
first draw opens what has problems.

- [ ] **Step 5: Wire the checks in**

`scripts/check.sh` line 40: add `editor-check` to the list:

```bash
  for t in js-check cleanup-check bible-check names-check design-check browser-check chapter-check listen-check pass2-check editor-check; do
```

`review/tools/design-check.mjs`: add the route after `/scene/d1-s003/listen`:

```js
  ["/scene/d1-s001/edit", `document.getElementById('edit')?.dataset.ready === '1' && ${V}.readyState >= 2`, "editor draft"],
```

add `demoFolder` to its `./cdp.mjs` import and `existsSync, unlinkSync` to its `node:fs` import (add the import
line `import { existsSync, unlinkSync } from "node:fs";` if it has none, and `import { join } from "node:path";`
likewise), add an OPEN action:

```js
    "editor draft": async () => { // the editor on d1-s001: the first visit starts a draft from the failed answer
      if (await b.js("!document.getElementById('start').hidden")) {
        await click(b, "#start-failed");
        await b.until("document.querySelectorAll('#entries > li').length === 4", 10000);
      }
    },
```

and right after `demo = await startDemo("fleet-review-design-check");` delete the movie's v1 draft so the editor
can open:

```js
  const v1 = join(demoFolder("fleet-review-design-check"), "d1-s001", "pass2-draft.json");
  if (existsSync(v1) && !JSON.parse(readFileSync(v1, "utf8")).schema) unlinkSync(v1); // the editor opens v2 only
```

(`readFileSync` from `node:fs` as well.)

- [ ] **Step 6: Run everything to see it pass**

Run, in order:
- `uv run --project review pytest review/tests/test_demo.py -q` (PASS)
- `node review/tools/js-check.mjs` (PASS)
- `node review/tools/editor-check.mjs` (expect `ALL PASS`)
- `node review/tools/design-check.mjs` (expect `ALL PASS`; a finding on the editor is fixed in the page or CSS
  with canonical components, never by adding a DRIFT entry)
- `node review/tools/listen-check.mjs` (PASS: the demo's new file must not change the room)

If the editor check's Play span reading is off by more than its window in CI, widen nothing: read
`video.currentTime` against `stopAt` in the page and fix `watch()`. If the card shows no name problem, Cass is not
guarded in d1-s001 on the demo's names: print `SceneEditor.data.checks.guarded` in the page and put a guarded
speaker of `demo.NAMES` (one shown only from a later scene) in `FAILED_TEXTS["card"]` and the check's expected note.

- [ ] **Step 7: Full suites, check, commit**

Run `uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add review/src/fleet_review/static/editor.js review/src/fleet_review/demo.py review/tests/test_demo.py review/tools/editor-check.mjs review/tools/design-check.mjs scripts/check.sh
git -c core.safecrlf=false commit -F - <<'EOF'
feat(review): the scene editor's page script, demo failed answer and browser check (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 10: The listening room stops editing drafts and links to the editor

**Files:**
- Modify: `review/src/fleet_review/app.py` (delete `save_draft`), `review/src/fleet_review/listen.py` (delete
  `apply_texts`), `review/src/fleet_review/pages.py` (`listen_page`), `review/src/fleet_review/static/listen-panel.js`
- Modify tests: `review/tests/test_listen.py`, `review/tests/test_pages.py`, `review/tools/listen-check.mjs`

**Interfaces:**
- Consumes: `listen.blank_draft_v2`, `listen.context`, `chapter_dirs` is not needed (tests build the context with
  `listen.context(room, scenes, view, room / "ch1", room / "table")`).
- Produces: `POST /api/scene/{scene}/draft` is gone (404); the room's draft column is read-only; the listening room
  of a movie scene links "Edit in the scene editor" (`/scene/{scene}/edit`); `#draft-create` is gone.

- [ ] **Step 1: Write the failing tests**

In `review/tests/test_listen.py`, extend the imports:

```python
from fleet_review import listen, pass2rules
from fleet_review.sources import load_scenes
from fleet_review.state import scene_views
from fleet_review.store import Store
```

and add after the `make_client` fixture:

```python
def blank_v2(room, scene="ch1-s002", write=True) -> dict:
    """A v2 draft as the scene editor's Start blank builds it (the room no longer creates drafts, ADR 0100)."""
    scenes = load_scenes(room)
    view = scene_views(scenes, Store(room / "review" / "blank-v2.db"))[scene]
    ctx = listen.context(room, scenes, view, room / "ch1", room / "table")
    cfg = listen.load_config(room)
    doc = listen.blank_draft_v2(ctx, cfg, pass2rules.speech_cps(listen.read_rate(room), cfg))
    if write:
        listen.write_json_atomic(room / scene / listen.DRAFT, doc)
    return doc


def test_the_room_no_longer_creates_or_saves_drafts(make_client, room):
    c = make_client()
    assert c.post("/api/scene/ch1-s002/draft", json={"action": "create"}).status_code in (404, 405)
    assert not (room / "ch1-s002" / listen.DRAFT).exists()
```

Append to `review/tests/test_pages.py`:

```python
def test_the_listening_room_links_a_movie_to_the_scene_editor(data, store):
    from fleet_review import pages

    movie = pages.listen_page(_view(data, store, "ch1-s001"))
    assert "<li><a href='/scene/ch1-s001/edit'>Edit in the scene editor</a></li>" in movie
    assert "draft-create" not in movie and "Start a draft" not in movie
    assert "/scene/ch1-s002/edit" not in pages.listen_page(_view(data, store)), (
        "in-engine scenes have no editor"
    )
```

and remove `"draft-create",` from `LISTEN_IDS`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --project review pytest review/tests/test_listen.py review/tests/test_pages.py -q -k "no_longer or scene_editor"`
Expected: FAIL (the draft is created with 200; no editor link).

- [ ] **Step 3: Remove draft creation and editing**

`app.py`: delete the whole `@app.post("/api/scene/{scene}/draft")` route (`save_draft`, lines 1669-1712). Keep
`texts_from` (the `/api/scene/{scene}/pass2` route uses it).

`listen.py`: delete `apply_texts` (lines 606-620); nothing else calls it. Update `apply_entries`'s docstring
"as apply_texts does for a v1 draft" to "as pass 2 does".

`pages.py` `listen_page`: the links and the empty state become

```python
links = (
    f"<li><a href='/scene/{scene}'>Borders</a></li><li><a href='/history/{scene}'>History</a></li>"
    + (f"<li><a href='/scene/{scene}/pass2'>Pass 2 texts</a></li>" if has_v2 else "")
    + (
        f"<li><a href='/scene/{scene}/edit'>Edit in the scene editor</a></li>" if movie else ""
    )  # ADR 0100
)
```

```python
        "<div id=script-empty hidden><p class=empty>No draft and no pass 2 output yet.</p></div>"
```

`static/listen-panel.js`:
- in `editor(col, id)`, right after `const ta = document.createElement("textarea");` add
  `ta.readOnly = col === "draft"; // the scene editor owns drafts (ADR 0100)`;
- in the same function replace `if ("importance" in answers[col][id]) ed.appendChild(importance(col, id));` with
  `if (col !== "draft" && "importance" in answers[col][id]) ed.appendChild(importance(col, id));`;
- in the `save-edits` handler delete the `if (todo.includes("draft")) { ... }` block (lines 327-334) and replace the
  three lines after `sync();` that choose the toast with

  ```js
    if (!done.length) toast(failed.message, true);
    else undoable(R.saveMessage(done), undoAll);
  ```

  (the comment "two requests, not atomic" goes with the half-saved branch);
- delete the `$("draft-create").addEventListener(...)` statement (lines 361-364).

- [ ] **Step 4: Rewrite the tests that made drafts through the room**

In `review/tests/test_listen.py`:
- `test_a_scene_without_lines_json_still_plays`: replace its last two lines with
  `with pytest.raises(listen.NotReady): blank_v2(room)`.
- `test_a_scene_whose_lines_are_all_unplaced`: replace `doc = c.post(DRAFT_URL, json=CREATE).json()["draft"]` with
  `doc = blank_v2(room)`.
- `test_routes_refuse_a_scene_that_does_not_exist`: drop the `("post", "/api/scene/nope/draft")` case.
- `test_create_draft_builds_a_v2_draft_from_the_skeleton`: rename to
  `test_a_blank_v2_draft_is_built_from_the_skeleton`, take `(room)` only, start with `doc = blank_v2(room)`, keep
  the assertions on `doc` (schema, scene, producer, kind, snap_t; no summary or lines; the orientation; empty
  texts; the box's order, shots and importance; seq), drop the client, the file comparison and the 409 line.
- `test_a_draft_file_with_unknown_keys_is_reported_not_served`: drop its last two lines (the POST save).
- `test_the_payload_carries_each_documents_schema_the_scaffolding_and_the_marks`: replace
  `c.post(DRAFT_URL, json=CREATE)` with `blank_v2(room)`.
- `machine_v2`: replace its first two lines with `draft = blank_v2(room, write=False)`.
- Delete these tests (they test the removed route): `test_create_draft_needs_the_shots_and_takes_no_other_fields`,
  `test_save_draft_writes_the_texts_atomically`, `test_a_hand_draft_may_keep_a_text_empty`,
  `test_save_draft_refuses_and_leaves_the_file` (with its parametrize), `test_save_draft_refuses_unknown_body_keys`,
  `test_save_draft_without_the_table_explains`, `test_a_movie_draft_flags_a_brief_longer_than_its_gap`,
  `test_save_draft_on_a_v2_draft_writes_texts_and_importance_onto_its_own_entries`,
  `test_save_draft_on_a_v2_draft_refuses_bad_entries_and_scaffolding_and_leaves_the_file`,
  `test_the_two_schemas_are_not_mixed_and_the_message_names_migrate_drafts`.
- Then delete the helpers and constants no test uses any more (`grep -n "DRAFT_URL\|CREATE\b\|save_body\|V1_MOVIE"
  review/tests/test_listen.py` must print nothing that is only a definition).

In `review/tools/listen-check.mjs`:
- the `[empty]` block (lines 842-856) becomes:

```js
  // a scene with no draft: the empty state says so; a movie's room links to the scene editor (ADR 0100)
  const draftFile = join(demoFolder("fleet-review-listen-check"), "d1-s001", "pass2-draft.json");
  const original = readFileSync(draftFile);
  try {
    unlinkSync(draftFile);
    await open("d1-s001");
    check("[empty] with no draft and no pass 2 output, the room says so and offers no draft of its own", await b.js(
      "!document.getElementById('script-empty').hidden && document.getElementById('draft-create') === null"), "");
    check("[empty] a movie's room links to the scene editor", await b.js(
      "!!document.querySelector(\"a[href='/scene/d1-s001/edit']\")"), "");
  } finally {
    writeFileSync(draftFile, original);
  }
```

- in the `[off grid]` block (lines 906-925), replace

```js
    await click(b, "#draft-create");
    await b.until("document.getElementById('toast').textContent === 'Draft started.'", 5000);
```

with a v2 draft written beside the shot list, then a reload:

```js
    writeFileSync(join(offDir, "pass2-draft.json"), JSON.stringify({ schema: "pass2-v2", scene: "d1-s008", kind: "evt",
      producer: "hand", snap_t: 1, flags: [], entries: [
        { id: "orientation", seq: 1, type: "orientation", importance: "essential", shots: [1], brief: "", full: "" },
        { id: "box:demo_008:16", seq: 2, type: "box", event: "demo_008", order: 16, shots: [1], importance: null,
          brief: "", full: "" }] }));
    await open("d1-s008");
```

  (if the room needs more fields on a box entry, copy the fields a box entry has in the demo's
  `d1-s003/pass2-draft.json`, with invented empty texts);
- the edit block (lines 714-791) edits pass 2's column instead of the draft's. Replace it with:

```js
  // an edit: counter near the cap, Save edits appears; a refused save; a saved one with Undo. Pass 2's column: the
  // draft is read-only in the room, the scene editor owns drafts (ADR 0100)
  await open("d1-s002"); // hearing the draft
  await openText("demo_002:3");
  check("[draft] the draft's texts are read-only here", await b.js(
    `${ta("draft", "demo_002:3", "brief")}.readOnly && !document.querySelector('#script .editor .imp')`), "");
  await hearCol("machine");
  await pauseAt(3.0);
  await openText("demo_002:3");
  const before3 = await b.js(`${ta("machine", "demo_002:3", "brief")}.value`);
  await type("machine", "demo_002:3", "brief", "x".repeat(121));
  check("[editor] the counter says how far over the cap", await b.js(
    `${ta("machine", "demo_002:3", "brief")}.closest('.field').querySelector('.count').textContent`) === "1 over", "");
  check("[editor] an edit shows Save edits and the count", await b.js(
    "!document.getElementById('save-edits').hidden && document.getElementById('dirty').textContent === '1 change not saved'"
    + " && !document.getElementById('save-edits').disabled"), "");
  await click(b, "#save-edits");
  const CAP = "line demo_002:3 brief is 121 characters; the cap is 120";
  await b.until(`document.getElementById('toast').textContent.includes(${J(CAP)})`, 5000);
  check("[editor] an edit over its cap is refused", (await toastText()).includes(CAP)
        && await b.js("document.getElementById('toast').classList.contains('error')"), await toastText());
  const edited = "The courier lifts a satchel from the cobbles.";
  await type("machine", "demo_002:3", "brief", edited);
  await press(b, "f");
  check("[editor] an edit is spoken before it is saved",
        await b.until(`window.__said.some(x => x.text === ${J(edited)})`, 3000), JSON.stringify(await said()));
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Pass 2 edits saved.')", 5000);
  check("[save] Save edits says what it saved, with Undo", await toastText() === "Pass 2 edits saved. Undo", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  await openText("demo_002:3");
  check("[save] Undo puts the earlier pass 2 text back", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === before3,
        await b.js(`${ta("machine", "demo_002:3", "brief")}.value`));
  const draft3 = await b.js("ListenRoom.data.draft.lines.find(e => e.order === 3).brief");
  const postsBefore = posts.length;
  await click(b, "#script .editor [data-act=use]");
  check("[editor] Use the draft's text copies it in, nothing saved", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === draft3
        && (await toastText()).startsWith("Draft's text copied in.") && posts.length === postsBefore,
        `${await toastText()} | ${posts.slice(postsBefore).join(" ")}`);
  check("[editor] after Use the draft's text, focus is on the brief", await b.js(
    `document.activeElement === ${ta("machine", "demo_002:3", "brief")}`), await b.js("document.activeElement?.outerHTML.slice(0, 80)"));
  await type("machine", "demo_002:3", "brief", edited);
  check("[editor] an edit after Use the draft's text drops its Undo", await b.js("!document.querySelector('#toast .undo')"), await toastText());
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Pass 2 edits saved.')", 5000);
  await open("d1-s002", null);
  await openText("demo_002:3");
  check("[save] a pass 2 edit is shown from the corrections log", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");
  // a save that worked is said as saved even when the reload after it fails (the page's next GET .../listen fails once)
  await hearCol("machine");
  await type("machine", "demo_002:4", "brief", "The bell rings twice.");
  await b.js(`(() => { const real = window.fetch;
    window.fetch = (u, o) => /\\/listen$/.test(String(u)) ? (window.fetch = real, Promise.resolve(new Response("down", { status: 503 }))) : real(u, o);
    return 0; })()`);
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Pass 2 edits saved')", 5000);
  check("[save] a failed reload after a save still says what saved, with Undo", await toastText() === "Pass 2 edits saved. Undo"
        && await b.js("document.getElementById('dirty').textContent") === "", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
```

  The helpers it uses (`open`, `openText`, `hearCol`, `ta`, `type`, `pauseAt`, `toastText`, `said`, `posts`, `J`,
  `press`) are the check's own; the half-saved checks are gone with the draft's save. If `brief3`/`brief4` are
  now unused, delete their definitions.

- [ ] **Step 5: Run the narrow tests, then the room's browser check**

Run: `uv run --project review pytest review/tests/test_listen.py review/tests/test_pages.py -q` (PASS),
`node review/tools/js-check.mjs` (PASS), `node review/tools/listen-check.mjs` (expect `ALL PASS`; fix only a
selector or a message the rewrite got wrong, never a check's intent), `node review/tools/design-check.mjs`
(ALL PASS).

- [ ] **Step 6: Full suite, check, commit**

Run `uv run --project review pytest review/tests -q` (PASS), `bash scripts/check.sh` (all OK), then:

```bash
git add review/src/fleet_review/app.py review/src/fleet_review/listen.py review/src/fleet_review/pages.py review/src/fleet_review/static/listen-panel.js review/tests/test_listen.py review/tests/test_pages.py review/tools/listen-check.mjs
git -c core.safecrlf=false commit -F - <<'EOF'
refactor(review): the listening room no longer edits drafts; movie scenes link to the scene editor (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

---

## Task 11: Full verification and the learning log

**Files:**
- Modify: `docs/learning-log.md`

**Interfaces:**
- Consumes: every task above, merged.
- Produces: one learning-log entry; ADRs 0100 and 0101 stay Proposed (no change to them or to
  `docs/adr/README.md`, which already lists both as Proposed).

- [ ] **Step 1: Run every suite on the merged branch**

Run, one after another, and read each summary line:
- `uv run --project worker pytest worker/tests -q` (PASS)
- `uv run --project review pytest review/tests -q` (PASS)
- `bash scripts/check.sh review-js` (every check `ok`, `editor-check` included)
- `bash scripts/check.sh` (all stages OK)

- [ ] **Step 2: One end-to-end look by hand on the demo**

Run `uv run --project review fleet-review demo` and open `/scene/d1-s001/edit` (the demo's v1 draft must be
deleted first in the demo folder the command prints). Start from the failed answer, fix the two entries, Save, Use,
open `/scene/d1-s001/pass2` (it says "Made by hand in the scene editor."), then Stop using. Stop the demo; leave no
process running.

- [ ] **Step 3: The learning-log entry**

Append to `docs/learning-log.md` an entry in the file's existing format: what was built (the failed answer file,
the hand-made pass2.json the run never touches, the editor page with live checks mirrored from `pass2rules` and
tested on the shared golden files, the compact pinned player), what was learned (a browser mirror of a server rule
stays honest only when both read the same golden files; a hash guard plus Undo keeps a single-user tool safe
without locks across tabs; the hand-made file is the same document as the model's, so review and export needed
only a trust exception), and the numbers: the task count, the test counts from the summary lines above, the wall
time from the first to the last commit (`git log --format='%ci' main..HEAD | sed -n '1p;$p'`), and $0 compute.
Record any failed attempt during the build with what it taught.

- [ ] **Step 4: Commit**

```bash
git add docs/learning-log.md
git -c core.safecrlf=false commit -F - <<'EOF'
docs: the scene editor in the learning log (ADR 0100)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF
EOF
```

Ship with `scripts/ship-pr.sh --hold` (ADRs 0100 and 0101 await the maintainer's approval).

---

## Self-Review

**Spec coverage.**
- Section 1 (worker): the failed answer file, atomic, replaced, deleted on success, split scenes keep passed
  calls → Task 1; hand-made skip with status and log `hand` → Task 2.
- Section 2 (hand-made pass2.json: producer, nulls, checks, based_on, started_from, flags rebuilt; reviewed and
  exported like any other) → Task 3 (loading, page, queue, export, `answer_flags`) and Task 5 (`hand_doc`).
- Section 3 (drafts: three create actions with 409, Save with the hash guard, Clear with Undo, Use with codes-only
  400, `pass2.before-hand.json`, failed file deleted, Undo, Stop using to `pass2.hand.json`) → Tasks 4, 5, 9;
  the listening room drops create, save and editing and links the editor → Task 10.
- Section 4 (page: header, primary states and reason, How fold, sticky player and compact pinned player, entries
  open or folded, Next problem, problems in plain words, counters, Play span, Clear, shots and lines, name helper,
  This scene, evt 404) → Tasks 6, 7, 8, 9.
- Section 5 (checks while typing, the server decides) → Task 7 (mirror on the golden files) and Tasks 4-5 (server).
- Section 6 (testing) → each task's tests; page tests in Task 9's `editor-check.mjs` and the design check.

**Placeholder scan.** No step says TBD or "similar to"; every code step carries its code. Two steps name a
fallback the builder applies only if the demo data differs from what was read (Task 9 Step 6, Task 10 Step 4);
each names the exact file and value to use.

**Type consistency.** `editor.FAILED`/`run.FAILED` are the same file name; the failed file's keys match between
`run.failed_doc` and `editor.read_failed`; `Outcome.answer`/`problems` are keyword fields added last, so window's
positional `Outcome(...)` calls keep their meaning; the payload keys Task 4 produces are the ones `editor.js` reads
(`draft`, `draft_sha`, `draft_error`, `sources`, `hand`, `in_use`, `checks`, `config`, `scaffolding`, `context`,
`result`); `EditorPlan` names used in `editor.js` are all exported in Task 7.

**Review focus.** Each of the five lines names a test in its owning task (Tasks 1, 2, 4, 5, 7).
