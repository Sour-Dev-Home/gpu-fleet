# Shot descriptions by Sonnet through Claude Code (Implementation Plan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a new maintainer-side step writes a plain-prose description of each shot piece. Sonnet makes it through
headless Claude Code on the maintainer's subscription, from dense frames. Pass 2 and the scene editor read it.

**Architecture:**
- **Pass 1 is unchanged.** `pass1-v2` keeps running as broker jobs on the local worker (qwen3-vl 8B). The speaker-first
  bible needs its `people[].appearance` and `position`.
- **A new "Describe" step** runs after the runner's Fetch step: `fleet-describe --data <D> --scene <S>`. For each
  manifest row it:
  1. extracts dense frames: 4 per second from 0.2 s in, at most 16, spread evenly; every frame for a piece under 1 s;
     1280 px;
  2. makes **one isolated `claude -p` call** with Sonnet, allowed only the Read tool;
  3. checks from the call's event stream that **every frame file was read**;
  4. writes `<scene>/describe/<shot>-<piece>.json`.
- It runs on the maintainer's machine, never on a worker. Workers hold no credentials, and the subscription login is
  the maintainer's.
- **Pass 2 gets each shot's description** as a new field, through a new bundle schema and new prompts:
  `pass2-bundle-v4`, `pass2-v5` and `pass2-v5w`.

**Tech Stack:** Python 3.12, PyAV, the Claude Code CLI (`claude -p`, stream-json output), pytest, and the review app
(fleet-review, vanilla JS).

**Spec:** the evidence is in two places:
- `docs/research/2026-12-10-pass1-model-comparison.md`: the model comparison;
- the tuning results below, which are not yet in the repo. Task 6 adds them to the learning log.

The maintainer's decisions (2026-12-10):
- "use sonnet sub agents or ask to leverage the subscription credits";
- then "Yes" to this ADR and plan.

**Tuning results, blind-judged against the hand-checked key:**
- **s006 + s007** (40 shots, 64 events):
  - dense frames (F1): 81.2% and 82.0% from two separate judges;
  - baseline motion-picked frames: 69.5% and 70.3%;
  - F1 beat the baseline on 11 events and lost on none (p = 0.001), then 12-0 (p = 0.0005).
- **Arms that did not help:**
  - dialogue: 64.8%;
  - chapter cast appearances: 70.3%;
  - quick-change prompt: 73.4%;
  - the previous shot's last frames as well: 75.8%;
  - dense frames at 768 px: 68.8%, losing 0-13 to F1.
- **s001 validation** (77 shots, 86 events, a fresh judge):
  - dense 77.9% against the baseline's 72.1% (17-8, p = 0.11);
  - fully caught events: 67.4% against 55.8%;
  - pooled with s006 + s007: 29-8, p = 0.0008.
- **Costs:**
  - dense frames made more "stays still" false claims: 6 against 3 on s001;
  - they cost about 70-90% more tokens than the baseline frames.
- **Batching leaked between shots.** When one agent described 10 shots, 3 of 154 texts mixed in a neighbouring shot.
  Hence one isolated call per piece.
- **Headless probe:** one 12-frame shot through `claude -p --model sonnet`. Every Read is in the stream with its
  `file_path`. The result event has `usage`. Asked to read all frames in one turn: 31k new and 55k cached input
  tokens, and 1.7k output.

## Global Constraints

- Never commit footage, frames, derived text (descriptions, dialogue, Gemini or Sonnet output) or absolute user
  paths. Descriptions live only in the footage folder (`<data>/<scene>/describe/`). Example text in a prompt or test
  is invented, never taken from the game.
- **The describe prompt is the measured one.** It is the base instruction that every tuning arm shared, plus a
  wrapper naming the frame files. Changing a word is a new version (`describe-v2`), never an edit in place.
- **The call is isolated:**
  - one shot piece per `claude -p` process;
  - its working directory is a fresh temp folder holding only that piece's JPEGs;
  - its tools are Read only (`--allowedTools Read --permission-mode dontAsk`, plus `--disallowedTools` for
    Bash, Write, Edit, WebFetch and WebSearch);
  - `--strict-mcp-config`;
  - `--model sonnet`.
- **No API key.** It uses the maintainer's Claude Code login. `--bare` needs an API key, so it is not used, and the
  maintainer's user-level CLAUDE.md still loads; note that in the ADR. Never put the token or any credential in
  argv, logs or files.
- Every behaviour change has a test that fails without it. Run tests narrowly first and the full suite last
  (`scripts/check.sh`, one at a time). Tests never call the real `claude`; they inject a fake runner.
- ADR 0104 is Accepted (maintainer, 2026-12-10); its index line goes in `docs/adr/README.md`.
- **For every task, an "Inputs" note:** what the step sees, and whether other data (audio, dialogue, game data,
  motion) would help: *use now*, *test later* or *not needed*, with the reason (maintainer, 2026-12-10).

