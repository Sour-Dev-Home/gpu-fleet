"""The pass 1 runner (Q151-Q155, Q157): one mp4 shot in, one validated JSON observation out.
No GPU and no model: a fake Ollama behind httpx.MockTransport, and synthetic mp4s made by PyAV."""

import itertools
import json
import logging
import os
import shutil
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av
import httpx
import pytest
from fleet_worker import pass1
from fleet_worker.loop import JobFailed
from fleet_worker.protocol import Job
from fleet_worker.smoke import ModelServerUnavailable
from videos import jpeg_size, make_mp4

MODEL = "qwen3-vl:8b-instruct"
DIGEST = "ab" * 32
JOB = Job("j1", "c" * 64, MODEL, "pass1-v2")
CFG = pass1.VERSIONS["pass1-v2"]
GOOD = {
    "setting": "A dim stone hall lit by torches.",
    "people": [
        {"appearance": "tall woman, long black coat", "position": "centre", "doing": "walks"}
    ],
    "actions": ["She walks to the door."],
    "on_screen_text": [],
    "camera": "Wide shot, still.",
    "confidence": "high",
}


@pytest.fixture(scope="module")
def shot(tmp_path_factory) -> Path:
    return make_mp4(tmp_path_factory.mktemp("shots") / "shot.mp4", seconds=6)


# --- sampling: Q154 ---


@pytest.mark.parametrize(
    ("duration", "count"), [(0.5, 2), (1, 2), (4, 2), (6, 3), (10, 5), (16, 8), (60, 8)]
)
def test_one_frame_per_two_seconds_clamped_to_2_through_8(duration, count):
    assert len(pass1.plan_frame_times(duration, CFG)) == count


def test_frames_are_evenly_spaced_inside_0_2_and_duration_minus_0_2():
    times = pass1.plan_frame_times(10, CFG)
    assert times[0] == pytest.approx(0.2) and times[-1] == pytest.approx(9.8)
    gaps = {round(b - a, 6) for a, b in itertools.pairwise(times)}
    assert len(gaps) == 1


@pytest.mark.parametrize("duration", [0.05, 0.1, 0.3, 0.39, 0.4, 0.7])
def test_a_very_short_shot_still_gets_two_distinct_times_inside_it(duration):
    times = pass1.plan_frame_times(duration, CFG)
    assert len(times) == 2 and times[0] < times[1]
    assert all(0 < t < duration for t in times)


def test_a_short_clip_still_yields_two_distinct_frames(tmp_path):
    clip = make_mp4(tmp_path / "short.mp4", seconds=0.3, fps=10)  # 3 frames
    frames = pass1.extract_frames(clip, CFG)
    assert len(frames) == 2 and frames[0].time < frames[1].time


def test_frame_times_are_relative_to_the_streams_start_time(tmp_path):
    clip = make_mp4(tmp_path / "late.mp4", seconds=6, start_seconds=5)  # the clock starts at 5 s
    frames = pass1.extract_frames(clip, CFG)
    assert len(frames) == 3
    for frame, t in zip(frames, pass1.plan_frame_times(6, CFG), strict=True):
        assert t <= frame.time < t + 0.25


def fake_container(duration=None, stream_duration=None, frames=0, rate=None):
    stream = SimpleNamespace(
        duration=stream_duration, time_base=Fraction(1, 1000), frames=frames, average_rate=rate
    )
    return SimpleNamespace(duration=duration), stream


def test_duration_comes_from_the_container_then_the_stream_then_frames_over_rate():
    c, s = fake_container(duration=2_000_000, stream_duration=9000, frames=90, rate=Fraction(30))
    assert pass1._duration_seconds(c, s) == pytest.approx(2.0)
    c, s = fake_container(duration=None, stream_duration=9000, frames=90, rate=Fraction(30))
    assert pass1._duration_seconds(c, s) == pytest.approx(9.0)
    c, s = fake_container(duration=None, stream_duration=None, frames=90, rate=Fraction(30))
    assert pass1._duration_seconds(c, s) == pytest.approx(3.0)
    c, s = fake_container()
    assert pass1._duration_seconds(c, s) == 0


def test_a_clip_with_no_duration_metadata_is_sampled_from_frames_over_rate(tmp_path, monkeypatch):
    clip = make_mp4(tmp_path / "x.mp4", seconds=6)
    monkeypatch.setattr(pass1, "_container_seconds", lambda c: None)  # as if the header had none
    monkeypatch.setattr(pass1, "_stream_seconds", lambda s: None)
    assert len(pass1.extract_frames(clip, CFG)) == 3


