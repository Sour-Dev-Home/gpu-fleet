"""ADR 0115: a movie cue sits at its shot (or at the end of the line speaking over it), one cue per moment, and it
carries shot_at and silence_after instead of room, gap and fits_chars. Invented data only. The same cases run against
fleet_review in review/tests/test_pass2rules_cue_time.py."""

import pytest
from fleet_worker.pass2 import config, skeleton

CFG = config.defaults()


def line(order: int, t: float, end: float) -> dict:
    return {
        "event": "d",
        "order": order,
        "t": t,
        "end": end,
        "score": 0.9,
        "label": "a",
        "occurrence": order,
    }


LINES = [line(1, 2.0, 5.0), line(2, 6.0, 9.0), line(3, 20.0, 22.0), line(4, 23.5, 26.0)]
STARTS = {1: 3.0, 2: 7.0, 3: 21.0, 4: 25.0, 5: 10.0, 6: 30.0}
# what v7 gave `at` for the same entries (the first shot's start, or the end of the line it follows)
V7_AT = {"silent:1": 5.0, "silent:2": 9.0, "silent:3": 22.0, "silent:4": 26.0, "silent:5": 30.0}


def movie(lines=LINES, starts=STARTS, start=0.0, end=40.0, cfg=CFG, kind="movie") -> list[dict]:
    shots = [{"shot": n, "start": start + s} for n, s in starts.items()]
    shifted = [{**x, "t": x["t"] + start, "end": x["end"] + start} for x in lines]
    got = skeleton.build_skeleton(kind, start, start + end, shifted, [], shots, cfg, 15.0)
    return [e for e in got["entries"] if e["type"] == "silent"]


def test_the_default_config_does_not_merge_cues():
    assert CFG["cue_min_chars"] == 0


def test_every_movie_cue_has_its_own_moment_and_none_is_merged():
    got = movie()
    assert [e["shots"] for e in got] == [[1], [2, 5], [3], [4], [6]]
    assert not any("merged_from" in e for e in got)


def test_at_is_the_shot_start_in_silence_and_the_end_of_the_line_speaking_over_it():
    got = {e["id"]: e for e in movie()}
    # shot 1 starts at 3.0 inside a line that ends at 5.0; shot 6 starts at 30.0 in silence
    assert got["silent:1"]["shot_at"] == 3.0 and got["silent:1"]["at"] == 5.0
    assert got["silent:2"]["shot_at"] == 7.0 and got["silent:2"]["at"] == 9.0
    assert got["silent:5"]["shot_at"] == 30.0 and got["silent:5"]["at"] == 30.0


def test_a_shot_that_starts_in_a_long_gap_is_cued_at_its_start():
    lines = [line(1, 2.0, 5.0), line(2, 20.0, 22.0)]
    got = movie(lines, {1: 3.0, 2: 8.0})
    assert [(e["shot_at"], e["at"]) for e in got] == [(3.0, 5.0), (8.0, 8.0)]


def test_a_shot_that_starts_in_a_short_gap_is_cued_at_its_start_not_at_the_line_end():
    got = movie([line(1, 2.0, 5.0), line(2, 9.0, 11.0)], {1: 6.5})
    assert [(e["shot_at"], e["at"]) for e in got] == [(6.5, 6.5)]


def test_at_is_never_mid_line():
    got = movie()
    for e in got:
        assert not any(x["t"] <= e["at"] < x["end"] for x in LINES), e["id"]


def test_at_is_never_later_than_v7_and_never_in_a_later_shot_than_the_entry_describes():
    got = movie()
    for e in got:
        assert e["at"] <= V7_AT[e["id"]], e["id"]
        playing = max((s, n) for n, s in STARTS.items() if s <= e["at"])[1]
        assert playing <= max(e["shots"]), e["id"]


def test_a_shot_that_starts_as_a_line_starts_is_in_speech_and_one_that_starts_as_it_ends_is_not():
    lines = [line(1, 2.0, 5.0), line(2, 20.0, 22.0)]
    got = movie(lines, {1: 20.0, 2: 5.0, 3: 30.0})
    assert [(e["shot_at"], e["at"]) for e in got] == [(5.0, 5.0), (20.0, 22.0), (30.0, 30.0)]


def test_overlapping_lines_are_one_stretch_of_speech():
    lines = [line(1, 2.0, 6.0), line(2, 5.0, 9.0)]
    (e,) = movie(lines, {1: 3.0})
    assert e["shot_at"] == 3.0 and e["at"] == 9.0