## Review Focus

1. **The model skips frames.** In tuning, an agent opened 3-7 of up to 16 frames without saying so. The stream
   check must fail the piece (retry once, then a clear error), never write a description from a subset.
2. **A usage limit is hit mid-scene** (the subscription's session or weekly limit). The run stops with a message
   naming the limit and how many pieces are done. A re-run resumes: finished pieces with the same input hash and
   version are skipped.
3. **A piece under 0.3 s** (s006 has 0.08-0.1 s shots). It gets every decoded frame, distinct, at least one; never an
   empty frame list.
4. **A scene where only some pieces have descriptions** (a run stopped by a limit). Pass 2 still builds its bundle,
   with an empty description for the missing pieces, rather than raise.
5. **The answer is empty, loops, or is an error string** (`is_error`, a non-`success` subtype). None of them may be
   written as a description.

Each line has its test in the task that owns the code: 1, 2 and 5 in Task 3; 3 in Task 2; 4 in Task 4.

---

## File structure

| File | Responsibility |
|---|---|
| `worker/src/fleet_worker/dense.py` (new) | Pure dense pick: frame times in, chosen indexes out. |
| `worker/src/fleet_worker/pass1.py` | `frame_times()`; `extract_frames(times=)`. |
| `worker/src/fleet_worker/describe.py` (new) | The version, frames to a temp folder, the `claude -p` call, the stream check, the result file. |
| `worker/src/fleet_worker/describe_cli.py` (new) | `fleet-describe`: one scene, resumable. |
| `worker/src/fleet_worker/prompts/describe-v1.txt` (new) | The measured prompt. |
| `worker/src/fleet_worker/pass2/bundle.py` | Carries each shot's description into the bundle. |
| `worker/src/fleet_worker/schemas/pass2-bundle-v4.json`, `prompts/pass2-v5.txt`, `pass2-v5w.txt` (new) | Pass 2 input and prompts with the description. |
| `review/src/fleet_review/runner.py`, `editcontext.py` | The Describe step; the description in the editor's shot notes. |
| `docs/adr/0104-shot-descriptions-by-sonnet-through-claude-code.md` | The decision. |

---

### Task 0: Rulings already made (no code)

- [x] Round 2 of the local experiments: prompt C stood (few-shot, change questions, propose-then-confirm, audio
  tags and native video did not beat it).
- [x] Model: the blind comparison put Sonnet at 75% against the local 8B's 56%, Haiku's 67% and Opus's 83%. The
  maintainer chose Sonnet on the subscription, with no metered API (memory: no paid frontier API).
- [x] Input: dense frames at 1280 px and no extra text, from the tuning results above.

### Task 1: ADR 0104 and the index

**Files:**
- Create: `docs/adr/0104-shot-descriptions-by-sonnet-through-claude-code.md`
- Modify: `docs/adr/README.md` (one index line after 0103)

**Inputs:** n/a (docs).

- [ ] **Step 1: Write the ADR**

```markdown
# 0104. Shot descriptions by Sonnet through Claude Code, from dense frames

**Status:** Accepted (2026-12-10: the maintainer chose Sonnet on the subscription and approved sending frames to Anthropic under this ADR)
**Date:** 2026-12-10
**Builds on:** ADR 0103 (Gemini once, for a reference), `docs/research/2026-12-10-pass1-model-comparison.md`.
**Amends:** the 2026-11-24 rule that copyrighted footage goes only to the maintainer's own backends (CLAUDE.md),
for this one step.

## Context
- **The local 8B misses fast action.** Pass 1's structured notes catch 41% of 150 hand-checked events in chapter 1,
  and the best local prose prompt 58%.
- **Blind comparison of models:** Sonnet 75%, Opus 83%, Haiku 67%.
- **Tuning Sonnet's input** found one change that helps: dense frames, 4 per second, at most 16, at 1280 px. They
  scored 81-82% against 70% on the tuning shots, and 78% against 72% on a fresh scene (pooled 29-8, p < 0.001).
  Adding dialogue, the cast's appearances or the previous shot's frames did not help, and 768 px hurt.
- **Isolation matters.** Describing several shots in one session leaked content between neighbouring shots.

## Decision
- **A new maintainer-side step, `fleet-describe`,** writes one prose description per shot piece. It runs one
  isolated `claude -p --model sonnet` process per piece, on the maintainer's Claude subscription, allowed only the
  Read tool, in a temp folder holding only that piece's frames.
- **It checks the call's event stream** and refuses a description unless every frame file was read.
- **Pass 1's structured call is unchanged** and stays local. Pass 2 and the scene editor read the description as the
  main evidence of what happens.
- **The description is derived text.** It stays in the footage folder, never in the repo.

## Consequences
- **Frames of the game leave the maintainer's machines** for Anthropic, about 1,000 per chapter.
- **Chapter 1 costs about 190 calls,** and in the probe each call used about 31k new and 55k cached input tokens.
  That counts against the subscription's limits, not a bill. A limit hit stops the step; a re-run resumes.
- **Runs are not byte-reproducible.** Claude Code has no seed, so two runs of the same shot differ slightly. Two
  judges' scores of separate runs agreed within 1 point.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Sonnet via Claude Code on the subscription | The local 8B (58% at best) | Frames stay on our machines; the step works offline | A local model reaches about 75% on the key |
| Sonnet | Opus (83%) | About 8 points of recall | Opus's limits allow a chapter a day |
| Subscription | The metered API (Batch: about $2-4 per chapter for Sonnet) | A seed, `--bare` isolation, and no shared limits with interactive work | Subscription limits block chapter runs |
| One isolated call per piece | Batches of shots per call | About 30% more tokens per shot | Never: batching leaked between shots |
| Dense frames, 1280 px | Motion-picked frames (about 40% fewer tokens) | Some tokens; slightly more "stays still" false claims | The false claims matter in pass 2 |
| No dialogue, cast or neighbour frames | Adding them | Nothing measured | A new prompt is tuned |

## Alternatives considered
- **Gemini in the pipeline:** 79% on the earlier key, but not on a plan the maintainer already pays for (ADR 0103).
- **The Agent SDK with an API key:** metered, which the maintainer ruled out.
```

- [ ] **Step 2: Add the index line** after 0103's in `docs/adr/README.md`:

```markdown
| [0104](0104-shot-descriptions-by-sonnet-through-claude-code.md) | Shot descriptions by Sonnet through Claude Code on the subscription, from dense frames, one isolated call per piece | Accepted |
```

- [ ] **Step 3: Commit**

```bash
git add docs/adr/0104-shot-descriptions-by-sonnet-through-claude-code.md docs/adr/README.md
git commit -m "docs(adr): 0104 shot descriptions by Sonnet through Claude Code"
```

### Task 2: Dense frame picks

**Files:**
- Create: `worker/src/fleet_worker/dense.py`
- Modify: `worker/src/fleet_worker/pass1.py` (add `frame_times()`; add `times=` to `extract_frames`)
- Test: `worker/tests/test_dense.py` (new); `worker/tests/test_pass1.py` (two tests)

**Interfaces:**
- Produces: `dense.pick(times: list[float], duration: float, *, edge: float = 0.2, fps: float = 4.0, cap: int = 16) -> list[int]`.
  It returns indexes into `times`, sorted and distinct, with at least one index when `times` is non-empty.
- Produces: `pass1.frame_times(path: Path, expired: Callable[[], bool] = ...) -> tuple[float, list[float]]`: the
  duration, and every decoded frame's time from the shot's own start. The same caps and errors as `extract_frames`.
- Produces: `pass1.extract_frames(path, cfg, expired=..., times: list[float] | None = None)`. When `times` is given,
  it is used instead of `plan_frame_times`.

**Inputs:** frame times only. *Not needed:* motion; at 4 fps the motion pick added nothing in tuning.

- [ ] **Step 1: Write the failing tests** in `worker/tests/test_dense.py` (ported from the spike's `dense_pick`, which produced the measured 81%)

```python
from fleet_worker.dense import pick


def grid(seconds, fps=60):
    return [i / fps for i in range(round(seconds * fps))]


def test_a_two_second_shot_gets_four_per_second_between_the_edges():
    t = grid(2.0)
    got = [t[i] for i in pick(t, 2.0)]
    assert got[0] == t[12] and abs(got[-1] - 1.8) < 0.02  # 0.2 s edges
    assert len(got) == 8  # 0.2, 0.45, ... 1.7 (7 picks), then the 1.8 edge


def test_a_long_shot_is_capped_at_sixteen_spread_over_the_whole_shot():
    t = grid(8.0)
    got = pick(t, 8.0)
    assert len(got) == 16 and t[got[0]] < 0.3 and t[got[-1]] > 7.7


def test_a_shot_under_one_second_takes_every_frame_up_to_the_cap():
    assert pick(grid(0.1), 0.1) == list(range(6))
    assert len(pick(grid(0.9), 0.9)) == 16


def test_picks_are_distinct_and_never_empty():
    assert pick([0.0], 1 / 60) == [0]
    t = grid(1.2, fps=8)  # a low frame rate: several wanted times share a frame
    got = pick(t, 1.2)
    assert got == sorted(set(got)) and got
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd worker && uv run pytest tests/test_dense.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'fleet_worker.dense'`.

- [ ] **Step 3: Implement `dense.py`**

```python
"""Pick a shot's frames for the describe step (ADR 0104): 4 per second from the edge, at most 16, spread evenly.
Pure: frame times in, indexes out. The values are the ones the tuning measured; changing them is a new describe
version."""


def pick(times, duration, *, edge=0.2, fps=4.0, cap=16):
    if not times:
        return []
    if duration < 1.0:
        idx = list(range(len(times)))
    else:
        edge = min(edge, duration / 4)
        want, t = [], edge
        while t <= duration - edge + 1e-6:
            want.append(t)
            t += 1 / fps
        if want[-1] < duration - edge - 0.05:
            want.append(duration - edge)
        idx = sorted({min(range(len(times)), key=lambda i: abs(times[i] - w)) for w in want})
    if len(idx) > cap:
        idx = [idx[round(j * (len(idx) - 1) / (cap - 1))] for j in range(cap)]
    return sorted(set(idx))
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `cd worker && uv run pytest tests/test_dense.py -q`
Expected: 4 passed.

- [ ] **Step 5: Add `frame_times()` and `extract_frames(times=)`** in `pass1.py`.
  - `frame_times` opens the file the same way `extract_frames` does: the same `av.open(..., format="mp4",
    options={"protocol_whitelist": "file"})`, `_duration_seconds`, `_start_seconds`, `_check_caps`, the same
    `_bad_input` errors, and the `expired()` check per frame. It returns `float(frame.time or 0.0) - start` for each
    decoded frame.
  - In `extract_frames`, add the keyword `times: list[float] | None = None`. Replace the call to
    `plan_frame_times(seconds, cfg)` with `wanted = times if times is not None else plan_frame_times(seconds, cfg)`,
    and use `wanted` below it.

  Add these tests to `test_pass1.py` (use the module's existing `make_mp4` helper and `shot` fixture):

```python
def test_frame_times_cover_every_frame_from_the_shots_own_start(tmp_path):
    path = tmp_path / "c.mp4"
    make_mp4(path, seconds=1, fps=10, start_seconds=5)
    duration, times = pass1.frame_times(path)
    assert len(times) == 10 and times[0] == pytest.approx(0, abs=0.01)
    assert duration == pytest.approx(1, abs=0.15)


def test_extract_frames_uses_given_times_instead_of_the_plan(shot):
    frames = pass1.extract_frames(shot, pass1.VERSIONS["pass1-v2"], times=[0.5, 1.5, 2.5, 3.5, 4.5])
    assert [round(f.time, 1) for f in frames] == [0.5, 1.5, 2.5, 3.5, 4.5]
```

- [ ] **Step 6: Run the narrow tests to see them pass**

Run: `cd worker && uv run pytest tests/test_dense.py tests/test_pass1.py -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add worker/src/fleet_worker/dense.py worker/src/fleet_worker/pass1.py worker/tests/test_dense.py worker/tests/test_pass1.py
git commit -m "feat(worker): dense frame picks for shot descriptions (ADR 0104)"
```

### Task 3: `fleet-describe`: one isolated Sonnet call per piece

**Files:**
- Create: `worker/src/fleet_worker/describe.py`, `worker/src/fleet_worker/describe_cli.py`, `worker/src/fleet_worker/prompts/describe-v1.txt`
- Modify: `worker/pyproject.toml` (`fleet-describe = "fleet_worker.describe_cli:entry"` under `[project.scripts]`); `worker/README.md` (a short section)
- Test: `worker/tests/test_describe.py` (new)

**Interfaces:**
- Consumes: `dense.pick`, `pass1.frame_times`, `pass1.extract_frames(times=)` from Task 2.
- Produces: `<data>/<scene>/describe/<shot:03d>-<piece>.json` holding
  `{"version": "describe-v1", "model": "sonnet", "input_sha256": str, "frame_times": [float], "text": str, "usage": {...}}`.
- Produces: `describe.describe_piece(clip: Path, sha256: str, run=subprocess.run) -> dict`, the document above.
  `describe.Limit(Exception)` is raised when the subscription's limit stops a call.

**Inputs:** frames only. *Not needed:* dialogue, cast appearances and neighbour frames; tuning measured each as no
gain or a loss. *Test later:* sound tags near events (round 2 found them relevant for 8% of events).

- [ ] **Step 1: Write the prompt** `describe-v1.txt`. The base instruction is the measured one, word for word. The
  first and last sentences are the wrapper that names the files, as in the probe. `{files}` is filled in at run time.

```text
# describe-v1 (ADR 0104). Final: changing any word is a new version.
The frames of one shot are these JPEG files in the current folder, named by order and time (f<k>_t<seconds>.jpg): {files}. Open all of them with the Read tool in a single turn, as parallel calls.
You are describing one shot of a video game cutscene for people who cannot see it. These frames are in time order with their times. Describe what happens in this shot, in order: who and what is on screen, what they do, and any event. Do not use names; describe people and creatures by their appearance. Report only what is visible. Write plain prose in the present tense.
Reply with the description only.
```

- [ ] **Step 2: Write the failing tests** in `worker/tests/test_describe.py`. A fake `run` stands in for
  `subprocess.run`; it returns a `CompletedProcess` whose stdout is stream-json lines.

```python
import json
import subprocess

import pytest
from fleet_worker import describe
from test_pass1 import shot  # noqa: F401 (a fixture: a 5 s test clip)

PROSE = "A figure in a red coat runs toward the camera, then stops and raises a hand."


def stream(reads, text=PROSE, subtype="success", is_error=False):
    lines = [{"type": "system", "subtype": "init"}]
    lines.append(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": f"/tmp/x/{n}"}}
                    for n in reads
                ]
            },
        }
    )
    lines.append(
        {
            "type": "result",
            "subtype": subtype,
            "is_error": is_error,
            "result": text,
            "usage": {"input_tokens": 4, "output_tokens": 300},
        }
    )
    return "\n".join(json.dumps(x) for x in lines)


