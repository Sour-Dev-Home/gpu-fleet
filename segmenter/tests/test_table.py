import pytest
from fleet_segment.table import SegmentError, chapter_prefix, load_chapter, write_atomic


def test_chapter_prefix():
    assert chapter_prefix("ch1") == "e01_"
    assert chapter_prefix("ch12") == "e12_"
    with pytest.raises(SegmentError, match="ch1"):
        chapter_prefix("one")


def test_loads_chapter_scenes_in_table_order(make_table):
    scenes = load_chapter(make_table(), "ch1")
    assert [s.event for s in scenes] == ["e01_001_001", "e01_004_001"]
    assert [s.kind for s in scenes] == ["movie", "evt"]


def test_movie_lines_all_kept_evt_lines_only_voiced(make_table):
    movie, evt = load_chapter(make_table(), "ch1")
    assert [line.order for line in movie.lines] == [1, 2]
    assert [line.order for line in evt.lines] == [
        1,
        3,
    ]  # order 2 has no voice: not heard, not aligned
    assert [line.frame for line in evt.lines] == [60, 90]
    assert movie.lines[0].frame is None


def test_last_frame_is_the_end_of_the_last_evt_command(make_table):
    movie, evt = load_chapter(make_table(), "ch1")
    assert evt.last_frame == 150
    assert movie.last_frame is None


def test_missing_file_names_it(tmp_path):
    (tmp_path / "t").mkdir()
    with pytest.raises(SegmentError, match="script-table.jsonl"):
        load_chapter(tmp_path / "t", "ch1")


def test_bad_json_line_names_the_line(make_table):
    d = make_table()
    (d / "script-table.jsonl").write_text('{"scene": "e01_001_001"}\nnot json\n', encoding="utf-8")
    with pytest.raises(SegmentError, match="line 2"):
        load_chapter(d, "ch1")


def test_no_scenes_for_the_chapter(make_table):
    with pytest.raises(SegmentError, match="ch3"):
        load_chapter(make_table(), "ch3")


def test_write_atomic_leaves_no_temp_file(tmp_path):
    out = tmp_path / "a" / "x.json"
    write_atomic(out, "{}")
    assert out.read_text(encoding="utf-8") == "{}"
    assert [p.name for p in out.parent.iterdir()] == ["x.json"]


def test_write_atomic_uses_lf_line_endings(tmp_path):
    out = tmp_path / "a.json"
    write_atomic(out, "a\nb\n")
    assert out.read_bytes() == b"a\nb\n"


def _script_only(order, voice):
    return {
        "scene": "e01_006_001",
        "order": order,
        "source": "msg-only",
        "startFrame": None,
        "text": f"Invented line {order}.",
        "voice": voice,
    }


def test_a_script_only_scene_is_an_in_engine_scene_without_timing(make_table):
    from conftest import ROWS

    rows = [*ROWS, _script_only(1, None), _script_only(2, "v9")]
    scene = load_chapter(make_table(rows), "ch1")[-1]
    assert (scene.event, scene.kind, scene.last_frame) == ("e01_006_001", "evt", None)
    assert [(line.order, line.frame) for line in scene.lines] == [(2, None)]  # only voiced lines


def test_an_unknown_source_is_refused(make_table):
    row = {**_script_only(1, "v9"), "source": "comic"}
    with pytest.raises(SegmentError, match="comic"):
        load_chapter(make_table([row]), "ch1")


def test_first_order_is_the_lowest_order_of_all_evt_lines_voiced_or_not(make_table):
    from conftest import ROWS

    rows = [dict(r) for r in ROWS]
    for r in rows:
        if r["scene"] == "e01_004_001" and r["order"] == 1:
            r["voice"] = None  # the opening box is silent: dropped from lines, still the anchor
    movie, evt = load_chapter(make_table(rows), "ch1")
    assert [line.order for line in evt.lines] == [3]
    assert evt.first_order == 1
    assert movie.first_order is None
