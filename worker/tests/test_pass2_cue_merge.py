"""ADR 0114: a movie cue whose dialogue gap is too small for a sentence joins the nearest cue that has room.
Invented data only. The same cases run against fleet_review in review/tests/test_pass2rules_cue_merge.py."""

import pytest
from fleet_worker.pass2 import config, skeleton

CFG = config.defaults()
STARTS = {1: 3.0, 2: 7.0, 3: 21.0, 4: 25.0}


def silent(when: float, shots: list[int], fits: int) -> dict:
    return {
        "type": "silent",
        "shots": shots,
        "at": when,
        "room": 1.0,
        "fits_chars": fits,
        "_when": when,
    }


def entries(*silents: dict) -> list[dict]:
    return [
        {"id": "card", "type": "card", "shots": [], "_when": float("-inf")},
        *silents,
        {"id": "recap", "type": "recap", "shots": [], "_when": float("inf")},
    ]


def merged(rows: list[dict]) -> list[dict]:
    return skeleton.merge_small_cues(rows, STARTS, 25)


def test_the_minimum_is_a_config_key_that_is_off_since_adr_0115():
    assert CFG["cue_min_chars"] == 0 and "cue_min_chars" in config.CONFIG_KEYS


def test_a_small_cue_gives_its_shots_to_the_nearest_cue_with_room():
    got = merged(entries(silent(5.0, [1], 12), silent(9.0, [2], 150), silent(26.0, [4], 150)))
    silents = [e for e in got if e["type"] == "silent"]
    assert [e["at"] for e in silents] == [9.0, 26.0]
    assert silents[0]["shots"] == [1, 2] and silents[0]["merged_from"] == [5.0]
    assert (
        silents[0]["fits_chars"] == 150 and silents[0]["room"] == 1.0
    )  # the receiver keeps its own timing
    assert "merged_from" not in silents[1]


def test_a_tie_goes_to_the_later_cue():
    got = merged(entries(silent(4.0, [1], 10), silent(2.0, [3], 150), silent(6.0, [2], 150)))
    silents = [e for e in got if e["type"] == "silent"]
    assert [(e["at"], e["shots"]) for e in silents] == [(2.0, [3]), (6.0, [1, 2])]


def test_a_tie_that_float_error_would_break_still_goes_to_the_later_cue():
    # |10.0 - 7.7| is 2.3 and |12.3 - 10.0| is 2.3000000000000007 in floats: the same distance to the millisecond
    got = merged(entries(silent(7.7, [1], 150), silent(10.0, [2], 10), silent(12.3, [3], 150)))
    silents = [e for e in got if e["type"] == "silent"]
    assert [(e["at"], e["shots"]) for e in silents] == [(7.7, [1]), (12.3, [2, 3])]


def test_merged_shots_stay_in_time_order_and_merged_from_lists_each_removed_entry():
    got = merged(entries(silent(5.0, [1], 5), silent(9.0, [3], 150), silent(10.0, [2], 5)))
    (only,) = [e for e in got if e["type"] == "silent"]
    assert only["shots"] == [1, 2, 3] and only["merged_from"] == [5.0, 10.0]


def test_a_small_cue_with_no_roomy_neighbour_goes_to_the_recap():
    got = merged(entries(silent(5.0, [1], 12), silent(9.0, [2], 24)))
    assert [e["type"] for e in got] == ["card", "recap"]
    assert got[-1]["shots"] == [1, 2]


def test_a_cue_exactly_at_the_minimum_is_kept():
    got = merged(entries(silent(5.0, [1], 25), silent(9.0, [2], 24)))
    silents = [e for e in got if e["type"] == "silent"]
    assert [e["at"] for e in silents] == [5.0] and silents[0]["shots"] == [1, 2]


def scene(kind: str) -> dict:
    lines = [
        {"event": "demo_001", "order": 1, "t": 2.0, "end": 5.0, "score": 0.9, "label": "a", "occurrence": 1},
        {"event": "demo_001", "order": 2, "t": 6.0, "end": 9.0, "score": 0.9, "label": "b", "occurrence": 1},
        {"event": "demo_001", "order": 3, "t": 20.0, "end": 22.0, "score": 0.9, "label": "a", "occurrence": 2},
        {"event": "demo_001", "order": 4, "t": 23.5, "end": 26.0, "score": 0.9, "label": "b", "occurrence": 2},
    ]  # fmt: skip
    shots = [{"shot": n, "start": s} for n, s in STARTS.items()]
    return skeleton.build_skeleton(
        kind, 0.0, 40.0, lines, [], shots, {**CFG, "cue_min_chars": 25}, 15.0
    )


def test_build_skeleton_merges_small_movie_cues_before_numbering():
    got = scene("movie")["entries"]
    silents = [e for e in got if e["type"] == "silent"]
    assert [e["id"] for e in silents] == ["silent:1", "silent:2"]
    assert [e["seq"] for e in got] == list(range(1, len(got) + 1))
    assert [(e["shots"], e.get("merged_from")) for e in silents] == [
        ([1, 2], [5.0]),
        ([3, 4], [22.0]),
    ]


def test_an_in_engine_scene_is_untouched():
    assert not any("merged_from" in e for e in scene("evt")["entries"])


@pytest.mark.parametrize("kind", ["movie", "evt"])
def test_no_minimum_means_no_merge(kind):
    cfg = {**CFG, "cue_min_chars": 0}
    lines = [{"event": "d", "order": 1, "t": 2.0, "end": 5.0, "score": 0.9, "label": "a", "occurrence": 1},
             {"event": "d", "order": 2, "t": 6.0, "end": 9.0, "score": 0.9, "label": "b", "occurrence": 1}]  # fmt: skip
    got = skeleton.build_skeleton(kind, 0.0, 12.0, lines, [], [{"shot": 1, "start": 3.0}, {"shot": 2, "start": 7.0}], cfg, 15.0)  # fmt: skip
    assert not any("merged_from" in e for e in got["entries"])
