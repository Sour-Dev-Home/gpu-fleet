# Speaker-first Story Bible Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the model-proposed rolling bible with one whose cast comes from the script's speakers, whose shots
come from line timing, and where the model only picks the speaker in each candidate shot and describes them.

**Architecture:** A new worker module `pass2/cast.py` (code only: cast + candidate shots) and `pass2/speaker_bible.py`
(one model call per speaker, validation, the draft document). `fleet-pass2 bible` switches to it; the document keeps
the `bible-v1` shape plus `method`, `candidates`, `seen` and optional `also_speakers`. fleet-review gains add/remove
shot and a two-speaker merge; the "Who is this" link becomes read-only for speaker-first drafts.

**Tech Stack:** Python 3.12, pytest, Ollama structured output (JSON schema `format`), FastAPI (fleet-review), plain JS
with `js-check` tests.

**Spec:** `docs/superpowers/specs/2026-12-04-speaker-first-bible-design.md` (ADR 0072, Accepted 2026-12-04).

## Global Constraints

- Worktree `.claude/worktrees/p2build`, branch `feat/pass2-v2`. Run commands from there.
- Prompt version `bible-sf1`; files `worker/src/fleet_worker/prompts/bible-sf1.txt` and
  `worker/src/fleet_worker/schemas/bible-sf1.json`. Prompt files are never edited after use: a change is a new version.
- Caps unchanged: label under 40 characters (at most 5 words), full under 200 characters (at most 30 words); config
  keys `bible_label_cap` and `bible_full_cap`; a new config key `bible_candidates` = 12.
- Attempts per speaker: `BIBLE_ATTEMPTS` = 4 (existing constant in `pass2/bible.py`).
- Names never reach the model's output: the model sees `spk-NN` ids and the box text, never `speakerName`; the existing
  `bible_problems` guards apply to every label and full.
- Problem messages and CLI output hold ids, codes, lengths and caps only, never entity or script text.
- Game footage and derived text stay on `D:`; never commit them or screenshots of them.
- PC load: one model or one test process at a time; `ollama stop <model>` after a run.
- Tests: each behaviour change has a test that fails without it (show RED); narrow tests first, the full worker
  (`uv run --project worker pytest worker/tests -q`) and review (`uv run --project review pytest review/tests -q`)
  suites last.
- Commits: conventional subjects; trailers `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`; if the ruff-format hook fails, re-add and
  commit again.

## Review Focus

1. A line whose start falls before the scene's first shot, or after the last shot's end → no candidate, no crash
   (Task 1 test).
2. The same shot holding two of one speaker's lines → one candidate, not two (Task 1 test).
3. A model answer that picks a ref from another candidate, or leaves a candidate out → repair, then skip that speaker
   only (Task 2 test).
4. A speaker whose lines all play off-screen (every pick null) → entity kept, `seen: false`, no appearances, a label
   that still passes the guards (Task 2 test).
5. Merging two speakers then confirming → pass 2 refers to the entity by whichever of its names is shown (Task 3 test).

---

### Task 1: The cast and candidate shots (code only)

**Files:**
- Create: `worker/src/fleet_worker/pass2/cast.py`
- Modify: `worker/src/fleet_worker/pass2/pass2-config.json` (add `"bible_candidates": 12`)
- Test: `worker/tests/test_pass2_cast.py`

**Interfaces:**
- Consumes: `bundle.Chapter` (`scenes`, `lines`, `rows`, `names`), `bundle.scene_shots(data, scene, start) -> list[dict]
  | Skip` (shots with `shot`, `start` relative to the scene start, `people`, `setting`), `rules.key_of(event, order)`.
- Produces: `cast.cast(ch, data, limit) -> list[dict] | Skip`, each item
  `{"speaker": str, "first": {"scene": str, "shot": int}, "candidates": [{"scene": str, "shot": int, "line": str, "t": float}]}`
  in order of first line (chapter scene order, then time); candidates sorted by (scene order, t).

- [ ] **Step 1: Write the failing tests** (`worker/tests/test_pass2_cast.py`). The fixture chapter (pass2_fixtures.make_chapter)
  has one scene ch1-s002 starting at 100.0, ending 115.0, shots 1-5 starting at 0, 2, 4, 6.5, 9 (relative), lines
  demo_002:3 (Ilse, t 102-104) and demo_002:4 (Bram, t 111-113).