def test_silence_after_runs_to_the_next_line_or_to_the_end_of_the_movie():
    got = {e["id"]: e for e in movie()}
    assert got["silent:1"]["silence_after"] == 1.0  # 5.0 to the line at 6.0
    assert got["silent:3"]["silence_after"] == 1.5  # 22.0 to the line at 23.5
    assert got["silent:5"]["silence_after"] == 10.0  # 30.0 to the end at 40.0, nothing follows


def test_times_are_seconds_from_the_scene_start_in_two_decimals():
    got = movie(start=100.0)
    assert [e["shot_at"] for e in got] == [3.0, 7.0, 21.0, 25.0, 30.0]
    assert [e["at"] for e in got] == [5.0, 9.0, 22.0, 26.0, 30.0]
    (e,) = movie([line(1, 0.0, 1.0)], {1: 3.337}, end=10.0)
    assert e["shot_at"] == 3.34 and e["silence_after"] == 6.66


def test_an_opening_stretch_cue_is_cued_at_its_shot():
    (e,) = movie([line(1, 20.0, 22.0)], {1: 1.5})
    assert e["shot_at"] == 1.5 and e["at"] == 1.5 and e["silence_after"] == 18.5


def test_a_movie_cue_no_longer_carries_the_gap_or_the_room():
    for e in movie():
        assert not {"gap", "room", "fits_chars"} & set(e), e["id"]


def test_an_in_engine_scene_keeps_its_timing_and_its_room():
    got = movie(kind="evt")
    assert got
    for e in got:
        assert {"offset", "room", "fits_chars"} <= set(e) and not {
            "shot_at",
            "silence_after",
            "at",
        } & set(e)


@pytest.mark.parametrize("min_chars", [25])
def test_a_non_zero_minimum_still_merges_movie_cues(min_chars):
    got = movie(cfg={**CFG, "cue_min_chars": min_chars})
    assert len(got) < 5 and any("merged_from" in e for e in got)
    assert not {"gap", "room", "fits_chars"} & {k for e in got for k in e}


def built(lines, starts, end=40.0):
    shots = [{"shot": n, "start": s} for n, s in starts.items()]
    return skeleton.build_skeleton("movie", 0.0, end, lines, [], shots, CFG, 15.0)


def test_overlapping_speech_never_pushes_a_cue_into_a_later_shot():
    # shot 2 starts at 12 inside line 1 (10-15), line 2 (14-20) overlaps it, and shot 3 starts at 17
    lines = [line(1, 10.0, 15.0), line(2, 14.0, 20.0), line(3, 30.0, 32.0)]
    got = built(lines, {1: 0.0, 2: 12.0, 3: 17.0})
    cues = {e["shots"][0]: e for e in got["entries"] if e["type"] == "silent"}
    assert (cues[2]["shot_at"], cues[2]["at"], cues[2]["silence_after"]) == (12.0, 15.0, 0.0)
    assert cues[2]["at"] <= 17.0  # the start of the shot after its last shot
    assert (cues[3]["shot_at"], cues[3]["at"]) == (
        17.0,
        20.0,
    )  # the last shot has no later one to land in
    assert [f["flag"] for f in got["flags"]] == ["cue-over-speech"]
    assert got["flags"][0]["reasons"][0].startswith(cues[2]["id"] + " ")


def test_a_line_that_outlasts_the_next_shot_puts_the_cue_at_that_shot_not_after_it():
    assert skeleton.cue_time(12.0, [(0.0, 30.0)], 40.0, 20.0) == (20.0, 0.0, True)
    assert skeleton.cue_time(12.0, [(0.0, 30.0), (10.0, 15.0)], 40.0, 20.0) == (
        15.0,
        0.0,
        True,
    )  # the shorter line's end
    assert skeleton.cue_time(12.0, [(0.0, 30.0)], 40.0, 30.0) == (
        30.0,
        10.0,
        False,
    )  # a limit at the silence is fine
    assert skeleton.cue_time(12.0, [(0.0, 30.0)], 40.0) == (
        30.0,
        10.0,
        False,
    )  # no later shot: nothing to land in


@pytest.mark.parametrize("shots", [{1: 1.0, 2: 12.0, 3: 17.0}, {1: 3.0, 2: 7.0, 3: 21.0, 4: 25.0}])
def test_no_cue_is_ever_in_a_later_shot_than_its_own(shots):
    lines = [line(1, 2.0, 9.0), line(2, 6.0, 12.0), line(3, 11.0, 24.0), line(4, 23.0, 26.0)]
    got = built(lines, shots)
    order = sorted(shots.values())
    for e in got["entries"]:
        if e["type"] != "silent":
            continue
        later = [v for v in order if v > max(shots[s] for s in e["shots"])]
        assert e["at"] <= min(later, default=40.0)


def test_a_cue_in_plain_silence_has_no_flag():
    assert built(LINES, STARTS)["flags"] == []
