# Pass 2 Windows Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `fleet-pass2 run` writes a complete, checked `pass2.json` for a scene too big for one model call by running it as ~10,000-token windows plus a recap call.

**Architecture:** A new `fleet_worker/pass2/window.py` cuts a scene's skeleton between shot-tied entries (pure `plan`), builds each call's bundle, and drives the calls through the existing `run.run_scene` with a new prompt version `pass2-v4w` and a `partial` check mode; the joined answer is checked as a whole scene and written as one `pass2.json`. Scenes that fit keep today's path, prompt (`pass2-v4`) and cache key.

**Tech Stack:** Python 3.13, pytest, uv (`uv run --project worker pytest ...`), Ollama (only for the final manual run).

**Spec:** `docs/superpowers/specs/2026-12-09-pass2-windows-design.md` (ADR 0099, Proposed).

## Global Constraints

- Window budget: `10000` estimated tokens (`bundle.estimate`, 3 characters a token).
- New prompt version: `pass2-v4w`, only for split scenes; its `config.OPTIONS` equal `pass2-v4`'s. `run.PROMPT` stays `"pass2-v4"`.
- A single-call scene's cache key, prompt version and output must not change.
- `card` and `orientation` go in window 1; `recap` gets its own call after the last window; every other entry is shot-tied.
- Each call cached in `<scene>/pass2.windows/` as `w1.json` … `wN.json`, `recap.json`.
- All or nothing: a failed call writes no `pass2.json`; an existing one stays untouched.
- Joined `pass2.json`: schema `pass2-v2`, `prompt_version: "pass2-v4w"`, `key` = `cache_key(inp, digest, "pass2-v4w")` of the whole scene, new field `windows: N`.
- `review/pass2-runs.jsonl` lines gain `windows` (int or null) and `failed_call` (`"w6"`, `"recap"`, `"joined"` or null).
- Console and log carry codes and numbers only, never model or game text.
- Never call a model or touch `D:/` in tests. Edit files with Edit/Write only (no Python/sed rewrites: a Windows text-mode rewrite turns LF into CRLF). Do not run `scripts/check.sh`.
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3iAXsB6gkvooMdfaiF`

## Ruling recorded against the spec

- The spec says `window_budget` is a key of `pass2-config.json`. That file's keys are mirrored in the review app (`fleet_review/pass2-config.json`, `pass2rules.CONFIG_KEYS`) with parity tests, and the room tunes only `snap_t`. Ruling: the budget is a module constant `config.WINDOW_BUDGET = 10000` beside `MAX_NUM_CTX` (ADR 0098 set that precedent). Cost if wrong: moving it into the config file later is one small change. Task 5 updates the spec line.

## Review Focus

1. A shot-tied entry with no shots (the fixture's `choice:demo_002:5` has `shots: []`): it must land in the window its `seq` order puts it in, and window shot ranges must still cover every shot exactly once. Test in Task 3.
2. The model re-answering an id from `earlier_entries`: the window must fail `extra` and be repaired like any other problem, never be silently merged. Test in Task 4.
3. A re-run after a mid-scene failure must not re-ask finished windows (cached), and a changed earlier window must re-ask everything after it. Test in Task 4.
4. A scene with no `recap` entry in its skeleton (an `evt` scene) must not make a recap call. Test in Task 4.
5. A split scene's old `pass2.json` from a single-call `pass2-v4` run must be replaced on success (its key differs) and kept on failure. Test in Task 4.

---

### Task 1: A `partial` check mode and a prompt version for `run_scene`

**Files:**
- Modify: `worker/src/fleet_worker/pass2/rules.py` (`validate_answer`, ~line 330)
- Modify: `worker/src/fleet_worker/pass2/run.py` (`Outcome`, `run_scene`; extract `scene_doc`)
- Modify: `review/src/fleet_review/pass2rules.py` (`validate_answer`, ~line 559)
- Test: `worker/tests/test_pass2_rules.py`, `worker/tests/test_pass2_run.py`, `review/tests/test_pass2rules.py`

**Interfaces:**
- Produces: `rules.validate_answer(answer, kind, skeleton, checks, cfg, *, draft=False, partial=False) -> list[dict]` (partial skips only `check_skeleton`).
- Produces: `run.Outcome(scene, status, detail, first_codes, windows: int | None = None, failed_call: str | None = None)`.
- Produces: `run.run_scene(inp, ask_fn, model, digest, cfg, cps, out_path, *, version: str = PROMPT, partial: bool = False) -> Outcome` (uses `version` for `cache_key`, `budget` and the doc's `prompt_version`).
- Produces: `run.scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg) -> dict` (the document `run_scene` writes today, built in one place).

- [ ] **Step 1: Write the failing tests**

In `worker/tests/test_pass2_rules.py` (reuse the file's existing imports and fixtures; if it has no SceneInput fixture, build one as `test_pass2_run.py`'s `inp` fixture does):

```python
def test_partial_skips_only_the_whole_scene_structure_check(inp):
    # a window of an evt scene: no orientation, seq not 1..n
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    answer = {
        "entries": [
            {
                "id": e["id"],
                "brief": "A courier waits.",
                "full": "A courier waits by the tower.",
                "importance": "detail",
            }
            for e in part
        ]
    }
    with pytest.raises(rules.SkeletonError):
        rules.validate_answer(answer, inp.kind, part, inp.checks, CFG)
    assert rules.validate_answer(answer, inp.kind, part, inp.checks, CFG, partial=True) == []