def fake(answers):
    calls = []

    def run(cmd, *, cwd, input, capture_output, text, timeout, check):
        calls.append({"cmd": cmd, "cwd": cwd, "input": input})
        names = sorted(p.name for p in __import__("pathlib").Path(cwd).iterdir())
        out = answers.pop(0)(names)
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    return run, calls


def test_a_piece_whose_every_frame_was_read_gets_its_description(shot):
    run, calls = fake([lambda names: stream(names)])
    doc = describe.describe_piece(shot, "ab" * 32, run=run)
    assert (
        doc["text"] == PROSE
        and doc["version"] == "describe-v1"
        and doc["input_sha256"] == "ab" * 32
    )
    assert doc["frame_times"] == sorted(doc["frame_times"]) and len(doc["frame_times"]) >= 2
    cmd = calls[0]["cmd"]
    assert (
        cmd[:2] == ["claude", "-p"]
        and "--model" in cmd
        and cmd[cmd.index("--model") + 1] == "sonnet"
    )
    assert cmd[cmd.index("--allowedTools") + 1] == "Read" and "--strict-mcp-config" in cmd
    assert "Bash" in cmd[cmd.index("--disallowedTools") + 1]


def test_skipped_frames_retry_once_then_fail_without_a_description(shot):
    run, calls = fake([lambda n: stream(n[:2]), lambda n: stream(n[:2])])
    with pytest.raises(describe.Unread) as e:
        describe.describe_piece(shot, "ab" * 32, run=run)
    assert len(calls) == 2 and "2 of" in str(e.value) and "red coat" not in str(e.value)


