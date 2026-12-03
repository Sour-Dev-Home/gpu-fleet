from fleet_segment.align import GOOD, align, norm
from fleet_segment.table import Line
from fleet_segment.transcribe import Segment


def L(event, order, text):
    return Line(event, order, text, None)


def S(t, text, length=2.0):
    return Segment(t, t + length, text)


def test_norm():
    assert norm("  Hold — the GATE, until dawn!! ") == "hold the gate until dawn"


def test_lines_in_order_get_their_times():
    lines = [L("a", 1, "Hold the gate until dawn."), L("a", 2, "The river is rising fast.")]
    segs = [S(10, "hold the gate until dawn"), S(14, "the river is rising fast")]
    got = align(lines, segs)
    assert [(m.line.order, m.start) for m in got] == [(1, 10), (2, 14)]
    assert all(m.score >= GOOD for m in got)


def test_chatter_between_lines_is_skipped():
    lines = [L("a", 1, "Hold the gate until dawn."), L("a", 2, "The river is rising fast.")]
    segs = [
        S(5, "ok"),
        S(10, "hold the gate until dawn"),
        S(12, "music"),
        S(14, "the river is rising fast"),
    ]
    assert [m.start for m in align(lines, segs)] == [10, 14]


def test_a_missing_line_is_left_out():
    lines = [
        L("a", 1, "Hold the gate until dawn."),
        L("a", 2, "Never heard at all."),
        L("a", 3, "The river is rising fast."),
    ]
    segs = [S(10, "hold the gate until dawn"), S(14, "the river is rising fast")]
    assert [m.line.order for m in align(lines, segs)] == [1, 3]


def test_a_line_split_across_segments():
    lines = [L("a", 1, "Hold the gate until dawn, and do not open it for anyone.")]
    segs = [S(10, "hold the gate until dawn", 2.0), S(12.5, "and do not open it for anyone", 2.5)]
    (m,) = align(lines, segs)
    assert (m.start, m.end) == (10, 15.0)


def test_a_repeated_line_goes_to_its_own_scene():
    lines = [
        L("a", 1, "Stay close to me."),
        L("a", 2, "The bridge is out."),
        L("b", 1, "Stay close to me."),
    ]
    segs = [S(10, "stay close to me"), S(13, "the bridge is out"), S(100, "stay close to me")]
    got = align(lines, segs)
    assert [(m.line.event, m.start) for m in got] == [("a", 10), ("a", 13), ("b", 100)]


def test_order_beats_a_better_earlier_match():
    lines = [L("a", 1, "The lantern is lit."), L("a", 2, "Nobody answers the bell.")]
    segs = [
        S(5, "nobody answers the bell"),
        S(10, "the lantern is lit"),
        S(20, "nobody answers the bell"),
    ]
    assert [m.start for m in align(lines, segs)] == [10, 20]