def test_partial_still_applies_the_other_rules(inp):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    answer = {
        "entries": [
            {"id": e["id"], "brief": "x", "full": "y", "importance": "detail"} for e in part
        ]
        + [{"id": "silent:99", "brief": "x", "full": "y", "importance": "detail"}]
    }
    codes = {
        p["code"]
        for p in rules.validate_answer(answer, inp.kind, part, inp.checks, CFG, partial=True)
    }
    assert "extra" in codes
```

In `worker/tests/test_pass2_run.py`:

```python
def test_run_scene_with_another_version_keys_and_records_that_version(inp, tmp_path):
    out = (
        tmp_path / "p.json"
    )  # pass2-v3 is a real older version with its own prompt file and OPTIONS
    got = run.run_scene(
        inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out, version="pass2-v3"
    )
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert got.status == "written"
    assert doc["prompt_version"] == "pass2-v3"
    assert (
        doc["key"]
        == bundle.cache_key(inp, "d" * 64, "pass2-v3")
        != bundle.cache_key(inp, "d" * 64, run.PROMPT)
    )


def test_the_default_version_is_unchanged(inp, tmp_path):
    out = tmp_path / "p.json"
    run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["prompt_version"] == "pass2-v4" and doc["key"] == bundle.cache_key(
        inp, "d" * 64, "pass2-v4"
    )
    assert "windows" not in doc


