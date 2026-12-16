from fleet_segment.align import Match
from fleet_segment.borders import (
    Calibration,
    assign_ids,
    map_blank,
    mark_overlaps,
    place,
    place_missing,
)
from fleet_segment.edges import Edges
from fleet_segment.table import Line, Scene

CAL = Calibration(fps=30.0, delay=0.1, fallback=False)


def edges(blacks=(), cuts=()):
    def fn(lo, hi):
        return Edges(
            tuple(b for b in blacks if lo <= b[0] <= hi or lo <= b[1] <= hi),
            tuple(c for c in cuts if lo <= c <= hi),
        )

    return fn


def evt_scene(n=2):
    lines = (Line("e", 1, "x", 60), Line("e", 3, "y", 90), Line("e", 5, "z", 100))[:n]
    return Scene("e", "evt", lines, 150, first_order=1)


def matches(scene, score=0.9):
    # first line heard at 12.1 s, last line ends at 20.0 s
    times = [(12.1, 14.0), (18.0, 20.0), (21.0, 22.0)]
    return [Match(line, a, b, score) for line, (a, b) in zip(scene.lines, times)]


def test_start_is_predicted_then_snapped_and_end_takes_the_fade():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(blacks=[(23.0, 24.0)], cuts=[9.95]))
    # predicted = 12.1 - 60/30 - 0.1 = 10.0; snapped to the cut at 9.95
    assert e["start"] == 9.95
    assert e["end"] == 23.0  # tail = (150-90)/30 = 2 s; window 20.0..26.0; the fade starts at 23.0
    assert e["confidence"] == "high"
    assert "start = first line − 2.10 s (EVT), snapped -0.05 s to a cut" in e["reasons"]
    assert e["explain"]["start"] == {
        "anchor": 12.1,
        "anchor_order": 1,
        "offset": -2.0,
        "delay": 0.1,
        "predicted": 10.0,
        "snapped": 9.95,
        "edge": "cut",
    }
    assert e["explain"]["end"] == {"from": 20.0, "to": 26.0, "edge": "fade", "at": 23.0}


def test_end_prefers_a_fade_over_an_earlier_cut():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(blacks=[(24.0, 25.0)], cuts=[9.95, 22.5]))
    assert e["end"] == 24.0


def test_no_fade_takes_the_first_cut_after_the_tail_and_is_low():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(cuts=[9.95, 21.0, 22.5]))
    assert e["end"] == 22.5  # 21.0 is before the tail ends at 22.0
    assert e["confidence"] == "low"
    assert "end: no fade within 6 s; took the cut at +0.50 s" in e["reasons"]


def test_no_edge_at_all():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges())
    assert (e["start"], e["end"]) == (10.0, 22.0)
    assert e["confidence"] == "low"
    assert "start: no fade or cut within 1 s of the EVT prediction" in e["reasons"]
    assert "end: no fade or cut after the last line" in e["reasons"]


def test_few_lines_aligned_is_low():
    s = evt_scene(3)
    ms = matches(s)
    ms[1] = Match(ms[1].line, ms[1].start, ms[1].end, 0.45)
    ms[2] = Match(ms[2].line, ms[2].start, ms[2].end, 0.45)
    e = place(s, ms, CAL, edges(blacks=[(25.0, 26.0)], cuts=[9.95]))
    assert e["confidence"] == "low"
    assert "only 1 of 3 lines aligned well" in e["reasons"]


def test_failed_calibration_takes_the_last_edge_before_the_first_line():
    s = evt_scene()
    e = place(
        s, matches(s), Calibration(30.0, 0.0, True), edges(blacks=[(23.0, 24.0)], cuts=[5.0, 11.0])
    )
    assert e["start"] == 11.0
    assert e["confidence"] == "low"
    assert "calibration failed: start from the picture only" in e["reasons"]


def test_movie_borders_from_edges_around_its_lines():
    s = Scene("m", "movie", (Line("m", 1, "x", None), Line("m", 2, "y", None)), None)
    ms = [Match(s.lines[0], 50.0, 52.0, 0.9), Match(s.lines[1], 60.0, 62.0, 0.9)]
    e = place(s, ms, CAL, edges(blacks=[(46.0, 48.5), (63.0, 64.0)], cuts=[40.0]))
    assert (e["start"], e["end"]) == (48.5, 63.0)
    assert e["confidence"] == "high"


def test_no_match_returns_none():
    assert place(evt_scene(), [], CAL, edges()) is None


def test_not_found_between_neighbours():
    e = place_missing(evt_scene(), 50.0, 80.0)
    assert (e["start"], e["end"], e["confidence"]) == (50.0, 80.0, "low")
    assert e["reasons"] == ["not found by voice: placed between its neighbours"]


def test_not_found_at_the_chapter_edges_keeps_start_before_end():
    assert (
        place_missing(evt_scene(), 50.0, None)["start"],
        place_missing(evt_scene(), 50.0, None)["end"],
    ) == (50.0, 51.0)
    e = place_missing(evt_scene(), None, None)
    assert 0 <= e["start"] < e["end"]
    e = place_missing(evt_scene(), 80.0, 70.0)  # neighbours overlap
    assert e["start"] < e["end"]


def test_cuts_inside_the_scene_are_listed():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(blacks=[(23.0, 24.0)], cuts=[9.95, 15.0, 30.0]))
    assert e["cuts"] == [15.0]
    assert e["events"] == []


