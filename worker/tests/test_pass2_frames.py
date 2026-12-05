"""bible-sf5 (ADR 0074): one frame per candidate, grabbed from the source video at call time. Synthetic video only:
ffmpeg's testsrc, never footage. The model is faked."""

import json
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bundle, cli, config, frames, llm, speaker_bible
from pass2_fixtures import make_chapter

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def jpeg_size(data: bytes) -> tuple[int, int]:
    """(width, height) from the first SOF marker of a JPEG."""
    assert data[:2] == b"\xff\xd8", "not a JPEG"
    i = 2
    while i < len(data):
        marker = data[i + 1]
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5 : i + 9])
            return w, h
        i += 2 + length
    raise AssertionError("no SOF marker")


@pytest.fixture
def video(tmp_path_factory):
    """A 120 s 960x540 test pattern (ffmpeg testsrc): the 'source video'."""
    out = tmp_path_factory.mktemp("vid") / "source.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=960x540:rate=1:duration=120",
         "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    return out


# --- the time of the frame ---


@pytest.mark.parametrize(
    ("line", "shot", "want"),
    [
        ((102.0, 104.0), (100.0, 106.0), 103.0),  # the middle of the heard line, inside the shot
        (
            (98.0, 101.0),
            (100.0, 106.0),
            100.1,
        ),  # the line's middle is before the shot: its first moment
        ((104.0, 120.0), (100.0, 106.0), 105.9),  # the middle is after the shot: its last moment
        (
            (99.0, 99.5),
            (100.0, 100.2),
            100.05,
        ),  # a shot shorter than 2 insets: its middle-ish, inside it
    ],
)
def test_the_frame_is_the_middle_of_the_line_clamped_inside_the_shot(line, shot, want):
    got = frames.frame_time(*line, *shot)
    assert got == pytest.approx(want, abs=1e-6)
    assert shot[0] <= got < shot[1]


# --- finding the source video ---


def _borders(data: Path, source: str) -> None:
    (data / "ch1").mkdir(parents=True, exist_ok=True)
    (data / "ch1" / "borders.json").write_text(
        json.dumps({"chapter": "ch1", "source": source, "source_sha256": "0" * 64, "scenes": []}),
        encoding="utf-8",
    )


def test_the_source_video_is_borders_jsons_source_under_the_data_folder(tmp_path):
    (tmp_path / "ch1.mp4").write_bytes(b"x")
    _borders(tmp_path, "ch1.mp4")
    assert frames.source_video(tmp_path, "ch1") == (tmp_path / "ch1.mp4").resolve()


@pytest.mark.parametrize("source", ["gone.mp4", "../outside.mp4"])
def test_a_missing_or_outside_source_video_is_an_error(tmp_path, source):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outside.mp4").write_bytes(b"x")
    _borders(data, source)
    with pytest.raises(frames.FramesError, match="source video"):
        frames.source_video(data, "ch1")


def test_no_borders_json_is_an_error(tmp_path):
    with pytest.raises(frames.FramesError, match="borders.json"):
        frames.source_video(tmp_path, "ch1")


# --- grabbing ---


def test_the_grab_seeks_to_the_time_and_scales_to_448_on_the_long_side(tmp_path):
    calls = []

    def fake(argv, **_k):
        calls.append(argv)
        Path(argv[-1]).write_bytes(b"\xff\xd8fake")

    got = frames.grab(Path("v.mp4"), 103.25, tmp_path / "a.jpg", run=fake)
    argv = calls[0]
    assert got == b"\xff\xd8fake"
    assert argv[argv.index("-ss") + 1] == "103.250"
    assert "448" in argv[argv.index("-vf") + 1]
    assert argv.count("-frames:v") == 1


@needs_ffmpeg
@pytest.mark.parametrize("size", [(960, 540), (540, 960), (320, 240)])
def test_a_real_grab_is_at_most_448_on_the_long_side(tmp_path, size):
    src = tmp_path / "s.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size[0]}x{size[1]}:rate=10:duration=3",
         "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(src)],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    w, h = jpeg_size(frames.grab(src, 1.0, tmp_path / "f.jpg"))
    assert max(w, h) <= 448
    assert max(w, h) == min(448, max(size))  # scaled down, never up


# --- the bible run ---


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def _good(payload, note):
    picks = [{"candidate": c["id"], "ref": c["people"][0]["ref"] if c["people"] else None}
             for c in payload["candidates"]]  # fmt: skip
    n = payload["speaker"][-2:]
    full = {
        "01": "A courier in a red scarf.",
        "02": "A tall guard in grey mail and a dented helmet.",
    }[n]
    return {"picks": picks, "label": f"the courier {n}", "full": full}