```python
import json

from fleet_worker.pass2 import bundle, cast
from pass2_fixtures import make_chapter, write


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def test_one_entry_per_speaker_with_a_timed_line_in_order_of_first_line(tmp_path):
    got = cast.cast(_ch(tmp_path), tmp_path / "data", 12)
    assert [c["speaker"] for c in got] == ["Ilse", "Bram"]
    assert got[0]["first"] == {"scene": "ch1-s002", "shot": 2}  # t 2.0 is shot 2's start
    assert got[1]["candidates"] == [
        {"scene": "ch1-s002", "shot": 5, "line": "demo_002:4", "t": 11.0}
    ]


def test_a_line_across_a_cut_adds_the_shot_it_ends_in(tmp_path):
    ch = _ch(tmp_path)
    ch.lines[0]["end"] = 105.0  # 2.0-5.0 crosses shot 3's start (4.0)
    got = cast.cast(ch, tmp_path / "data", 12)
    assert [c["shot"] for c in got[0]["candidates"]] == [2, 3]


def test_a_line_without_a_speaker_or_outside_the_shots_makes_no_candidate(tmp_path):
    ch = _ch(tmp_path)
    ch.rows[0]["speakerName"] = None  # narration
    ch.lines[1]["t"], ch.lines[1]["end"] = 99.0, 99.5  # before the first shot
    assert cast.cast(ch, tmp_path / "data", 12) == []


def test_two_lines_in_one_shot_give_one_candidate(tmp_path):
    ch = _ch(tmp_path)
    ch.lines.append({**ch.lines[0], "order": 5, "t": 102.5, "end": 103.0})
    ch.rows.append({**ch.rows[0], "order": 5})
    got = cast.cast(ch, tmp_path / "data", 12)
    assert [c["shot"] for c in got[0]["candidates"]] == [2]


def test_candidates_spread_over_scenes_before_a_second_from_one_scene():
    picks = cast.spread(
        [{"scene": "a", "shot": 1, "t": 1.0}, {"scene": "a", "shot": 2, "t": 2.0},
         {"scene": "a", "shot": 3, "t": 3.0}, {"scene": "b", "shot": 1, "t": 1.0}],
        ["a", "b"], 2,
    )  # fmt: skip
    assert [(p["scene"], p["shot"]) for p in picks] == [("a", 1), ("b", 1)]
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_cast.py -q`
Expected: FAIL (`ModuleNotFoundError` / `AttributeError: cast`).

- [ ] **Step 3: Implement** `worker/src/fleet_worker/pass2/cast.py`:

```python
"""Speaker-first bible, stages 1-2 (ADR 0072): the cast from the script's speakers and candidate shots from line
timing. Code only: no model."""

from pathlib import Path

from .bundle import Chapter, Skip, scene_shots
from .rules import key_of


def spread(items: list[dict], scene_order: list[str], limit: int) -> list[dict]:
    """At most `limit` items: each scene's first (in time) before any scene's second, then back in (scene, t)
    order. The page's rule for speaker cards."""
    pos = {s: i for i, s in enumerate(scene_order)}
    by: dict[str, list[dict]] = {}
    for x in sorted(items, key=lambda x: (pos.get(x["scene"], len(pos)), x["t"])):
        by.setdefault(x["scene"], []).append(x)
    out: list[dict] = []
    rank = 0
    while len(out) < limit and any(rank < len(v) for v in by.values()):
        for s in sorted(by, key=lambda s: pos.get(s, len(pos))):
            if rank < len(by[s]) and len(out) < limit:
                out.append(by[s][rank])
        rank += 1
    return sorted(out, key=lambda x: (pos.get(x["scene"], len(pos)), x["t"]))


def cast(ch: Chapter, data: Path, limit: int) -> list[dict] | Skip:
    """One entry per names.json speaker with a timed line (lines.json) in the chapter's confirmed scenes. A line's
    candidate is the shot holding its start (shot spans: start to the next shot's start, the last to the scene end);
    a line that runs past a cut also adds the shot its end falls in. One candidate per (scene, shot)."""
    order = [s["scene"] for s in ch.scenes]
    row = {(r["scene"], r["order"]): r for r in ch.rows}
    known = {sp["speaker"] for sp in ch.names}
    found: dict[str, list[dict]] = {}
    for s in ch.scenes:
        shots = scene_shots(data, s["scene"], s["start"])
        if isinstance(shots, Skip):
            return shots
        mine = sorted(shots, key=lambda x: x["start"])
        ends = [n["start"] for n in mine[1:]] + [s["end"] - s["start"]]
        spans = [(x["shot"], x["start"], e) for x, e in zip(mine, ends, strict=True)]
        for x in sorted((x for x in ch.lines if x["scene"] == s["scene"]), key=lambda x: x["t"]):
            who = (row.get((x["event"], x["order"])) or {}).get("speakerName")
            if who not in known:
                continue
            t, end = x["t"] - s["start"], x["end"] - s["start"]
            start_shot = next((n for n, a, b in spans if a <= t < b), None)
            if start_shot is None:
                continue
            shots_here = [start_shot]
            end_shot = next((n for n, a, b in spans if a < end <= b), None)
            if end_shot is not None and end_shot != start_shot:
                shots_here.append(end_shot)
            have = {(c["scene"], c["shot"]) for c in found.get(who, [])}
            for n in shots_here:
                if (s["scene"], n) not in have:
                    found.setdefault(who, []).append(
                        {
                            "scene": s["scene"],
                            "shot": n,
                            "line": key_of(x["event"], x["order"]),
                            "t": round(t, 3),
                        }
                    )
    pos = {s: i for i, s in enumerate(order)}
    first = {w: min(c, key=lambda x: (pos[x["scene"]], x["t"])) for w, c in found.items()}
    out = []
    for who in sorted(found, key=lambda w: (pos[first[w]["scene"]], first[w]["t"])):
        f = first[who]
        out.append({"speaker": who, "first": {"scene": f["scene"], "shot": f["shot"]},
                    "candidates": spread(found[who], order, limit)})  # fmt: skip
    return out
```

