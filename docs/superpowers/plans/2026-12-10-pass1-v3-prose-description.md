# Pass 1 v3: a prose description beside the structured notes (Implementation Plan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** pass 1 adds a second model call per shot that writes plain prose about what happens, from frames picked where the picture changes most. Pass 2 and the scene editor read that prose.

**Architecture:**
- **New version `pass1-v3`.** It keeps v2's structured call unchanged (the speaker-first bible needs `people[].appearance` and `position`) and adds a "describe" call.
- **The describe call** uses motion-picked frames and a prose prompt (prompt C).
- **The prose goes in the result envelope** as `description`, beside `observation`, so v2 consumers are untouched.
- **Pass 2 gets it as a new per-shot `description` field.** This is a new bundle schema and new prompts: `pass2-bundle-v4`, `pass2-v5` and `pass2-v5w`.

**Tech Stack:** Python 3.12, PyAV, httpx, Ollama `/api/chat` with qwen3-vl:8b-instruct, pytest, and the review app (fleet-review, vanilla JS).

**Spec:** the evidence and decision are in `docs/superpowers/plans/2026-12-09-event-description-pipeline.md` (the tests, results and "Where the tests leave us"). The decision is ADR 0104, written in Task 1.
- On 150 hand-checked events (s001, s006, s007), today's pass 1 caught 41% and prompt C on motion-picked frames caught 58%. On the same events, C beat pass 1 on 46 events and lost on 9.
- The maintainer approved it on 2026-12-10: "switch pass 1 to prompt C".

## Global Constraints

- Ollama options for every call: `temperature 0`, `seed 0`, an explicit `num_ctx`, `use_mmap false`, `think false` (CLAUDE.md; ADR 0042).
- The prompt, schema and sampling constants are all part of the version. Changing any of them means a new version, never an edit in place (pass1.py docstring; worker/README.md).
- A prompt file is final once shipped: copy it to the next version's file instead of editing it.
- Never commit footage, derived text (model output, Gemini text, dialogue) or absolute user paths. **Example answers in a prompt must be invented, never taken from the game's footage or from Gemini's reference.**
- Every behaviour change has a test that fails without it. Run tests narrowly first and the full suite last (`scripts/check.sh`, one at a time).
- The ADR stays Proposed until the maintainer approves it; its index line goes in `docs/adr/README.md`.
- **For every task, an "Inputs" note:** what the step sees, and whether other data (audio, video-native input, dialogue, game data, motion) would help, decided as *use now*, *test later* or *not needed*, with the reason. (Maintainer, 2026-12-10.)

## Review Focus

1. **A shot with no motion at all** (a held frame or still image). The motion pick must still return the two edge frames, and the describe call must still run.
2. **A shot under 0.3 s** (s006 has 0.08–0.1 s shots). The pick needs distinct times inside the shot, never the same time twice.
3. **A describe answer that loops** (a phrase repeated to the token limit; 3 of 19 long-prompt answers looped in testing). It must fail retryable, never become a result.
4. **A scene whose pieces mix v2 and v3 results** (pass 1 half re-run). Pass 2 must still build its bundle, with an empty description for the v2 pieces, rather than raise KeyError.
5. **A prose answer that quotes on-screen subtitles.** The describe prompt tells the model not to transcribe text, and pass 2's existing subtitle filter is not applied to prose. A test pins the prompt sentence.

Each line has its test in the task that owns the code: 1 and 2 in Task 2, 3 in Task 3, 4 in Task 4, 5 in Task 3.

---

## File structure

| File | Responsibility |
|---|---|
| `worker/src/fleet_worker/motion.py` (new) | Pure motion pick: grey thumbnails in, frame times out. No I/O. |
| `worker/src/fleet_worker/pass1.py` | `thumbnails()` decoder; `extract_frames(times=)`; the `DescribeConfig` version entry; the describe call; the envelope. |
| `worker/src/fleet_worker/prompts/pass1-v3.txt`, `pass1-v3-describe.txt` (new) | The structured prompt (a copy of v2) and the prose prompt. |
| `worker/src/fleet_worker/schemas/pass1-v3.json` (new) | A copy of v2's observation schema. |
| `worker/src/fleet_worker/pass2/bundle.py` | Carries each shot's description into the bundle. |
| `worker/src/fleet_worker/schemas/pass2-bundle-v4.json`, `prompts/pass2-v5.txt`, `pass2-v5w.txt` (new) | Pass 2 input and prompts that use the description. |
| `worker/src/fleet_worker/pass2/config.py`, `run.py` | The new pass 2 versions. |
| `review/src/fleet_review/runner.py`, `editcontext.py` | Default pass 1 version; the description in the editor's shot notes. |
| `docs/adr/0104-pass1-v3-prose-description.md` | The decision. |