class Recorder:
    """A fake grabber: records the times it was asked for, returns a tiny file per call."""

    def __init__(self):
        self.times: list[float] = []

    def __call__(self, video, t, out, **_k):
        self.times.append(t)
        out.write_bytes(b"\xff\xd8" + str(round(t, 3)).encode())
        return out.read_bytes()


def _run(tmp_path, ask, grabber, **kw):
    ch = _ch(tmp_path)
    fr = frames.Frames(tmp_path / "source.mp4", grab=grabber)
    kw.setdefault(
        "pick", True
    )  # the sf5 frame-only pick: ADR 0080 retired it as the default, not as code
    return speaker_bible.run(
        ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults(), frames=fr, **kw
    )


def test_one_image_per_candidate_reaches_the_ask_function_in_candidate_order(tmp_path):
    seen = []

    def ask(payload, note, images=None):
        seen.append((payload, images))
        return _good(payload, note)

    grabber = Recorder()
    _run(tmp_path, ask, grabber)
    assert seen
    for payload, images in seen:
        assert len(images) == len(payload["candidates"])
        assert [c["frame"] for c in payload["candidates"]] == list(range(1, len(images) + 1))
    # one grab per candidate, once: a repair attempt reuses the images
    assert len(grabber.times) == sum(len(p["candidates"]) for p, _ in seen)


def test_the_times_grabbed_are_each_lines_middle_clamped_inside_its_candidate_shot(tmp_path):
    grabber = Recorder()
    _run(tmp_path, lambda p, n, images=None: _good(p, n), grabber)
    # lines: 102-104 (middle 103, shot 2 spans 102-104: inside) and 111-113 (middle 112, shot 5 spans 109-115)
    assert sorted(set(grabber.times)) == [103.0, 112.0]


def test_a_line_that_begins_before_its_shot_is_clamped_into_the_shot(tmp_path):
    ch = _ch(tmp_path)
    # the line is heard from 103.5 to 105.9; its middle (104.7) is in shot 3 (104.0-106.5), but the candidate
    # list also has the shot the line STARTS in (shot 2, 102.0-104.0): its frame must be inside shot 2
    ch.lines[0].update(t=103.5, end=105.9)
    grabber = Recorder()
    fr = frames.Frames(tmp_path / "s.mp4", grab=grabber)
    speaker_bible.run(
        ch, tmp_path / "data", lambda p, n, images=None: _good(p, n), "m:1", "d" * 64,
        config.defaults(), frames=fr, pick=True,
    )  # fmt: skip
    in_shot_2 = [t for t in grabber.times if 102.0 <= t < 104.0]
    in_shot_3 = [t for t in grabber.times if 104.0 <= t < 106.5]
    assert in_shot_2 and in_shot_3  # one frame per shot, none outside both
    assert all(102.0 <= t < 106.5 or t > 109 for t in grabber.times)


