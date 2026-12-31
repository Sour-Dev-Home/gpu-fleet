"""A collapsed stretch (long, almost no words) is transcribed again in 28 s pieces (ADR 0152). Text is invented."""

import json
from dataclasses import asdict
from itertools import pairwise

import pytest
from fleet_segment.transcribe import CHUNK, Segment, cache_key, cached_chunk

KEY = cache_key("ab" * 32, "small")


def words(n):
    return " ".join(["mumble"] * n)


def fake(calls, chunk, piece=lambda a, n: [Segment(a + 1.0, a + 3.0, "two words")]):
    """A transcriber: `chunk` for a whole 600 s call, `piece(start, length)` for a second try."""

    def run(source, start, length):
        calls.append((start, length))
        return list(chunk) if length == CHUNK else piece(start, length)

    return run


def read(tmp_path, transcriber, start=600.0):
    return cached_chunk(tmp_path, KEY, start, transcriber, tmp_path / "v.mkv")


def on_disk(tmp_path):
    (only,) = list(tmp_path.glob("*.json"))
    return [Segment(**d) for d in json.loads(only.read_text(encoding="utf-8"))]


def put_cache(tmp_path, segments, start=600.0):
    """A chunk file as the earlier code wrote it: no marker of any kind."""
    path = tmp_path / f"{KEY}-{int(start):07d}.json"
    path.write_text(json.dumps([asdict(s) for s in segments]), encoding="utf-8")
    return path


BEFORE = Segment(602.0, 604.0, "an invented line")
COLLAPSED = Segment(610.0, 805.0, words(6))  # 195 s
AFTER = Segment(900.0, 902.0, "another invented line")


def test_a_collapsed_segment_is_redone_in_pieces_and_replaced_in_place(tmp_path):
    calls = []
    got = read(tmp_path, fake(calls, [BEFORE, COLLAPSED, AFTER]))
    # 28 s pieces that cover 610-805 with no gap and no overlap
    assert calls == [(600.0, CHUNK)] + [(610.0 + 28 * i, 28.0) for i in range(6)] + [(778.0, 27.0)]
    new = [Segment(a + 1.0, a + 3.0, "two words") for a, _ in calls[1:]]
    assert got == [BEFORE, *new, AFTER]
    assert on_disk(tmp_path) == got


@pytest.mark.parametrize(
    "length, n, redone",
    [(40.0, 1, False), (41.0, 8, True), (50.0, 10, False), (50.0, 9, True)],
)
def test_what_counts_as_collapsed(tmp_path, length, n, redone):
    calls = []
    read(tmp_path, fake(calls, [Segment(610.0, 610.0 + length, words(n))]))
    assert (len(calls) > 1) is redone


def test_an_old_cache_is_healed_without_transcribing_the_chunk_again(tmp_path):
    put_cache(tmp_path, [COLLAPSED])
    calls = []
    got = read(tmp_path, fake(calls, []))
    assert CHUNK not in [n for _, n in calls] and len(calls) == 7
    assert len(got) == 7 and on_disk(tmp_path) == got
    calls.clear()
    assert read(tmp_path, fake(calls, [])) == got
    assert calls == []


@pytest.mark.parametrize("found", [0, 6])
def test_no_more_words_keeps_the_segment_and_is_not_tried_again(tmp_path, found):
    path = put_cache(tmp_path, [COLLAPSED])
    before = path.read_bytes()
    calls = []

    def piece(a, n):  # all `found` words come from the first piece
        return [Segment(a, a + 1.0, words(found))] if a == 610.0 and found else []

    assert read(tmp_path, fake(calls, [], piece)) == [COLLAPSED]
    assert len(calls) == 7
    assert path.read_bytes() == before  # an older reader sees the same plain list
    calls.clear()
    assert read(tmp_path, fake(calls, [], piece)) == [COLLAPSED]
    assert calls == []


def test_one_more_word_is_better(tmp_path):
    put_cache(tmp_path, [COLLAPSED])

    def piece(a, n):
        return [Segment(a, a + 1.0, words(7))] if a == 610.0 else [Segment(a, a + 1.0, "")]

    assert read(tmp_path, fake([], [], piece)) == [Segment(610.0, 611.0, words(7))]