def test_the_extracted_frames_are_jpegs_at_the_planned_times(shot):
    frames = pass1.extract_frames(shot, CFG)
    assert len(frames) == 3
    planned = pass1.plan_frame_times(6, CFG)
    for frame, t in zip(frames, planned, strict=True):
        assert frame.jpeg[:3] == b"\xff\xd8\xff"
        assert t <= frame.time < t + 0.25  # the first decoded frame at or after the target (10 fps)


def test_a_large_frame_is_scaled_so_its_long_side_is_at_most_1280(tmp_path):
    big = make_mp4(tmp_path / "big.mp4", seconds=1, width=1920, height=1080, fps=5)
    (frame, *_) = pass1.extract_frames(big, CFG)
    assert (frame.width, frame.height) == (1280, 720)
    assert jpeg_size(frame.jpeg) == (1280, 720)


def test_a_small_frame_is_not_enlarged(shot):
    (frame, *_) = pass1.extract_frames(shot, CFG)
    assert (frame.width, frame.height) == (320, 240)


def test_the_limit_is_part_of_the_version_table_not_a_loose_constant():
    assert CFG.max_side == 1280 and (CFG.min_frames, CFG.max_frames) == (2, 8)
    assert CFG.seconds_per_frame == 2 and CFG.edge_seconds == 0.2
    assert CFG.options == {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 12288,
        "num_predict": 2048,
        "use_mmap": False,
    }


# --- bad input: Q151 ---


def test_a_corrupt_file_is_bad_input_and_not_retryable(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"this is not a video" * 100)
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(bad, CFG)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_a_zero_length_file_is_bad_input(tmp_path):
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(empty, CFG)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_a_video_with_no_frames_is_bad_input(tmp_path):
    none = make_mp4(tmp_path / "none.mp4", seconds=0)
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(none, CFG)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_a_truncated_mp4_is_bad_input(shot, tmp_path):
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(shot.read_bytes()[:200])
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(cut, CFG)
    assert e.value.reason == "bad_input"


# --- FFmpeg hardening: the input is untrusted bytes ---


def test_the_file_is_opened_as_an_mp4_that_may_read_only_local_files(shot, monkeypatch):
    calls = []
    real = av.open

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(pass1.av, "open", spy)
    pass1.extract_frames(shot, CFG)
    assert calls == [{"format": "mp4", "options": {"protocol_whitelist": "file"}}]


def test_a_frame_larger_than_4k_is_bad_input_before_any_decoding(tmp_path):
    big = make_mp4(tmp_path / "big.mp4", seconds=1, width=3904, height=2176, fps=1)
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(big, CFG)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "resolution" in e.value.detail


def test_exactly_4k_is_accepted(tmp_path):
    ok = make_mp4(tmp_path / "uhd.mp4", seconds=1, width=3840, height=2160, fps=1)
    (frame, *_) = pass1.extract_frames(ok, CFG)
    assert frame.width == 1280


def test_a_shot_longer_than_120_seconds_is_bad_input(tmp_path):
    long = make_mp4(tmp_path / "long.mp4", seconds=121, width=64, height=64, fps=1)
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(long, CFG)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "duration" in e.value.detail


def test_a_file_with_more_than_four_streams_is_bad_input():
    container = SimpleNamespace(streams=[object()] * 5)
    with pytest.raises(JobFailed) as e:
        pass1._check_caps(
            container, SimpleNamespace(codec_context=SimpleNamespace(width=1, height=1)), 5.0
        )
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "streams" in e.value.detail


def test_the_job_deadline_covers_the_decode_loop(shot):
    with pytest.raises(JobFailed) as e:
        pass1.extract_frames(shot, CFG, expired=lambda: True)
    assert (e.value.reason, e.value.retryable) == ("timeout", True)


# --- the validator: Q152 ---


def errors(doc) -> list[str]:
    return pass1.validate_observation(doc)


def test_the_good_document_is_valid():
    assert errors(GOOD) == []


@pytest.mark.parametrize("key", sorted(GOOD))
def test_a_missing_key_is_reported(key):
    doc = {k: v for k, v in GOOD.items() if k != key}
    assert errors(doc) and key in errors(doc)[0]


def test_an_unexpected_key_is_refused_so_the_model_cannot_add_ids():
    assert errors({**GOOD, "id": "scene-4"})


def test_a_person_needs_all_three_fields_and_no_others():
    assert errors({**GOOD, "people": [{"appearance": "a", "position": "b"}]})
    extra = {"appearance": "a", "position": "b", "doing": "c", "name": "N"}
    assert errors({**GOOD, "people": [extra]})


@pytest.mark.parametrize(
    "patch",
    [
        {"confidence": "certain"},
        {"setting": 3},
        {"setting": ""},
        {"setting": "x" * 501},
        {"actions": "walks"},
        {"actions": [1]},
        {"people": [{"appearance": "a", "position": "b", "doing": 1}]},
        {"people": [{"appearance": "a", "position": "b", "doing": "c"}] * 21},
        {"on_screen_text": [None]},
    ],
)
def test_wrong_types_values_and_sizes_are_refused(patch):
    assert errors({**GOOD, **patch})


