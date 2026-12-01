"""The pass 1 runner (Q151-Q155, Q157): one mp4 shot in, one validated JSON observation out.
No GPU and no model: a fake Ollama behind httpx.MockTransport, and synthetic mp4s made by PyAV."""

import itertools
import json
import logging
import shutil
import tempfile
from pathlib import Path

import httpx
import pytest
from fleet_worker import pass1
from fleet_worker.loop import JobFailed
from fleet_worker.protocol import Job
from fleet_worker.smoke import ModelServerUnavailable
from videos import jpeg_size, make_mp4

MODEL = "qwen3-vl:8b"
DIGEST = "ab" * 32
JOB = Job("j1", "c" * 64, MODEL, "pass1-v1")
CFG = pass1.VERSIONS["pass1-v1"]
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


def test_a_very_short_shot_still_gets_times_inside_it():
    assert all(0 <= t <= 0.3 for t in pass1.plan_frame_times(0.3, CFG))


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
    schema = pass1.load_schema("pass1-v1")
    assert schema["title"] == "pass1-v1" and "confidence" in schema["properties"]


# --- the prompt: Q152 ---


def test_the_prompt_file_is_marked_draft_and_that_header_is_not_sent():
    raw = pass1.prompt_path("pass1-v1").read_text(encoding="utf-8")
    assert raw.splitlines()[0].startswith("# DRAFT")
    sent = pass1.load_prompt("pass1-v1")
    assert "DRAFT" not in sent and not sent.startswith("#")


def test_the_prompt_states_the_observation_rules():
    text = pass1.load_prompt("pass1-v1").lower()
    for phrase in ("present tense", "never use names", "not what it means", "verbatim"):
        assert phrase in text


# --- a fake Ollama ---


def chat_stream(*texts: str, extra: dict | None = None) -> httpx.Response:
    lines = [
        json.dumps({"message": {"role": "assistant", "content": t}, "done": False}) for t in texts
    ]
    lines.append(json.dumps({"message": {"content": ""}, "done": True, **(extra or {})}))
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
    assert doc["prompt_version"] == "pass1-v1" and doc["model"] == MODEL
    assert doc["model_digest"] == DIGEST and doc["frame_count"] == 3
    assert len(doc["frame_times"]) == 3 and doc["frame_times"] == sorted(doc["frame_times"])
    assert set(doc) == {
        "prompt_version",
        "model",
        "model_digest",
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
    assert body["format"] == pass1.load_schema("pass1-v1")  # structured outputs
    (message,) = body["messages"]
    assert message["role"] == "user" and len(message["images"]) == 3
    assert message["content"] == pass1.load_prompt("pass1-v1")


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
    assert len(second["messages"]) == 3  # the original, the bad answer, the repair request
    assert second["messages"][1] == {"role": "assistant", "content": bad}
    repair = second["messages"][2]
    assert repair["role"] == "user"
    assert repair["content"].startswith("your JSON failed validation: ")
    assert "confidence" in repair["content"] and secret not in repair["content"]
    assert second["options"] == first["options"] and second["format"] == first["format"]


def test_text_that_is_not_json_is_repaired_too(shot):
    ollama = FakeOllama("Sure! Here you go", json.dumps(GOOD))
    assert json.loads(run(shot, ollama))["observation"] == GOOD
    assert "not valid JSON" in ollama.requests[1]["messages"][2]["content"]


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
    ],
)
def test_an_out_of_memory_message_is_oom_retryable(shot, reply):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(reply))
    assert (e.value.reason, e.value.retryable) == ("oom", True)
    assert "memory" not in e.value.detail  # codes only, not the server's words


def test_an_error_line_in_the_stream_is_model_error(shot):
    with pytest.raises(JobFailed) as e:
        run(shot, FakeOllama(httpx.Response(200, content=json.dumps({"error": "boom"}))))
    assert e.value.reason == "model_error"
    assert "boom" not in e.value.detail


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


# --- startup: Q155 ---


def tags(*models: dict) -> httpx.Client:
    return httpx.Client(
        base_url="http://model",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"models": list(models)})),
    )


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
    with pytest.raises(ModelServerUnavailable, match="ollama pull qwen3-vl:8b"):
        pass1.check_models(tags(entry(name="other:1b")), {MODEL: DIGEST})


def test_an_unreachable_model_server_refuses():
    def down(request):
        raise httpx.ConnectError("refused")

    client = httpx.Client(base_url="http://model", transport=httpx.MockTransport(down))
    with pytest.raises(ModelServerUnavailable, match="unreachable"):
        pass1.check_models(client, {MODEL: DIGEST})


def test_the_runner_declares_its_version_model_and_that_it_wants_the_input():
    runner = pass1.make_pass1(FakeOllama().client(), {MODEL: DIGEST})
    assert runner.prompt_versions == frozenset({"pass1-v1"})
    assert runner.models == frozenset({MODEL})
    assert runner.wants_input is True