def test_every_collapsed_segment_of_a_chunk_is_handled(tmp_path):
    quiet = Segment(820.0, 876.0, words(2))
    second = Segment(1000.0, 1056.0, words(3))
    put_cache(tmp_path, [COLLAPSED, quiet, second])
    calls = []

    def piece(a, n):
        return [] if 820.0 <= a < 876.0 else [Segment(a + 1.0, a + 3.0, "several invented words")]

    got = read(tmp_path, fake(calls, [], piece))
    assert [s.start for s in got] == sorted(s.start for s in got)
    assert quiet in got and COLLAPSED not in got and second not in got
    assert len(got) == 7 + 1 + 2
    calls.clear()
    read(tmp_path, fake(calls, [], piece))
    assert calls == []


def test_a_stretch_over_the_chunk_end_stops_at_the_chunk_end(tmp_path):
    put_cache(tmp_path, [Segment(1150.0, 1230.0, words(2))])
    calls = []
    read(tmp_path, fake(calls, []))
    assert calls == [(1150.0, 28.0), (1178.0, 22.0)]  # the next chunk has its own audio


def test_a_tail_under_a_second_joins_the_last_piece(tmp_path):
    put_cache(tmp_path, [Segment(610.0, 666.5, words(2))])
    calls = []
    read(tmp_path, fake(calls, []))
    assert calls == [(610.0, 28.0), (638.0, 28.5)]


def test_a_failing_second_try_leaves_a_valid_chunk_and_runs_again(tmp_path):
    second = Segment(1000.0, 1056.0, words(3))

    def piece(a, n):
        if a >= 1000.0:
            raise RuntimeError("the model died")
        return [Segment(a + 1.0, a + 3.0, "several invented words")]

    failed = []
    got = cached_chunk(
        tmp_path, KEY, 600.0, fake([], [COLLAPSED, second], piece), tmp_path / "v.mkv", failed
    )
    assert failed == [(second, "RuntimeError")]
    kept = on_disk(tmp_path)
    assert (
        len(kept) == 8 and kept[-1] == second
    )  # the first stretch is healed, the second untouched
    assert got == kept
    calls = []
    read(tmp_path, fake(calls, []))
    assert calls == [(1000.0, 28.0), (1028.0, 28.0)]  # no whole chunk, not marked quiet


def test_a_fresh_chunk_is_saved_before_its_first_second_try(tmp_path):
    def stop(a, n):
        raise KeyboardInterrupt  # Ctrl+C is not a failed try: the run stops

    with pytest.raises(KeyboardInterrupt):
        read(tmp_path, fake([], [BEFORE, COLLAPSED], stop))
    assert on_disk(tmp_path) == [BEFORE, COLLAPSED]


def test_a_neighbour_inside_the_stretch_is_not_heard_twice(tmp_path):
    inside = Segment(700.0, 702.0, "the neighbour line")

    def piece(a, n):
        near = [Segment(700.1, 701.9, "the neighbour line")] if a <= 700.0 < a + n else []
        return [Segment(a + 1.0, a + 3.0, "two words"), *near]

    got = read(tmp_path, fake([], [COLLAPSED, inside], piece))
    assert [s for s in got if s.text == inside.text] == [inside]
    assert [s.start for s in got] == sorted(s.start for s in got) and len(got) == 8


def test_a_piece_keeps_its_times_inside_itself(tmp_path):
    got = read(
        tmp_path, fake([], [COLLAPSED], lambda a, n: [Segment(a - 0.3, a + n + 0.4, "two words")])
    )
    assert got[0].start == 610.0 and got[-1].end == 805.0
    assert all(a.end == b.start for a, b in pairwise(got))


def test_a_damaged_quiet_marker_only_means_trying_again(tmp_path):
    put_cache(tmp_path, [COLLAPSED])
    read(tmp_path, fake([], [], lambda a, n: []))
    (marker,) = list(tmp_path.glob("*.quiet"))
    marker.write_text("[[610", encoding="utf-8")
    calls = []
    assert read(tmp_path, fake(calls, [], lambda a, n: [])) == [COLLAPSED]
    assert len(calls) == 7
