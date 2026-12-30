import json

import pytest
from fleet_segment.align import Match
from fleet_segment.calibrate import Sample, fit, samples_from
from fleet_segment.table import Line, SegmentError


def synth(fps, delay, frames, starts):
    return [
        Sample(f"s{i}", start + f / fps + delay, f, start)
        for i, (f, start) in enumerate(zip(frames, starts))
    ]


@pytest.mark.parametrize("fps", [30.0, 60.0])
def test_recovers_fps_and_delay(fps):
    cal, res, notes = fit(synth(fps, 0.2, [60, 150], [100.0, 500.0]))
    assert (cal.fps, cal.delay, cal.fallback) == (fps, 0.2, False)
    assert all(abs(v) < 0.001 for v in res.values())
    assert notes == []


def test_one_sample_picks_the_smaller_delay_and_says_so():
    cal, _, notes = fit(synth(30.0, 0.1, [75], [779.0]))
    assert cal.fps == 30.0 and cal.delay == 0.1
    assert notes == [
        "one sample cannot test the frame rate; chose the one with the smaller voice delay"
    ]


def test_large_residual_falls_back():
    # |delay| stays under MAX_DELAY, so only the residual clause can trip the fallback
    samples = [Sample("a", 100.2, 6, 100.0), Sample("b", 502.0, 6, 500.0)]
    cal, res, _ = fit(samples)
    assert cal.fallback is True
    assert abs(cal.delay) <= 1.0
    assert max(abs(v) for v in res.values()) > 0.5


def test_median_delay_resists_one_bad_scene_and_names_it():
    good = synth(30.0, 0.1, [30, 60], [100.0, 200.0])
    bad = Sample("e01_007_001", 300.0 + 90 / 30.0 + 0.1 + 0.6, 90, 300.0)
    samples = [*good, bad]
    cal, res, notes = fit(samples)
    assert cal.delay == 0.10
    assert abs(res["e01_007_001"] - 0.6) < 0.01
    assert cal.fallback is True
    assert notes == ["calibration falls back: worst residual 0.60 s at e01_007_001"]


def test_implausible_delay_falls_back():
    cal, _, _ = fit(synth(30.0, 3.0, [60, 150], [100.0, 500.0]))
    assert cal.fallback is True


def test_no_samples():
    with pytest.raises(SegmentError, match="confirm"):
        fit([])


def test_samples_anchor_on_the_scenes_first_text_box():
    line1, line2 = Line("e7", 1, "x", 75), Line("e7", 2, "y", 120)
    ms = {"e7": [Match(line1, 781.0, 783.0, 0.9), Match(line2, 785.0, 786.0, 0.9)]}
    confirmed = [
        {"scene": "ch1-s002", "event": "e7", "start": 779.333, "end": 841.584},
        {"scene": "ch1-s001", "event": "", "start": 273.0, "end": 436.0},
    ]
    got = samples_from(confirmed, {"ch1-s002": "e7"}, ms, {"e7": 1})
    assert got == [Sample("ch1-s002", 781.0, 75, 779.333)]


def test_samples_skip_a_scene_whose_first_box_was_not_heard_clearly():
    line1, line2 = Line("e7", 1, "x", 75), Line("e7", 2, "y", 120)
    ms = {"e7": [Match(line1, 781.0, 783.0, 0.5), Match(line2, 785.0, 786.0, 0.9)]}
    confirmed = [{"scene": "ch1-s002", "event": "e7", "start": 779.333, "end": 841.584}]
    assert samples_from(confirmed, {}, ms, {"e7": 1}) == []
    # an unvoiced first box (order 1 is not in the voiced lines) also disqualifies the scene
    ms = {"e7": [Match(line2, 785.0, 786.0, 0.9)]}
    assert samples_from(confirmed, {}, ms, {"e7": 1}) == []


def test_a_confirmed_movie_never_anchors_the_evt_offset():
    confirmed = [{"scene": "ch1-s001", "event": "m01", "kind": "movie", "start": 10.0, "end": 40.0}]
    match = Match(Line("m01", 1, "x", 0), 12.0, 13.0, 0.99)
    assert samples_from(confirmed, {}, {"m01": [match]}, {"m01": 1}) == []


def test_fit_returns_plain_types_when_the_transcriber_gives_numpy_floats():
    """The real transcriber's times are numpy floats; calibration.json must still serialise (a chapter 1
    run crashed with 'Object of type bool is not JSON serializable')."""
    np = pytest.importorskip("numpy")
    samples = [
        Sample(f"s{i}", np.float64(100.0 * i + 0.2 + 6 / 30.0), 6, 100.0 * i) for i in range(1, 4)
    ]
    cal, residuals, _ = fit(samples)
    assert type(cal.fallback) is bool
    assert type(cal.delay) is float and type(cal.fps) is float
    assert all(type(v) is float for v in residuals.values())
    json.dumps({"fallback": cal.fallback, "delay": cal.delay, "residuals": residuals})


def test_a_confirmed_place_far_from_where_the_line_aligned_is_no_sample():
    """ADR 0153: a moved scene plays out of story order, so its line aligns at the old place."""
    ms = {"e7": [Match(Line("e7", 1, "x", 75), 781.0, 783.0, 0.9)]}
    confirmed = [{"scene": "ch1-m001", "event": "e7", "start": 3000.0, "end": 3060.0}]
    assert samples_from(confirmed, {}, ms, {"e7": 1}) == []


def test_samples_from_takes_none_from_a_leftover_scene():
    line = Line("e1", 1, "x", 75)
    match = Match(line, 781.0, 783.0, 0.9)
    confirmed = [{"scene": "ch1-x001", "kind": "leftover", "start": 10.0, "end": 20.0}]
    out = samples_from(confirmed, {"ch1-x001": "e1"}, {"e1": [match]}, {"e1": 1})
    assert out == []