def test_a_non_object_is_refused():
    assert errors([GOOD]) and errors("text") and errors(None)


def test_error_messages_carry_the_path_but_never_the_models_text():
    secret = "SECRET-MODEL-TEXT"
    for doc in (
        {**GOOD, "confidence": secret},
        {**GOOD, secret: 1},
        {**GOOD, "people": [{"appearance": 1, "position": secret, "doing": "x", secret: 2}]},
    ):
        assert errors(doc)
        assert secret not in " ".join(errors(doc))
    assert any("people[0]" in m for m in errors({**GOOD, "people": [{"appearance": 1}]}))


def test_bool_is_not_a_string_or_a_number():
    assert errors({**GOOD, "setting": True})


def test_the_schema_file_ships_in_the_package_and_is_what_ollama_is_sent():
    schema = pass1.load_schema("pass1-v2")
    assert schema["title"] == "pass1-v2" and "confidence" in schema["properties"]


# --- the prompt: Q152 ---


def test_the_prompt_file_is_final_cites_its_checklist_and_that_header_is_not_sent():
    raw = pass1.prompt_path("pass1-v2").read_text(encoding="utf-8")
    header = raw.split("\nYou are")[0]
    assert header.startswith("# FINAL (pass1-v2)") and "DRAFT" not in raw
    assert "audio-description-checklist.md at c9f36b16" in header.replace("\n# ", "")
    sent = pass1.load_prompt("pass1-v2")
    assert not sent.startswith("#") and "c9f36b16" not in sent and "checklist" not in sent


def test_the_prompt_states_the_observation_rules():
    text = " ".join(pass1.load_prompt("pass1-v2").lower().split())
    for phrase in (
        "present tense and the third person",  # checklist rule 3
        "not what it means",  # rule 4
        "time of day, the weather and the lighting",  # rule 8
        'not by "he", "she" or "they"',  # rule 10
        "do not call it a flashback",  # rule 11
        "use the general term",  # rule 12
        "never use names",
        "never state race or ethnicity",  # Q164
        '"appears to be a man" or "appears to be a woman" only when it is visually clear',
        "do not name the emotion",  # rule 4: the expression, not the emotion read from it
        "for a creature, its general kind",
        "there is no sound",
        "verbatim",
    ):
        assert phrase in text, phrase
    # Phrasings that would undo a rule: an emotion allowed by label, or a gendered example.
    for phrase in ("only report an emotion", "the man in", "the woman in"):
        assert phrase not in text, phrase


def test_the_draft_prompt_is_not_implemented_so_its_jobs_are_never_claimed():
    # Q163: worker 0.0.3 shipped the draft as pass1-v1. A worker that still ran it would answer
    # v1 jobs with a different prompt under the same result key; so v1 is gone, not kept beside v2.
    assert set(pass1.VERSIONS) == {"pass1-v2"} and pass1.PROMPT_VERSION == "pass1-v2"
    shipped = {p.name for d in ("prompts", "schemas") for p in pass1._resource(d).iterdir()}
    assert not {n for n in shipped if n.startswith("pass1-v1")}


# --- a fake Ollama ---


def chat_stream(*texts: str, extra: dict | None = None) -> httpx.Response:
    lines = [
        json.dumps({"message": {"role": "assistant", "content": t}, "done": False}) for t in texts
    ]
    # what a healthy Ollama ends with: the images were read (thousands of prompt tokens) and the
    # answer ended by itself
    done = {"done_reason": "stop", "prompt_eval_count": 5000, **(extra or {})}
    lines.append(json.dumps({"message": {"content": ""}, "done": True, **done}))
    return httpx.Response(200, content="\n".join(lines).encode())


class FakeOllama:
    def __init__(self, *replies):
        self.replies = list(replies)  # str -> a streamed answer; httpx.Response -> as is; Exception
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return chat_stream(reply) if isinstance(reply, str) else reply

    def client(self) -> httpx.Client:
        return httpx.Client(base_url="http://model", transport=httpx.MockTransport(self))


def run(shot_path: Path, ollama: FakeOllama, clock=None, keepalive=lambda: None, **kw):
    runner = pass1.make_pass1(
        ollama.client(), {MODEL: DIGEST}, **({"clock": clock} if clock else {}), **kw
    )

    def fetch(dest: Path) -> None:
        shutil.copyfile(shot_path, dest)

    return runner(JOB, keepalive, fetch_input=fetch)


