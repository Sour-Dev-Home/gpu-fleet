from fleet_worker.pass2 import bundle, cast
from pass2_fixtures import make_chapter


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def test_one_entry_per_speaker_with_a_timed_line_in_order_of_first_line(tmp_path):
    got = cast.cast(_ch(tmp_path), tmp_path / "data", 12)
    assert [c["speaker"] for c in got] == ["Ilse", "Bram"]
    assert got[0]["first"] == {"scene": "ch1-s002", "shot": 2}  # t 2.0 is shot 2's start
    assert got[1]["candidates"] == [
        {"scene": "ch1-s002", "shot": 5, "line": "demo_002:4", "t": 11.0}
    ]


def test_a_line_across_a_cut_adds_the_shot_it_ends_in(tmp_path):
    ch = _ch(tmp_path)
    ch.lines[0]["end"] = 105.0  # 2.0-5.0 crosses shot 3's start (4.0)
    got = cast.cast(ch, tmp_path / "data", 12)
    assert [c["shot"] for c in got[0]["candidates"]] == [2, 3]


def test_a_line_ending_exactly_on_a_cut_or_with_no_length_adds_no_other_shot(tmp_path):
    ch = _ch(tmp_path)
    ch.lines[0]["end"] = 104.0  # 2.0-4.0 ends where shot 3 starts: shot 3 is not heard
    assert [c["shot"] for c in cast.cast(ch, tmp_path / "data", 12)[0]["candidates"]] == [2]
    ch.lines[0]["end"] = 102.0  # zero length at shot 2's start: shot 1 is not added either
    assert [c["shot"] for c in cast.cast(ch, tmp_path / "data", 12)[0]["candidates"]] == [2]


def test_a_speaker_missing_from_names_makes_no_entry(tmp_path):
    ch = _ch(tmp_path)
    ch.rows[0]["speakerName"] = "Stranger"
    assert [c["speaker"] for c in cast.cast(ch, tmp_path / "data", 12)] == ["Bram"]


def test_a_line_without_a_speaker_or_outside_the_shots_makes_no_candidate(tmp_path):
    ch = _ch(tmp_path)
    ch.rows[0]["speakerName"] = None  # narration
    ch.lines[1]["t"], ch.lines[1]["end"] = 99.0, 99.5  # before the first shot
    assert cast.cast(ch, tmp_path / "data", 12) == []


def test_two_lines_in_one_shot_give_one_candidate(tmp_path):
    ch = _ch(tmp_path)
    ch.lines.append({**ch.lines[0], "order": 5, "t": 102.5, "end": 103.0})
    ch.rows.append({**ch.rows[0], "order": 5})
    got = cast.cast(ch, tmp_path / "data", 12)
    assert [c["shot"] for c in got[0]["candidates"]] == [2]


def test_candidates_spread_over_scenes_before_a_second_from_one_scene():
    picks = cast.spread(
        [{"scene": "a", "shot": 1, "t": 1.0}, {"scene": "a", "shot": 2, "t": 2.0},
         {"scene": "a", "shot": 3, "t": 3.0}, {"scene": "b", "shot": 1, "t": 1.0}],
        ["a", "b"], 2,
    )  # fmt: skip
    assert [(p["scene"], p["shot"]) for p in picks] == [("a", 1), ("b", 1)]
