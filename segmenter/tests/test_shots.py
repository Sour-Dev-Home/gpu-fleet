from pathlib import Path

import pytest
from fleet_segment.shots import (
    MAX_PIECE,
    OVERLAP,
    Row,
    format_manifest,
    parse_manifest,
    pieces,
    plan_rows,
    same_window,
    spans,
    window,
)
from fleet_segment.table import SegmentError

GOLDEN = Path(__file__).parent / "golden" / "manifest.tsv"
SHAS = [
    "20a8b134f1266dc7ad0158f7205817ff07eb5f09ec74f67e7c0f65bc63e2e875",
    "88a1380467f4856c86dfb5859c330e47b333d47faf1fef9f7338556423645e46",
    "9d573bf6744be3c38ea8a964b428d69e80510eede9be6891fd2287c24f86dd03",
]


def golden_rows() -> list[Row]:
    planned = plan_rows([(10.0, 14.5), (14.5, 45.5)])
    return [
        Row(r.shot, r.piece, r.start, r.length, f"shots/{sha}.mp4", sha)
        for r, sha in zip(planned, SHAS, strict=True)
    ]


def test_spans_split_the_window_at_cuts_inside_it():
    assert spans(10.0, 20.0, [15.0, 12.0, 25.0, 5.0], 30.0) == [
        (10.0, 12.0),
        (12.0, 15.0),
        (15.0, 20.0),
    ]


def test_a_cut_on_the_window_edge_is_not_a_shot():
    assert spans(10.0, 20.0, [10.0, 20.0], 30.0) == [(10.0, 20.0)]


def test_a_sub_frame_span_joins_the_shot_before():
    # 12.0-12.02 is shorter than 1/30 s: it joins 10-12, so the shot before ends at 12.02
    assert spans(10.0, 20.0, [12.0, 12.02], 30.0) == [(10.0, 12.02), (12.02, 20.0)]


def test_a_sub_frame_first_span_joins_the_next():
    # nothing comes before the first span, so its cut is dropped and it joins the next shot
    assert spans(10.0, 20.0, [10.01, 14.0], 30.0) == [(10.0, 14.0), (14.0, 20.0)]


def test_a_sub_frame_last_span_joins_the_shot_before():
    assert spans(10.0, 20.0, [15.0, 19.99], 30.0) == [(10.0, 15.0), (15.0, 20.0)]


def test_a_span_of_exactly_one_frame_is_kept():
    # scdet times are rounded to the ms: one frame at 30 fps reads 0.033 s, not 0.0333...
    assert spans(10.0, 20.0, [12.0, 12.033], 30.0) == [(10.0, 12.0), (12.0, 12.033), (12.033, 20.0)]


@pytest.mark.parametrize(
    ("start", "end", "fps"), [(10.0, 10.0, 30.0), (10.0, 10.01, 30.0), (10.0, 20.0, 0.0)]
)
def test_an_empty_window_or_a_bad_frame_rate_is_refused(start, end, fps):
    with pytest.raises(SegmentError):
        spans(start, end, [], fps)


def test_pieces_a_shot_of_30_s_is_one_piece():
    assert MAX_PIECE == 30.0 and OVERLAP == 1.0
    assert pieces(100.0, 130.0) == [(100.0, 30.0)]


def test_pieces_a_shot_over_30_s_overlaps_by_1_s():
    assert pieces(14.5, 45.5) == [(14.5, 30.0), (43.5, 2.0)]


def test_pieces_a_long_shot_has_at_most_30_s_per_piece():
    assert pieces(0.0, 59.5) == [(0.0, 30.0), (29.0, 30.0), (58.0, 1.5)]


def test_rows_number_shots_and_pieces_from_1():
    rows = plan_rows([(10.0, 14.5), (14.5, 45.5)])
    assert [(r.shot, r.piece, r.start, r.length) for r in rows] == [
        (1, 1, 10.0, 4.5),
        (2, 1, 14.5, 30.0),
        (2, 2, 43.5, 2.0),
    ]