def test_a_valid_answer_becomes_the_result_with_the_codes_envelope(shot):
    out = run(shot, FakeOllama(json.dumps(GOOD)))
    doc = json.loads(out)
    assert doc["observation"] == GOOD  # the model's JSON, untouched
    assert doc["prompt_version"] == "pass1-v2" and doc["model"] == MODEL
    assert doc["model_digest"] == DIGEST and doc["frame_count"] == 3
    assert doc["input_sha256"] == JOB.input_sha256
    assert len(doc["frame_times"]) == 3 and doc["frame_times"] == sorted(doc["frame_times"])
    assert set(doc) == {
        "prompt_version",
        "model",
        "model_digest",
        "input_sha256",
        "frame_count",
        "frame_times",
        "observation",
    }
    assert out.endswith(b"\n")


def test_the_result_holds_no_frames_and_no_id_or_time_from_the_model(shot):
    doc = json.loads(run(shot, FakeOllama(json.dumps(GOOD))))
    flat = json.dumps(doc)
    assert "/9j/" not in flat  # the base64 start of a JPEG
    assert JOB.job_id not in flat


def test_one_chat_request_carries_every_frame_and_the_amd_gpu_settings(shot):
    ollama = FakeOllama(json.dumps(GOOD))
    run(shot, ollama)
    (body,) = ollama.requests
    assert body["model"] == MODEL and body["stream"] is True and body["think"] is False
    assert body["options"] == CFG.options
    assert body["options"]["use_mmap"] is False and body["options"]["num_ctx"] == 12288
    assert body["format"] == pass1.load_schema("pass1-v2")  # structured outputs
    (message,) = body["messages"]
    assert message["role"] == "user" and len(message["images"]) == 3
    assert message["content"] == pass1.load_prompt("pass1-v2")


def test_each_chunk_renews_the_lease_through_keepalive(shot):
    beats = []
    ollama = FakeOllama(chat_stream(json.dumps(GOOD)[:20], json.dumps(GOOD)[20:]))
    run(shot, ollama, keepalive=lambda: beats.append(1))
    assert len(beats) >= 3


def test_an_invalid_answer_gets_one_repair_with_only_the_path_and_message(shot):
    secret = "SECRET-MODEL-TEXT"
    bad = json.dumps({**GOOD, "confidence": secret})
    ollama = FakeOllama(bad, json.dumps(GOOD))
    out = run(shot, ollama)
    assert json.loads(out)["observation"] == GOOD
    first, second = ollama.requests
    # The repair re-asks from scratch: one message with the same images and the prompt plus a
    # note. The bad answer is not sent back (it costs context, and context overflow is what drops
    # the images).
    (repair,) = second["messages"]
    assert repair["images"] == first["messages"][0]["images"]
    assert repair["content"].startswith(first["messages"][0]["content"])
    assert "your previous output was invalid" in repair["content"]
    assert "confidence" in repair["content"] and secret not in repair["content"]
    assert bad not in json.dumps(second["messages"])
    assert second["options"] == first["options"] and second["format"] == first["format"]


LOOP = {**GOOD, "actions": ["She waits."] * 12}


def test_a_looping_answer_is_asked_again_once_with_a_repeat_penalty(shot):
    ollama = FakeOllama(json.dumps(LOOP), json.dumps(GOOD))
    out = run(shot, ollama)
    assert json.loads(out)["observation"] == GOOD
    first, second = ollama.requests
    assert "repeat_penalty" not in first["options"]
    assert second["options"] == {**CFG.options, "repeat_penalty": 1.15}
    assert second["options"]["temperature"] == 0
    assert second["messages"] == first["messages"]  # the same prompt: no note


def test_a_looping_people_list_counts_too(shot):
    person = GOOD["people"][0]
    ollama = FakeOllama(json.dumps({**GOOD, "people": [person] * 3}), json.dumps(GOOD))
    run(shot, ollama)
    assert len(ollama.requests) == 2


def test_an_item_twice_is_not_a_loop(shot):
    twice = {**GOOD, "actions": ["She waits.", "she waits ", "She leaves."]}
    ollama = FakeOllama(json.dumps(twice))
    run(shot, ollama)
    assert len(ollama.requests) == 1


def test_a_sign_shown_three_times_is_not_a_loop(shot):
    sign = {**GOOD, "on_screen_text": ["EXIT", "exit", "EXIT ", "EXIT"]}
    ollama = FakeOllama(json.dumps(sign))
    out = run(shot, ollama)
    assert len(ollama.requests) == 1
    assert json.loads(out)["observation"] == sign


def test_a_clean_answer_is_not_asked_again(shot):
    ollama = FakeOllama(json.dumps(GOOD))
    run(shot, ollama)
    assert len(ollama.requests) == 1