Add `"bible_candidates": 12` to `worker/src/fleet_worker/pass2/pass2-config.json` (next to `bible_label_cap`).

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --project worker pytest worker/tests/test_pass2_cast.py worker/tests/test_pass2_config.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/pass2/cast.py worker/src/fleet_worker/pass2/pass2-config.json worker/tests/test_pass2_cast.py
git commit -m "feat(pass2): the bible's cast from the script's speakers and candidate shots from line timing (ADR 0072)"
```

---

### Task 2: One description call per speaker; `fleet-pass2 bible` uses it

**Files:**
- Create: `worker/src/fleet_worker/pass2/speaker_bible.py`
- Create: `worker/src/fleet_worker/prompts/bible-sf1.txt`, `worker/src/fleet_worker/schemas/bible-sf1.json`
- Modify: `worker/src/fleet_worker/pass2/config.py` (`BIBLE_VERSION = "bible-sf1"`; `OPTIONS["bible-sf1"]`)
- Modify: `worker/src/fleet_worker/pass2/cli.py` (`_bible` calls `speaker_bible.run`; prints skips with `entity`)
- Test: `worker/tests/test_pass2_speaker_bible.py`; update `worker/tests/test_pass2_config.py` and the CLI tests in
  `worker/tests/test_pass2_bible.py` that drive `cli.main(["bible", ...])`.

**Interfaces:**
- Consumes: `cast.cast(ch, data, limit)`; `bible.bible_problems(entities, guarded, script, literals, cfg) -> list[dict]`;
  `bible.BIBLE_ATTEMPTS`, `bible.BibleError`; `bundle.scene_shots`, `bundle.estimate(version, payload, note)`,
  `bundle.canonical`; `rules.guarded_names`, `rules.TOKEN_FALLBACKS`; `loop.JobFailed`.
- Produces: `speaker_bible.run(ch, data, ask_fn, model, digest, cfg) -> dict` (the draft document) and
  `speaker_bible.payload(entry, shots_by_scene, box) -> tuple[dict, dict[str, tuple[str, int]], dict[str, str]]`
  (payload, candidate id -> (scene, shot), ref -> candidate id).

**The document** (bible-v1 shape plus fields):
```json
{"schema": "bible-v1", "method": "speaker-first", "chapter": "ch1", "inputs_sha256": "...", "model": "...",
 "model_digest": "...", "reference": null, "skipped": [],
 "entities": [{"id": "char-01", "kind": "character", "label": "the courier", "full": "...", "speaker": "Ilse",
               "first": {"scene": "ch1-s002", "shot": 2}, "appearances": [{"scene": "ch1-s002", "shots": [2]}],
               "candidates": [{"scene": "ch1-s002", "shot": 2, "line": "demo_002:3"}], "seen": true}]}
```
Ids `char-NN` in cast order. `first` = the first picked shot, or the cast's first when nothing was picked. A skip:
`{"scene": <the speaker's first scene>, "entity": "char-NN", "reason": "invalid" | "too_long" | <JobFailed reason>,
"codes": [...], "first_codes": [...], "problems": [...]}` (codes/problems only for invalid). A skipped speaker has no
entity; ids are still numbered in cast order (a gap shows the skip).

**The payload** (what the model reads; candidate ids `c1`.., refs `c1:1`..):
```json
{"speaker": "spk-01", "box": "???",
 "candidates": [{"id": "c1", "setting": "a square", "line": "Morning came late to the square.",
                 "people": [{"ref": "c1:1", "appearance": "...", "position": "left", "doing": "waiting"}]}]}
```
`box` is the names.json `box` with tokens replaced by their stand-in (`rules.TOKEN_FALLBACKS`); never `speaker`.

**The answer** (`bible-sf1.json`): `{"picks": [{"candidate": "c1", "ref": "c1:1" | null}], "label": str (maxLength
40), "full": str (maxLength 200)}`, `additionalProperties: false`, picks `maxItems` 12.

**Validation (code), problems with codes:** `schema`; `pick-unknown` (a candidate id not in the payload);
`pick-twice`; `pick-missing` (one problem naming the missing ids); `ref-foreign` (a ref not in its candidate's
people); then `bible_problems` over (entities so far + this one) with guarded = `guarded_names(table speakers,
ch.names)`, script = every table text of the chapter, literals = line keys + scene ids + `spk-NN` + entity ids.

**Labels fixed by code (after a valid answer):** a token speaker (`TOKEN_FALLBACKS` has its speaker or its box) →
label = the fallback ("the protagonist"); else a role box (contains a word character, no `<`, casefold not equal to
the speaker or a form... note: today the guard refuses every table speakerName, so this mostly falls back) →
candidate `"the " + box.lower()` (or the box if it starts with "the "), used only if `bible_problems` passes with it;
else the model's label.

- [ ] **Step 1: Write the failing tests** (`worker/tests/test_pass2_speaker_bible.py`):

```python
import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bible, bundle, config, speaker_bible
from pass2_fixtures import make_chapter


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def _good(payload, note):
    """Pick the first person in every candidate; a label from the speaker id so labels stay unique."""
    picks = [{"candidate": c["id"], "ref": c["people"][0]["ref"] if c["people"] else None}
             for c in payload["candidates"]]  # fmt: skip
    n = payload["speaker"][-2:]
    return {"picks": picks, "label": f"the courier {n}", "full": "A courier in a red scarf."}


def run(tmp_path, ask, ch=None):
    ch = ch or _ch(tmp_path)
    return speaker_bible.run(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())


