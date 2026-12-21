# Reference set and scorer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Freeze maintainer-approved chapter 1 scenes as a reference set, score any pass 2 draft against it (Sonnet judge + local checks), and refuse a whole-chapter pass 2 run until every reference scene meets the bar.

**Architecture:** Three new modules in `worker/src/fleet_worker/pass2/`: `reference.py` (freeze and load versioned copies), `judge.py` (one isolated Sonnet call per scene through the existing `claude_writer.ask`, answer validated by ids), `refscore.py` (local checks, the bar, the run file, spot checks, the gate). They hang off `fleet-pass2` as `reference freeze|score|spot|gate`; `fleet-pass2 run` with no `--scene` and no `--out` calls the gate first.

**Tech Stack:** Python 3.12 stdlib, pytest, the packaged prompt/schema resources (`fleet_worker.packaged`), `claude -p` via `claude_writer.ask`.

**Spec:** `docs/superpowers/specs/2026-12-20-reference-set-and-scorer-design.md` (ADR 0134).

## Global Constraints

- Derived text (briefs, fulls, shot descriptions, dialogue) is never printed by `freeze`, `score` or `gate`, never logged, never committed; their stdout carries ids, numbers and enums only. Only `spot` prints text, and only the maintainer runs it in their own terminal (an agent never runs `spot`).
- All reference and score files live under `<data>/<chapter>/`: `reference/v<N>/<scene>.json`, `reference/v<N>/manifest.json`, `scores/<run-id>.json`. Nothing under the repo.
- A frozen version is never edited or overwritten; a new approval makes `v<N+1>`.
- Only a `pass2.json` whose `producer` is `"hand"` can be frozen (made by the scene editor's Use, ADR 0100).
- The judge sees no game lines: shot descriptions pass through `bundle.drop_script_sentences` with the reference's `checks.script` runs (`script_run_words` from `pass2-config.json`, 6).
- A judge answer that fails validation is retried once; a second failure leaves the scene `unscored`, and an unscored scene never passes.
- The bar (v1): coverage ≥ 0.90, false claims = 0, fit problems = 0, concise ≥ 4, timely ≥ 4, per scene.
- Spot checks: 2 judged cues per scene per run; the gate requires the latest run's spot checks answered and cumulative agreement ≥ 0.80.
- Tests use invented text only, never game text.
- Fakes replace `subprocess.run` through the `run=` parameter `claude_writer.ask` already takes; no test calls Claude.

## Review Focus

1. A draft scene missing from the draft folder: report that scene `missing` (not passed, not a crash) — test in Task 3.
2. A judge answer naming an id twice, an unknown id, or skipping one: invalid, retried, then `unscored` — test in Task 2.
3. Freezing twice the same day with nothing new: refuse with "nothing changed since v<N>" rather than make an identical version — test in Task 1.
4. `gate` with no score runs yet: fails with exit 1 and "no score run", not a traceback — test in Task 4.
5. A scene with no silent cues (an evt scene with only boxes): coverage still computed over its reference entries; the fit check skips the movie-only fragment rule — test in Task 3.

---

### Task 1: Freeze and load the reference set

**Files:**
- Create: `worker/src/fleet_worker/pass2/reference.py`
- Modify: `worker/src/fleet_worker/pass2/cli.py` (add `reference freeze`)
- Test: `worker/tests/test_pass2_reference.py`

**Interfaces:**
- Produces:
  - `class RefError(Exception)` — message is ids and codes only.
  - `freeze(data: Path, chapter: str, scenes: list[str], now: str) -> str` returns the new version name (`"v1"`, `"v2"`, ...). Scene ids are full (`"ch1-s001"`).
  - `latest(data: Path, chapter: str) -> str | None` the highest `v<N>`.
  - `load(data: Path, chapter: str, version: str | None = None) -> dict[str, dict]` scene id → frozen pass2 doc; raises `RefError("reference_changed:<scene>")` when a file's sha256 differs from the manifest.

- [ ] **Step 1: Write the failing tests**

```python
import hashlib, json
from pathlib import Path
import pytest
from fleet_worker.pass2 import reference


def _scene(data: Path, sid: str, producer="hand", brief="A woman crosses the bridge at dusk."):
    d = data / sid
    d.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": "pass2-v2",
        "scene": sid,
        "kind": "movie",
        "producer": producer,
        "prompt_version": "pass2-v8",
        "entries": [{"id": "silent:1", "type": "silent", "at": 1.0, "brief": brief, "full": brief}],
        "checks": {"script": ["An invented line of dialogue for the test only."]},
    }
    (d / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_freeze_copies_hand_made_scenes_into_v1_with_a_manifest(tmp_path):
    _scene(tmp_path, "ch1-s001")
    _scene(tmp_path, "ch1-s002")
    assert (
        reference.freeze(tmp_path, "ch1", ["ch1-s001", "ch1-s002"], "2026-12-21T00:00:00Z") == "v1"
    )
    m = json.loads((tmp_path / "ch1/reference/v1/manifest.json").read_text(encoding="utf-8"))
    raw = (tmp_path / "ch1/reference/v1/ch1-s001.json").read_bytes()
    assert m["scenes"]["ch1-s001"] == {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "prompt_version": "pass2-v8",
    }
    assert m["frozen_at"] == "2026-12-21T00:00:00Z"


def test_freeze_refuses_a_model_made_scene(tmp_path):
    _scene(tmp_path, "ch1-s001", producer=None)
    with pytest.raises(reference.RefError, match="not_hand_made:ch1-s001"):
        reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    assert not (tmp_path / "ch1/reference").exists()


def test_a_second_freeze_makes_v2_and_leaves_v1_untouched(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t1")
    before = (tmp_path / "ch1/reference/v1/ch1-s001.json").read_bytes()
    _scene(tmp_path, "ch1-s001", brief="A man waits by the gate in the rain.")
    assert reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t2") == "v2"
    assert (tmp_path / "ch1/reference/v1/ch1-s001.json").read_bytes() == before


def test_freezing_with_nothing_changed_is_refused(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t1")
    with pytest.raises(reference.RefError, match="unchanged:v1"):
        reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t2")


def test_load_refuses_a_reference_edited_after_freezing(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    p = tmp_path / "ch1/reference/v1/ch1-s001.json"
    p.write_text(p.read_text(encoding="utf-8").replace("dusk", "dawn"), encoding="utf-8")
    with pytest.raises(reference.RefError, match="reference_changed:ch1-s001"):
        reference.load(tmp_path, "ch1")


def test_freeze_cli_prints_the_version_only(tmp_path, capsys):
    from fleet_worker.pass2 import cli

    _scene(tmp_path, "ch1-s001")
    assert (
        cli.main(
            [
                "reference",
                "freeze",
                "--data",
                str(tmp_path),
                "--chapter",
                "ch1",
                "--scene",
                "ch1-s001",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "v1" in out and "bridge" not in out
```

- [ ] **Step 2: Run them and watch them fail**

Run: `cd worker && uv run pytest tests/test_pass2_reference.py -q`
Expected: FAIL, `ImportError: cannot import name 'reference'`.

- [ ] **Step 3: Implement `reference.py`**

```python
"""The reference set (ADR 0134): maintainer-approved pass2.json files frozen as versioned copies under
<data>/<chapter>/reference/v<N>/, with a manifest of sha256s. A version is never edited; derived text never leaves
the footage folder. Errors carry ids and codes only."""

import hashlib
import json
import re
from pathlib import Path

VERSION = re.compile(r"v([1-9][0-9]{0,3})")


class RefError(Exception):
    pass


def _root(data: Path, chapter: str) -> Path:
    return data / chapter / "reference"


def latest(data: Path, chapter: str) -> str | None:
    root = _root(data, chapter)
    ns = (
        [int(m.group(1)) for p in root.iterdir() if (m := VERSION.fullmatch(p.name))]
        if root.is_dir()
        else []
    )
    return f"v{max(ns)}" if ns else None


def _manifest(data: Path, chapter: str, version: str) -> dict:
    return json.loads(
        (_root(data, chapter) / version / "manifest.json").read_text(encoding="utf-8")
    )


def freeze(data: Path, chapter: str, scenes: list[str], now: str) -> str:
    if not scenes:
        raise RefError("no_scenes")
    raws: dict[str, bytes] = {}
    for sid in scenes:
        path = data / sid / "pass2.json"
        try:
            raw = path.read_bytes()
            doc = json.loads(raw)
        except (OSError, ValueError):
            raise RefError(f"unreadable:{sid}") from None
        if not isinstance(doc, dict) or doc.get("producer") != "hand":
            raise RefError(f"not_hand_made:{sid}")
        raws[sid] = raw
    entry = {sid: {"sha256": hashlib.sha256(raw).hexdigest(),
                   "prompt_version": json.loads(raw).get("prompt_version")} for sid, raw in raws.items()}  # fmt: skip
    prev = latest(data, chapter)
    if prev and _manifest(data, chapter, prev)["scenes"] == entry:
        raise RefError(f"unchanged:{prev}")
    version = f"v{int(prev[1:]) + 1}" if prev else "v1"
    out = _root(data, chapter) / version
    out.mkdir(parents=True)  # exist_ok=False: a version is never written twice
    for sid, raw in raws.items():
        (out / f"{sid}.json").write_bytes(raw)
    manifest = {"version": version, "chapter": chapter, "frozen_at": now, "scenes": entry}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return version


def load(data: Path, chapter: str, version: str | None = None) -> dict[str, dict]:
    version = version or latest(data, chapter)
    if version is None:
        raise RefError("no_reference")
    root = _root(data, chapter) / version
    out = {}
    for sid, meta in _manifest(data, chapter, version)["scenes"].items():
        raw = (root / f"{sid}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise RefError(f"reference_changed:{sid}")
        out[sid] = json.loads(raw)
    return out
```

- [ ] **Step 4: Add the CLI subcommand** in `cli.py`'s `_parser()` beside `bible-score`, and dispatch it in `main()` the way `bible-score` is dispatched:

```python
ref = sub.add_parser(
    "reference", help="the reference set and its scorer (ADR 0134)"
).add_subparsers(dest="reference", required=True)
rf = ref.add_parser(
    "freeze", help="copy approved (hand-made) pass2.json files into a new reference version"
)
rf.add_argument("--data", required=True, type=Path)
rf.add_argument("--chapter", required=True)
rf.add_argument(
    "--scene", action="append", required=True, help="a scene id such as ch1-s001 (repeatable)"
)
```

```python
def _reference(a) -> int:
    from datetime import UTC, datetime
    from . import reference

    try:
        if a.reference == "freeze":
            now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            print(
                f"reference: froze {reference.freeze(a.data, a.chapter, a.scene, now)} ({len(a.scene)} scenes)"
            )
            return 0
    except reference.RefError as e:
        print(f"reference: {e}", file=sys.stderr)
        return 1
    return 2
```

- [ ] **Step 5: Run the tests** — `cd worker && uv run pytest tests/test_pass2_reference.py -q` → all pass.

- [ ] **Step 6: Commit** — `git add worker/src/fleet_worker/pass2/reference.py worker/src/fleet_worker/pass2/cli.py worker/tests/test_pass2_reference.py && git commit -m "feat(pass2): freeze approved scenes as a versioned reference set (ADR 0134)"`

---

### Task 2: The Sonnet judge

**Files:**
- Create: `worker/src/fleet_worker/prompts/judge-v1.txt`, `worker/src/fleet_worker/schemas/judge-v1.json`, `worker/src/fleet_worker/pass2/judge.py`
- Test: `worker/tests/test_pass2_judge.py`

**Interfaces:**
- Consumes: `claude_writer.ask(version, payload, note="", run=subprocess.run) -> Reply` (fields `answer: dict | None`, then seconds, tokens, model); raises `claude_writer.Limit` and `loop.JobFailed`. `bundle.drop_script_sentences(text, runs, n)`, `rules.script_runs(script, n)`.
- Produces:
  - `VERSION = "judge-v1"`
  - `cues(doc: dict) -> list[dict]` → `[{"id", "type", "at"?, "brief", "full"}]` (entries with a non-empty brief or full; `at` only when present).
  - `payload(ref: dict, draft: dict, descriptions: list[str], n: int = 6) -> dict` → `{"reference": cues(ref), "draft": cues(draft), "shots": [filtered texts]}`.
  - `valid(answer, ref_ids: list[str], draft_ids: list[str]) -> bool`
  - `judge(ref: dict, draft: dict, descriptions: list[str], run=subprocess.run) -> dict | None` — the validated answer, or None after two invalid answers. Lets `Limit` and `JobFailed` propagate.

- [ ] **Step 1: Write the schema** `schemas/judge-v1.json`:

```json
{
  "$comment": "judge-v1 (ADR 0134): a pass 2 draft scene judged against its reference",
  "type": "object", "additionalProperties": false,
  "required": ["coverage", "claims", "concise", "timely"],
  "properties": {
    "coverage": {"type": "array", "items": {"type": "object", "additionalProperties": false,
      "required": ["ref", "verdict"], "properties": {
        "ref": {"type": "string", "maxLength": 80},
        "verdict": {"enum": ["covered", "partial", "missing"]}}}},
    "claims": {"type": "array", "items": {"type": "object", "additionalProperties": false,
      "required": ["draft", "verdict"], "properties": {
        "draft": {"type": "string", "maxLength": 80},
        "verdict": {"enum": ["supported", "unneeded", "false"]}}}},
    "concise": {"type": "integer", "minimum": 1, "maximum": 5},
    "timely": {"type": "integer", "minimum": 1, "maximum": 5}
  }
}
```

- [ ] **Step 2: Write the prompt** `prompts/judge-v1.txt` (header comment lines like `pass2-v8.txt`'s):

```text
# judge-v1 (ADR 0134): judge a pass 2 draft scene against the maintainer-approved reference of the same scene
# sources: docs/superpowers/specs/2026-12-20-reference-set-and-scorer-design.md
You judge audio description cues for a blind player of a video game. INPUT holds three lists for one scene:
"reference" (cues the maintainer approved), "draft" (new cues to judge) and "shots" (descriptions of what each shot
shows). Each cue has an id, a type, an optional time "at" in seconds, a short "brief" and a longer "full".

Answer with JSON only:
- "coverage": one item per reference cue, in reference order, with its id as "ref" and a verdict: "covered" when the
  draft tells the listener the same thing, "partial" when it tells only part of it or blurs it, "missing" when nothing
  in the draft tells it.
- "claims": one item per draft cue, with its id as "draft" and a verdict: "supported" when the reference or the shots
  back it, "unneeded" when it is true but adds nothing the listener needs, "false" when the reference or the shots
  contradict it or nothing backs it.
- "concise": 1 to 5, how well the draft says what is needed in as few words as a listener can follow (5 best).
- "timely": 1 to 5, how well each draft cue sits at the moment it describes, compared with the reference times (5
  best; judge by order alone when times are missing).
Judge meaning, not wording: a cue that says the same thing in other words is covered.
```

- [ ] **Step 3: Write the failing tests**

```python
import json, subprocess
from fleet_worker.pass2 import judge

REF = {
    "entries": [
        {
            "id": "silent:1",
            "type": "silent",
            "at": 1.0,
            "brief": "A woman crosses the bridge.",
            "full": "x",
        },
        {
            "id": "silent:2",
            "type": "silent",
            "at": 4.0,
            "brief": "She drops a red lantern.",
            "full": "y",
        },
    ],
    "checks": {"script": ["Nobody will ever cross this bridge again my friend."]},
}
DRAFT = {
    "entries": [
        {
            "id": "silent:1",
            "type": "silent",
            "at": 1.2,
            "brief": "A woman walks over a bridge.",
            "full": "z",
        }
    ]
}
GOOD = {
    "coverage": [
        {"ref": "silent:1", "verdict": "covered"},
        {"ref": "silent:2", "verdict": "missing"},
    ],
    "claims": [{"draft": "silent:1", "verdict": "supported"}],
    "concise": 4,
    "timely": 5,
}


def _run(*answers):
    calls = []

    def run(cmd, **kw):
        calls.append(kw["input"])
        a = answers[min(len(calls), len(answers)) - 1]
        ev = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "structured_output": a,
            "usage": {},
            "modelUsage": {},
            "duration_ms": 1,
        }
        return subprocess.CompletedProcess(cmd, 0, json.dumps(ev) + "\n", "")

    run.calls = calls
    return run


def test_a_valid_answer_comes_back_as_is():
    assert judge.judge(REF, DRAFT, [], run=_run(GOOD)) == GOOD


def test_an_answer_skipping_a_reference_cue_is_retried_then_unscored():
    bad = dict(GOOD, coverage=GOOD["coverage"][:1])
    run = _run(bad, bad)
    assert judge.judge(REF, DRAFT, [], run=run) is None
    assert len(run.calls) == 2


def test_a_duplicate_or_unknown_id_is_invalid():
    dup = dict(GOOD, claims=GOOD["claims"] * 2)
    unknown = dict(GOOD, claims=[{"draft": "silent:9", "verdict": "supported"}])
    assert not judge.valid(dup, ["silent:1", "silent:2"], ["silent:1"])
    assert not judge.valid(unknown, ["silent:1", "silent:2"], ["silent:1"])


def test_a_retry_that_comes_back_valid_is_used():
    bad = dict(GOOD, concise=9)
    assert judge.judge(REF, DRAFT, [], run=_run(bad, GOOD)) == GOOD


def test_shot_descriptions_lose_sentences_that_quote_the_script():
    p = judge.payload(
        REF,
        DRAFT,
        ["A bridge at dusk. He says nobody will ever cross this bridge again my friend."],
    )
    assert p["shots"] == ["A bridge at dusk."]
    assert [c["id"] for c in p["reference"]] == ["silent:1", "silent:2"]
```

- [ ] **Step 4: Run them and watch them fail** — `cd worker && uv run pytest tests/test_pass2_judge.py -q` → `ImportError`.

- [ ] **Step 5: Implement `judge.py`**

```python
"""The reference-set judge (ADR 0134): one isolated Sonnet call per scene through claude_writer.ask, the answer
checked id by id. Two invalid answers leave the scene unscored (None); an unscored scene never passes."""

import subprocess
from collections.abc import Callable

from . import claude_writer
from .bundle import drop_script_sentences
from .rules import script_runs

VERSION = "judge-v1"


def cues(doc: dict) -> list[dict]:
    out = []
    for e in doc.get("entries", []):
        if not (e.get("brief") or e.get("full")):
            continue
        c = {
            "id": e["id"],
            "type": e.get("type"),
            "brief": e.get("brief", ""),
            "full": e.get("full", ""),
        }
        if isinstance(e.get("at"), (int, float)):
            c["at"] = e["at"]
        out.append(c)
    return out


def payload(ref: dict, draft: dict, descriptions: list[str], n: int = 6) -> dict:
    runs = script_runs(ref.get("checks", {}).get("script", []), n)
    shots = [t for d in descriptions if (t := drop_script_sentences(d, runs, n).strip())]
    return {"reference": cues(ref), "draft": cues(draft), "shots": shots}


def _ids_match(items, key: str, want: list[str]) -> bool:
    got = [i.get(key) for i in items if isinstance(i, dict)]
    return len(got) == len(items) and sorted(got) == sorted(want) and len(set(got)) == len(got)


def valid(answer, ref_ids: list[str], draft_ids: list[str]) -> bool:
    if not isinstance(answer, dict):
        return False
    cov, claims = answer.get("coverage"), answer.get("claims")
    if not (isinstance(cov, list) and isinstance(claims, list)):
        return False
    if not (_ids_match(cov, "ref", ref_ids) and _ids_match(claims, "draft", draft_ids)):
        return False
    if any(i.get("verdict") not in ("covered", "partial", "missing") for i in cov):
        return False
    if any(i.get("verdict") not in ("supported", "unneeded", "false") for i in claims):
        return False
    return all(
        isinstance(answer.get(k), int) and 1 <= answer[k] <= 5 for k in ("concise", "timely")
    )


def judge(
    ref: dict, draft: dict, descriptions: list[str], run: Callable = subprocess.run
) -> dict | None:
    p = payload(ref, draft, descriptions)
    ref_ids, draft_ids = [c["id"] for c in p["reference"]], [c["id"] for c in p["draft"]]
    note = ""
    for _ in range(2):
        answer = claude_writer.ask(VERSION, p, note=note, run=run).answer
        if valid(answer, ref_ids, draft_ids):
            return answer
        note = "Your last answer did not list every reference id once in coverage and every draft id once in claims."
    return None
```

- [ ] **Step 6: Run the tests**, plus the packaged-resource tests that check every prompt has a schema: `cd worker && uv run pytest tests/test_pass2_judge.py tests/test_packaged*.py -q` → pass. If a test lists known prompt versions, add `judge-v1` there.

- [ ] **Step 7: Commit** — `git commit -m "feat(pass2): a Sonnet judge for drafts against the reference set (ADR 0134)"` with the five files.

---

### Task 3: Score a draft run

**Files:**
- Create: `worker/src/fleet_worker/pass2/refscore.py`
- Modify: `worker/src/fleet_worker/pass2/cli.py` (add `reference score`)
- Test: `worker/tests/test_pass2_refscore.py`

**Interfaces:**
- Consumes: `reference.load`, `judge.judge`, `run.answer_flags(entries, cps, margin)`, `rules.is_sentence(text)`, `config.speech_cps(None, cfg)` and the pass 2 config loader `cli.py` already uses (read `cli.py` around line 139 for the exact call that yields `cfg`).
- Produces:
  - `BAR = {"coverage": 0.90, "false": 0, "fit": 0, "concise": 4, "timely": 4}`
  - `fit_problems(doc: dict, cps: float, margin: float) -> int` — count of `pause-needed`/`gap-overflow` reasons from `answer_flags` plus movie `silent` briefs failing `is_sentence`.
  - `scene_score(ref: dict, draft: dict | None, answer: dict | None, cps: float, margin: float) -> dict` → `{"status": "scored"|"unscored"|"missing", "coverage": float|None, "false": int|None, "fit": int, "concise": int|None, "timely": int|None, "dt_median": float|None, "passed": bool, "verdicts": {"coverage": {ref_id: verdict}, "claims": {draft_id: verdict}}}`
  - `score_run(data: Path, chapter: str, draft: Path, now: str, judge_fn=judge.judge, rng=random.Random()) -> dict` — writes and returns `<data>/<chapter>/scores/<run_id>.json`: `{"run": run_id, "reference": "v<N>", "at": now, "scenes": {sid: scene_score(...)}, "spot": [{"scene", "kind": "coverage"|"claims", "id", "verdict", "agree": None}], "passed": bool}`. `run_id = now` with `:` removed. Draft scenes are read from `<draft>/<scene>/pass2.json`; shot descriptions from `<data>/<scene>/describe/*.json` field `text`, in file-name order.

- [ ] **Step 1: Write the failing tests** (`_ref`/`_draft` build invented docs as in Task 1; `fake_judge` returns a fixed answer)

```python
import json, random
from pathlib import Path
from fleet_worker.pass2 import refscore, reference


def _doc(sid, briefs, producer="hand", kind="movie"):
    return {
        "schema": "pass2-v2",
        "scene": sid,
        "kind": kind,
        "producer": producer,
        "prompt_version": "pass2-v8",
        "entries": [
            {"id": f"silent:{i + 1}", "type": "silent", "at": float(i), "brief": b, "full": b}
            for i, b in enumerate(briefs)
        ],
        "checks": {"script": []},
    }


def _setup(tmp_path, draft_briefs):
    data, drafts = tmp_path / "data", tmp_path / "drafts"
    for sid in ("ch1-s001", "ch1-s002"):
        (data / sid).mkdir(parents=True)
        (data / sid / "pass2.json").write_text(
            json.dumps(_doc(sid, ["A woman crosses the bridge.", "She drops a lantern."])),
            encoding="utf-8",
        )
    reference.freeze(data, "ch1", ["ch1-s001", "ch1-s002"], "t")
    (drafts / "ch1-s001").mkdir(parents=True)
    (drafts / "ch1-s001" / "pass2.json").write_text(
        json.dumps(_doc("ch1-s001", draft_briefs, producer=None)), encoding="utf-8"
    )
    return data, drafts


def _answer(cov, claims, concise=5, timely=5):
    return {
        "coverage": [{"ref": f"silent:{i + 1}", "verdict": v} for i, v in enumerate(cov)],
        "claims": [{"draft": f"silent:{i + 1}", "verdict": v} for i, v in enumerate(claims)],
        "concise": concise,
        "timely": timely,
    }


def test_a_scene_meeting_every_bar_passes():
    ref, draft = (
        _doc("s", ["A woman crosses the bridge.", "She drops a lantern."]),
        _doc("s", ["A woman crosses a bridge.", "She lets a lantern fall."]),
    )
    s = refscore.scene_score(
        ref, draft, _answer(["covered", "covered"], ["supported", "supported"]), 15.0, 0.3
    )
    assert s["status"] == "scored" and s["coverage"] == 1.0 and s["passed"]


def test_a_partial_counts_half_and_one_false_claim_fails():
    ref, draft = (
        _doc("s", ["A woman crosses the bridge.", "She drops a lantern."]),
        _doc("s", ["A woman crosses a bridge.", "A dragon lands nearby."]),
    )
    s = refscore.scene_score(
        ref, draft, _answer(["covered", "partial"], ["supported", "false"]), 15.0, 0.3
    )
    assert s["coverage"] == 0.75 and s["false"] == 1 and not s["passed"]


def test_a_movie_fragment_is_a_fit_problem():
    assert refscore.fit_problems(_doc("s", ["A bench."]), 15.0, 0.3) == 1


def test_an_evt_scene_without_silent_cues_skips_the_fragment_rule():
    doc = {
        "kind": "evt",
        "entries": [{"id": "box:e:1", "type": "box", "brief": "Talk.", "full": "Talk."}],
    }
    assert refscore.fit_problems(doc, 15.0, 0.3) == 0


def test_an_unscored_or_missing_scene_never_passes():
    ref = _doc("s", ["A woman crosses the bridge."])
    assert refscore.scene_score(ref, ref, None, 15.0, 0.3)["status"] == "unscored"
    m = refscore.scene_score(ref, None, None, 15.0, 0.3)
    assert m["status"] == "missing" and not m["passed"]


def test_score_run_writes_ids_and_numbers_only_and_picks_two_spots_per_scored_scene(tmp_path):
    data, drafts = _setup(tmp_path, ["A woman crosses a bridge.", "She lets a lantern fall."])
    r = refscore.score_run(
        data,
        "ch1",
        drafts,
        "2026-12-21T01:02:03Z",
        15.0,
        0.3,
        judge_fn=lambda *a, **k: _answer(["covered", "covered"], ["supported", "supported"]),
        rng=random.Random(0),
    )
    assert r["scenes"]["ch1-s002"]["status"] == "missing" and not r["passed"]
    assert len([s for s in r["spot"] if s["scene"] == "ch1-s001"]) == 2
    text = (data / "ch1" / "scores" / "2026-12-21T010203Z.json").read_text(encoding="utf-8")
    assert "bridge" not in text and "lantern" not in text
```

- [ ] **Step 2: Run them and watch them fail** — `cd worker && uv run pytest tests/test_pass2_refscore.py -q` → `ImportError`.

- [ ] **Step 3: Implement `refscore.py`**

```python
"""Score a pass 2 draft run against the reference set (ADR 0134). The run file holds ids, verdicts and numbers only;
derived text stays in the scene files."""

import json
import random
import statistics
from pathlib import Path

from . import judge, reference
from .rules import is_sentence
from .run import answer_flags

BAR = {"coverage": 0.90, "false": 0, "fit": 0, "concise": 4, "timely": 4}
WEIGHT = {"covered": 1.0, "partial": 0.5, "missing": 0.0}
SPOTS = 2


def fit_problems(doc: dict, cps: float, margin: float) -> int:
    entries = doc.get("entries", [])
    n = sum(len(f["reasons"]) for f in answer_flags(entries, cps, margin))
    if doc.get("kind") == "movie":
        n += sum(
            1
            for e in entries
            if e.get("type") == "silent" and e.get("brief") and not is_sentence(e["brief"])
        )
    return n


def _dt_median(ref: dict, draft: dict, cov: dict) -> float | None:
    at_ref = {
        e["id"]: e["at"] for e in ref.get("entries", []) if isinstance(e.get("at"), (int, float))
    }
    at_draft = {
        e["id"]: e["at"] for e in draft.get("entries", []) if isinstance(e.get("at"), (int, float))
    }
    d = [
        abs(at_ref[i] - at_draft[i])
        for i, v in cov.items()
        if v != "missing" and i in at_ref and i in at_draft
    ]
    return round(statistics.median(d), 2) if d else None


def scene_score(
    ref: dict, draft: dict | None, answer: dict | None, cps: float, margin: float
) -> dict:
    blank = {"coverage": None, "false": None, "concise": None, "timely": None, "dt_median": None,
             "passed": False, "verdicts": {"coverage": {}, "claims": {}}}  # fmt: skip
    if draft is None:
        return {"status": "missing", "fit": 0, **blank}
    fit = fit_problems(draft, cps, margin)
    if answer is None:
        return {"status": "unscored", "fit": fit, **blank}
    cov = {i["ref"]: i["verdict"] for i in answer["coverage"]}
    claims = {i["draft"]: i["verdict"] for i in answer["claims"]}
    coverage = round(sum(WEIGHT[v] for v in cov.values()) / len(cov), 4) if cov else 1.0
    false = sum(1 for v in claims.values() if v == "false")
    passed = (coverage >= BAR["coverage"] and false <= BAR["false"] and fit <= BAR["fit"]
              and answer["concise"] >= BAR["concise"] and answer["timely"] >= BAR["timely"])  # fmt: skip
    return {"status": "scored", "coverage": coverage, "false": false, "fit": fit, "concise": answer["concise"],
            "timely": answer["timely"], "dt_median": _dt_median(ref, draft, cov), "passed": passed,
            "verdicts": {"coverage": cov, "claims": claims}}  # fmt: skip


def _read(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _descriptions(data: Path, sid: str) -> list[str]:
    out = []
    for p in sorted((data / sid / "describe").glob("*.json")):
        d = _read(p)
        if d and isinstance(d.get("text"), str):
            out.append(d["text"])
    return out


def score_run(data: Path, chapter: str, draft: Path, now: str, cps: float, margin: float,
              judge_fn=judge.judge, rng: random.Random | None = None) -> dict:  # fmt: skip
    rng = rng or random.Random()
    version = reference.latest(data, chapter)
    refs = reference.load(data, chapter, version)
    scenes, spot = {}, []
    for sid, ref in sorted(refs.items()):
        d = _read(draft / sid / "pass2.json")
        answer = judge_fn(ref, d, _descriptions(data, sid)) if d is not None else None
        s = scenes[sid] = scene_score(ref, d, answer, cps, margin)
        pool = [
            (k, i, v) for k in ("coverage", "claims") for i, v in sorted(s["verdicts"][k].items())
        ]
        for k, i, v in rng.sample(pool, min(SPOTS, len(pool))):
            spot.append({"scene": sid, "kind": k, "id": i, "verdict": v, "agree": None})
    run_id = now.replace(":", "")
    out = {"run": run_id, "reference": version, "at": now, "scenes": scenes, "spot": spot,
           "passed": bool(scenes) and all(s["passed"] for s in scenes.values())}  # fmt: skip
    folder = data / chapter / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run_id}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
```

- [ ] **Step 4: Add `reference score`** to `cli.py` (`--data`, `--chapter`, `--draft` required). In `_reference`, load `cfg` and `cps` the way the `run` command does, call `refscore.score_run(..., cps, cfg["gap_margin"])`, then print one line per scene: `<scene> <status> coverage=<x> false=<n> fit=<n> concise=<n> timely=<n> <pass|FAIL>` and a last line `run <run_id>: <passed|not passed>; <k> spot checks to answer`. Catch `claude_writer.Limit` → print `reference: usage limit`, return 3.

- [ ] **Step 5: Run the tests** — `cd worker && uv run pytest tests/test_pass2_refscore.py -q` → pass.

- [ ] **Step 6: Commit** — `git commit -m "feat(pass2): score a draft run against the reference set (ADR 0134)"`

---

### Task 4: Spot checks, the gate, and the whole-chapter guard

**Files:**
- Modify: `worker/src/fleet_worker/pass2/refscore.py`, `worker/src/fleet_worker/pass2/cli.py`
- Test: `worker/tests/test_pass2_refscore.py` (append), `worker/tests/test_pass2_cli.py` (or the existing CLI test file for `run`; find it with `grep -ln "\"run\"" worker/tests/test_pass2*.py`)

**Interfaces:**
- Produces:
  - `TRUST = 0.80`
  - `latest_run(data: Path, chapter: str) -> dict | None`
  - `agreement(data: Path, chapter: str) -> float | None` — share of answered spots (`agree` True) across every run file; None with no answers.
  - `gate(data: Path, chapter: str) -> tuple[bool, str]` — reasons: `"no score run"`, `"latest run not passed"`, `"spot checks unanswered"`, `"judge agreement <x> below 0.80"`, or `"passed"`.
  - `answer_spot(data, chapter, run_id, index: int, agree: bool) -> None` writes `agree` into that run file.

- [ ] **Step 1: Write the failing tests**

```python
def _run_file(data, run_id, passed, spot):
    f = data / "ch1" / "scores"
    f.mkdir(parents=True, exist_ok=True)
    (f / f"{run_id}.json").write_text(
        json.dumps({"run": run_id, "passed": passed, "scenes": {}, "spot": spot}), encoding="utf-8"
    )


def test_gate_with_no_score_run_fails(tmp_path):
    assert refscore.gate(tmp_path, "ch1") == (False, "no score run")


def test_gate_needs_the_latest_run_passed_and_its_spots_answered(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": None}])
    assert refscore.gate(tmp_path, "ch1") == (False, "spot checks unanswered")
    refscore.answer_spot(tmp_path, "ch1", "2026-12-21T010000Z", 0, True)
    assert refscore.gate(tmp_path, "ch1") == (True, "passed")


def test_gate_fails_when_the_judge_disagrees_with_the_maintainer_too_often(tmp_path):
    _run_file(tmp_path, "2026-12-20T010000Z", False, [{"agree": False}] * 3 + [{"agree": True}])
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}])
    ok, why = refscore.gate(tmp_path, "ch1")
    assert not ok and why.startswith("judge agreement 0.4")


def test_a_whole_chapter_run_is_refused_until_the_gate_passes(tmp_path, capsys):
    from fleet_worker.pass2 import cli

    rc = cli.main(["run", "--data", str(tmp_path), "--chapter", "ch1", "--table", str(tmp_path)])
    assert rc == 1 and "reference gate: no score run" in capsys.readouterr().err
```

- [ ] **Step 2: Run them and watch them fail.**

- [ ] **Step 3: Implement** in `refscore.py`:

```python
TRUST = 0.80


def _runs(data: Path, chapter: str) -> list[Path]:
    folder = data / chapter / "scores"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def latest_run(data: Path, chapter: str) -> dict | None:
    runs = _runs(data, chapter)
    return _read(runs[-1]) if runs else None


def agreement(data: Path, chapter: str) -> float | None:
    answers = [s["agree"] for p in _runs(data, chapter) for s in (_read(p) or {}).get("spot", [])
               if isinstance(s.get("agree"), bool)]  # fmt: skip
    return round(sum(answers) / len(answers), 4) if answers else None


def gate(data: Path, chapter: str) -> tuple[bool, str]:
    last = latest_run(data, chapter)
    if last is None:
        return False, "no score run"
    if not last.get("passed"):
        return False, "latest run not passed"
    if any(s.get("agree") is None for s in last.get("spot", [])):
        return False, "spot checks unanswered"
    a = agreement(data, chapter)
    if a is not None and a < TRUST:
        return False, f"judge agreement {a:.2f} below {TRUST:.2f}"
    return True, "passed"


def answer_spot(data: Path, chapter: str, run_id: str, index: int, agree: bool) -> None:
    path = data / chapter / "scores" / f"{run_id}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["spot"][index]["agree"] = agree
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")
```

- [ ] **Step 4: CLI.**
  - `reference gate --data --chapter`: print `reference gate: <reason>`; exit 0 when it passes, else 1.
  - `reference spot --data --chapter [--draft DIR]` (the maintainer runs it; it prints derived text): for each unanswered spot of the latest run, print the scene, the kind, the verdict, the reference cue's brief and full (from `reference.load`) and, for a `claims` spot, the draft cue's brief and full (from `<draft>/<scene>/pass2.json`; `--draft` is required when the run has claims spots). Ask `Agree with the judge? [y/n] `, read with `input()`, and call `answer_spot`. Its help text says: "prints scene text: run it yourself, never through an agent".
  - In the `run` dispatch, before anything else: when `not a.scene and a.out is None`, call `refscore.gate(a.data, a.chapter)`; on failure print `reference gate: <reason>` to stderr and return 1.

- [ ] **Step 5: Run the tests**, then the whole pass 2 suite: `cd worker && uv run pytest tests -q -k pass2`. All pass.

- [ ] **Step 6: Docs.** Add to `docs/runbook.md` (or the pass 2 section of the runbook that documents `fleet-pass2 run`; find it with `grep -n "fleet-pass2 run" docs/*.md`) a short "Reference set (ADR 0134)" section: approve in the scene editor with Use → `fleet-pass2 reference freeze --data D:/fleet-footage --chapter ch1 --scene ch1-s001 ...` → a draft run with `--scene ... --out <dir>` → `reference score --draft <dir>` → the maintainer runs `reference spot` → `reference gate`. Update the spec's command names (`fleet-reference`/`fleet-score` become `fleet-pass2 reference ...`).

- [ ] **Step 7: Full check and commit** — `scripts/check.sh` (through the heavy gate as usual), then `git commit -m "feat(pass2): spot checks and the reference gate before a whole-chapter run (ADR 0134)"`.
