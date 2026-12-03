import subprocess
import sys

import pytest
from fleet_segment.table import SegmentError
from fleet_segment.transcribe import CHUNK, Segment, _pcm, cache_key, cached_chunk, whisper


def counting(calls):
    def fake(source, start, length):
        calls.append((start, length))
        return [Segment(start + 1.0, start + 2.5, "invented words")]

    return fake


def test_second_call_reads_the_cache(tmp_path):
    calls = []
    key = cache_key("ab" * 32, "small")
    a = cached_chunk(tmp_path, key, 600.0, counting(calls), tmp_path / "v.mkv")
    b = cached_chunk(tmp_path, key, 600.0, counting(calls), tmp_path / "v.mkv")
    assert a == b == [Segment(601.0, 602.5, "invented words")]
    assert calls == [(600.0, CHUNK)]


def test_model_is_part_of_the_key(tmp_path):
    calls = []
    for model in ("small", "large-v3"):
        cached_chunk(
            tmp_path, cache_key("ab" * 32, model), 0.0, counting(calls), tmp_path / "v.mkv"
        )
    assert len(calls) == 2


def test_corrupt_cache_is_redone(tmp_path):
    calls = []
    key = cache_key("ab" * 32, "small")
    cached_chunk(tmp_path, key, 0.0, counting(calls), tmp_path / "v.mkv")
    (only,) = list(tmp_path.glob("*.json"))
    only.write_text('[{"start": 1', encoding="utf-8")  # a run killed mid-write
    again = cached_chunk(tmp_path, key, 0.0, counting(calls), tmp_path / "v.mkv")
    assert again == [Segment(1.0, 2.5, "invented words")]
    assert len(calls) == 2


def test_non_utf8_cache_is_redone(tmp_path):
    calls = []
    key = cache_key("ab" * 32, "small")
    cached_chunk(tmp_path, key, 0.0, counting(calls), tmp_path / "v.mkv")
    (only,) = list(tmp_path.glob("*.json"))
    only.write_bytes(b"\xff\xfe")  # not UTF-8 at all
    again = cached_chunk(tmp_path, key, 0.0, counting(calls), tmp_path / "v.mkv")
    assert again == [Segment(1.0, 2.5, "invented words")]
    assert len(calls) == 2


def test_pcm_without_ffmpeg_says_so(tmp_path):
    def missing(argv, **kwargs):
        raise FileNotFoundError("ffmpeg")

    with pytest.raises(SegmentError, match="ffmpeg"):
        _pcm(tmp_path / "v.mkv", 0.0, CHUNK, run=missing)


def test_pcm_failed_ffmpeg_is_a_segment_error(tmp_path):
    def failed(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"boom")

    with pytest.raises(SegmentError, match="could not read the audio"):
        _pcm(tmp_path / "v.mkv", 0.0, CHUNK, run=failed)


def test_pcm_returns_the_audio_and_seeks_in_seconds(tmp_path):
    seen = []

    def ok(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b"\x01\x00", stderr=b"")

    assert _pcm(tmp_path / "v.mkv", 600.0, CHUNK, run=ok) == b"\x01\x00"
    argv = seen[0]
    assert argv[argv.index("-ss") + 1] == "600.000"
    assert argv[argv.index("-t") + 1] == "600.000"


def test_whisper_without_the_extra_says_how_to_install(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import now raises ImportError
    run = whisper("small")
    with pytest.raises(SegmentError, match="--extra transcribe"):
        run(tmp_path / "v.mkv", 0.0, CHUNK)