def test_one_entity_per_speaker_with_picked_shots_and_the_bible_v1_shape(tmp_path):
    doc = run(tmp_path, _good)
    assert doc["method"] == "speaker-first" and doc["schema"] == "bible-v1" and doc["skipped"] == []
    a, b = doc["entities"]
    assert (a["id"], a["speaker"], b["id"], b["speaker"]) == ("char-01", "Ilse", "char-02", "Bram")
    assert a["appearances"] == [{"scene": "ch1-s002", "shots": [2]}] and a["seen"] is True
    assert a["candidates"] == [{"scene": "ch1-s002", "shot": 2, "line": "demo_002:3"}]


def test_the_model_sees_speaker_ids_and_the_box_never_the_name(tmp_path):
    seen = []
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n))
    assert seen[0]["speaker"] == "spk-01" and seen[0]["box"] == "???"
    assert "Ilse" not in str(seen[0]) and "Bram" not in str(seen)


def test_all_null_picks_keep_the_entity_unseen_without_appearances(tmp_path):
    def none(p, n):
        return {
            **_good(p, n),
            "picks": [{"candidate": c["id"], "ref": None} for c in p["candidates"]],
        }

    e = run(tmp_path, none)["entities"][0]
    assert (
        e["seen"] is False
        and e["appearances"] == []
        and e["first"] == {"scene": "ch1-s002", "shot": 2}
    )


@pytest.mark.parametrize("bad, code", [
    (lambda p: {"candidate": "c9", "ref": None}, "pick-unknown"),
    (lambda p: {"candidate": p["candidates"][0]["id"], "ref": "c9:1"}, "ref-foreign"),
])  # fmt: skip
def test_a_bad_pick_is_repaired_then_only_that_speaker_is_skipped(tmp_path, bad, code):
    notes = []

    def ask(p, n):
        notes.append(n)
        if p["speaker"] == "spk-01":
            return {**_good(p, n), "picks": [bad(p)]}
        return _good(p, n)

    doc = run(tmp_path, ask)
    (s,) = doc["skipped"]
    assert s["entity"] == "char-01" and s["reason"] == "invalid" and code in s["codes"]
    assert len([n for n in notes if n]) == bible.BIBLE_ATTEMPTS - 1
    assert [e["id"] for e in doc["entities"]] == ["char-02"]


def test_a_missing_pick_is_one_problem_naming_the_candidates(tmp_path):
    def ask(p, n):
        return {**_good(p, n), "picks": []}

    with pytest.raises(bible.BibleError) as e:  # every speaker skipped: no-answer
        run(tmp_path, ask)
    assert any(p["code"] == "pick-missing" and "c1" in p["message"] for p in e.value.problems)


def test_a_name_in_a_label_is_refused(tmp_path):
    def ask(p, n):
        return {**_good(p, n), "label": "Ilse"} if p["speaker"] == "spk-01" else _good(p, n)

    doc = run(tmp_path, ask)
    assert doc["skipped"][0]["codes"] == ["name"] and "Ilse" not in str(doc["skipped"])


def test_the_protagonist_label_is_set_by_code(tmp_path):
    ch = _ch(tmp_path)
    ch.names[0]["box"] = "<HERO_NAME>"
    e = run(tmp_path, _good, ch)["entities"][0]
    assert e["label"] == "the protagonist"


def test_a_retryable_failure_skips_the_speaker_and_keeps_the_rest(tmp_path):
    def ask(p, n):
        if p["speaker"] == "spk-01":
            raise JobFailed("timeout", "slow", True)
        return _good(p, n)

    doc = run(tmp_path, ask)
    assert doc["skipped"] == [{"scene": "ch1-s002", "entity": "char-01", "reason": "timeout"}]
```

Also in `worker/tests/test_pass2_config.py`, the caps test reads `config.BIBLE_VERSION`'s schema at
`load_schema(v)["properties"]` (label/full are top-level in sf1) — change the expected version to `"bible-sf1"` and
the schema path to `["properties"]`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --project worker pytest worker/tests/test_pass2_speaker_bible.py worker/tests/test_pass2_config.py -q`
Expected: FAIL (`ImportError: speaker_bible`; the config pin).

- [ ] **Step 3: Write the prompt** `worker/src/fleet_worker/prompts/bible-sf1.txt` (header lines start with `#`; the
  numbers in "under N characters" must equal the caps):

```text
# bible-sf1 (spec docs/superpowers/specs/2026-12-04-speaker-first-bible-design.md section 2; ADR 0072)
# Changing any word below is a new prompt version: copy this file to bible-sf2.txt instead.
# The character numbers must equal bible_label_cap and bible_full_cap (tests/test_pass2_config.py pins them).
You describe one speaking character of a video game chapter for a blind player.

The INPUT is JSON. "speaker" is the character's id. "box" is what the game's dialogue box shows for them before
their name is known. "candidates" are shots taken while this character speaks one of their lines; each has the
"line", the "setting" and the "people" a vision model saw, each with a "ref". The camera often shows the listener
instead of the speaker, so the speaker may not be in a shot.

For every candidate, pick the ref of the person who is the speaker, or null when none of them is: {"candidate": <id>,
"ref": <ref> | null}. Pick the same person across shots: the one whose appearance repeats.
Then describe that person from the people you picked: "label" is a short descriptor a listener can recognise, at most
5 words and under 40 characters, such as "the hooded woman"; "full" is one sentence of at most 30 words, under 200
characters, appearance only, not story or intent.

Never use a name in "label" or "full". Never invent an id or a ref. Shorter is better: a listener hears every word.

Answer with JSON only: {"picks": [...], "label": "...", "full": "..."}.
```

