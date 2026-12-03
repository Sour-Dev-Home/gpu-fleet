import sys

import pytest
from fleet_segment.table import SegmentError
from fleet_segment.transcribe import CHUNK, Segment, cache_key, cached_chunk, whisper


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


def test_whisper_without_the_extra_says_how_to_install(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import now raises ImportError
    run = whisper("small")
    with pytest.raises(SegmentError, match="--extra transcribe"):
        run(tmp_path / "v.mkv", 0.0, CHUNK)