def test_skipped_frames_then_a_full_read_succeeds(shot):
    run, calls = fake([lambda n: stream(n[:1]), lambda n: stream(n)])
    assert describe.describe_piece(shot, "ab" * 32, run=run)["text"] == PROSE and len(calls) == 2


@pytest.mark.parametrize("text", ["You've hit your session limit", "You've hit your weekly limit"])
def test_a_usage_limit_raises_limit(shot, text):
    run, _ = fake([lambda n: stream(n, text=text, subtype="error_during_execution", is_error=True)])
    with pytest.raises(describe.Limit):
        describe.describe_piece(shot, "ab" * 32, run=run)


@pytest.mark.parametrize("text", ["   ", "he raises his hand and " * 40])
def test_an_empty_or_looping_answer_is_refused(shot, text):
    run, _ = fake([lambda n: stream(n, text=text), lambda n: stream(n, text=text)])
    with pytest.raises(describe.BadAnswer):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_the_call_folder_holds_only_the_frames(shot):
    seen = {}

    def answer(names):
        seen["names"] = names
        return stream(names)

    run, _ = fake([answer])
    describe.describe_piece(shot, "ab" * 32, run=run)
    assert seen["names"] and all(n.endswith(".jpg") and n.startswith("f") for n in seen["names"])