def test_the_frames_are_never_written_where_they_stay(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    during = []

    def ask(payload, note, images=None):
        during.append(len(list(scratch.rglob("*"))))
        return _good(payload, note)

    class Spy(Recorder):
        def __call__(self, video, t, out, **k):
            assert out.parent.parent == scratch  # inside a temp dir under the temp root
            return super().__call__(video, t, out, **k)

    _run(tmp_path, ask, Spy())
    assert not list(scratch.rglob("*")), "temp frames were left behind"


def test_temp_frames_are_removed_even_when_the_model_call_fails(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    def ask(payload, note, images=None):
        raise JobFailed("model_error", "boom", retryable=False)

    with pytest.raises(JobFailed):
        _run(tmp_path, ask, Recorder())
    assert not list(scratch.rglob("*"))


def test_the_images_are_counted_in_the_token_estimate():
    payload = {"x": "y"}
    _, plain, room = bundle.estimate(config.BIBLE_VERSION, payload)
    _, framed, room2 = bundle.estimate(config.BIBLE_VERSION, payload, images=12)
    assert framed - plain == 12 * bundle.IMAGE_TOKENS and room == room2
    assert 12 * bundle.IMAGE_TOKENS < room  # twelve frames fit the num_ctx pinned for sf5


def test_a_speaker_whose_frames_overflow_the_budget_is_not_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "IMAGE_TOKENS", 100_000)
    asked = []
    with pytest.raises(speaker_bible.BibleError):  # every speaker was too long: nobody answered
        _run(tmp_path, lambda p, n, images=None: asked.append(1) or _good(p, n), Recorder())
    assert not asked


# --- the version ---


def test_sf5_is_the_bible_version_with_its_own_prompt_schema_and_options():
    from fleet_worker.packaged import load_prompt, load_schema

    assert config.BIBLE_VERSION == "bible-sf5"
    text = load_prompt("bible-sf5")
    for word in (
        "frame",
        "mouth",
        "facing the camera",
        "others",
        "described_as",
        "one pick per candidate",
    ):
        assert word in text
    assert text != load_prompt("bible-sf4")
    assert (
        load_schema("bible-sf5")["properties"]["picks"]
        == load_schema("bible-sf4")["properties"]["picks"]
    )
    o = config.OPTIONS["bible-sf5"]
    assert o == {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 24576,
        "num_predict": 1024,
        "use_mmap": False,
    }
    # ~12 images at the estimate's per-image cost, plus the sf4 text budget (about 7.6k for 12 shots), plus the answer
    # measured on ch1 (qwen3-vl:8b-instruct): 12 images = 19446 prompt tokens in all, so 24576 holds them
    assert o["num_ctx"] >= 19446 + o["num_predict"]
    assert config.OPTIONS["bible-sf4"]["num_ctx"] == 16384  # sf4 stays as it ran


def test_ask_sends_images_in_ollamas_images_field_base64(monkeypatch):
    import base64

    sent = {}

    def chat(client, body, *_a):
        sent.update(body)
        return type("A", (), {"text": "{}", "prompt_tokens": 5, "done_reason": "stop"})()

    monkeypatch.setattr(llm, "chat", chat)
    llm.ask(None, "m", "bible-sf5", {"a": 1}, images=[b"\xff\xd8one", b"\xff\xd8two"])
    msg = sent["messages"][0]
    assert [base64.b64decode(i) for i in msg["images"]] == [b"\xff\xd8one", b"\xff\xd8two"]
    llm.ask(None, "m", "bible-sf4", {"a": 1})
    assert "images" not in sent["messages"][0]


# --- the CLI ---


def _args(tmp_path, *more):
    return ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table", str(tmp_path / "table"),
            "--model", "m:1", *more]  # fmt: skip


