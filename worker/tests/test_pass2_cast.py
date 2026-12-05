import pytest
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


def _two_scenes(tmp_path):
    """The invented chapter plus a second scene (ch1-s003, event demo_003, a movie with no EVT) where Ilse and Bram
    speak again, 100 s later."""
    import shutil

    ch = _ch(tmp_path)
    data = tmp_path / "data"
    shutil.copytree(data / "ch1-s002", data / "ch1-s003")
    lines = (data / "ch1-s002" / "manifest.tsv").read_text(encoding="utf-8").splitlines()
    out = [lines[0]]
    for row in lines[1:]:
        f = row.split("\t")
        f[2] = f"{float(f[2]) + 100:.3f}"
        out.append("\t".join(f))
    (data / "ch1-s003" / "manifest.tsv").write_text("\n".join(out) + "\n", encoding="utf-8")
    ch.scenes.append(
        {"scene": "ch1-s003", "event": "demo_003", "kind": "movie", "start": 200.0, "end": 215.0}
    )
    for order, t in ((3, 202.0), (4, 211.0)):
        ch.lines.append(
            {"scene": "ch1-s003", "event": "demo_003", "order": order, "t": t, "end": t + 1}
        )
    ch.rows.append({**ch.rows[0], "scene": "demo_003", "order": 3})
    ch.rows.append({**ch.rows[1], "scene": "demo_003", "order": 4})
    return ch


def _stage(*resources):
    from evt_fixtures import PERSON, build_evt
    from fleet_worker.pass2 import evt

    return evt.parse(build_evt([(i + 1, PERSON, r) for i, r in enumerate(resources)], []))


def test_a_speaker_not_on_stage_in_a_scene_with_an_evt_loses_that_scenes_candidates(tmp_path):
    ch = _two_scenes(tmp_path)
    got = {
        c["speaker"]: c for c in cast.cast(ch, tmp_path / "data", 12, {"ch1-s002": _stage(7)})
    }  # Ilse only
    assert [(c["scene"], c["shot"]) for c in got["Bram"]["candidates"]] == [("ch1-s003", 5)]
    assert [c["scene"] for c in got["Ilse"]["candidates"]] == [
        "ch1-s002",
        "ch1-s003",
    ]  # a movie is unchanged
    assert got["Bram"]["first"]["scene"] == "ch1-s003"


def test_scenes_without_an_evt_and_speakers_without_an_id_are_unchanged(tmp_path):
    ch = _two_scenes(tmp_path)
    plain = cast.cast(ch, tmp_path / "data", 12)
    assert cast.cast(ch, tmp_path / "data", 12, {}) == plain
    for r in ch.rows:
        r.pop("speakerId", None)
    assert cast.cast(ch, tmp_path / "data", 12, {"ch1-s002": _stage(7)}) == plain


def test_a_speaker_the_evts_would_remove_everywhere_is_kept_with_their_candidates(tmp_path):
    got = cast.cast(_ch(tmp_path), tmp_path / "data", 12, {"ch1-s002": _stage(7)})
    assert [c["speaker"] for c in got] == [
        "Ilse",
        "Bram",
    ]  # a wrong or partial EVT never deletes a cast member
    assert len(got[1]["candidates"]) == 1


@pytest.mark.parametrize("sid, res", [
    ("81", 81), ("M2136_002", 2136), (81, 81), ("0", None), (0, None), (None, None), ("Protagonist", None), (True, None),
    ("M12_x", None),
])  # fmt: skip
def test_a_speaker_id_maps_to_its_evt_resource_in_both_table_forms(sid, res):
    # the real script table writes ids as text, "81" or "M2136_002"; ints alone matched no ch1 speaker at all
    assert cast.resource_of(sid) == res