```

  Add a CLI test for resuming and for the limit:

```python
def test_the_cli_skips_finished_pieces_and_stops_on_a_limit(tmp_path, shot, monkeypatch):
    from fleet_worker import describe_cli

    scene = tmp_path / "ch1-s001"
    (scene / "shots").mkdir(parents=True)
    rows = ["shot\tpiece\tstart\tlength\tfile\tsha256"]
    for k in (1, 2, 3):
        (scene / "shots" / f"{k}.mp4").write_bytes(shot.read_bytes())
        rows.append(f"{k:03d}\t1\t0\t5\tshots/{k}.mp4\t{k:064d}")
    (scene / "manifest.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (scene / "describe").mkdir()
    (scene / "describe" / "001-1.json").write_text(
        json.dumps({"version": "describe-v1", "input_sha256": f"{1:064d}", "text": "x"}),
        encoding="utf-8",
    )
    done = []

    def piece(clip, sha, run=None):
        if sha == f"{3:064d}":
            raise describe.Limit("session limit")
        done.append(sha)
        return {"version": "describe-v1", "input_sha256": sha, "text": "y", "frame_times": [0.2]}

    monkeypatch.setattr(describe, "describe_piece", piece)
    rc = describe_cli.main(["--data", str(tmp_path), "--scene", "ch1-s001"])
    assert rc == 3 and done == [f"{2:064d}"]
    assert (scene / "describe" / "002-1.json").is_file() and not (
        scene / "describe" / "003-1.json"
    ).exists()
```

- [ ] **Step 3: Run them to see them fail**

Run: `cd worker && uv run pytest tests/test_describe.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'fleet_worker.describe'`.

- [ ] **Step 4: Implement `describe.py`.**
  - **Constants** (the version; changing any is a new version): `VERSION = "describe-v1"`, `MODEL = "sonnet"`,
    `FPS = 4.0`, `CAP = 16`, `EDGE = 0.2`, `MAX_SIDE = 1280`, `MAX_CHARS = 4000`, `TIMEOUT = 600`.
  - **Exceptions:** `Unread`, `BadAnswer` and `Limit`, all subclasses of `DescribeError(Exception)`. Messages hold
    codes and counts only, never model text.
  - **`describe_piece(clip, sha256, run=subprocess.run)`:**
    1. `duration, times = pass1.frame_times(clip)`, then `idx = dense.pick(times, duration, edge=EDGE, fps=FPS, cap=CAP)`.
    2. `frames = pass1.extract_frames(clip, cfg, times=[times[i] for i in idx])`, where `cfg` is
       `dataclasses.replace(pass1.VERSIONS["pass1-v2"], max_side=MAX_SIDE)`. Note in a comment that only `max_side`
       is read from it.
    3. In a `tempfile.TemporaryDirectory()`, write `f{k}_t{time:.2f}.jpg` for each frame (k from 1).
    4. Fill the prompt's `{files}` with the names joined by spaces. Call `run(cmd, cwd=tmp, input=prompt,
       capture_output=True, text=True, timeout=TIMEOUT, check=False)` with:
       `["claude", "-p", "--model", MODEL, "--allowedTools", "Read", "--disallowedTools", "Bash,Write,Edit,WebFetch,WebSearch", "--permission-mode", "dontAsk", "--strict-mcp-config", "--max-turns", "40", "--output-format", "stream-json", "--verbose"]`.
       On Windows, resolve `claude` with `shutil.which("claude")` first and fail clearly if it is missing.
    5. **Parse the stream** line by line, skipping lines that are not JSON. Collect the base names of every `Read`
       tool_use's `input.file_path`, and the last `result` event.
    6. **No result event, or `is_error`:** raise `Limit` when the result text contains "limit"
       (case-insensitive), otherwise `BadAnswer`.
    7. **Not every frame name read:** retry the call once; then raise `Unread(f"read {k} of {n} frames")`.
    8. **Text** = `result.strip()`. If it is empty, longer than `MAX_CHARS`, or `looped(text)`, retry once; then
       raise `BadAnswer`.
    9. Return the document, with `frame_times` set to `[f.time for f in frames]` and `usage` copied from the result
       event.
  - **`looped(text, n=5, times=4)`:** true when some run of n words repeats `times` or more.

```python
def looped(text: str, n: int = 5, times: int = 4) -> bool:
    words = text.lower().split()
    seen: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - n + 1):
        key = tuple(words[i : i + n])
        seen[key] = seen.get(key, 0) + 1
        if seen[key] >= times:
            return True
    return False