def test_the_manifest_text_is_the_golden_file():
    assert format_manifest(golden_rows()) == GOLDEN.read_text(encoding="utf-8")


def test_the_manifest_round_trips():
    assert parse_manifest(format_manifest(golden_rows())) == golden_rows()


@pytest.mark.parametrize(
    "text",
    [
        "shot\tstart\tlength\tsha256\tfile\n001\t1.000\t2.000\tx\ty\n",  # the hand-cut header
        "shot\tpiece\tstart\tlength\tfile\tsha256\n",  # no rows
        "shot\tpiece\tstart\tlength\tfile\tsha256\n000\t1\t1.000\t2.000\tshots/"
        + SHAS[0]
        + ".mp4\t"
        + SHAS[0]
        + "\n",  # shot 0
        "shot\tpiece\tstart\tlength\tfile\tsha256\n001\t1\t1.000\t2.000\t../x.mp4\t"
        + SHAS[0]
        + "\n",
        "shot\tpiece\tstart\tlength\tfile\tsha256\n001\t1\tnan\t2.000\tshots/"
        + SHAS[0]
        + ".mp4\t"
        + SHAS[0]
        + "\n",
    ],
)
def test_a_manifest_this_tool_did_not_write_is_refused(text):
    with pytest.raises(SegmentError):
        parse_manifest(text)


def moved(i: int, **over) -> list[Row]:
    rows = golden_rows()
    rows[i] = Row(**{**rows[i].__dict__, **over})
    return rows


@pytest.mark.parametrize(
    ("rows", "words"),
    [
        (golden_rows() + golden_rows()[2:], "line 5 repeats shot 2 piece 2"),
        ([golden_rows()[i] for i in (0, 2, 1)], "line 3 is out of order"),
        ([golden_rows()[i] for i in (1, 2, 0)], "line 2 is out of order"),
        (moved(1, shot=3), "line 3 is out of order"),  # a shot number skipped
        (moved(2, piece=3), "line 4 is out of order"),  # a piece number skipped
        (moved(0, start=-1.0, length=15.5), "line 2 starts before 0"),
        (moved(1, start=14.6, length=29.9), "line 3 leaves a gap or an overlap"),  # 0.1 s gap
        (moved(1, start=14.4, length=30.1), "line 3 leaves a gap or an overlap"),  # 0.1 s overlap
        (moved(1, start=14.502, length=29.998), "line 3 leaves a gap or an overlap"),  # 2 ms
        (moved(2, start=43.0, length=2.5), "line 4 leaves a gap or an overlap"),  # 1.5 s overlap
        (moved(2, start=44.5, length=1.0), "line 4 leaves a gap or an overlap"),  # pieces abut
    ],
)
def test_rows_that_do_not_tile_the_window_in_order_are_refused(rows, words):
    with pytest.raises(SegmentError, match=words) as e:
        parse_manifest(format_manifest(rows))
    assert "\n" not in str(e.value)


def test_rows_within_the_rounding_still_tile():
    rows = moved(1, start=14.501, length=29.999)  # 1 ms: the writer rounds to the millisecond
    assert parse_manifest(format_manifest(rows)) == rows
    # 10.0 + 0.1 is 10.1 plus a binary float error, so 10.101 is 1 ms and a hair away
    a = Row(1, 1, 10.0, 0.1, f"shots/{SHAS[0]}.mp4", SHAS[0])
    b = Row(2, 1, 10.101, 1.0, f"shots/{SHAS[1]}.mp4", SHAS[1])
    assert parse_manifest(format_manifest([a, b])) == [a, b]


def test_the_manifest_records_its_window():
    rows = golden_rows()
    assert window(rows) == (10.0, 45.5)
    assert same_window(rows, 10.0005, 45.501)
    assert not same_window(rows, 10.0, 46.0)
    assert not same_window(rows, 9.0, 45.5)