def test_a_cut_into_black_is_not_a_start():
    s = evt_scene()
    # predicted start 10.0; a hard cut from picture to black at 9.9 is where the scene ENDS, not starts
    e = place(s, matches(s), CAL, edges(blacks=[(9.9, 10.6)], cuts=[9.9, 10.6]))
    assert e["start"] == 10.6


def test_mark_overlaps():
    a = {"start": 10.0, "end": 30.0, "confidence": "high", "reasons": []}
    b = {"start": 29.0, "end": 40.0, "confidence": "high", "reasons": []}
    mark_overlaps([a, b])
    assert a["confidence"] == "high"
    assert b["confidence"] == "low"
    assert "overlaps the previous scene by 1.00 s" in b["reasons"]


def test_assign_ids_keeps_known_and_numbers_new_in_story_order():
    ids = assign_ids("ch1", ["e1", "e2", "e3", "e4"], {"e3": "ch1-s002", "e1": "ch1-s001"})
    assert ids == {"e1": "ch1-s001", "e2": "ch1-s003", "e3": "ch1-s002", "e4": "ch1-s004"}


def test_map_blank_takes_the_earliest_event_inside_and_reports_the_rest():
    known = {}
    notes = map_blank(
        [{"scene": "ch1-s001", "start": 273.0, "end": 436.0}],
        {"e4": 290.0, "e5": 400.0, "e7": 800.0},
        known,
    )
    assert known == {"e4": "ch1-s001"}
    assert notes == ["ch1-s001: also contains e5; mapped to e4"]


def test_map_blank_with_nothing_inside():
    known = {}
    notes = map_blank([{"scene": "ch1-s009", "start": 1.0, "end": 2.0}], {"e4": 290.0}, known)
    assert known == {}
    assert notes == ["ch1-s009: no aligned scene inside its borders; not carried over"]


def test_anchor_order_is_reported_when_anchored():
    s = evt_scene()
    e = place(s, matches(s), CAL, edges(cuts=[9.95]))
    assert e["explain"]["start"]["anchor_order"] == 1


def test_first_line_unmatched_but_second_matches_is_not_anchored():
    s = evt_scene()
    ms = matches(s)[1:]  # line order 1 was not heard; order 3 matched at 0.9
    e = place(s, ms, CAL, edges(blacks=[(9.0, 10.0)], cuts=[]))
    assert "first line not heard clearly; start from the picture" in e["reasons"]
    assert "anchor_order" not in e["explain"]["start"]
    assert (
        e["start"] == 10.0
    )  # approach B: the last edge before the first match (18.0 - 10 s window)
    assert e["confidence"] == "low"


def test_low_scored_first_line_is_not_an_anchor():
    s = evt_scene()
    ms = matches(s)
    ms[0] = Match(ms[0].line, ms[0].start, ms[0].end, 0.3)
    e = place(s, ms, CAL, edges(cuts=[9.95]))
    assert "first line not heard clearly; start from the picture" in e["reasons"]


def test_unvoiced_first_box_means_no_anchor():
    # the table's first box (order 1) is silent, so the voiced lines start at order 3
    s = Scene("e", "evt", (Line("e", 3, "y", 90), Line("e", 5, "z", 100)), 150, first_order=1)
    ms = [Match(s.lines[0], 12.1, 14.0, 0.9), Match(s.lines[1], 18.0, 20.0, 0.9)]
    e = place(s, ms, CAL, edges(blacks=[(23.0, 24.0)], cuts=[11.0]))
    assert "first line not heard clearly; start from the picture" in e["reasons"]
    assert e["start"] == 11.0


def test_assign_ids_counts_blank_confirmed_ids_as_taken():
    ids = assign_ids("ch1", ["e1", "e2"], {"e1": "ch1-s002"}, taken=["ch1-s005"])
    assert ids == {"e1": "ch1-s002", "e2": "ch1-s006"}


def test_map_blank_prefers_an_evt_event_over_an_earlier_movie():
    known = {}
    notes = map_blank(
        [{"scene": "ch1-s001", "start": 273.0, "end": 436.0}],
        {"m1": 280.0, "e5": 400.0},
        known,
        evt=frozenset({"e5"}),
    )
    assert known == {"e5": "ch1-s001"}
    assert notes == ["ch1-s001: also contains m1; mapped to e5"]


def test_a_scene_without_event_timing_starts_from_the_picture_and_says_why():
    s = Scene("e", "evt", (Line("e", 1, "x", None), Line("e", 2, "y", None)), None, first_order=1)
    found = [Match(line, 12.0 + i, 13.0 + i, 1.0, "x") for i, line in enumerate(s.lines)]
    e = place(s, found, CAL, edges(cuts=[5.0, 11.0]))
    assert (e["start"], e["confidence"]) == (11.0, "low")
    assert "no event timing: start from the picture" in e["reasons"]
    assert not any("not heard" in r for r in e["reasons"])  # it was heard: that is not the reason


def test_map_blank_never_maps_a_leftover_scene():
    known = {}
    notes = map_blank(
        [{"scene": "ch1-x001", "start": 0, "end": 10, "leftover": True}], {"e1": 5.0}, known
    )
    assert known == {}
    assert notes == []


def test_an_x_id_does_not_move_the_s_counter():
    ids = assign_ids("ch1", ["e1"], {}, ["ch1-x001"])
    assert ids == {"e1": "ch1-s001"}