```

- [ ] **Step 5: Implement `describe_cli.py`.**
  - `main(argv) -> int` with `--data` and `--scene` (check the scene id with the same pattern the runner uses), and
    an optional `--limit N` (stop after N new pieces; for trials).
  - Read `manifest.tsv` sorted by (shot, piece). For each row, skip it when `describe/<shot>-<piece>.json` exists
    with the same `version` and `input_sha256` (the manifest's `sha256`).
  - Otherwise call `describe.describe_piece`. Write the result atomically: a `.tmp` file, then `os.replace`.
  - Print one line per piece: `shot 004 piece 1: 12 frames, 31k+55k in, 1.7k out`, with counts only.
  - **On `Limit`:** print `stopped: Claude usage limit; N of M pieces done; run again later to resume`, return 3.
  - **On `Unread` or `BadAnswer`:** print the piece and the code, continue, and return 1 at the end.
  - **When every piece is done:** return 0.
  - `entry()` calls `sys.exit(main(sys.argv[1:]))`.

- [ ] **Step 6: Run the tests to see them pass**

Run: `cd worker && uv run pytest tests/test_describe.py tests/test_dense.py -q`
Expected: all pass.

- [ ] **Step 7: Mutation check.** Run `scripts/mutate.py` on the every-frame-read check, the `Limit` branch and
  `looped`. Every mutant must be killed.

- [ ] **Step 8: One real call (the maintainer's subscription, about 90k tokens).** Run it on one s007 piece:
  `uv run --project worker fleet-describe --data "$FLEET_DATA" --scene ch1-s007 --limit 1`.
  - Check that the output file exists and its text reads as a description.
  - Record the token line in the ledger.
  - Do not commit the output.

- [ ] **Step 9: Commit**

```bash
git add worker/src/fleet_worker/describe.py worker/src/fleet_worker/describe_cli.py worker/src/fleet_worker/prompts/describe-v1.txt worker/pyproject.toml worker/README.md worker/tests/test_describe.py
git commit -m "feat(worker): fleet-describe writes shot descriptions with Sonnet through Claude Code (ADR 0104)"
```

### Task 4: Pass 2 reads the description

**Files:**
- Modify: `worker/src/fleet_worker/pass2/bundle.py` (`scene_shots` and the shot dict it builds)
- Create: `worker/src/fleet_worker/schemas/pass2-bundle-v4.json` (v3 plus `description` in each shot's `required` and `properties`)
- Create: `worker/src/fleet_worker/prompts/pass2-v5.txt`, `pass2-v5w.txt` (copies of v4 and v4w, with the paragraph below)
- Modify: `worker/src/fleet_worker/pass2/config.py` (`OPTIONS` entries for v5 and v5w, equal to v4's; `WINDOW_PROMPT = "pass2-v5w"`); `worker/src/fleet_worker/pass2/run.py` (`PROMPT = "pass2-v5"`)
- Test: `worker/tests/test_pass2_bundle.py` (extend), and `worker/tests/pass2_fixtures.py` if a fixture writes pass 1 files

**Interfaces:**
- Consumes: Task 3's `describe/<shot>-<piece>.json` `text`.
- Produces: each bundle shot has `"description": str`: its pieces' texts joined with `"\n"` in piece order. A missing
  file, or one whose `version` is not `describe-v1`, contributes nothing.

**Inputs:** pass 2 already sees the dialogue, the bible and the structured notes. *Use now:* the description. *Not
needed:* frames in pass 2; ADR 0099's window work showed context size is the limit.

- [ ] **Step 1: Write the failing tests.** Follow the existing tests in `test_pass2_bundle.py` that write
  `pass1/<shot>-<piece>.json`. Read the helper names that exist, and use those.

```python
def write_desc(data, scene, shot, piece, text):
    d = data / scene / "describe"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{shot:03d}-{piece}.json").write_text(
        json.dumps({"version": "describe-v1", "input_sha256": "0" * 64, "text": text}),
        encoding="utf-8",
    )


