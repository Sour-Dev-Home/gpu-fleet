import difflib
import random

from fleet_segment.align import FLOOR, GOOD, MAX_SPAN, Match, align, norm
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


def test_a_match_keeps_the_heard_text_of_the_segments_it_spans():
    # heard.json (ADR 0051): the transcript's own words for the 1-3 segments a line took, joined
    lines = [L("a", 1, "Hold the gate until dawn.")]
    segs = [S(10, " Hold the gate,"), S(12, "until dawn. ")]
    (m,) = align(lines, segs)
    assert (m.start, m.end, m.heard) == (10, 14, "Hold the gate, until dawn.")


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


def _reference_score(a, b):
    # the straightforward scorer the fast path must agree with
    m = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if m.real_quick_ratio() < FLOOR or m.quick_ratio() < FLOOR:
        return 0.0
    return m.ratio()


def _reference_align(lines, segments):
    n, m = len(lines), len(segments)
    want = [norm(x.text) for x in lines]
    heard = [norm(s.text) for s in segments]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [[0] * (m + 1) for _ in range(n + 1)]
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(m + 1):
            b, s, sc = best[i - 1][j], 0, 0.0
            if j and best[i][j - 1] > b:
                b, s = best[i][j - 1], -1
            for w in range(1, min(MAX_SPAN, j) + 1):
                r = _reference_score(want[i - 1], " ".join(heard[j - w : j]))
                if r >= FLOOR and best[i - 1][j - w] + r > b:
                    b, s, sc = best[i - 1][j - w] + r, w, r
            best[i][j], step[i][j], score[i][j] = b, s, sc
    out = []
    i, j = n, m
    while i > 0:
        s = step[i][j]
        if s == 0:
            i -= 1
        elif s == -1:
            j -= 1
        else:
            out.append(
                Match(
                    lines[i - 1],
                    segments[j - s].start,
                    segments[j - 1].end,
                    round(score[i][j], 3),
                    " ".join(seg.text.strip() for seg in segments[j - s : j]),
                )
            )
            i, j = i - 1, j - s
    out.reverse()
    return out


def test_fast_path_matches_the_reference_on_a_synthetic_chapter():
    rng = random.Random(7)
    vocab = [
        "hold", "gate", "dawn", "river", "rising", "fast", "lantern", "bell", "answer", "stay",
        "close", "bridge", "out", "the", "a", "of", "to", "and", "it", "is",
    ]  # fmt: skip
    lines = [
        L("a", k + 1, " ".join(rng.choice(vocab) for _ in range(rng.randint(4, 9))) + ".")
        for k in range(40)
    ]
    segs, t, nxt = [], 0.0, 0
    for _ in range(400):
        if nxt < len(lines) and rng.random() < 0.1:
            words = norm(lines[nxt].text).split()
            text = " ".join(words[: rng.randint(2, len(words))])
            nxt += 1
        else:
            text = " ".join(rng.choice(vocab) for _ in range(rng.randint(1, 5)))
        segs.append(S(t, text, 1.5))
        t += 2.0
    assert align(lines, segs) == _reference_align(lines, segs)


def test_a_weak_pairing_below_the_floor_is_no_match():
    # "the rain stopped at noon" scores 0.375 against the line: above 0, below FLOOR
    lines = [L("a", 1, "Hold the gate until dawn.")]
    segs = [S(10, "the rain stopped at noon")]
    assert align(lines, segs) == []