def test_a_retry_that_still_loops_fails_as_bad_output(shot):
    ollama = FakeOllama(json.dumps(LOOP), json.dumps(LOOP))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert e.value.reason == "bad_output" and e.value.retryable
    assert "repeat" in str(e.value)
    assert len(ollama.requests) == 2  # one retry, never a third


def test_text_that_is_not_json_is_repaired_too(shot):
    ollama = FakeOllama("Sure! Here you go", json.dumps(GOOD))
    assert json.loads(run(shot, ollama))["observation"] == GOOD
    assert "not valid JSON" in ollama.requests[1]["messages"][0]["content"]


# --- the model may not have seen the images (context overflow) ---


def test_an_answer_cut_off_by_the_length_limit_fails_without_a_repair(shot):
    ollama = FakeOllama(chat_stream(json.dumps(GOOD), extra={"done_reason": "length"}))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert e.value.reason == "bad_output" and "length" in e.value.detail
    assert len(ollama.requests) == 1  # a repair would only overflow again


def thinking_stream(chars: int) -> httpx.Response:
    lines = [
        json.dumps(
            {"message": {"role": "assistant", "content": "", "thinking": "x" * n}, "done": False}
        )
        for n in (chars - 10, 10)
    ]
    done = {"message": {"content": ""}, "done": True, "done_reason": "length"}
    return httpx.Response(200, content="\n".join([*lines, json.dumps(done)]).encode())


def test_a_cut_off_after_thinking_says_the_budget_went_to_reasoning(shot):
    ollama = FakeOllama(thinking_stream(8852))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert e.value.reason == "bad_output" and e.value.retryable is True
    assert "reasoning (8852 chars)" in e.value.detail and "non-thinking model" in e.value.detail
    assert len(ollama.requests) == 1


def test_a_cut_off_without_thinking_keeps_the_plain_message(shot):
    ollama = FakeOllama(chat_stream(json.dumps(GOOD), extra={"done_reason": "length"}))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert e.value.detail == "output cut off (done_reason=length)"


def test_a_repair_that_ends_on_the_length_limit_fails_even_if_it_parses(shot):
    bad = json.dumps({**GOOD, "confidence": "nope"})
    ollama = FakeOllama(bad, chat_stream(json.dumps(GOOD), extra={"done_reason": "length"}))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert e.value.reason == "bad_output"


def test_a_prompt_too_small_to_hold_the_images_is_a_failure_not_a_result(shot):
    # 3 frames of 320x240 need at least 3 * 37 tokens; 10 means Ollama dropped the images
    ollama = FakeOllama(chat_stream(json.dumps(GOOD), extra={"prompt_eval_count": 10}))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert (e.value.reason, e.value.retryable) == ("model_error", True)
    assert "prompt_tokens=10" in e.value.detail


def test_the_repair_call_is_checked_for_dropped_images_too(shot):
    bad = json.dumps({**GOOD, "confidence": "nope"})
    ollama = FakeOllama(bad, chat_stream(json.dumps(GOOD), extra={"prompt_eval_count": 10}))
    with pytest.raises(JobFailed) as e:  # invented-but-valid JSON must not pass
        run(shot, ollama)
    assert e.value.reason == "model_error"


def test_a_missing_prompt_token_count_is_a_failure(shot):
    ollama = FakeOllama(chat_stream(json.dumps(GOOD), extra={"prompt_eval_count": None}))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert e.value.reason == "model_error"


def test_the_token_floor_scales_with_the_frames_not_a_fixed_number(shot):
    floor = pass1.image_token_floor([pass1.Frame(0.0, b"", 1280, 720)] * 8, "")
    assert floor > 8 * 300  # real cost is about 900 tokens a 1280x720 frame
    assert floor < 8 * 920  # and the floor stays below it, or good runs would fail


def test_the_floor_also_counts_the_text_so_small_frames_that_were_dropped_are_caught():
    # Two sub-720p frames cost few image tokens; the prompt text alone (~500 tokens for
    # pass1-v1) must not clear the floor when the images were dropped.
    text = pass1.load_prompt("pass1-v2")
    frames = [pass1.Frame(0.0, b"", 854, 480)] * 2
    text_only_tokens = len(text) // 4  # what a prompt with no images costs, roughly
    assert pass1.image_token_floor(frames, text) > text_only_tokens


def test_the_text_part_of_the_floor_stays_below_a_real_prompt():
    # Measured on qwen3-vl:8b: two 640x360 frames + 900 chars of text = 2323 prompt tokens.
    assert pass1.image_token_floor([pass1.Frame(0.0, b"", 640, 360)] * 2, "x" * 900) < 2323