- [ ] **Step 4: Write the schema** `worker/src/fleet_worker/schemas/bible-sf1.json`:

```json
{
  "$comment": "bible-sf1 answer: one speaker's picks per candidate shot, then label and full (caps = bible_label_cap, bible_full_cap)",
  "type": "object",
  "additionalProperties": false,
  "required": ["picks", "label", "full"],
  "properties": {
    "picks": {
      "type": "array",
      "maxItems": 12,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["candidate", "ref"],
        "properties": {
          "candidate": { "type": "string", "minLength": 1, "maxLength": 8 },
          "ref": { "type": ["string", "null"], "maxLength": 12 }
        }
      }
    },
    "label": { "type": "string", "maxLength": 40 },
    "full": { "type": "string", "maxLength": 200 }
  }
}
```

- [ ] **Step 5: Config** — in `worker/src/fleet_worker/pass2/config.py` set
  `BIBLE_VERSION = "bible-sf1"  # ADR 0072: one call per speaker` and add:

```python
    # One speaker per call: <=12 candidate shots of a few people each, ~1-3k prompt tokens.
    "bible-sf1": {"temperature": 0, "seed": 0, "num_ctx": 8192, "num_predict": 1024, "use_mmap": False},
```

- [ ] **Step 6: Implement** `worker/src/fleet_worker/pass2/speaker_bible.py`:

```python
"""Speaker-first bible, stage 3 (ADR 0072): one model call per speaker picks the speaker in each candidate shot and
describes them; code fixes the protagonist's label and assembles the bible-v1 document."""

import copy
import hashlib
import re
from collections.abc import Callable
from pathlib import Path

from ..loop import JobFailed
from ..ollama import validate_doc
from ..packaged import load_schema
from .bible import BIBLE_ATTEMPTS, BibleError, bible_problems
from .bundle import Chapter, Skip, canonical, estimate, scene_shots
from .cast import cast
from .config import BIBLE_VERSION
from .rules import TOKEN_FALLBACKS, guarded_names, key_of


def _p(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


def _stand_in(text: str) -> str:
    for token, word in TOKEN_FALLBACKS.items():
        text = text.replace(token, word)
    return text


def payload(entry: dict, shots_by_scene: dict[str, list[dict]], box: str | None, sid: str,
            texts: dict[str, str]) -> tuple[dict, dict[str, tuple[str, int]], dict[str, str]]:  # fmt: skip
    """The model's input for one speaker: candidates c1.. with their people refs c1:1.. (pass 1 order)."""
    cands, where, owner = [], {}, {}
    for i, c in enumerate(entry["candidates"], 1):
        cid = f"c{i}"
        shot = next(s for s in shots_by_scene[c["scene"]] if s["shot"] == c["shot"])
        people = []
        for n, person in enumerate(shot.get("people", []), 1):
            ref = f"{cid}:{n}"
            owner[ref] = cid
            people.append(
                {
                    "ref": ref,
                    **{k: person[k] for k in ("appearance", "position", "doing") if k in person},
                }
            )
        where[cid] = (c["scene"], c["shot"])
        cands.append({"id": cid, "setting": shot.get("setting", ""), "line": _stand_in(texts.get(c["line"], "")),
                      "people": people})  # fmt: skip
    return (
        {"speaker": sid, "box": _stand_in(box) if box else None, "candidates": cands},
        where,
        owner,
    )


def _shape() -> dict:
    s = copy.deepcopy(load_schema(BIBLE_VERSION))
    for key in ("label", "full"):  # caps are reported by bible_problems, with messages that teach
        s["properties"][key].pop("maxLength", None)
    return s


def check_picks(
    answer: dict, where: dict[str, tuple[str, int]], owner: dict[str, str]
) -> list[dict]:
    problems = [_p("$", "schema", m) for m in validate_doc(answer, _shape())]
    if problems:
        return problems
    seen: set[str] = set()
    for i, pk in enumerate(answer["picks"]):
        cid, ref = pk["candidate"], pk["ref"]
        if cid not in where:
            problems.append(_p(f"$.picks[{i}].candidate", "pick-unknown", "no such candidate"))
            continue
        if cid in seen:
            problems.append(
                _p(
                    f"$.picks[{i}].candidate",
                    "pick-twice",
                    f"candidate {cid} is picked more than once",
                )
            )
        seen.add(cid)
        if ref is not None and owner.get(ref) != cid:
            problems.append(
                _p(
                    f"$.picks[{i}].ref",
                    "ref-foreign",
                    f"ref {ref} is not a person in candidate {cid}",
                )
            )
    missing = [c for c in where if c not in seen]
    if missing:
        problems.append(_p("$", "pick-missing", f"{len(missing)} candidates have no pick, give each a ref or null: "
                           + ", ".join(missing)))  # fmt: skip
    return problems


def _token_label(sp: dict) -> str | None:
    return TOKEN_FALLBACKS.get(sp["speaker"]) or TOKEN_FALLBACKS.get((sp.get("box") or "").strip())


def _role_label(sp: dict) -> str | None:
    box = (sp.get("box") or "").strip()
    own = {sp["speaker"].casefold(), *(f.strip().casefold() for f in sp.get("forms", []))}
    if not re.search(r"\w", box) or "<" in box or box.casefold() in own:
        return None
    low = box.lower()
    return low if low.startswith("the ") else f"the {low}"


def run(
    ch: Chapter, data: Path, ask_fn: Callable[[dict, str], dict], model: str, digest: str, cfg: dict
) -> dict:
    entries = cast(ch, data, cfg["bible_candidates"])
    if isinstance(entries, Skip):
        raise BibleError([_p("$", "input", f"{entries.scene}: {entries.reason}")])
    shots_by_scene: dict[str, list[dict]] = {}
    for s in ch.scenes:
        got = scene_shots(data, s["scene"], s["start"])
        if isinstance(got, Skip):
            raise BibleError([_p("$", "input", f"{got.scene}: {got.reason}")])
        shots_by_scene[s["scene"]] = got
    texts = {
        key_of(r["scene"], r["order"]): r["text"] for r in ch.rows if isinstance(r.get("text"), str)
    }
    script = list(texts.values())
    guarded = guarded_names(
        [r["speakerName"] for r in ch.rows if isinstance(r.get("speakerName"), str)], ch.names
    )
    names = {sp["speaker"]: sp for sp in ch.names}
    sids = {sp["speaker"]: f"spk-{i:02d}" for i, sp in enumerate(ch.names, 1)}
    literals = list(texts) + [s["scene"] for s in ch.scenes] + list(sids.values())
    entities: list[dict] = []
    skipped: list[dict] = []
    inputs = []
    for n, entry in enumerate(entries, 1):
        eid, sp = f"char-{n:02d}", names[entry["speaker"]]
        call, where, owner = payload(
            entry, shots_by_scene, sp.get("box"), sids[entry["speaker"]], texts
        )
        inputs.append(call)
        skip = {"scene": entry["first"]["scene"], "entity": eid}
        note, first_codes, made = "", None, None
        for _attempt in range(BIBLE_ATTEMPTS):
            fits, tokens, room = estimate(BIBLE_VERSION, call, note)
            if not fits:
                skipped.append({**skip, "reason": "too_long", "tokens": tokens, "budget": room})
                break
            try:
                answer = ask_fn(call, note)
            except JobFailed as e:
                if not e.retryable:
                    raise
                skipped.append({**skip, "reason": e.reason})
                break
            problems = check_picks(answer, where, owner) if isinstance(answer, dict) else [
                _p("$", "schema", "not a JSON object")]  # fmt: skip
            if not problems:
                made = _entity(eid, entry, answer, where)
                for fixed in (_token_label(sp), _role_label(sp)):
                    if fixed is None:
                        continue
                    trial = {**made, "label": fixed}
                    if fixed == _token_label(sp) or not bible_problems(entities + [trial], guarded, script,
                                                                         literals + [eid], cfg):  # fmt: skip
                        made = trial
                        break
                problems = bible_problems(entities + [made], guarded, script,
                                          literals + [e["id"] for e in entities] + [eid], cfg)  # fmt: skip
            if not problems:
                entities.append(made)
                break
            first_codes = first_codes or sorted({p["code"] for p in problems})
            note = "your previous output was invalid: " + "; ".join(
                f"{p['path']} {p['code']}: {p['message']}" for p in problems[:8]
            )
        else:
            skipped.append({**skip, "reason": "invalid", "codes": sorted({p["code"] for p in problems}),
                            "first_codes": first_codes, "problems": problems[:20]})  # fmt: skip
    if entries and not entities:
        raise BibleError([_p("$", "no-answer", "no speaker answered")]
                         + [{**p, "path": f"{x['entity']} {p['path']}"} for x in skipped for p in x.get("problems", [])])  # fmt: skip
    return {"schema": "bible-v1", "method": "speaker-first", "chapter": ch.chapter,
            "inputs_sha256": hashlib.sha256(canonical({"speakers": inputs})).hexdigest(),
            "model": model, "model_digest": digest, "reference": None, "entities": entities,
            "skipped": skipped}  # fmt: skip


def _entity(eid: str, entry: dict, answer: dict, where: dict[str, tuple[str, int]]) -> dict:
    picked = sorted({where[p["candidate"]] for p in answer["picks"] if p["ref"] is not None})
    by: dict[str, list[int]] = {}
    for scene, shot in picked:
        by.setdefault(scene, []).append(shot)
    scenes = list(dict.fromkeys(c["scene"] for c in entry["candidates"]))
    appearances = [{"scene": s, "shots": sorted(by[s])} for s in scenes if s in by]
    first = ({"scene": appearances[0]["scene"], "shot": appearances[0]["shots"][0]} if appearances
             else dict(entry["first"]))  # fmt: skip
    return {"id": eid, "kind": "character", "label": answer["label"].strip(), "full": answer["full"].strip(),
            "speaker": entry["speaker"], "first": first, "appearances": appearances,
            "candidates": [{k: c[k] for k in ("scene", "shot", "line")} for c in entry["candidates"]],
            "seen": bool(appearances)}  # fmt: skip
```

Note for the implementer: `picked` sorts by scene *name*; order appearances by the chapter's scene order (the
`scenes` list above, which follows candidate order = chapter order). The `for ... else` runs the `else` only when no
`break` happened, i.e. all attempts were invalid.