---

### Task 0: Choose the describe prompt from round 2 (gate, no code)

**Ruling (2026-12-10, round 2 done):** use prompt C. On the s006+s007 subset (64 events) nothing beat C: few-shot (E3) −0.8 points (paired p = 1.0), change questions (E1) −27, self-propose-then-confirm (E2) +2.3 (p = 1.0), audio tags (E4) relevant for 8% of events, native video through llama.cpp (E5) −18, with the same runtime given images matching C. No architecture change, so Tasks 1-6 stand. E4 does not meet step 2's bar, so no sounds follow-up.
Round 2 of the experiments is running. Its results are in the spike folder's `round2/summary.txt` and will be relayed by the controller.

- [ ] **Step 1: Read the round 2 result** and record a ruling in the ledger:
  - **E3, few-shot C, beats C** by at least 5 points of recall with a paired win: use E3's prompt in Task 3. But **write the two examples new, by hand, about an invented scene.** The test examples came from Gemini's reference, which is derived text and must not be committed. Re-measure the hand-written version on the same subset before shipping it.
  - **E2 (local propose-then-confirm) or E5 (a video-native model) wins clearly:** stop. Those change the architecture (a second confirm stage, or a new runtime), so the controller writes a new plan.
  - **Otherwise:** use prompt C as given in Task 3.
- [ ] **Step 2: Inputs note.** Record E4's result (sound tags near events). If sound tags cover 50% or more of the fast events, file a follow-up to add a `sounds` field to the describe call's input. Leave it out of this plan: it needs an audio model at run time, which is a new dependency and an ADR of its own.

### Task 1: ADR 0104 and the index

**Files:**
- Create: `docs/adr/0104-pass1-v3-prose-description.md`
- Modify: `docs/adr/README.md` (one index line after 0103)

**Inputs:** n/a (docs).

- [ ] **Step 1: Write the ADR**

```markdown
# 0104. Pass 1 v3 adds a prose description beside the structured notes

**Status:** Proposed (the maintainer approved prompt C on 2026-12-10: "switch pass 1 to prompt C"; the format choice below awaits approval)
**Date:** 2026-12-10
**Builds on:** ADR 0039 and 0040 (pass 1's prompt and schema), ADR 0103 and the event-description plan (the measurements).

## Context
On 150 hand-checked events in chapter 1, today's pass 1 (structured JSON, one frame every 2 s) caught 41%. A plain
prose prompt on frames picked where the picture changes most caught 58% (C beat pass 1 on 46 events, lost on 9).
Pass 1's structured fields are load-bearing: the speaker-first bible matches people across shots by `appearance`
and finds "the person on the left" by `position`, and pass 2's input schema requires them.

## Decision
- A new pass 1 version, `pass1-v3`, makes two calls per shot. The structured call is v2's, unchanged. A new
  "describe" call sends frames picked by motion (both edges, plus up to 6 change peaks at least 0.15 s apart) and
  asks for prose: what happens, in order.
- The prose is stored in the result envelope as `description: {text, frame_times}`, beside `observation`. v2
  readers ignore it.
- Pass 2 gets each shot's description (new bundle `pass2-bundle-v4`, prompts `pass2-v5` and `pass2-v5w`) and is
  told to treat it as the main evidence of action.
- A describe answer that loops or runs to the length limit fails retryable; it never becomes a result.

## Consequences
- Pass 1 takes about twice as long: about 7 s more per shot on the RX 9070.
- Every scene's pass 1 and pass 2 results become out of date, and the runner re-runs them.
- The scene editor can show what happens in each shot, not only who is in it.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Two calls (structured + prose) | One call with a prose field inside the JSON | Half the pass 1 time | A one-call version is measured within 2 points of two calls |
| Prose beside the JSON | Prose replacing the JSON | Nothing the bible needs | The bible stops reading per-person fields |
| Motion-picked frames for prose | v2's evenly spaced frames | Predictable frame counts | A video-native runtime replaces loose frames |
| No sound in pass 1 yet | Sound tags as input now | The jolts and impacts the picture misses | Sound tags cover most fast events (round 2, E4) |

## Alternatives considered
- **Gemini in the pipeline:** 79% on the earlier key, but it breaks the $0 and local-footage decisions (ADR 0103).
- **A bigger local model (30B-A3B):** measured worse than the 8B.
```