def test_invalid_twice_is_bad_output_retryable_and_quotes_no_model_text(shot):
    secret = "SECRET-MODEL-TEXT"
    bad = json.dumps({**GOOD, "confidence": secret})
    ollama = FakeOllama(bad, bad)
    with pytest.raises(JobFailed) as e:
        run(shot, ollama)
    assert (e.value.reason, e.value.retryable) == ("bad_output", True)
    assert secret not in e.value.detail and secret not in str(e.value)
    assert len(ollama.requests) == 2  # one repair, never a second


def test_a_5xx_from_ollama_is_model_error_retryable(shot):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(httpx.Response(503, text="busy")))
    assert (e.value.reason, e.value.retryable) == ("model_error", True)
    assert "503" in e.value.detail


def test_a_connection_error_is_model_error_retryable(shot):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(httpx.ConnectError("refused")))
    assert (e.value.reason, e.value.retryable) == ("model_error", True)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500, json={"error": "llama runner process: CUDA out of memory"}),
        httpx.Response(500, json={"error": "model requires more system memory (12 GiB)"}),
        httpx.Response(200, content=json.dumps({"error": "hipMalloc failed: out of memory"})),
        httpx.Response(500, json={"error": "llama runner process has terminated: exit status 2"}),
        httpx.Response(200, content=json.dumps({"error": "llama runner process has terminated"})),
    ],
)
def test_an_out_of_memory_message_is_oom_retryable(shot, reply):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(reply))
    assert (e.value.reason, e.value.retryable) == ("oom", True)
    assert "memory" not in e.value.detail  # codes only, not the server's words


def test_a_context_length_400_is_bad_input_not_retryable_and_never_echoes_the_server(shot):
    body = {"error": "the prompt is longer than the context length of 8192 tokens SECRETWORDS"}
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(httpx.Response(400, json=body)))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "SECRETWORDS" not in e.value.detail and "prompt" not in e.value.detail


def test_an_exit_status_that_is_not_a_dead_runner_is_not_called_oom(shot):
    reply = httpx.Response(500, json={"error": "unsupported model format: exit status 1"})
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(reply))
    assert e.value.reason == "model_error"


def test_an_error_line_in_the_stream_is_model_error(shot):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(httpx.Response(200, content=json.dumps({"error": "boom"}))))
    assert e.value.reason == "model_error"
    assert "boom" not in e.value.detail


@pytest.mark.parametrize(
    "content",
    [
        b"[1, 2]",
        b"null",
        b'"text"',
        b"42",
        b'{"message": "x", "done": false}',
        b'{"message": {"content": 5}, "done": false}',
    ],
)
def test_a_stream_line_that_is_not_the_expected_shape_is_model_error(shot, content):
    with pytest.raises(JobFailed) as e:  # never an AttributeError that would crash the worker
        run(shot, FakeOllama(httpx.Response(200, content=content)))
    assert (e.value.reason, e.value.retryable) == ("model_error", True)


def test_a_read_timeout_is_timeout_retryable(shot):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(httpx.ReadTimeout("slow")))
    assert (e.value.reason, e.value.retryable) == ("timeout", True)


def test_the_runners_own_time_limit_is_timeout_retryable(shot):
    now = [0.0]

    def clock() -> float:
        now[0] += 400  # every look at the clock costs 400 s: the 900 s limit passes mid-stream
        return now[0]

    ollama = FakeOllama(chat_stream(*json.dumps(GOOD)))
    with pytest.raises(JobFailed) as e:
        run(shot, ollama, clock=clock)
    assert (e.value.reason, e.value.retryable) == ("timeout", True)


def test_without_a_way_to_fetch_the_input_the_job_is_bad_input():
    runner = pass1.make_pass1(FakeOllama().client(), {MODEL: DIGEST})
    with pytest.raises(JobFailed) as e:
        runner(JOB, lambda: None, fetch_input=None)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


# --- temp files: Q157 ---