def test_a_shot_carries_its_pieces_descriptions_in_order(tmp_path):
    # two pieces of shot 1, each with a pass 1 result (existing helpers)
    write_desc(tmp_path, SCENE, 1, 1, "A man stands.")
    write_desc(tmp_path, SCENE, 1, 2, "He turns and runs.")
    assert (
        bundle.scene_shots(tmp_path, SCENE, 0.0)[0]["description"]
        == "A man stands.\nHe turns and runs."
    )


def test_a_piece_without_a_description_gives_an_empty_part_not_an_error(tmp_path):
    write_desc(tmp_path, SCENE, 1, 2, "He runs.")  # piece 1 has none (a run stopped by a limit)
    assert bundle.scene_shots(tmp_path, SCENE, 0.0)[0]["description"] == "He runs."
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd worker && uv run pytest tests/test_pass2_bundle.py -q`
Expected: FAIL with `KeyError: 'description'`.

- [ ] **Step 3: Implement.** In `scene_shots`, for each row read `describe/<shot>-<piece>.json` when it exists and its
  `version` is `describe-v1`, and keep its `text`. Set `description` to the non-empty texts joined with `"\n"`.
  Leave `_merge_observations` unchanged.

- [ ] **Step 4: Write the prompts.** Copy `pass2-v4.txt` to `pass2-v5.txt`. Change its header comment to
  `# pass2-v5 (pass2-v4 plus each shot's prose "description"; ADR 0104)`, and add this paragraph right after the first
  INPUT paragraph:

```text
Each shot also has "description": a careful account, in prose, of what happens in that shot, in order, from many
frames. Treat it as the main evidence of what happens; use the other shot fields for who looks like what and where
they are. It may say someone "stays still" when a small movement was missed, so do not state stillness from it
alone. An empty "description" means only the other fields are known.
```

  Do the same for `pass2-v4w.txt` → `pass2-v5w.txt`. Add the `OPTIONS` entries and switch `PROMPT` and
  `WINDOW_PROMPT`. The stillness sentence answers the false claims that dense frames added in tuning.

- [ ] **Step 5: Run the narrow tests, then all pass 2 tests**

Run: `cd worker && uv run pytest tests/test_pass2_bundle.py tests/test_prompt_versions.py -q && uv run pytest tests -q -k pass2`
Expected: all pass. Fix fixtures that compare whole bundle dicts by adding `"description": ""`.