- [ ] **Step 2: Add the index line** after 0103's in `docs/adr/README.md`:

```markdown
| [0104](0104-pass1-v3-prose-description.md) | Pass 1 v3 adds a prose description, from motion-picked frames, beside the structured notes; pass 2 reads it as the main evidence of action | Proposed |
```

- [ ] **Step 3: Commit**

```bash
git add docs/adr/0104-pass1-v3-prose-description.md docs/adr/README.md
git commit -m "docs(adr): 0104 pass 1 v3 adds a prose description beside the structured notes"
```

### Task 2: Motion-picked frame times

**Files:**
- Create: `worker/src/fleet_worker/motion.py`
- Modify: `worker/src/fleet_worker/pass1.py` (add `thumbnails()`; add `times=` to `extract_frames`)
- Test: `worker/tests/test_motion.py` (new); `worker/tests/test_pass1.py` (two tests)

**Interfaces:**
- Produces: `motion.pick_times(thumbs: list[tuple[float, bytes]], duration: float, edge: float, *, min_gap: float = 0.15, max_peaks: int = 6, window: float = 0.1, threshold: float = 1.0) -> list[float]`, sorted and distinct.
- Produces: `pass1.thumbnails(path: Path, expired: Callable[[], bool] = ...) -> tuple[float, list[tuple[float, bytes]]]`, returning the duration and (time, 64×36 grey bytes) for every frame, times from the shot's start. It applies the same caps and errors as `extract_frames`.
- Produces: `pass1.extract_frames(path, cfg, expired=..., times: list[float] | None = None)`. When `times` is given it is used instead of `plan_frame_times`.

**Inputs:** pixel motion only. *Test later:* sound-tag times as extra picks (Task 0, step 2). *Not needed:* optical flow; round 1's camera-compensated motion matched chance on the fast events.

- [ ] **Step 1: Write the failing tests** in `worker/tests/test_motion.py`

```python
from fleet_worker.motion import pick_times

W = 64 * 36


def flat(v: int) -> bytes:
    return bytes([v]) * W


def clip(values, fps=60):
    return [(i / fps, flat(v)) for i, v in enumerate(values)]


def test_a_still_shot_gets_only_its_two_edge_frames():
    thumbs = clip([10] * 120)  # 2 s, no change at all
    assert pick_times(thumbs, 2.0, 0.2) == [thumbs[12][0], thumbs[108][0]]


def test_a_change_peak_is_picked_between_the_edges():
    values = [10] * 60 + [200] * 60  # a cut-like change at 1.0 s
    times = pick_times(clip(values), 2.0, 0.2)
    assert len(times) == 3 and 0.95 <= times[1] <= 1.15


def test_peaks_closer_than_min_gap_count_once_and_at_most_max_peaks_are_kept():
    values = [(i * 37) % 256 for i in range(240)]  # changes everywhere for 4 s
    times = pick_times(clip(values), 4.0, 0.2, max_peaks=3)
    assert len(times) == 5  # 2 edges + 3 peaks
    assert all(b - a >= 0.15 for a, b in zip(times, times[1:]))


def test_a_very_short_shot_gets_two_distinct_times_inside_it():
    thumbs = clip([10, 90, 10, 90, 10], fps=60)  # 0.083 s, like s006's shortest shots
    times = pick_times(thumbs, 5 / 60, 0.2)
    assert len(times) == len(set(times)) >= 2
    assert all(0 <= t <= 5 / 60 for t in times)
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd worker && uv run pytest tests/test_motion.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'fleet_worker.motion'`.