@pytest.fixture
def cli_run(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    calls = []

    def ask(_client, _model, version, payload, *, note="", images=None, **_k):
        calls.append((version, payload, images))
        return llm.Reply(json.dumps(_good(payload, note)), 0.0, 1, "stop")

    monkeypatch.setattr(cli.llm, "served_digest", lambda *_: "d" * 64)
    monkeypatch.setattr(cli.llm, "ask", ask)
    monkeypatch.setattr(cli.llm, "capabilities", lambda *_: ["completion", "vision"])
    return calls


@needs_ffmpeg
def test_the_cli_grabs_real_frames_of_at_most_448_px_and_leaves_no_temp_files(
    tmp_path, cli_run, video, monkeypatch
):
    shutil.copy(video, tmp_path / "data" / "source.mp4")
    _borders(tmp_path / "data", "source.mp4")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    assert (
        cli.main(_args(tmp_path, "--pick")) == 0
    )  # the retired sf5 pick (ADR 0080), still reachable
    assert cli_run
    for version, payload, images in cli_run:
        assert version == "bible-sf5"
        assert len(images) == len(payload["candidates"])
        assert all(max(jpeg_size(i)) <= 448 for i in images)
    assert not list(scratch.rglob("*"))


def test_a_missing_source_video_stops_the_run_before_any_model_call(tmp_path, cli_run, capsys):
    _borders(tmp_path / "data", "gone.mp4")
    assert cli.main(_args(tmp_path)) == 1
    assert cli_run == []
    assert "source video" in capsys.readouterr().err


def test_no_borders_json_stops_the_run_before_any_model_call(tmp_path, cli_run, capsys):
    assert cli.main(_args(tmp_path)) == 1
    assert cli_run == [] and "borders.json" in capsys.readouterr().err


def test_a_text_only_model_fails_fast_with_a_clear_error(tmp_path, cli_run, monkeypatch, capsys):
    (tmp_path / "data" / "source.mp4").write_bytes(b"x")
    _borders(tmp_path / "data", "source.mp4")
    monkeypatch.setattr(cli.llm, "capabilities", lambda *_: ["completion"])
    assert cli.main(_args(tmp_path)) == 1
    assert cli_run == []
    err = capsys.readouterr().err
    assert "vision" in err and "--no-frames" in err


def test_no_frames_runs_the_text_only_sf4_without_a_video_or_a_vision_model(
    tmp_path, cli_run, monkeypatch
):
    monkeypatch.setattr(cli.llm, "capabilities", lambda *_: ["completion"])
    assert cli.main(_args(tmp_path, "--no-frames")) == 0
    assert {v for v, _, _ in cli_run} == {"bible-sf4"} and all(i is None for _, _, i in cli_run)
    answers = json.loads(
        (tmp_path / "data" / "ch1" / "bible.answers.json").read_text(encoding="utf-8")
    )
    assert answers["prompt_version"] == "bible-sf4"


# --- crops around a speaker's box (bible-sf6) ---


def test_the_crop_is_the_box_plus_30_percent_of_its_size_on_each_side():
    x0, y0, x1, y1 = frames.crop_rect((0.4, 0.3, 0.6, 0.7))
    assert (x0, y0, x1, y1) == pytest.approx((0.34, 0.18, 0.66, 0.82))


def test_a_crop_at_the_frame_edge_is_shifted_inside_not_shrunk():
    x0, y0, x1, y1 = frames.crop_rect((0.0, 0.3, 0.1, 0.7))
    assert x0 == 0.0 and x1 - x0 == pytest.approx(
        0.1 * 1.6
    )  # the margin is not cut off the box's side
    assert (y0, y1) == pytest.approx((0.18, 0.82))
    x0, _, x1, _ = frames.crop_rect((0.9, 0.3, 1.0, 0.7))
    assert x1 == 1.0 and x1 - x0 == pytest.approx(0.1 * 1.6)


def test_a_small_box_gets_at_least_20_percent_of_the_frame_height_in_both_directions():
    x0, y0, x1, y1 = frames.crop_rect((0.5, 0.5, 0.51, 0.52))
    assert y1 - y0 == pytest.approx(0.2)
    assert (x1 - x0) * 16 / 9 == pytest.approx(0.2)  # the same in pixels: a square
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((0.505, 0.51))


def test_a_small_box_in_a_corner_keeps_the_minimum_size_inside_the_frame():
    x0, y0, x1, y1 = frames.crop_rect((0.995, 0.99, 1.0, 1.0))
    assert (x1, y1) == (1.0, 1.0) and y1 - y0 == pytest.approx(0.2)
    assert x0 == pytest.approx(1 - 0.2 * 9 / 16)


def test_a_box_larger_than_the_frame_is_the_whole_frame():
    assert frames.crop_rect((0.0, 0.0, 1.0, 1.0)) == (0.0, 0.0, 1.0, 1.0)


def test_a_crop_grab_cuts_the_rectangle_then_scales_to_448(tmp_path):
    calls = []

    def fake(argv, **_k):
        calls.append(argv)
        Path(argv[-1]).write_bytes(b"\xff\xd8c")

    frames.grab(Path("v.mp4"), 5.0, tmp_path / "a.jpg", run=fake, rect=(0.25, 0.1, 0.75, 0.9))
    vf = calls[0][calls[0].index("-vf") + 1]
    assert vf.index("crop=") < vf.index("scale=") and "448" in vf
    assert "iw*0.5" in vf and "ih*0.8" in vf and "iw*0.25" in vf and "ih*0.1" in vf


@needs_ffmpeg
def test_a_real_crop_is_at_most_448_on_the_long_side_with_the_rectangles_proportions(tmp_path):
    src = tmp_path / "s.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=10:duration=3",
         "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(src)],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    w, h = jpeg_size(frames.grab(src, 1.0, tmp_path / "c.jpg", rect=(0.25, 0.1, 0.75, 0.9)))
    assert max(w, h) == 448 and w / h == pytest.approx((0.5 * 1280) / (0.8 * 720), abs=0.02)
    w, h = jpeg_size(frames.grab(src, 1.0, tmp_path / "d.jpg", rect=(0.0, 0.0, 0.1, 0.1)))
    assert max(w, h) <= 448 and max(w, h) == 128  # a small crop is never scaled up


def test_an_image_is_counted_at_the_measured_1500_tokens():
    # the real sf5 run on ch1: 1 image 2865 prompt tokens, 4 images 7377, 12 images 19446: (19446 - 2865) / 11 = 1507
    assert bundle.IMAGE_TOKENS == 1500