def test_run_scene_partial_accepts_a_window_skeleton(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    ans = {
        "entries": [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    }
    got = run.run_scene(
        sub, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True
    )
    assert got.status == "written"
```

(Add `import dataclasses` at the top of `test_pass2_run.py`.)

In `review/tests/test_pass2rules.py`, the mirror:

```python
def test_partial_skips_only_the_structure_check_in_the_mirror_too():
    import inspect

    assert inspect.signature(pass2rules.validate_answer).parameters["partial"].default is False
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_rules.py worker/tests/test_pass2_run.py -q`
Expected: FAIL (`unexpected keyword argument 'partial'` / `'version'`).
Run: `uv run --project review pytest review/tests/test_pass2rules.py -q -k partial`
Expected: FAIL (`KeyError: 'partial'`).

- [ ] **Step 3: Implement**

`rules.validate_answer` (and the identical change in `review/src/fleet_review/pass2rules.py`):

```python
def validate_answer(answer, kind: str, skeleton: list[dict], checks: Checks, cfg: dict, *,
                    draft: bool = False, partial: bool = False) -> list[dict]:  # fmt: skip
    """... partial: the skeleton is one window of a split scene (ADR 0099): every rule but the whole-scene
    structure check, which runs on the joined answer."""
    if not partial:
        check_skeleton(kind, skeleton)
```

`run.py`:

```python
@dataclass(frozen=True)
class Outcome:
    scene: str
    status: str  # written | cached | skipped | failed
    detail: str  # codes and numbers only: never model or game text
    first_codes: list[str]  # problem codes of the first answer (rule 5 and 7 counts per model)
    windows: int | None = None  # a split scene's window count (ADR 0099)
    failed_call: str | None = None  # "w3", "recap" or "joined" when a split scene failed (ADR 0099)


def scene_doc(inp: SceneInput, key: str, model: str, digest: str, version: str, entries: list[dict],
              problems: list[dict], cps: float, cfg: dict) -> dict:  # fmt: skip
    over = [p["message"] for p in problems if p["code"] == "cap"]
    doc = {"schema": "pass2-v2", "scene": inp.scene, "kind": inp.kind, "key": key, "model": model,
           "model_digest": digest, "prompt_version": version, "names_sha256": inp.names_sha256,
           "bible_sha256": inp.bible_sha256, "checks": checks_doc(inp.checks),
           "flags": inp.flags + answer_flags(entries, cps, cfg["gap_margin"])
           + ([{"flag": "over-cap", "reasons": over}] if over else []), "entries": entries}  # fmt: skip
    if inp.first_line_at is not None:
        doc["firstLineAt"] = inp.first_line_at
    return doc
```

In `run_scene`: add `*, version: str = PROMPT, partial: bool = False`; replace `PROMPT` with `version` in `cache_key(...)` and `budget(...)`; pass `partial=partial` to `validate_answer`; replace the inline doc with `doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)`. Keep `Outcome` a frozen dataclass if it is one today (check the decorator above it).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_rules.py worker/tests/test_pass2_run.py -q` → PASS.
Run: `uv run --project review pytest review/tests/test_pass2rules.py -q` → PASS.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/pass2/rules.py worker/src/fleet_worker/pass2/run.py review/src/fleet_review/pass2rules.py worker/tests/test_pass2_rules.py worker/tests/test_pass2_run.py review/tests/test_pass2rules.py
git commit -m "feat(pass2): a partial check mode and a prompt version for run_scene (ADR 0099)"
```

---

### Task 2: The `pass2-v4w` prompt and the window budget

**Files:**
- Create: `worker/src/fleet_worker/prompts/pass2-v4w.txt`
- Modify: `worker/src/fleet_worker/pass2/config.py` (`OPTIONS`, constants near `MAX_NUM_CTX` line 30)
- Test: `worker/tests/test_pass2_run.py`

**Interfaces:**
- Produces: `config.WINDOW_BUDGET = 10000`, `config.WINDOW_PROMPT = "pass2-v4w"`, `config.OPTIONS["pass2-v4w"]`.

- [ ] **Step 1: Write the failing tests**

```python
from fleet_worker.packaged import load_prompt


def test_the_window_prompt_is_v4_plus_one_paragraph_about_earlier_entries():
    v4, v4w = load_prompt("pass2-v4"), load_prompt("pass2-v4w")
    assert "earlier_entries" in v4w and "earlier_entries" not in v4
    assert v4w.startswith(
        v4.split("Answer with JSON only")[0]
    )  # v4's text unchanged up to the answer format
    assert v4w.rstrip().endswith(v4.rstrip().split("\n\n")[-1])  # same answer format paragraph last


def test_the_window_prompt_has_v4s_options_and_v4_stays_the_single_call_prompt():
    assert config.OPTIONS[config.WINDOW_PROMPT] == config.OPTIONS["pass2-v4"]
    assert run.PROMPT == "pass2-v4" and config.WINDOW_PROMPT == "pass2-v4w"
    assert config.WINDOW_BUDGET == 10000
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_run.py -q -k "window_prompt"`
Expected: FAIL (no such prompt / attribute).

- [ ] **Step 3: Implement**

Copy the file: `cp worker/src/fleet_worker/prompts/pass2-v4.txt worker/src/fleet_worker/prompts/pass2-v4w.txt`. With the Edit tool, replace its first comment line with:

```
# pass2-v4w (pass2-v4 plus "earlier_entries", for a scene split into windows; ADR 0099)
```

and insert this paragraph (followed by a blank line) immediately before the paragraph starting `Answer with JSON only:`:

```
A scene too long for one INPUT comes in parts. Then "shots" holds only this part's shots, and "earlier_entries",
when present, lists descriptions already written, each with its "id", "brief" and "full": the part just before
this one, or for a "recap" the whole scene in order. They are context: keep people, places and wording consistent
with them, and do not repeat what they already say. Never answer an id from "earlier_entries"; answer exactly the
entries in "entries".
```

In `config.py` beside `MAX_NUM_CTX`:

```python
WINDOW_BUDGET = (
    10000  # a split scene's window, estimated tokens (ADR 0099: 10k beat 20k on ch1-s001)
)
WINDOW_PROMPT = "pass2-v4w"  # the prompt of a split scene's calls (ADR 0099); single-call scenes keep run.PROMPT
```

and in `OPTIONS`, after `"pass2-v4"`:

```python
    "pass2-v4w": {  # v4's options; the prompt adds earlier_entries for a split scene (ADR 0099)
        **...copy pass2-v4's keys and values literally...
    },
```

(Write the dict literally with the same keys and values as `"pass2-v4"`, not a reference, matching how the file writes each version.) If the wheel lists prompt files explicitly (`grep -n "prompts" worker/pyproject.toml`), add the new file there.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_run.py -q` → PASS.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/prompts/pass2-v4w.txt worker/src/fleet_worker/pass2/config.py worker/tests/test_pass2_run.py
git commit -m "feat(pass2): the pass2-v4w window prompt and a 10k window budget (ADR 0099)"
```

---

### Task 3: Cutting a scene into windows (`window.plan`, bundles)

**Files:**
- Create: `worker/src/fleet_worker/pass2/window.py`
- Test: `worker/tests/test_pass2_window.py`

**Interfaces:**
- Consumes: `config.WINDOW_BUDGET`, `config.WINDOW_PROMPT`, `config.MAX_NUM_CTX`, `config.OPTIONS`, `config.caps_of(type_, cfg)`, `bundle.estimate(version, payload)`, `bundle.SceneInput`, `bundle.Skip(scene, reason)`.
- Produces:
  - `START_TYPES = {"card", "orientation"}`, `END_TYPES = {"recap"}`
  - `@dataclass(frozen=True) class Window: index: int; entries: list[dict]; first_shot: int | None; last_shot: int | None` (entries are skeleton entries in `seq` order; shot range inclusive; `None` when the window holds no shots)
  - `plan(inp: SceneInput, cfg: dict, budget: int = config.WINDOW_BUDGET) -> list[Window] | Skip`
  - `bundle_for(inp: SceneInput, w: Window, earlier: list[dict]) -> dict`
  - `recap_bundle(inp: SceneInput, written: list[dict]) -> dict`
  - `context_of(entries: list[dict]) -> list[dict]` (`[{"id", "brief", "full"}]` from written entries)

- [ ] **Step 1: Write the failing tests**

```python
import pytest
from fleet_worker.pass2 import bundle, config, window
from pass2_fixtures import make_chapter

CFG = config.defaults()


@pytest.fixture
def inp(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    # evt scene: orientation [1], box:demo_002:3 [2], silent:1 [3], silent:2 [4], silent:3 [5], choice:demo_002:5 []


def base(inp):
    """The estimate of a window with no shots and no entries: the floor every budget must clear."""
    return bundle.estimate(config.WINDOW_PROMPT, {**inp.bundle, "shots": [], "entries": []})[1]


def test_a_budget_that_fits_everything_makes_one_window(inp):
    ws = window.plan(inp, CFG, budget=10**6)
    assert len(ws) == 1 and [e["id"] for e in ws[0].entries] == [e["id"] for e in inp.skeleton]


def test_cuts_fall_between_entries_and_every_shot_is_in_exactly_one_window(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)  # about one entry with its shot per window
    assert len(ws) > 1
    ids = [e["id"] for w in ws for e in w.entries]
    assert ids == [e["id"] for e in inp.skeleton]  # every entry once, in order
    shots = [
        s for w in ws if w.first_shot is not None for s in range(w.first_shot, w.last_shot + 1)
    ]
    assert shots == [s["shot"] for s in inp.bundle["shots"]]


def test_the_start_entries_are_in_window_1(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    assert ws[0].entries[0]["type"] == "orientation"
    assert all(e["type"] not in window.START_TYPES for w in ws[1:] for e in w.entries)


def test_an_entry_without_shots_stays_in_seq_order(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    last = ws[-1]
    assert last.entries[-1]["id"] == "choice:demo_002:5"


def test_recap_is_not_in_any_window(inp):
    recap = {
        **inp.skeleton[-1],
        "id": "recap",
        "type": "recap",
        "shots": [],
        "seq": len(inp.skeleton) + 1,
    }
    import dataclasses

    with_recap = dataclasses.replace(inp, skeleton=inp.skeleton + [recap])
    ws = window.plan(with_recap, CFG, budget=10**6)
    assert all(e["type"] != "recap" for w in ws for e in w.entries)


def test_an_entry_too_big_for_the_largest_context_skips_the_scene_naming_it(inp, monkeypatch):
    monkeypatch.setattr(
        config, "MAX_NUM_CTX", base(inp) + config.OPTIONS[config.WINDOW_PROMPT]["num_predict"] + 10
    )
    got = window.plan(inp, CFG, budget=base(inp) + 5)
    assert isinstance(got, bundle.Skip) and "orientation" in got.reason


def test_window_bundles_carry_only_their_shots_and_entries_and_the_earlier_entries(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    w2 = ws[1]
    earlier = [{"id": "orientation", "brief": "b", "full": "f"}]
    b = window.bundle_for(inp, w2, earlier)
    assert [s["shot"] for s in b["shots"]] == list(range(w2.first_shot, w2.last_shot + 1))
    assert [e["id"] for e in b["entries"]] == [e["id"] for e in w2.entries]
    assert b["earlier_entries"] == earlier and b["dialogue"] == inp.bundle["dialogue"]
    assert "earlier_entries" not in window.bundle_for(inp, ws[0], [])


def test_the_recap_bundle_has_no_shots_and_every_written_entry(inp):
    written = [{"id": e["id"], "brief": "b", "full": "f", "type": e["type"]} for e in inp.skeleton]
    b = window.recap_bundle(inp, written)
    assert b["shots"] == [] and [e["id"] for e in b["earlier_entries"]] == [
        e["id"] for e in inp.skeleton
    ]
    assert set(b["earlier_entries"][0]) == {"id", "brief", "full"}
```

(The fixture scene has no `recap` in its bundle entries; `recap_bundle` must select `entries` by `type in END_TYPES` from `inp.bundle["entries"]`, giving `[]` here, which is fine for this test. If `base(inp) + 150` does not split the fixture into more than one window, print `bundle.estimate` for one-entry windows and pick the margin from that; the assertions are what matter.)

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_window.py -q`
Expected: FAIL (`No module named ... window`).

- [ ] **Step 3: Implement `window.py`**

```python
"""A pass 2 scene too big for one call, run as windows (ADR 0099): cut between shot-tied entries, window 1 holds the
start entries (card, orientation), recap gets its own call that reads every window's entries."""

from __future__ import annotations

from dataclasses import dataclass

from . import config
from .bundle import SceneInput, Skip, estimate

START_TYPES = {"card", "orientation"}
END_TYPES = {"recap"}


@dataclass(frozen=True)
class Window:
    index: int
    entries: list[dict]
    first_shot: int | None
    last_shot: int | None


def context_of(entries: list[dict]) -> list[dict]:
    return [
        {"id": e["id"], "brief": e.get("brief", ""), "full": e.get("full", "")} for e in entries
    ]


def _placeholder(entries: list[dict], cfg: dict) -> list[dict]:
    """The previous window's entries at their caps: what the next window's earlier_entries may cost at most."""
    out = []
    for e in entries:
        b, f = config.caps_of(e["type"], cfg)
        out.append({"id": e["id"], "brief": "x" * b, "full": "x" * f})
    return out


def _bundle(
    inp: SceneInput, entries: list[dict], first: int | None, last: int | None, earlier: list[dict]
) -> dict:
    ids = {e["id"] for e in entries}
    shots = [] if first is None else [s for s in inp.bundle["shots"] if first <= s["shot"] <= last]
    doc = {
        **inp.bundle,
        "shots": shots,
        "entries": [x for x in inp.bundle["entries"] if x["id"] in ids],
    }
    if earlier:
        doc["earlier_entries"] = earlier
    return doc


def _spans(
    groups: list[list[dict]], lo: int | None, hi: int | None
) -> list[tuple[int | None, int | None]]:
    """Each group's inclusive shot range: from the shot after the previous range to its own last shot; the last
    group runs to the scene's last shot. (None, None) for a group that holds no shots."""
    out, after = [], None
    for i, g in enumerate(groups):
        own = [s for e in g for s in e["shots"]]
        first = lo if after is None else after + 1
        last = (
            hi
            if i == len(groups) - 1
            else max(own, default=first - 1 if first is not None else None)
        )
        if lo is None or last is None or last < first:
            out.append((None, None))
            continue
        out.append((first, last))
        after = last
    return out


def _cost(inp: SceneInput, groups: list[list[dict]], lo, hi, cfg: dict) -> int:
    """The estimate of the last group as a window (not yet the scene's last), the group before it as context."""
    first, last = _spans(groups + [[]], lo, hi)[
        -2
    ]  # a trailing empty group keeps the last real one non-final
    prev = _placeholder(groups[-2], cfg) if len(groups) > 1 else []
    return estimate(config.WINDOW_PROMPT, _bundle(inp, groups[-1], first, last, prev))[1]


def plan(inp: SceneInput, cfg: dict, budget: int = config.WINDOW_BUDGET) -> list[Window] | Skip:
    nums = [s["shot"] for s in inp.bundle["shots"]]
    lo, hi = (min(nums), max(nums)) if nums else (None, None)
    start = [e for e in inp.skeleton if e["type"] in START_TYPES]
    groups: list[list[dict]] = [list(start)]
    for e in (e for e in inp.skeleton if e["type"] not in START_TYPES | END_TYPES):
        closable = any(
            x["type"] not in START_TYPES for x in groups[-1]
        )  # never close a start-only window 1
        if closable and _cost(inp, groups[:-1] + [groups[-1] + [e]], lo, hi, cfg) > budget:
            groups.append([e])
        else:
            groups[-1].append(e)
    groups = [g for g in groups if g]
    room = config.MAX_NUM_CTX - config.OPTIONS[config.WINDOW_PROMPT]["num_predict"]
    out = []
    for i, (g, (first, last)) in enumerate(zip(groups, _spans(groups, lo, hi), strict=True), 1):
        prev = _placeholder(groups[i - 2], cfg) if i > 1 else []
        size = estimate(config.WINDOW_PROMPT, _bundle(inp, g, first, last, prev))[1]
        if size > room:
            return Skip(
                inp.scene,
                f"window {i} ({g[0]['id']}) too large even for num_ctx {config.MAX_NUM_CTX}: "
                f"~{size} tokens",
            )
        out.append(Window(i, g, first, last))
    return out


def bundle_for(inp: SceneInput, w: Window, earlier: list[dict]) -> dict:
    return _bundle(inp, w.entries, w.first_shot, w.last_shot, earlier)


def recap_bundle(inp: SceneInput, written: list[dict]) -> dict:
    ends = {e["id"] for e in inp.skeleton if e["type"] in END_TYPES}
    return {
        **inp.bundle,
        "shots": [],
        "entries": [x for x in inp.bundle["entries"] if x["id"] in ends],
        "earlier_entries": context_of(written),
    }
```

The rule the code keeps: start entries open window 1 and window 1 is never closed while it holds only them (a card needs the opening shots); each shot-tied entry joins the current window while its estimate stays within `budget`, else opens the next window; an entry's earlier shots that fall before its window's range stay with the previous window. If a test shows `_spans` mishandling a group with no shots, fix `_spans` and add the case to the tests.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_window.py -q` → PASS. Then `uv run --project worker ruff check worker/src/fleet_worker/pass2/window.py`.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/pass2/window.py worker/tests/test_pass2_window.py
git commit -m "feat(pass2): cut a scene too big for one call into windows (ADR 0099)"
```

---

### Task 4: Running a split scene (`window.run_split`)

**Files:**
- Modify: `worker/src/fleet_worker/pass2/window.py`
- Test: `worker/tests/test_pass2_window.py`

**Interfaces:**
- Consumes: Task 1's `run.run_scene(..., version=, partial=)`, `run.Outcome(..., windows=, failed_call=)`, `run.scene_doc`, `run.merge_entries`, `run._write_atomic`, `run.SOFT`, `rules.validate_answer`; Task 3's `plan`, `bundle_for`, `recap_bundle`, `context_of`; `bundle.cache_key`.
- Produces: `run_split(inp, ask_fn, model, digest, cfg, cps, out_path: Path, budget: int = config.WINDOW_BUDGET) -> Outcome` where `ask_fn(bundle, note) -> dict | None` asks with `config.WINDOW_PROMPT`.

- [ ] **Step 1: Write the failing tests** (append to `worker/tests/test_pass2_window.py`)

```python
import json

from fleet_worker.pass2 import run


def answer_for(b):
    """A valid answer for exactly the entries a call's bundle asks for."""
    out = []
    for e in b["entries"]:
        a = {
            "id": e["id"],
            "brief": "A courier waits.",
            "full": "A courier in a red scarf waits by the tower.",
        }
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        out.append(a)
    return {"entries": out}


def small(inp):
    return base(inp) + 150


def test_a_split_scene_is_written_as_one_pass2_json(inp, tmp_path):
    asked = []

    def ask(b, note):
        asked.append(b)
        return answer_for(b)

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert got.status == "written" and got.windows == len(asked) > 1
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    assert doc["prompt_version"] == "pass2-v4w" and doc["windows"] == got.windows
    assert doc["key"] == bundle.cache_key(inp, "d" * 64, "pass2-v4w")
    assert "earlier_entries" not in asked[0]
    assert [e["id"] for e in asked[1]["earlier_entries"]] == [e["id"] for e in asked[0]["entries"]]


def test_a_failed_window_writes_nothing_and_keeps_the_old_file(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    out.write_text('{"old": true}', encoding="utf-8")
    calls = []

    def ask(b, note):
        calls.append(1)
        return None if len(calls) >= 3 else answer_for(b)  # window 2 never answers JSON

    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "failed" and got.failed_call == "w2"
    assert json.loads(out.read_text(encoding="utf-8")) == {"old": True}


def test_a_rerun_resumes_at_the_failed_window(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    fail = {"on": True}
    seen = []

    def ask(b, note):
        seen.append(b["entries"][0]["id"])
        if fail["on"] and len(seen) >= 2:
            return None
        return answer_for(b)

    window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    fail["on"], seen[:] = False, []
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written"
    first_window_first_id = inp.skeleton[0]["id"]
    assert first_window_first_id not in seen  # window 1 came from its cache


def test_re_answering_an_earlier_id_fails_extra_and_is_repaired(inp, tmp_path):
    notes = []

    def ask(b, note):
        notes.append(note)
        a = answer_for(b)
        if b.get("earlier_entries") and not note:
            e0 = b["earlier_entries"][0]
            a["entries"].append({"id": e0["id"], "brief": "x", "full": "y"})
        return a

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written" and any("extra" in n for n in notes)


def test_a_scene_without_recap_makes_no_recap_call(inp, tmp_path):
    asked = []
    out = tmp_path / "ch1-s002" / "pass2.json"
    window.run_split(
        inp,
        lambda b, n: asked.append(b) or answer_for(b),
        "m:1",
        "d" * 64,
        CFG,
        15.0,
        out,
        budget=small(inp),
    )
    assert all(b["shots"] or b["entries"][0]["type"] != "recap" for b in asked)
    assert not (out.parent / "pass2.windows" / "recap.json").exists()


def test_a_cached_joined_scene_asks_nothing(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    window.run_split(
        inp, lambda b, n: answer_for(b), "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    got = window.run_split(
        inp, lambda b, n: pytest.fail("asked"), "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "cached"
```

Also a recap test: build a movie-kind variant of the fixture by replacing `inp` with `dataclasses.replace(inp, kind="movie", skeleton=..., bundle=...)` where the skeleton is `card` (seq 1, shots []), the fixture's silent entries renumbered `seq` 2.., and `recap` (last seq, shots []); add `card`/`recap` to `bundle["entries"]` by copying a silent bundle entry's shape with `id`/`type` changed and `shots: []`. Assert: the last call's bundle has `shots == []`, entries `["recap"]`, and `earlier_entries` holds every other entry in order; `card` was asked in the first call. If `rules.KIND_TYPES["movie"]` or `EXACTLY_ONE["movie"]` needs more entry types for a valid movie skeleton, read them (`grep -n "KIND_TYPES\|EXACTLY_ONE" -A8 worker/src/fleet_worker/pass2/rules.py`) and build the minimal valid skeleton.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_window.py -q -k "split or failed or rerun or earlier or recap or cached"`
Expected: FAIL (`module 'window' has no attribute 'run_split'`).

- [ ] **Step 3: Implement `run_split`** (in `window.py`)

```python
import dataclasses
import json
from pathlib import Path

from . import run as runner
from .bundle import cache_key
from .rules import validate_answer


def _call(inp, skeleton, b, name, ask_fn, model, digest, cfg, cps, parts: Path):
    sub = dataclasses.replace(inp, scene=f"{inp.scene}#{name}", bundle=b, skeleton=skeleton)
    out = runner.run_scene(
        sub,
        ask_fn,
        model,
        digest,
        cfg,
        cps,
        parts / f"{name}.json",
        version=config.WINDOW_PROMPT,
        partial=True,
    )
    if out.status not in ("written", "cached"):
        return out, None
    return out, json.loads((parts / f"{name}.json").read_text(encoding="utf-8"))["entries"]


def run_split(
    inp, ask_fn, model, digest, cfg, cps, out_path: Path, budget: int = config.WINDOW_BUDGET
):
    key = cache_key(inp, digest, config.WINDOW_PROMPT)
    if out_path.is_file():
        try:
            if json.loads(out_path.read_text(encoding="utf-8")).get("key") == key:
                return runner.Outcome(inp.scene, "cached", "", [])
        except ValueError:
            pass
    windows = plan(inp, cfg, budget)
    if isinstance(windows, Skip):
        return runner.Outcome(inp.scene, "skipped", windows.reason, [])
    parts, written, earlier, first = out_path.parent / "pass2.windows", [], [], set()
    for w in windows:
        out, got = _call(
            inp,
            w.entries,
            bundle_for(inp, w, earlier),
            f"w{w.index}",
            ask_fn,
            model,
            digest,
            cfg,
            cps,
            parts,
        )
        first |= set(out.first_codes)
        if got is None:
            return runner.Outcome(
                inp.scene,
                "failed",
                f"w{w.index}: {out.detail}",
                sorted(first),
                len(windows),
                f"w{w.index}",
            )
        written += got
        earlier = context_of(got)
    ends = [e for e in inp.skeleton if e["type"] in END_TYPES]
    if ends:
        out, got = _call(
            inp, ends, recap_bundle(inp, written), "recap", ask_fn, model, digest, cfg, cps, parts
        )
        first |= set(out.first_codes)
        if got is None:
            return runner.Outcome(
                inp.scene, "failed", f"recap: {out.detail}", sorted(first), len(windows), "recap"
            )
        written += got
    by = {e["id"]: e for e in written}
    answer = {
        "entries": [
            {k: by[e["id"]][k] for k in ("id", "brief", "full", "importance") if k in by[e["id"]]}
            for e in inp.skeleton
        ]
    }
    problems = validate_answer(answer, inp.kind, inp.skeleton, inp.checks, cfg)
    hard = sorted({p["code"] for p in problems if p["code"] not in runner.SOFT})
    if hard:
        return runner.Outcome(
            inp.scene, "failed", f"joined: {hard}", sorted(first), len(windows), "joined"
        )
    entries = runner.merge_entries(inp.skeleton, answer)
    doc = runner.scene_doc(
        inp, key, model, digest, config.WINDOW_PROMPT, entries, problems, cps, cfg
    )
    doc["windows"] = len(windows)
    runner._write_atomic(out_path, doc)
    return runner.Outcome(
        inp.scene,
        "written",
        f"{len(entries)} entries in {len(windows)} windows",
        sorted(first),
        len(windows),
    )
```

Watch for an import cycle (`run` importing `bundle`, `window` importing `run`): `window` imports `run`, never the reverse. `merge_entries` re-adds the skeleton's fields, so the joined answer carries only `id`, `brief`, `full`, `importance`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_window.py -q` → PASS.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/pass2/window.py worker/tests/test_pass2_window.py
git commit -m "feat(pass2): run a split scene window by window and join one pass2.json (ADR 0099)"
```

---

### Task 5: `fleet-pass2 run` sends a scene too big for one call to the windows; docs

**Files:**
- Modify: `worker/src/fleet_worker/pass2/cli.py` (`_run`, ~lines 420-490)
- Modify: `docs/adr/0099-pass2-splits-a-scene-too-big-for-one-call.md`, `docs/superpowers/specs/2026-12-09-pass2-windows-design.md`, `docs/learning-log.md`
- Test: `worker/tests/test_pass2_cli_windows.py` (new; copy the setup pattern of an existing CLI test, e.g. `worker/tests/test_pass2_cli_seen.py`, for how `_run` is called with a fake Ollama client)

**Interfaces:**
- Consumes: `window.run_split`, `bundle.num_ctx_for`, `run.Outcome.windows/failed_call`, `config.WINDOW_PROMPT`.

- [ ] **Step 1: Write the failing tests**

Using the existing CLI test pattern (fake client or monkeypatched `llm.ask`), with `config.MAX_NUM_CTX` and `config.OPTIONS[run.PROMPT]["num_ctx"]` monkeypatched low enough that the fixture scene `ch1-s002` does not fit one call but `config.WINDOW_BUDGET` (monkeypatched to `base + 150` as in Task 3) does:

```python
def test_a_scene_too_big_for_one_call_runs_as_windows_and_logs_it(...):
    # run fleet-pass2 run on the fixture chapter
    # assert: ch1-s002/pass2.json written with "windows" >= 2 and prompt_version "pass2-v4w"
    # assert: every llm.ask call for that scene used version "pass2-v4w"
    # assert: the last review/pass2-runs.jsonl line has "windows" >= 2 and "failed_call" None
    # assert: stdout line for ch1-s002 contains "written" and no game text


def test_a_scene_that_fits_still_runs_as_one_call_with_pass2_v4(...):
    # default sizes: pass2.json has prompt_version "pass2-v4", no "windows"; the log line has "windows": None
```

Write these as full tests following the neighbouring CLI test file's fixtures; the comments above are the required assertions.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_cli_windows.py -q`
Expected: FAIL (the scene is "skipped ... too large").

- [ ] **Step 3: Implement**

In `cli._run`, turn the inner `ask` into a maker so each call path asks with its own prompt version:

```python
def make_ask(version: str):
    def ask(bundle_doc: dict, note: str) -> dict | None:
        size = bundle_mod.num_ctx_for(version, bundle_doc, note) or config.MAX_NUM_CTX
        ctx[0] = max(ctx[0], size)
        reply = llm.ask(client, model, version, bundle_doc, note=note, num_ctx=size)
        seconds[0] += reply.seconds
        try:
            return json.loads(reply.text)
        except ValueError:
            return None

    return ask
```

and where `run_scene` is called:

```python
if bundle_mod.num_ctx_for(runner.PROMPT, inp.bundle) is None:  # ADR 0099: too big for one call
    out = window.run_split(
        inp, make_ask(config.WINDOW_PROMPT), model, digest, cfg, cps, a.data / name / "pass2.json"
    )
else:
    out = runner.run_scene(
        inp, make_ask(runner.PROMPT), model, digest, cfg, cps, a.data / name / "pass2.json"
    )
```

Add `"windows": out.windows, "failed_call": out.failed_call` to the `pass2-runs.jsonl` record. Import `window` beside the other local imports in `_run`. The `llm.ask` signature is `llm.ask(client, model, version, payload, note=..., num_ctx=...)`; confirm with `grep -n "^def ask" -A8 worker/src/fleet_worker/pass2/llm.py`.

- [ ] **Step 4: Run to verify they pass, then the full worker and review suites**

Run: `uv run --project worker pytest worker/tests/test_pass2_cli_windows.py -q` → PASS.
Run: `uv run --project worker pytest worker/tests -q` → all pass.
Run: `uv run --project review pytest review/tests -q` → all pass.

- [ ] **Step 5: Docs**

- ADR 0099: add a `## Consequences` section (split scenes use `pass2-v4w`; `pass2.windows/` holds per-call caches; the run log's `windows`/`failed_call`; single-call scenes unchanged) and change `## Decision (so far)` to `## Decision`; replace the `## Open` section with the ruling that the budget is `config.WINDOW_BUDGET`.
- Spec: change "`window_budget` is a new key in `pass2-config.json`: `10000`" to "`config.WINDOW_BUDGET = 10000` (a module constant beside `MAX_NUM_CTX`; ruling in the plan)".
- `docs/learning-log.md`: one entry for 2026-12-09: s001 too big (46,980 est. tokens), trimming measured and rejected, the 10k/20k spike table from ADR 0099, what was built.

- [ ] **Step 6: Commit**

```bash
git add worker/src/fleet_worker/pass2/cli.py worker/tests/test_pass2_cli_windows.py docs/adr/0099-pass2-splits-a-scene-too-big-for-one-call.md docs/superpowers/specs/2026-12-09-pass2-windows-design.md docs/learning-log.md
git commit -m "feat(pass2): fleet-pass2 run runs a scene too big for one call as windows (ADR 0099)"
```

---

## After the tasks (controller, not a task)

Whole-branch review; push; PR held for the maintainer. With the maintainer's go-ahead, one GPU run: `fleet-pass2 run --data D:/fleet-footage --chapter ch1 --table <script-table> --scene ch1-s001`, unload the model, numbers into the learning log.