- [ ] **Step 6: Commit**

```bash
git add worker/src/fleet_worker/pass2 worker/src/fleet_worker/schemas/pass2-bundle-v4.json worker/src/fleet_worker/prompts/pass2-v5*.txt worker/tests
git commit -m "feat(worker): pass 2 reads each shot's description (ADR 0104)"
```

### Task 5: The review app runs Describe and shows the description

**Files:**
- Modify: `review/src/fleet_review/runner.py` (`steps_for`: a Describe step after Fetch for the pass1 type)
- Modify: `review/src/fleet_review/editcontext.py` (`_notes` returns `"description"`)
- Modify: `review/src/fleet_review/static/editor-plan.js` (`shotNote`/`shotNotes`) and `editor.js`, **only after the fleet-design steps**
- Test: `review/tests/test_editcontext.py`, `review/tests/test_runner*.py`, `review/tools/js-check.mjs` cases

**Inputs:** n/a (orchestration and display).

- [ ] **Step 1: Write the failing Python tests**

```python
def test_pass1_steps_end_with_describe_which_needs_no_token():
    steps = runner.steps_for(runner.PASS1, runner.PASS1.defaults, SCOPE)
    assert [s.key for s in steps][-1] == "describe" and steps[-1].needs_token is False
    cmd = steps[-1].commands[0]
    assert "fleet-describe" in cmd and cmd[cmd.index("--scene") + 1] == SCOPE.scene


def test_notes_include_the_shots_description_in_piece_order(tmp_path):
    write(tmp_path, "001-1.json", {"observation": OBS})
    write(tmp_path, "001-2.json", {"observation": OBS})
    desc(tmp_path, "001-1.json", "A man stands.")
    desc(tmp_path, "001-2.json", "He runs.")
    assert editcontext._notes(tmp_path, 1)["description"] == "A man stands.\nHe runs."


def test_a_shot_without_descriptions_has_an_empty_one(tmp_path):
    write(tmp_path, "001-1.json", {"observation": OBS})
    assert editcontext._notes(tmp_path, 1)["description"] == ""
```

  `desc` writes `{"version": "describe-v1", "text": ...}` to `describe/<name>` beside `pass1/`. Read the test
  module's real helper names, and the runner tests' `SCOPE`, before writing these.

- [ ] **Step 2: Run them to see them fail,** then implement.
  - Add `PlannedStep("describe", "Describe", [uv("worker", "fleet-describe", "--data", str(s.data), "--scene", s.scene)], False)` after Fetch.
  - Map exit code 3 to a step summary: "Stopped at the Claude usage limit: run again later to resume."
  - In `_notes`, collect the `describe/` texts per piece and join them with `"\n"`. Keep the defensive `try`.

  Run: `cd review && uv run pytest tests/test_editcontext.py tests/test_runner.py -q`.

- [ ] **Step 3: The display, through the fleet-design steps** (`.claude/skills/fleet-design`):
  1. census the editor page;
  2. mock up the shot note with the description as its first line and the people line folded under it;
  3. screenshot it in both themes and both widths;
  4. **get the maintainer's approval of the mockup**;
  5. build, adding a js-check case that a note with a description shows it first.

  If approval is still pending when everything else is done, ship Tasks 1-4 and this task's steps 1-2, and leave the
  display as a follow-up in the PR body.

- [ ] **Step 4: Commit**

```bash
git add review
git commit -m "feat(review): a Describe step after pass 1; shot notes carry the description (ADR 0104)"
```

### Task 6: Measure it on the real footage, then log it

**Files:**
- Modify: `docs/learning-log.md`; `docs/research/2026-12-10-pass1-model-comparison.md` (a section on the tuning and this run)

**Inputs:** the hand-checked key (150 real events, outside the repo, read-only).

- [ ] **Step 1: Ask the maintainer before the run.** It runs `fleet-describe` on s001, s006 and s007 (117 pieces) on
  the subscription: about 10 million input tokens, mostly cached, and about 1 hour.
- [ ] **Step 2: Score the descriptions blind** against the key, the way the tuning rounds did: a fresh judge,
  relabelled sets, judgement files outside the repo. **The ship rule:** recall at least 78% on s006 + s007 and at
  least 75% on s001 (the tuning's dense results minus about 3 points). If it falls short, find out why before
  merging. The likely causes are the wrapper sentence and the one-turn read.
- [ ] **Step 3: Re-run pass 2 v5 on the three scenes.** Read three scene descriptions next to the old ones, and give
  the maintainer the review app link to compare them.
- [ ] **Step 4: Learning-log entry.** Cover the tuning (every arm, with its number and tokens), the s001 validation,
  the probe and this run (recall, tokens per piece, time per scene), and any failure (record-failures rule).
  Commit, then `scripts/check.sh`, then ship with `scripts/ship-pr.sh --hold`: the maintainer merges after reading the measured results.