- [ ] **Step 3: Implement `motion.py`** (ported from the spike's `motion_pick`, which produced the measured 58%)

```python
"""Pick the frames of a shot where the picture changes most (pass1-v3's describe call; ADR 0104).

Anime holds a drawing for several frames, so each frame is compared with the one about `window` seconds earlier,
not the previous one. Pure: grey thumbnails in, times out."""


def _diff(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def pick_times(thumbs, duration, edge, *, min_gap=0.15, max_peaks=6, window=0.1, threshold=1.0):
    times = [t for t, _ in thumbs]
    edge = min(edge, duration / 4)

    def nearest(t):
        return min(range(len(times)), key=lambda i: abs(times[i] - t))

    picks = sorted({nearest(edge), nearest(duration - edge)})
    if len(picks) == 1 and len(times) > 1:  # a shot too short for two edge frames: first and last
        picks = [0, len(times) - 1]
    diff = [0.0] * len(thumbs)
    for i in range(len(thumbs)):
        j = i
        while j > 0 and times[i] - times[j] < window:
            j -= 1
        if j < i:
            diff[i] = _diff(thumbs[i][1], thumbs[j][1])
    peaks: list[int] = []
    cands = [
        (d, i)
        for i, d in enumerate(diff)
        if d > threshold
        and all(
            d >= diff[k]
            for k in range(len(thumbs))
            if k != i and abs(times[k] - times[i]) <= min_gap
        )
    ]
    for _, i in sorted(cands, reverse=True):
        if len(peaks) >= max_peaks:
            break
        if all(abs(times[i] - times[k]) >= min_gap for k in picks + peaks):
            peaks.append(i)
    return [times[i] for i in sorted(set(picks + peaks))]
```

- [ ] **Step 4: Run the tests to see them pass**

Run: `cd worker && uv run pytest tests/test_motion.py -q`
Expected: 4 passed.

- [ ] **Step 5: Add `thumbnails()` and `extract_frames(times=)`** in `pass1.py`.
  - `thumbnails` opens the file the same way `extract_frames` does: the same `av.open(..., format="mp4", options={"protocol_whitelist": "file"})`, `_duration_seconds`, `_start_seconds`, `_check_caps`, the same `_bad_input` errors, and the `expired()` check per frame.
  - For each frame it appends `(float(frame.time or 0.0) - start, bytes(frame.reformat(width=64, height=36, format="gray").planes[0])[:64 * 36])`.
  - In `extract_frames`, replace the line that calls `plan_frame_times(seconds, cfg)` with `wanted = times if times is not None else plan_frame_times(seconds, cfg)`, and use `wanted` below it.

  Add these tests to `test_pass1.py`:

```python
def test_thumbnails_cover_every_frame_from_the_shots_own_start(tmp_path):
    path = tmp_path / "c.mp4"
    make_mp4(path, seconds=1, fps=10, start_seconds=5)
    duration, thumbs = pass1.thumbnails(path)
    assert len(thumbs) == 10 and thumbs[0][0] == pytest.approx(0, abs=0.01)
    assert all(len(g) == 64 * 36 for _, g in thumbs) and duration == pytest.approx(1, abs=0.15)


def test_extract_frames_uses_given_times_instead_of_the_plan(shot):
    frames = pass1.extract_frames(shot, pass1.VERSIONS["pass1-v2"], times=[0.5, 1.5, 2.5, 3.5, 4.5])
    assert [round(f.time, 1) for f in frames] == [0.5, 1.5, 2.5, 3.5, 4.5]
```

- [ ] **Step 6: Run the narrow tests to see them pass**

Run: `cd worker && uv run pytest tests/test_motion.py tests/test_pass1.py -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add worker/src/fleet_worker/motion.py worker/src/fleet_worker/pass1.py worker/tests/test_motion.py worker/tests/test_pass1.py
git commit -m "feat(worker): pick a shot's frames where the picture changes most (ADR 0104)"
```

### Task 3: The pass1-v3 version and its describe call

**Files:**
- Create: `worker/src/fleet_worker/prompts/pass1-v3.txt` (copy `pass1-v2.txt`; change only its header line to name v3 and ADR 0104)
- Create: `worker/src/fleet_worker/schemas/pass1-v3.json` (copy `pass1-v2.json` byte for byte)
- Create: `worker/src/fleet_worker/prompts/pass1-v3-describe.txt`
- Modify: `worker/src/fleet_worker/pass1.py` (`DescribeConfig`, the `VERSIONS["pass1-v3"]` entry, `looped()`, the describe call, the envelope); `worker/src/fleet_worker/cli.py:20` (list pass1-v3 in the help text); `worker/README.md` (the versions table)
- Test: `worker/tests/test_pass1_v3.py` (new)

**Interfaces:**
- Consumes: `motion.pick_times`, `pass1.thumbnails`, `pass1.extract_frames(times=)` from Task 2.
- Produces: the result envelope of a v3 job gains `"description": {"text": str, "frame_times": list[float]}`. A v2 job's envelope is unchanged.
- Produces: `pass1.looped(text: str) -> bool`.

**Inputs:** frames only. *Test later:*
- the shot's dialogue lines with their times, which could anchor actions to speech but risk the model transcribing them;
- sound tags (Task 0).

*Not needed:* the bible. It caused wrong-person claims in test 3.

- [ ] **Step 1: Write the describe prompt** `pass1-v3-describe.txt`. Use prompt C, or Task 0's ruling. The first line is a header that is not sent, the way v2's is; follow `load_prompt`'s convention for comments, and check `test_the_prompt_file_is_final_cites_its_checklist_and_that_header_is_not_sent` for the exact form.

```text
# pass1-v3-describe (ADR 0104). Final: changing any word is a new version.
You are describing one shot of a video game cutscene for people who cannot see it. These frames are in time order with their times. Describe what happens in this shot, in order: who and what is on screen, what they do, and any event. Do not use names; describe people and creatures by their appearance. Report only what is visible. Do not copy subtitles or other on-screen text. Write plain prose in the present tense.
```

The sentence "Do not copy subtitles or other on-screen text." is new compared with C. It closes review focus 5. Say so in the ledger, because it is the only change from the measured prompt.

- [ ] **Step 2: Write the failing tests** in `worker/tests/test_pass1_v3.py`. Reuse `FakeOllama`, `chat_stream`, `GOOD`, `MODEL` and `DIGEST` by importing them from `test_pass1`, and build the job with `dataclasses.replace(JOB, prompt_version="pass1-v3")`.

```python
import dataclasses
import json
import shutil

import pytest
from fleet_worker import pass1
from fleet_worker.loop import JobFailed
from test_pass1 import DIGEST, GOOD, JOB, MODEL, FakeOllama, shot  # noqa: F401 (shot is a fixture)

V3 = dataclasses.replace(JOB, prompt_version="pass1-v3")
PROSE = "A figure in a red coat runs toward the camera, then stops and raises a hand."


def run3(shot_path, ollama):
    runner = pass1.make_pass1(ollama.client(), {MODEL: DIGEST})
    return json.loads(runner(V3, lambda: None, fetch_input=lambda d: shutil.copyfile(shot_path, d)))


def test_v3_keeps_the_structured_observation_and_adds_the_description(shot):
    doc = run3(shot, FakeOllama(json.dumps(GOOD), PROSE))
    assert doc["observation"] == GOOD and doc["prompt_version"] == "pass1-v3"
    assert doc["description"]["text"] == PROSE
    assert doc["description"]["frame_times"] == sorted(doc["description"]["frame_times"])


def test_the_describe_call_sends_one_message_per_frame_with_its_time_and_no_schema(shot):
    ollama = FakeOllama(json.dumps(GOOD), PROSE)
    doc = run3(shot, ollama)
    body = ollama.requests[1]
    assert "format" not in body and body["options"]["use_mmap"] is False
    framed = [m for m in body["messages"] if m.get("images")]
    assert len(framed) == len(doc["description"]["frame_times"])
    assert framed[0]["content"].startswith("Frame 1 of ")


def test_a_looping_description_fails_retryable_and_quotes_nothing(shot):
    loop = "he raises his hand and " * 40
    with pytest.raises(JobFailed) as e:
        run3(shot, FakeOllama(json.dumps(GOOD), loop))
    assert e.value.kind == "bad_output" and e.value.retryable and "raises" not in str(e.value)


def test_an_empty_description_fails_retryable(shot):
    with pytest.raises(JobFailed) as e:
        run3(shot, FakeOllama(json.dumps(GOOD), "   "))
    assert e.value.kind == "bad_output" and e.value.retryable


def test_a_v2_job_makes_one_call_and_no_description(shot):
    ollama = FakeOllama(json.dumps(GOOD))
    out = json.loads(
        pass1.make_pass1(ollama.client(), {MODEL: DIGEST})(
            JOB, lambda: None, fetch_input=lambda d: shutil.copyfile(shot, d)
        )
    )
    assert "description" not in out and len(ollama.requests) == 1


@pytest.mark.parametrize(
    "text,expected",
    [
        ("he raises his hand and " * 40, True),
        (PROSE, False),
        ("The door opens. The door opens. A man walks in and sits.", False),
    ],
)
def test_looped_spots_a_phrase_repeated_to_the_limit(text, expected):
    assert pass1.looped(text) is expected


def test_the_describe_prompt_forbids_copying_subtitles():
    assert "Do not copy subtitles" in pass1.load_prompt("pass1-v3-describe")
```

Check `JobFailed`'s attribute names in `fleet_worker/loop.py` before you run these, and use the real ones.

- [ ] **Step 3: Run them to see them fail**

Run: `cd worker && uv run pytest tests/test_pass1_v3.py -q`
Expected: FAIL (`KeyError: 'pass1-v3'`, and `looped` not defined).

- [ ] **Step 4: Implement.** In `pass1.py`:

```python
@dataclass(frozen=True)
class DescribeConfig:
    """pass1-v3's second call (ADR 0104): prose from frames picked where the picture changes most."""

    prompt: str  # a prompt file name, e.g. "pass1-v3-describe"
    min_gap: float
    max_peaks: int
    max_side: int
    max_chars: int
    options: dict[str, Any] = field(default_factory=dict)
```

- Add `describe: DescribeConfig | None = None` as the last field of `Pass1Config`.
- Add the version entry:

```python
    "pass1-v3": Pass1Config(  # v2's structured call unchanged, plus the describe call (ADR 0104)
        seconds_per_frame=2.0, min_frames=2, max_frames=8, edge_seconds=0.2, max_side=1280,
        options={"temperature": 0, "seed": 0, "num_ctx": 12288, "num_predict": 2048, "use_mmap": False},
        describe=DescribeConfig(
            prompt="pass1-v3-describe", min_gap=0.15, max_peaks=6, max_side=1280, max_chars=4000,
            options={"temperature": 0, "seed": 0, "num_ctx": 12288, "num_predict": 1024,
                     "use_mmap": False, "repeat_penalty": 1.1},
        ),
    ),
```

- Add the loop check:

```python
def looped(text: str, n: int = 5, times: int = 4) -> bool:
    """True when some n-word run repeats `times` or more: the long-prompt loop seen in testing."""
    words = text.lower().split()
    seen: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - n + 1):
        key = tuple(words[i : i + n])
        seen[key] = seen.get(key, 0) + 1
        if seen[key] >= times:
            return True
    return False
```

- In `make_pass1`, **after** the structured result is built and still inside `pass1`, when `cfg.describe` is set:
  1. Re-fetch the clip into a fresh temp dir, as the structured call does.
  2. Call `thumbnails()` and `motion.pick_times(thumbs, duration, cfg.edge_seconds, min_gap=..., max_peaks=...)`.
  3. Call `extract_frames(clip, cfg, expired, times=picked)`. Scaling uses `cfg.max_side`, which equals `describe.max_side` here. Record that equality in a comment.
  4. Send one `/api/chat` with messages `[prompt] + [{"role": "user", "content": f"Frame {k} of {n}, t = {t:.2f} s", "images": [b64]}...] + [{"role": "user", "content": "Write the description now."}]`, with `think: False`, no `format`, and `describe.options`.
  5. Reuse the length and token-floor guards: factor the body of `ask()` into a helper that takes `messages`, `format` and `options`.
  6. Strip the text. If it is empty, `looped(text)` is true, or it is longer than `max_chars`, raise `JobFailed("bad_output", "description invalid", retryable=True)`. Never put the model's text in the message.
  7. Set `result["description"] = {"text": text, "frame_times": [f.time for f in frames]}`.

  The clip is fetched twice so the "only the JSON leaves this function" rule (Q157) holds without keeping the file across two model calls. That costs one extra download. If `fetch_input` is local, keep it simple. The alternative is to decode both frame sets in the first temp dir before any model call; **prefer that** if it keeps the code shorter. Either way, the clip is deleted before the first model call.

- [ ] **Step 5: Run the tests to see them pass**

Run: `cd worker && uv run pytest tests/test_pass1_v3.py tests/test_pass1.py tests/test_prompt_versions.py -q`
Expected: all pass. If `test_prompt_versions` lists versions, add v3 and `pass1-v3-describe` to it.

- [ ] **Step 6: Mutation check.** Run `scripts/mutate.py` on `looped` and on the empty-text guard; both mutants must be killed.

- [ ] **Step 7: Commit**

```bash
git add worker/src/fleet_worker/pass1.py worker/src/fleet_worker/prompts/pass1-v3*.txt worker/src/fleet_worker/schemas/pass1-v3.json worker/src/fleet_worker/cli.py worker/README.md worker/tests/test_pass1_v3.py
git commit -m "feat(worker): pass1-v3 adds a prose description from motion-picked frames (ADR 0104)"
```

### Task 4: Pass 2 reads the description

**Files:**
- Modify: `worker/src/fleet_worker/pass2/bundle.py` (`scene_shots` and the shot dict it builds)
- Create: `worker/src/fleet_worker/schemas/pass2-bundle-v4.json` (v3 plus `description` in each shot's `required` and `properties`)
- Create: `worker/src/fleet_worker/prompts/pass2-v5.txt`, `pass2-v5w.txt` (copies of v4 and v4w, with the paragraph below)
- Modify: `worker/src/fleet_worker/pass2/config.py` (`OPTIONS` entries for v5 and v5w, equal to v4's; `WINDOW_PROMPT = "pass2-v5w"`); `worker/src/fleet_worker/pass2/run.py:14` (`PROMPT = "pass2-v5"`)
- Test: `worker/tests/test_pass2_bundle.py` (extend), and `worker/tests/pass2_fixtures.py` if a fixture writes pass 1 files

**Interfaces:**
- Consumes: Task 3's envelope `description.text`.
- Produces: each bundle shot has `"description": str`. The pieces' texts are joined with `"\n"` in piece order, and a piece without a description contributes `""`, skipped in the join.

**Inputs:** pass 2 already sees the dialogue, the bible and the structured notes. *Use now:* the description. *Test later:* sound tags (Task 0). *Not needed:* frames in pass 2; ADR 0099's window work showed context size is the limit.

- [ ] **Step 1: Write the failing tests.** Follow the existing tests in `test_pass2_bundle.py` that write `pass1/<shot>-<piece>.json` files.

```python
def test_a_shot_carries_its_pieces_descriptions_in_order(tmp_path):
    write_pass1(tmp_path, shot=1, piece=1, obs=OBS, description="A man stands.")
    write_pass1(tmp_path, shot=1, piece=2, obs=OBS, description="He turns and runs.")
    shots = bundle.scene_shots(tmp_path, SCENE, 0.0)
    assert shots[0]["description"] == "A man stands.\nHe turns and runs."


def test_a_v2_piece_beside_a_v3_piece_gives_an_empty_part_not_an_error(tmp_path):
    write_pass1(tmp_path, shot=1, piece=1, obs=OBS)  # v2: no description key
    write_pass1(tmp_path, shot=1, piece=2, obs=OBS, description="He runs.")
    assert bundle.scene_shots(tmp_path, SCENE, 0.0)[0]["description"] == "He runs."
```

Read the helper names that exist (`write_pass1`, `OBS`, `SCENE` may be named differently) and use those. Add an optional `description` argument to the fixture writer if it has none.

- [ ] **Step 2: Run them to see them fail**

Run: `cd worker && uv run pytest tests/test_pass2_bundle.py -q`
Expected: FAIL with `KeyError: 'description'`.

- [ ] **Step 3: Implement.**
  - In `scene_shots`, when reading each piece's envelope (today it keeps only `["observation"]`, about line 278), also keep `(env.get("description") or {}).get("text", "")`.
  - Set `shot["description"] = "\n".join(t for t in texts if t)`.
  - Leave `_merge_observations` unchanged.

- [ ] **Step 4: Write the prompts.** Copy `pass2-v4.txt` to `pass2-v5.txt`. Change its header comment to `# pass2-v5 (pass2-v4 plus each shot's prose "description"; ADR 0104)` and add this paragraph right after the first INPUT paragraph:

```text
Each shot also has "description": the vision model's own account, in prose, of what happens in that shot, in order.
Treat it as the main evidence of what happens; use the other shot fields for who looks like what and where they
are. An empty "description" means only the other fields are known.
```

Do the same for `pass2-v4w.txt` → `pass2-v5w.txt`. Add the `OPTIONS` entries and switch `PROMPT` and `WINDOW_PROMPT`.

- [ ] **Step 5: Run the narrow tests,** then all pass 2 tests

Run: `cd worker && uv run pytest tests/test_pass2_bundle.py tests/test_prompt_versions.py -q && uv run pytest tests -q -k pass2`
Expected: all pass. Fix fixtures that compare whole bundle dicts, by adding `"description": ""`.

- [ ] **Step 6: Commit**

```bash
git add worker/src/fleet_worker/pass2 worker/src/fleet_worker/schemas/pass2-bundle-v4.json worker/src/fleet_worker/prompts/pass2-v5*.txt worker/tests
git commit -m "feat(worker): pass 2 reads each shot's prose description (ADR 0104)"
```

### Task 5: The review app runs v3 and shows the description

**Files:**
- Modify: `review/src/fleet_review/runner.py:173` (default `"pass1-v3"`)
- Modify: `review/src/fleet_review/editcontext.py` (`_notes` returns `"description"`)
- Modify: `review/src/fleet_review/static/editor-plan.js` (`shotNote`/`shotNotes`) and `editor.js:140`, **only after the fleet-design steps**
- Test: `review/tests/test_editcontext.py`, `review/tools/js-check.mjs` cases, `review/tests/test_runner*.py`

**Inputs:** n/a (display). The editor shows what pass 1 produced.

- [ ] **Step 1: Write the failing Python tests**

```python
def test_notes_include_the_shots_description_in_piece_order(tmp_path):
    write(
        tmp_path,
        "001-1.json",
        {"observation": OBS, "description": {"text": "A man stands.", "frame_times": [0.2]}},
    )
    write(
        tmp_path,
        "001-2.json",
        {"observation": OBS, "description": {"text": "He runs.", "frame_times": [0.2]}},
    )
    assert editcontext._notes(tmp_path, 1)["description"] == "A man stands.\nHe runs."


def test_a_v2_result_has_an_empty_description(tmp_path):
    write(tmp_path, "001-1.json", {"observation": OBS})
    assert editcontext._notes(tmp_path, 1)["description"] == ""
```

Also update the runner test that pins the default version to `pass1-v3`.

- [ ] **Step 2: Run them to see them fail,** then implement.
  - In `_notes`, collect `env.get("description", {}).get("text")` strings per piece and join them with `"\n"`. Keep the defensive `try` around the whole file read.
  - Change the runner default.

  Run: `cd review && uv run pytest tests/test_editcontext.py -q`.

- [ ] **Step 3: The display, through the fleet-design steps** (`.claude/skills/fleet-design`):
  1. census the editor page;
  2. mock up the shot note with the description as its first line and the people line folded under it;
  3. screenshot it in both themes and both widths;
  4. **get the maintainer's approval of the mockup**;
  5. build, adding a js-check case that a note with a description shows it first.

  If approval is still pending when everything else is done, ship Tasks 1–4 and this task's steps 1–2, and leave the display as a follow-up in the PR body.

- [ ] **Step 4: Commit**

```bash
git add review
git commit -m "feat(review): run pass1-v3 by default; shot notes carry the description (ADR 0104)"
```

### Task 6: Measure it on the real footage, then log it

**Files:**
- Modify: `docs/learning-log.md`; `docs/superpowers/plans/2026-12-09-event-description-pipeline.md` (a results row)

**Inputs:** the hand-checked key (150 real events, outside the repo, read-only).

- [ ] **Step 1: Ask the maintainer before using the GPU.** Re-run pass 1 v3 on s001, s006 and s007: 117 shots at about 14 s each, about 30 minutes. Then re-run pass 2 v5 on those scenes.
- [ ] **Step 2: Score the descriptions** against the key, the way `rescore` did, with per-event judgement files kept outside the repo. The ship rule: recall within 3 points of the spike's C (58%) or better. If it falls short, find out why (the frame times or the new subtitle sentence) before merging.
- [ ] **Step 3: Read three pass 2 scene descriptions** next to the old ones, and give the maintainer the review app link to compare them.
- [ ] **Step 4: Learning-log entry.** Cover what was built, the numbers (recall, s/shot, re-run time), and any failure (record-failures rule). Commit, then `scripts/check.sh`, then ship with `scripts/ship-pr.sh --hold`: ADR 0104 is Proposed.