@pytest.fixture
def tmp_root(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def test_the_clip_is_downloaded_under_the_temp_dir_and_gone_after_success(shot, tmp_root):
    seen = []
    runner = pass1.make_pass1(FakeOllama(json.dumps(GOOD)).client(), {MODEL: DIGEST})

    def fetch(dest: Path) -> None:
        seen.append(dest)
        shutil.copyfile(shot, dest)

    runner(JOB, lambda: None, fetch_input=fetch)
    assert seen and seen[0].is_relative_to(tmp_root)
    assert list(tmp_root.iterdir()) == []


def test_the_clip_is_gone_after_a_model_failure(shot, tmp_root):
    with pytest.raises(JobFailed):
        run(shot, FakeOllama(httpx.Response(503)))
    assert list(tmp_root.iterdir()) == []


def test_the_clip_is_gone_after_a_bad_input(tmp_root, tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"nope" * 50)
    with pytest.raises(JobFailed):
        run(bad, FakeOllama())
    assert list(tmp_root.iterdir()) == []


def test_the_clip_is_gone_even_if_the_download_itself_fails(tmp_root):
    def fetch(dest: Path) -> None:
        dest.write_bytes(b"partial")
        raise RuntimeError("download broke")

    runner = pass1.make_pass1(FakeOllama().client(), {MODEL: DIGEST})
    with pytest.raises(RuntimeError):
        runner(JOB, lambda: None, fetch_input=fetch)
    assert list(tmp_root.iterdir()) == []


def test_the_temp_dir_ignores_cleanup_errors(shot, monkeypatch):
    seen = []
    real = tempfile.TemporaryDirectory

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(pass1.tempfile, "TemporaryDirectory", spy)
    run(shot, FakeOllama(json.dumps(GOOD)))
    assert seen and all(k.get("ignore_cleanup_errors") is True for k in seen)


def test_a_clip_that_cannot_be_unlinked_does_not_crash_the_job(shot, tmp_root, monkeypatch):
    def denied(self, *a, **k):  # Windows: a handle still open on the file
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "unlink", denied)
    out = run(shot, FakeOllama(json.dumps(GOOD)))
    assert json.loads(out)["observation"] == GOOD


def test_the_clip_is_unlinked_before_the_model_call_not_only_with_the_dir(shot, tmp_root):
    seen = []

    class Spy(FakeOllama):
        def __call__(self, request):
            seen.append([p.name for d in tmp_root.iterdir() for p in d.iterdir()])
            return super().__call__(request)

    run(shot, Spy(json.dumps(GOOD)))
    assert seen == [[]]  # the model call happens with no clip on disk


def make_stale(root: Path, name: str, age_seconds: float) -> Path:
    d = root / name
    d.mkdir()
    (d / "shot.mp4").write_bytes(b"x")
    old = time.time() - age_seconds
    os.utime(d, (old, old))
    return d


def test_startup_sweeps_old_pass1_dirs_and_nothing_else(tmp_root):
    old = make_stale(tmp_root, "fleet-pass1-abc", 7200)
    fresh = make_stale(tmp_root, "fleet-pass1-def", 10)  # maybe another worker's live job
    other = make_stale(tmp_root, "someone-elses-old", 7200)
    pass1.sweep_stale_temp()
    assert not old.exists() and fresh.exists() and other.exists()


def test_make_pass1_sweeps_at_startup(tmp_root):
    old = make_stale(tmp_root, "fleet-pass1-abc", 7200)
    pass1.make_pass1(FakeOllama().client(), {MODEL: DIGEST})
    assert not old.exists()


def test_a_sweep_that_is_denied_never_crashes_the_worker(tmp_root, monkeypatch):
    make_stale(tmp_root, "fleet-pass1-abc", 7200)

    def denied(*a, **k):
        raise PermissionError("in use")

    monkeypatch.setattr(shutil, "rmtree", denied)
    pass1.sweep_stale_temp()  # no exception


# --- startup: Q155 ---