- [ ] **Step 7: Switch the CLI** — in `worker/src/fleet_worker/pass2/cli.py` `_bible`, replace
  `bible.run_bible(ch, a.data, ask, a.model, digest, load_config(a.data))` with
  `speaker_bible.run(ch, a.data, ask, a.model, digest, load_config(a.data))` (import `speaker_bible`), and in the skip
  printout show the entity: `print(f"{s['scene']} {s.get('entity', '')}: skipped, {s['reason']}{extra}", ...)`.
  Update the existing CLI tests in `worker/tests/test_pass2_bible.py` (`test_the_cli_*`) to fake answers in the sf1
  shape (`_good` above) and the new skip line; keep their exit-code assertions (0, 3, 1) unchanged.

- [ ] **Step 8: Run tests**

Run: `uv run --project worker pytest worker/tests/test_pass2_speaker_bible.py worker/tests/test_pass2_cast.py worker/tests/test_pass2_config.py worker/tests/test_pass2_bible.py -q`
Expected: PASS. Then the full worker suite.

- [ ] **Step 9: Commit**

```bash
git add worker/src/fleet_worker/pass2/speaker_bible.py worker/src/fleet_worker/prompts/bible-sf1.txt worker/src/fleet_worker/schemas/bible-sf1.json worker/src/fleet_worker/pass2/config.py worker/src/fleet_worker/pass2/cli.py worker/tests/
git commit -m "feat(pass2): fleet-pass2 bible describes one speaker per call (bible-sf1, ADR 0072)"
```

---

### Task 3: Review page and pass 2 for speaker-first drafts

**Files:**
- Modify: `review/src/fleet_review/bible.py` (`set_shot`, `merge` keeps both speakers, `problems`)
- Modify: `review/src/fleet_review/app.py` (`save_bible`: action `shot`; speaker read-only for speaker-first)
- Modify: `review/src/fleet_review/pages.py` and `review/src/fleet_review/static/bible.js` (+ its pure module
  `bible-plan.js`): candidates not picked shown greyed with an "add" button; picked frames get "remove"; the "Who is
  this" select is disabled with the text "set from the script" for speaker-first drafts
- Modify: `worker/src/fleet_worker/pass2/bundle.py` (`refer_as` reads `also_speakers`)
- Test: `review/tests/test_bible.py`, `review/tests/test_pages.py`, `worker/tests/test_pass2_bundle.py`, js-check
  tests next to `bible-plan.js`'s existing ones

**Interfaces:**
- Consumes: the Task 2 document (`method`, `candidates`, `seen`).
- Produces: `bible.set_shot(entities, id_, scene, shot, on, scene_order) -> list[dict]`; entities may carry
  `"also_speakers": [str]` after a merge.

- [ ] **Step 1: Failing tests** (`review/tests/test_bible.py`):

```python
from fleet_review import bible

E = [{"id": "char-01", "kind": "character", "label": "a", "full": "f", "speaker": "Ilse",
      "first": {"scene": "s1", "shot": 2}, "appearances": [{"scene": "s1", "shots": [2]}],
      "candidates": [{"scene": "s1", "shot": 2, "line": "e:1"}, {"scene": "s2", "shot": 5, "line": "e:2"}],
      "seen": True},
     {"id": "char-02", "kind": "character", "label": "b", "full": "f", "speaker": "Bram",
      "first": {"scene": "s2", "shot": 1}, "appearances": [{"scene": "s2", "shots": [1]}], "candidates": [],
      "seen": True}]  # fmt: skip


def test_set_shot_adds_and_removes_and_keeps_scene_order():
    on = bible.set_shot(E, "char-01", "s2", 5, True, ["s1", "s2"])[0]
    assert (
        on["appearances"] == [{"scene": "s1", "shots": [2]}, {"scene": "s2", "shots": [5]}]
        and on["seen"]
    )
    off = bible.set_shot(E, "char-01", "s1", 2, False, ["s1", "s2"])[0]
    assert (
        off["appearances"] == []
        and off["seen"] is False
        and off["first"] == {"scene": "s1", "shot": 2}
    )


def test_merging_two_speakers_keeps_both_links():
    (m,) = bible.merge(E, "char-01", "char-02", ["s1", "s2"])
    assert m["speaker"] == "Ilse" and m["also_speakers"] == ["Bram"]


def test_one_speaker_in_two_entities_is_still_refused_counting_also_speakers():
    two = [{**E[0], "also_speakers": ["Bram"]}, E[1]]
    names = [
        {"speaker": "Ilse", "box": "?", "forms": []},
        {"speaker": "Bram", "box": "?", "forms": []},
    ]
    msgs = bible.problems(
        two, names, [], [], {"bible_label_cap": 40, "bible_full_cap": 200, "script_run_words": 6}
    )
    assert any("same name" in m for m in msgs)
```

  And in `review/tests/test_pages.py` (or the app tests that post to `/api/chapter/{chapter}/bible`): posting
  `{"action": "edit", ..., "speaker": "Bram"}` on a speaker-first draft whose entity's speaker is Ilse → 400 with
  "set from the script"; posting `{"action": "shot", "id": "char-01", "scene": ..., "shot": 5, "on": true}` → 200
  and the corrections row carries the new appearances. In `worker/tests/test_pass2_bundle.py`: an entity with
  `speaker` "Ilse" (not shown) and `also_speakers` ["Bram"] (shown) is referred to as "Bram".