def tags(*models: dict, show=None) -> httpx.Client:
    """A fake Ollama: /api/tags lists `models`; /api/show answers `show` (a dict, an httpx.Response,
    or None for a body without a capabilities field)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/show":
            assert request.method == "POST" and json.loads(request.content)["model"]
            if isinstance(show, httpx.Response):
                return show
            return httpx.Response(200, json=show if show is not None else {"details": {}})
        return httpx.Response(200, json={"models": list(models)})

    return httpx.Client(base_url="http://model", transport=httpx.MockTransport(handler))


def entry(name=MODEL, digest=DIGEST, quant="Q4_K_M") -> dict:
    return {"name": name, "digest": digest, "details": {"quantization_level": quant}}


def test_the_lock_names_the_pinned_model_with_a_full_sha256_digest():
    lock = pass1.load_model_lock()
    assert list(lock) == [MODEL]
    assert len(lock[MODEL]) == 64 and set(lock[MODEL]) <= set("0123456789abcdef")


def test_a_matching_digest_is_accepted_and_the_quantization_is_logged(caplog):
    caplog.set_level(logging.INFO)
    digests = pass1.check_models(tags(entry()), {MODEL: DIGEST})
    assert digests == {MODEL: DIGEST}
    assert "Q4_K_M" in caplog.text


def test_a_digest_mismatch_refuses_with_both_digests_in_the_message():
    other = "cd" * 32
    with pytest.raises(ModelServerUnavailable) as e:
        pass1.check_models(tags(entry(digest=other)), {MODEL: DIGEST})
    msg = str(e.value)
    assert MODEL in msg and other[:12] in msg and DIGEST[:12] in msg and "models.lock" in msg


def test_a_missing_model_refuses_and_says_how_to_pull_it():
    with pytest.raises(ModelServerUnavailable, match="ollama pull qwen3-vl:8b-instruct"):
        pass1.check_models(tags(entry(name="other:1b")), {MODEL: DIGEST})


def test_a_thinking_edition_is_refused_with_the_instruct_name_and_pull_command():
    caps = {"capabilities": ["completion", "vision", "tools", "thinking"]}
    with pytest.raises(ModelServerUnavailable) as e:
        pass1.check_models(tags(entry(), show=caps), {MODEL: DIGEST})
    msg = str(e.value)
    assert "thinking" in msg and "Instruct" in msg and f"ollama pull {MODEL}" in msg


def probing(chat_message: dict | None) -> httpx.Client:
    """A fake Ollama whose model lists `thinking` and answers the think-off probe with `chat_message`
    (None: the probe call fails)."""
    caps = {"capabilities": ["completion", "tools", "thinking"]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/show":
            return httpx.Response(200, json=caps)
        if request.url.path == "/api/chat":
            body = json.loads(request.content)
            assert body["think"] is False and body["options"]["use_mmap"] is False
            if chat_message is None:
                return httpx.Response(500, json={"error": "boom"})
            return httpx.Response(200, json={"message": chat_message, "done": True})
        return httpx.Response(200, json={"models": [entry()]})

    return httpx.Client(base_url="http://model", transport=httpx.MockTransport(handler))


def test_a_hybrid_model_that_honours_think_off_is_accepted_and_logged(caplog):
    # qwen3:14b lists `thinking` but answers plainly with think: false (measured 2026-12-04).
    caplog.set_level(logging.INFO)
    client = probing({"role": "assistant", "content": "ok"})
    assert pass1.check_models(client, {MODEL: DIGEST}) == {MODEL: DIGEST}
    assert "think: false honoured" in caplog.text


@pytest.mark.parametrize(
    "message",
    [
        {"role": "assistant", "content": "ok", "thinking": "let me think"},  # reasons anyway
        {"role": "assistant", "content": "<think>hmm</think>ok"},  # reasoning inline
        None,  # the probe failed: unknown, so refused as before
    ],
)
def test_a_thinking_model_that_reasons_with_think_off_is_refused(message):
    with pytest.raises(ModelServerUnavailable, match="Thinking edition"):
        pass1.check_models(probing(message), {MODEL: DIGEST})


def test_a_model_without_the_thinking_capability_is_accepted():
    caps = {"capabilities": ["completion", "vision", "tools"]}
    assert pass1.check_models(tags(entry(), show=caps), {MODEL: DIGEST}) == {MODEL: DIGEST}


@pytest.mark.parametrize(
    "show",
    [
        httpx.Response(404, json={"error": "not found"}),  # an Ollama too old for capabilities
        httpx.Response(200, json={"details": {}}),  # no capabilities field
        httpx.Response(200, content=b"not json"),
        httpx.Response(
            200, json={"capabilities": "thinking"}
        ),  # not a list: unknown, not a substring match
    ],
)
def test_an_unknown_capability_list_is_allowed_but_logged(show, caplog):
    caplog.set_level(logging.WARNING)
    assert pass1.check_models(tags(entry(), show=show), {MODEL: DIGEST}) == {MODEL: DIGEST}
    assert "capabilit" in caplog.text


def test_an_unreachable_model_server_refuses():
    def down(request):
        raise httpx.ConnectError("refused")

    client = httpx.Client(base_url="http://model", transport=httpx.MockTransport(down))
    with pytest.raises(ModelServerUnavailable, match="unreachable"):
        pass1.check_models(client, {MODEL: DIGEST})


def test_the_runner_declares_its_version_model_and_that_it_wants_the_input():
    runner = pass1.make_pass1(FakeOllama().client(), {MODEL: DIGEST})
    assert runner.prompt_versions == frozenset({"pass1-v2"})
    assert runner.models == frozenset({MODEL})
    assert runner.wants_input is True


def test_frame_times_cover_every_frame_from_the_shots_own_start(tmp_path):
    path = tmp_path / "c.mp4"
    make_mp4(path, seconds=1, fps=10, start_seconds=5)
    duration, times = pass1.frame_times(path)
    assert len(times) == 10 and times[0] == pytest.approx(0, abs=0.01)
    assert duration == pytest.approx(1, abs=0.15)


def test_extract_frames_uses_given_times_instead_of_the_plan(shot):
    frames = pass1.extract_frames(shot, pass1.VERSIONS["pass1-v2"], times=[0.5, 1.5, 2.5, 3.5, 4.5])
    assert [round(f.time, 1) for f in frames] == [0.5, 1.5, 2.5, 3.5, 4.5]