- [ ] **Step 2: Run them; expect FAIL** (`AttributeError: set_shot`, merge drops Bram, refer_as uses the label).

Run: `uv run --project review pytest review/tests/test_bible.py -q` and
`uv run --project worker pytest worker/tests/test_pass2_bundle.py -q`

- [ ] **Step 3: Implement** in `review/src/fleet_review/bible.py`:

```python
def set_shot(
    entities: list[dict], id_: str, scene: str, shot: int, on: bool, scene_order: list[str]
) -> list[dict]:
    """Add or remove one shot of an entity's appearances (the page's add/remove on a speaker card)."""
    out = copy.deepcopy(entities)
    e = next(x for x in out if x["id"] == id_)
    by = {a["scene"]: set(a["shots"]) for a in e["appearances"]}
    if on:
        by.setdefault(scene, set()).add(int(shot))
    else:
        by.get(scene, set()).discard(int(shot))
    e["appearances"] = [{"scene": s, "shots": sorted(by[s])} for s in scene_order if by.get(s)]
    if e["appearances"]:
        e["first"] = {
            "scene": e["appearances"][0]["scene"],
            "shot": e["appearances"][0]["shots"][0],
        }
    if "seen" in e or e.get("candidates") is not None:
        e["seen"] = bool(e["appearances"])
    return out
```

  In `merge`, after computing `k`'s appearances: if `d["speaker"]` and `d["speaker"] != k["speaker"]`, set
  `k["also_speakers"] = sorted({*k.get("also_speakers", []), d["speaker"], *d.get("also_speakers", [])} - {k["speaker"]})`;
  if `k["speaker"]` is None take `d["speaker"]` instead. In `problems`, the allowed-speaker check and the
  `by_speaker` grouping iterate `[e["speaker"], *e.get("also_speakers", [])]` (skipping None).

  In `review/src/fleet_review/app.py` `save_bible`: accept `"shot"` (int) and `"on"` (bool) in the type check; add
  `elif action == "shot": new = bible.set_shot(st.entities, body["id"], body["scene"], body["shot"], body["on"], order)`;
  for `action == "edit"` when `st.draft.get("method") == "speaker-first"`, refuse with 400
  `"the speaker link is set from the script"` if `speaker` differs from the entity's current `speaker`. Update the
  400 message listing actions.

  In `worker/src/fleet_worker/pass2/bundle.py` `refer_as`: for each bible entity, the name to use is the first of
  `[b["speaker"], *b.get("also_speakers", [])]` whose casefold is in `names`, else `b["label"]`.

  Page (`pages.py` bible card + `static/bible.js`): for entities with `candidates`, render each candidate as a frame
  (the existing frame route `bible.frame_url(scene, t)` needs a time: use the shot's start from `entity_strips`'s
  shot table, as the strips already do) with class `cand` when not in appearances (CSS: opacity .45) and a button
  "add" / "remove" posting `{"action": "shot", ...}` through the same save path the card's Save uses; the "Who is
  this" `<select>` gets `disabled` and a note "set from the script" when the draft's `method` is speaker-first. Put the
  pure decision (which candidates are picked, the button label) in `bible-plan.js` with a js-check test that fails
  without it; keep DOM wiring thin.

- [ ] **Step 4: Run the narrow tests, then both full suites; expect PASS.**

- [ ] **Step 5: Commit**

```bash
git add review/ worker/src/fleet_worker/pass2/bundle.py worker/tests/test_pass2_bundle.py
git commit -m "feat(review): add and remove a speaker's shots; a merge keeps both script names (ADR 0072)"
```

---

### Task 4 (controller): live run on ch1 and the spike's pass mark

- [ ] Back up the current draft, then run `fleet-pass2 bible` on ch1 with `qwen3:14b`, then `qwen3-vl:8b-instruct`
  (one at a time, `ollama stop` after each), copying each real draft to `D:/fleet-footage/ch1/bible-sf1-<model>/`
  only if the run wrote it.
- [ ] Pass mark (spec section 6): Russell, the protagonist and Gallica are separate entities, each with at least one
  correct picked shot (check on the bible page). Record per model: entities, seen/unseen, skipped, seconds.
- [ ] Restart fleet-review so the maintainer reviews the better draft.

### Task 5: Remove the rolling bible

**Files:** `worker/src/fleet_worker/pass2/bible.py` (remove `merge_answer`, `chunks`, `_ask_part`, `run_bible`,
`scene_payload`, `refs_of`, `_shape_schema` and their constants except `BIBLE_ATTEMPTS`; keep `bible_problems`,
`BibleError`), the `spike bible` CLI subcommand if it calls `merge_answer` (`cli.py` ~line 140: remove it and its
parser entry and tests), `worker/tests/test_pass2_bible_merge.py` (delete), the rolling tests in
`worker/tests/test_pass2_bible.py` (keep the golden-file `bible_problems` tests and the CLI tests). Prompt and schema
files `bible-v1..v3` stay (history).

- [x] Delete, run the full worker suite (PASS), `grep -rn "merge_answer\|run_bible\|chunks(" worker/` returns nothing.
- [x] Commit: `refactor(pass2): remove the rolling bible (superseded by ADR 0072)`.
